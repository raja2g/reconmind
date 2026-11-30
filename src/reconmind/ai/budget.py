"""Prices, cost arithmetic and the hard spending cap for LLM calls.

Purpose:
    Make it impossible to overspend. Every live call is priced in advance (worst case), the
    running total is read from the ledger of past calls, and a call that could cross the
    limit is refused before it is sent.

Concepts used (good interview topics):
    * Cost control as code: a budget guard, not a hope. The limit comes from settings.
    * ``Decimal`` for money, here too. Prices are exact decimal text in the config table.
    * Pessimistic estimation: input tokens are estimated generously (3 characters per
      token) and the output is assumed to use the whole allowed maximum.
    * The ledger is the source of truth: spend is the sum of ``agent_runs.cost_usd`` for
      live calls, so a restart or a second process sees the same total.
    * Provider prices are configuration the owner verifies, never guesses in the code.

Finance example:
    With a 4.00 USD cap, a call priced at 0.003 USD is allowed until the ledger reaches
    3.997 USD; the next call is refused and the agent falls back to the rule-based answer.

Used by:
    ``reconmind.ai.analyze`` and ``reconmind.ai.llm_client`` (factory).
"""

from __future__ import annotations

import logging
import math
import sqlite3
from dataclasses import dataclass
from decimal import ROUND_UP, Decimal

logger = logging.getLogger(__name__)

TOKENS_PER_MILLION = Decimal(1_000_000)
CHARS_PER_TOKEN_ESTIMATE = 3  # conservative: real text averages about 4 characters per token
_COST_QUANTUM = Decimal("0.000001")


class BudgetExceeded(RuntimeError):
    """Raised when a call could push total spend past the limit."""


class PriceNotConfigured(LookupError):
    """Raised when a model has no entry in ``config/llm_prices.yaml``."""


@dataclass(frozen=True)
class Price:
    """USD price of a model per million tokens.

    Attributes:
        model: Model id.
        input_per_million: USD per million input tokens.
        output_per_million: USD per million output tokens.
        verified_on: Date the owner checked the price (text).
    """

    model: str
    input_per_million: Decimal
    output_per_million: Decimal
    verified_on: str = ""

    def cost(self, tokens_in: int, tokens_out: int) -> Decimal:
        """Return the cost in USD of a call, rounded up to a millionth of a dollar.

        Args:
            tokens_in: Input tokens.
            tokens_out: Output tokens (including any hidden reasoning tokens).

        Returns:
            The cost as a ``Decimal``.
        """
        raw = (
            Decimal(tokens_in) * self.input_per_million
            + Decimal(tokens_out) * self.output_per_million
        ) / TOKENS_PER_MILLION
        return raw.quantize(_COST_QUANTUM, rounding=ROUND_UP)


def estimate_tokens(text: str) -> int:
    """Estimate the number of tokens in a text, on the high side.

    Args:
        text: Any text.

    Returns:
        A pessimistic token estimate (one token per 3 characters, rounded up).
    """
    return math.ceil(len(text) / CHARS_PER_TOKEN_ESTIMATE)


def get_price(conn: sqlite3.Connection, model: str) -> Price:
    """Look up the price of a model.

    Args:
        conn: An open connection with seeded configuration.
        model: Model id as used in ``LLM_MODEL``.

    Returns:
        The price.

    Raises:
        PriceNotConfigured: If the model is not listed.
    """
    row = conn.execute("SELECT * FROM config_llm_prices WHERE model = ?", (model,)).fetchone()
    if row is None:
        raise PriceNotConfigured(
            f"Model {model!r} has no price in config/llm_prices.yaml. Check the provider's pricing "
            "page, add an entry, and run scripts/seed_config.py."
        )
    return Price(
        model=row["model"],
        input_per_million=Decimal(row["input_per_million"]),
        output_per_million=Decimal(row["output_per_million"]),
        verified_on=row["verified_on"],
    )


class BudgetGuard:
    """Refuses calls that could take total live spend past a hard limit.

    Attributes:
        limit_usd: The cap in USD.
    """

    def __init__(self, conn: sqlite3.Connection, limit_usd: Decimal) -> None:
        """Create a guard.

        Args:
            conn: An open connection (the ledger is ``agent_runs``).
            limit_usd: Maximum total live spend in USD.
        """
        self._conn = conn
        self.limit_usd = limit_usd

    def spent_usd(self) -> Decimal:
        """Return the total cost of all live calls recorded so far."""
        row = self._conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM agent_runs WHERE llm_mode = 'live'"
        ).fetchone()
        return Decimal(str(row[0])).quantize(_COST_QUANTUM, rounding=ROUND_UP)

    def remaining_usd(self) -> Decimal:
        """Return how much may still be spent (never negative)."""
        return max(self.limit_usd - self.spent_usd(), Decimal(0))

    def check(self, price: Price, prompt_text: str, max_output_tokens: int) -> Decimal:
        """Approve a call or refuse it.

        The worst case is assumed: an estimated number of input tokens and the maximum
        number of output tokens.

        Args:
            price: Price of the model.
            prompt_text: Everything that will be sent (system and user text).
            max_output_tokens: The output limit sent with the call.

        Returns:
            The worst-case cost of the call, in USD.

        Raises:
            BudgetExceeded: If spent plus worst case would exceed the limit.
        """
        worst_case = price.cost(estimate_tokens(prompt_text), max_output_tokens)
        spent = self.spent_usd()
        if spent + worst_case > self.limit_usd:
            raise BudgetExceeded(
                f"Budget guard: spent {spent} + worst case {worst_case} would exceed "
                f"the limit {self.limit_usd} USD"
            )
        return worst_case
