"""One interface for every way of getting an answer: live API, cache, or rule-based mock.

Purpose:
    The rest of the application asks an ``LLMClient`` to ``complete`` a request and gets a
    response with text and token counts. Which engine answers is decided once, by
    ``build_llm_client``, from the setting ``LLM_MODE``.

Concepts used (good interview topics):
    * Provider-agnostic interface (a Protocol): swapping OpenAI for another provider means
      writing one new class, not changing the agent.
    * Three modes. ``mock`` is a rule-based stand-in that needs no key and costs nothing;
      ``replay`` answers only from the cache of earlier live calls; ``live`` calls the API
      and caches every answer.
    * Cache by content hash: model, prompt version and the exact text decide the key, so a
      changed prompt or input is never served an old answer.
    * Retries with exponential backoff for temporary errors (rate limit, timeout, server
      error) and no retry for permanent ones (bad key, bad request).
    * Dependency injection: the real SDK client, the sleep function and the clock are
      parameters, so every behaviour here is tested without a network.

Finance example:
    The golden-set evaluation runs 50 exceptions. The first run pays for 50 calls; every later
    run with the same prompt is answered from the cache at zero cost.

Used by:
    ``reconmind.ai.analyze``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from reconmind.ai.budget import estimate_tokens, get_price
from reconmind.settings import Settings

logger = logging.getLogger(__name__)

MODE_LIVE = "live"
MODE_REPLAY = "replay"
MODE_MOCK = "mock"

_TRANSIENT_ERROR_NAMES = frozenset(
    {"RateLimitError", "APIConnectionError", "APITimeoutError", "InternalServerError",
     "ServiceUnavailableError", "Timeout", "TimeoutError", "ConnectionError"}
)
_BACKOFF_SECONDS = (1.0, 2.0, 4.0, 8.0)


class LLMError(RuntimeError):
    """A call failed and retrying will not help (bad key, bad request, empty answer)."""


class LLMTransientError(LLMError):
    """A call failed for a temporary reason and may succeed if repeated."""


class LLMNotConfiguredError(LLMError):
    """The client cannot be used because a setting is missing."""


class ReplayMissError(LLMError):
    """Replay mode was asked for an answer that is not in the cache."""


@dataclass(frozen=True)
class LLMRequest:
    """What to ask the model.

    Attributes:
        system: System prompt (the rules).
        user: User message (the data of one exception).
        model: Model id.
        prompt_version: Version label of the system prompt (part of the cache key).
        max_output_tokens: Upper limit of output tokens.
    """

    system: str
    user: str
    model: str
    prompt_version: str
    max_output_tokens: int


@dataclass(frozen=True)
class LLMResponse:
    """What the model answered.

    Attributes:
        text: The reply text.
        tokens_in: Input tokens billed.
        tokens_out: Output tokens billed (including hidden reasoning tokens).
        model: Model that answered.
        mode: "live", "replay" or "mock".
        latency_ms: Time the call took.
        cached: True when the answer came from the cache (no cost).
    """

    text: str
    tokens_in: int
    tokens_out: int
    model: str
    mode: str
    latency_ms: int = 0
    cached: bool = False


class LLMClient(Protocol):
    """Anything that can answer an ``LLMRequest``."""

    mode: str

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Answer the request, or raise ``LLMError``."""
        ...


def cache_key(request: LLMRequest) -> str:
    """Return the cache key of a request.

    Args:
        request: The request.

    Returns:
        A SHA-256 hex digest of model, prompt version, system and user text.
    """
    payload = json.dumps(
        [request.model, request.prompt_version, request.system, request.user], ensure_ascii=False
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class MockLLM:
    """A rule-based stand-in for a language model. It is not an AI.

    It reads the exception in the user message and answers with the rule engine's own
    suggestion, in the same JSON format a real model must use. This makes the whole pipeline
    runnable with no key and no cost, and is the baseline the real model is compared with.
    """

    mode = MODE_MOCK
    _CODE = re.compile(r"\bE(0[1-9]|10)\b")

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Answer from the exception data in the request.

        Args:
            request: A request whose user text is the JSON built by ``messages``.

        Returns:
            A valid-format answer with zero cost.

        Raises:
            LLMError: If the user text is not the expected JSON.
        """
        started = time.perf_counter()
        try:
            data = json.loads(_first_json_object(request.user))
            exception = data["exception"]
        except (ValueError, KeyError, TypeError) as error:
            raise LLMError(f"MockLLM cannot read the request: {error}") from error

        instruction = str(data.get("sme_instruction", ""))
        asked = self._CODE.search(instruction)
        suggested = exception.get("suggested_category")
        code = f"E{asked.group(1)}" if asked else (suggested or "UNDETERMINED")
        confidence = 0.30 if code == "UNDETERMINED" else 0.80
        lines = data.get("lines", [])
        shown = ", ".join(
            f"{line['doc_no']} ({line['doc_type']}) {line['amount']} {exception.get('currency') or ''}".strip()
            for line in lines[:3]
        )
        rationale = (
            f"Rule engine reason {exception.get('rule_reason')}; "
            f"suggested category {suggested or 'none'}. Documents: {shown or 'none'}."
        )
        candidates = data.get("candidate_lines", [])
        proposed = candidates[0]["group_key"] if code == "E01" and candidates else None
        reply = {
            "category_code": code,
            "confidence": confidence,
            "rationale": rationale,
            "evidence": [
                {"fact": f"Rule reason is {exception.get('rule_reason')}", "supports": True},
                {"fact": f"{len(lines)} open line(s) in the group", "supports": True},
            ],
            "proposed_match_group_key": proposed,
            "cited_sources": [],
        }
        text = json.dumps(reply)
        return LLMResponse(
            text=text, tokens_in=estimate_tokens(request.system + request.user),
            tokens_out=estimate_tokens(text), model="mock", mode=MODE_MOCK,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


def _first_json_object(text: str) -> str:
    """Return the text from the first "{" to the last "}" (the user message is JSON)."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the request")
    return text[start : end + 1]


class CachingLLM:
    """Wraps another client with a database cache; with no inner client it is replay mode.

    Attributes:
        mode: "live" when an inner client exists, otherwise "replay".
    """

    def __init__(self, conn: sqlite3.Connection, inner: LLMClient | None) -> None:
        """Create the wrapper.

        Args:
            conn: An open connection (table ``llm_cache``).
            inner: The client to call on a cache miss, or None for replay-only.
        """
        self._conn = conn
        self._inner = inner
        self.mode = MODE_LIVE if inner is not None else MODE_REPLAY

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Return the cached answer, or call the inner client and cache its answer.

        Args:
            request: The request.

        Returns:
            The response; ``cached`` is True for a cache hit.

        Raises:
            ReplayMissError: In replay mode when there is no cached answer.
            LLMError: When the inner client fails.
        """
        key = cache_key(request)
        row = self._conn.execute(
            "SELECT response_text, model FROM llm_cache WHERE cache_key = ?", (key,)
        ).fetchone()
        if row is not None:
            logger.info("LLM cache hit for model %s", row["model"])
            return LLMResponse(row["response_text"], 0, 0, row["model"], self.mode, 0, True)
        if self._inner is None:
            raise ReplayMissError("No cached answer for this request (replay mode)")
        response = self._inner.complete(request)
        with self._conn:  # commit the cache row on its own
            self._conn.execute(
                "INSERT OR REPLACE INTO llm_cache (cache_key, model, prompt_version, "
                "response_text, tokens_in, tokens_out) VALUES (?, ?, ?, ?, ?, ?)",
                (key, response.model, request.prompt_version, response.text,
                 response.tokens_in, response.tokens_out),
            )
        return response


class OpenAILLM:
    """Calls the OpenAI Chat Completions API.

    The SDK is imported only when the client is created, so the rest of the project works
    without it. A ready-made SDK client can be injected for tests.
    """

    mode = MODE_LIVE

    def __init__(self, api_key: str, sdk_client: Any | None = None, timeout_s: float = 60.0) -> None:
        """Create the client.

        Args:
            api_key: The API key (never logged).
            sdk_client: An object with ``chat.completions.create`` (for tests). If omitted,
                the ``openai`` package is imported and used.
            timeout_s: Seconds to wait for one call.

        Raises:
            LLMNotConfiguredError: If there is no key, or the ``openai`` package is missing.
        """
        if sdk_client is None:
            if not api_key:
                raise LLMNotConfiguredError("OPENAI_API_KEY is not set")
            try:
                from openai import OpenAI
            except ImportError as error:
                raise LLMNotConfiguredError("The 'openai' package is not installed") from error
            sdk_client = OpenAI(api_key=api_key, timeout=timeout_s)
        self._sdk = sdk_client

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Send the request and return the reply.

        Args:
            request: The request.

        Returns:
            The response with the token usage reported by the API.

        Raises:
            LLMTransientError: For rate limits, timeouts, connection and server errors.
            LLMError: For every other failure, including an empty reply.
        """
        started = time.perf_counter()
        try:
            result = self._sdk.chat.completions.create(
                model=request.model,
                messages=[
                    {"role": "system", "content": request.system},
                    {"role": "user", "content": request.user},
                ],
                response_format={"type": "json_object"},
                max_completion_tokens=request.max_output_tokens,
            )
        except Exception as error:  # the SDK raises its own exception classes
            name = type(error).__name__
            if name in _TRANSIENT_ERROR_NAMES:
                raise LLMTransientError(f"{name}: {error}") from error
            raise LLMError(f"{name}: {error}") from error
        try:
            text = result.choices[0].message.content or ""
            usage = result.usage
            tokens_in, tokens_out = int(usage.prompt_tokens), int(usage.completion_tokens)
        except (AttributeError, IndexError, TypeError) as error:
            raise LLMError(f"Unexpected response shape from the API: {error}") from error
        if not text.strip():
            raise LLMError("The model returned an empty answer (output limit too low?)")
        return LLMResponse(
            text=text, tokens_in=tokens_in, tokens_out=tokens_out, model=request.model,
            mode=MODE_LIVE, latency_ms=int((time.perf_counter() - started) * 1000),
        )


def complete_with_retries(
    client: LLMClient,
    request: LLMRequest,
    attempts: int = 3,
    sleep: Callable[[float], None] = time.sleep,
) -> LLMResponse:
    """Call a client, repeating after temporary errors with growing pauses.

    Args:
        client: The client.
        request: The request.
        attempts: Total tries (at least 1).
        sleep: Function used to wait (replaced in tests).

    Returns:
        The response.

    Raises:
        LLMTransientError: If every attempt failed with a temporary error.
        LLMError: Immediately, for a permanent error.
    """
    last: LLMTransientError | None = None
    for attempt in range(1, max(attempts, 1) + 1):
        try:
            return client.complete(request)
        except LLMTransientError as error:
            last = error
            if attempt < attempts:
                pause = _BACKOFF_SECONDS[min(attempt - 1, len(_BACKOFF_SECONDS) - 1)]
                logger.warning("Temporary LLM error (attempt %d of %d): %s; waiting %.0fs",
                               attempt, attempts, error, pause)
                sleep(pause)
    assert last is not None
    raise last


def build_llm_client(settings: Settings, conn: sqlite3.Connection) -> LLMClient:
    """Create the client for the configured mode.

    Args:
        settings: Application settings (``llm_mode``, ``llm_model``, key).
        conn: An open connection (cache and prices).

    Returns:
        ``MockLLM`` (mock), ``CachingLLM`` without an inner client (replay), or
        ``CachingLLM`` around ``OpenAILLM`` (live).

    Raises:
        reconmind.ai.budget.PriceNotConfigured: In live mode, if the model has no price.
        LLMNotConfiguredError: In live mode, if the key or the package is missing.
    """
    if settings.llm_mode == MODE_MOCK:
        return MockLLM()
    if settings.llm_mode == MODE_REPLAY:
        return CachingLLM(conn, None)
    get_price(conn, settings.llm_model)  # refuse early if the model has no verified price
    return CachingLLM(conn, OpenAILLM(settings.openai_api_key.reveal()))
