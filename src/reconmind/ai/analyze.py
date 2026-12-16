"""Analyse one exception: build the input, call the model, validate, retry, record.

Purpose:
    The single service that turns an exception into a validated AI analysis, safely:
    within budget, with retries for temporary errors, with a second chance if the reply is
    invalid, and with every attempt written to the ledger.

Concepts used (good interview topics):
    * Guardrails around a probabilistic component: budget check before the call, strict
      validation after it, and a defined result (never a crash) for every failure.
    * Self-correction loop: if the first reply breaks a rule, the second attempt tells the
      model exactly which rules it broke.
    * Failure is an outcome, not an exception: ``AnalysisOutcome.status`` is SUCCESS,
      INVALID_OUTPUT, ERROR or BUDGET_STOP, so the workflow (Day 10) can route to the SME
      with the rule engine's suggestion when the AI is unavailable.
    * The AI never changes data here. This service only reads the database and writes the
      ``agent_runs`` ledger.

Finance example:
    The budget guard has 0.002 USD left and a call could cost 0.018 USD in the worst case.
    The call is not sent, the run is recorded as BUDGET_STOP, and the exception goes to the
    SME with the rule-based suggestion only.

Used by:
    ``scripts/analyze_exception.py`` and, from Day 10, the LangGraph agent.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from reconmind.ai.analysis import CatalogRules, parse_payload
from reconmind.ai.budget import BudgetExceeded, BudgetGuard, get_price
from reconmind.ai.llm_client import (
    MODE_LIVE,
    MODE_MOCK,
    LLMClient,
    LLMError,
    LLMRequest,
    complete_with_retries,
)
from reconmind.ai.messages import build_agent_input, to_user_message
from reconmind.ai.prompts import load_exception_prompt
from reconmind.ai.runs import (
    OUTCOME_BUDGET_STOP,
    OUTCOME_ERROR,
    OUTCOME_INVALID,
    OUTCOME_SUCCESS,
    record_agent_run,
)
from reconmind.db import repo
from reconmind.settings import Settings

logger = logging.getLogger(__name__)

STATUS_SUCCESS = OUTCOME_SUCCESS
STATUS_INVALID = OUTCOME_INVALID
STATUS_ERROR = OUTCOME_ERROR
STATUS_BUDGET_STOP = OUTCOME_BUDGET_STOP


@dataclass(frozen=True)
class AnalysisConfig:
    """Settings of one analysis run.

    Attributes:
        model: Model id ("mock" in mock mode).
        llm_mode: "live", "replay" or "mock".
        prompt_version: Prompt label, for example "v1.0".
        max_output_tokens: Output limit per call.
        max_attempts: Attempts to get a valid answer (the second repeats with the errors).
        retry_attempts: Tries per call for temporary provider errors.
        budget_limit_usd: Hard cap on total live spend.
    """

    model: str
    llm_mode: str
    prompt_version: str
    max_output_tokens: int
    max_attempts: int
    retry_attempts: int
    budget_limit_usd: Decimal


@dataclass
class AnalysisOutcome:
    """The result of analysing one exception.

    Attributes:
        exception_id: The exception.
        status: SUCCESS, INVALID_OUTPUT, ERROR or BUDGET_STOP.
        analysis: The typed analysis on success (an ``ExceptionAnalysis``), else None.
        problems: Why the last attempt failed (empty on success).
        attempts: Attempts made.
        cost_usd: Total cost of the attempts in USD.
        run_ids: Ids of the ``agent_runs`` rows written.
    """

    exception_id: int
    status: str
    analysis: Any | None = None
    problems: list[str] = field(default_factory=list)
    attempts: int = 0
    cost_usd: Decimal = Decimal(0)
    run_ids: list[int] = field(default_factory=list)


def load_analysis_config(conn: sqlite3.Connection, settings: Settings) -> AnalysisConfig:
    """Build the run configuration from settings and the parameter table.

    Args:
        conn: An open connection with seeded configuration.
        settings: Application settings.

    Returns:
        The configuration.
    """
    mode = settings.llm_mode
    return AnalysisConfig(
        model="mock" if mode == MODE_MOCK else settings.llm_model,
        llm_mode=mode,
        prompt_version=repo.get_param(conn, "prompt_version"),
        max_output_tokens=repo.get_int_param(conn, "llm_max_output_tokens"),
        max_attempts=repo.get_int_param(conn, "llm_max_attempts"),
        retry_attempts=repo.get_int_param(conn, "llm_retry_attempts"),
        budget_limit_usd=Decimal(str(settings.llm_budget_usd)),
    )


def catalog_rules(conn: sqlite3.Connection) -> CatalogRules:
    """Read the catalog codes and the undetectable codes from the database."""
    rows = repo.get_catalog(conn)
    return CatalogRules(
        valid_codes=frozenset(r["code"] for r in rows),
        undetectable_codes=frozenset(r["code"] for r in rows if not r["detectable"]),
    )


def default_to_model(payload: dict[str, Any]) -> Any:
    """Convert a checked payload to the Pydantic ``ExceptionAnalysis``.

    Imported on use, so modules that only need the checks do not need Pydantic installed.

    Args:
        payload: A payload that passed ``analysis.check_payload``.

    Returns:
        The typed analysis.

    Raises:
        ValueError: If Pydantic rejects the payload.
    """
    from reconmind.ai.schemas import to_analysis

    return to_analysis(payload)


def _feedback(problems: list[str]) -> str:
    """Text appended to the second attempt, listing the rules the first reply broke."""
    cleaned = "; ".join(problems).replace("{", "(").replace("}", ")")
    return (
        f"\n\nYour previous reply was rejected for these reasons: {cleaned}. "
        "Reply again with ONLY the JSON object in the required shape."
    )


def analyze_exception(
    conn: sqlite3.Connection,
    client: LLMClient,
    exception_id: int,
    config: AnalysisConfig,
    *,
    sme_instruction: str = "",
    loop: int = 0,
    to_model: Callable[[dict[str, Any]], Any] = default_to_model,
    sleep: Callable[[float], None] = time.sleep,
) -> AnalysisOutcome:
    """Analyse one exception with the language model.

    Args:
        conn: An open connection.
        client: The LLM client (mock, replay or live).
        exception_id: Id of the exception to analyse.
        config: Run configuration.
        sme_instruction: Instruction from the SME on a re-analysis.
        loop: Number of re-analysis rounds already done.
        to_model: Converts a checked payload to a typed object (replaced in tests).
        sleep: Function used to wait between retries (replaced in tests).

    Returns:
        The outcome. This function does not raise for AI failures; it reports them.

    Raises:
        reconmind.ai.messages.ExceptionNotFound: If the exception does not exist.
        reconmind.ai.budget.PriceNotConfigured: In live mode, if the model has no price.
    """
    system = load_exception_prompt(config.prompt_version)
    base_user = to_user_message(build_agent_input(conn, exception_id, sme_instruction, loop))
    rules = catalog_rules(conn)
    live = config.llm_mode == MODE_LIVE
    price = get_price(conn, config.model) if live else None
    guard = BudgetGuard(conn, config.budget_limit_usd) if live else None

    outcome = AnalysisOutcome(exception_id=exception_id, status=STATUS_INVALID)
    user = base_user
    for attempt in range(1, config.max_attempts + 1):
        outcome.attempts = attempt
        request = LLMRequest(system, user, config.model, config.prompt_version,
                             config.max_output_tokens)

        def log(status: str, response_text: str, tokens: tuple[int, int] = (0, 0),
                cost: Decimal = Decimal(0), latency: int = 0, mode: str = config.llm_mode) -> None:
            outcome.run_ids.append(record_agent_run(
                conn, exception_id=exception_id, attempt=attempt, # noqa: B023
                prompt_version=config.prompt_version, model=config.model, llm_mode=mode,
                tokens_in=tokens[0], tokens_out=tokens[1], cost_usd=cost, latency_ms=latency,
                outcome=status, input_text=user, output_text=response_text)) # noqa: B023

        if guard is not None and price is not None:
            try:
                guard.check(price, system + user, config.max_output_tokens)
            except BudgetExceeded as error:
                log(OUTCOME_BUDGET_STOP, str(error))
                outcome.status, outcome.problems = STATUS_BUDGET_STOP, [str(error)]
                logger.warning("Exception %d: %s", exception_id, error)
                return outcome
        try:
            response = complete_with_retries(client, request, config.retry_attempts, sleep)
        except LLMError as error:
            log(OUTCOME_ERROR, f"{type(error).__name__}: {error}")
            outcome.status, outcome.problems = STATUS_ERROR, [str(error)]
            logger.error("Exception %d: LLM call failed: %s", exception_id, error)
            return outcome

        cost = Decimal(0)
        if price is not None and response.mode == MODE_LIVE and not response.cached:
            cost = price.cost(response.tokens_in, response.tokens_out)
        outcome.cost_usd += cost

        payload, problems = parse_payload(response.text, rules, sme_instruction)
        analysis = None
        if not problems and payload is not None:
            try:
                analysis = to_model(payload)
            except ValueError as error:
                problems = [str(error)]
        tokens = (response.tokens_in, response.tokens_out)
        if not problems:
            log(OUTCOME_SUCCESS, response.text, tokens, cost, response.latency_ms, response.mode)
            outcome.status, outcome.analysis, outcome.problems = STATUS_SUCCESS, analysis, []
            logger.info("Exception %d analysed on attempt %d (cost %s USD)", exception_id,
                        attempt, outcome.cost_usd)
            return outcome
        log(OUTCOME_INVALID, response.text, tokens, cost, response.latency_ms, response.mode)
        outcome.problems = problems
        logger.warning("Exception %d: invalid reply on attempt %d: %s", exception_id, attempt,
                       problems)
        user = base_user + _feedback(problems)
    outcome.status = STATUS_INVALID
    return outcome
