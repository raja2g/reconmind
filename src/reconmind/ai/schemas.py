"""The Pydantic contract of an AI analysis.

Purpose:
    Turn a checked JSON payload into a typed Python object, and describe the contract as a
    JSON Schema. This is the "structured output" of the AI: not free text, but a validated
    object with known fields.

Concepts used (good interview topics):
    * Pydantic v2 models: field types, numeric bounds and custom validators in one place.
    * ``extra="forbid"``: unknown fields are errors, so the model cannot smuggle in extras.
    * One contract, two uses: validate the reply, and export ``model_json_schema()`` for
      documentation or for providers that accept a JSON Schema.
    * Layered validation: ``analysis.py`` enforces business rules first (catalog codes,
      SME-instruction rule); this model then guarantees the types.

Finance example:
    ``ExceptionAnalysis`` says: a category code, a confidence between 0 and 1, a rationale of
    at most 60 words, one to six pieces of evidence that each say whether they support the
    category, and an optional counterpart group (only for E01).

Used by:
    ``reconmind.ai.analyze`` (conversion) and, from Day 10, the LangGraph agent.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from reconmind.ai.analysis import (
    MAX_CITED_SOURCES,
    MAX_EVIDENCE,
    MAX_FACT_CHARS,
    MAX_RATIONALE_WORDS,
    MIN_EVIDENCE,
)

logger = logging.getLogger(__name__)


class Evidence(BaseModel):
    """One fact that supports or contradicts the chosen category."""

    model_config = ConfigDict(extra="forbid")

    fact: str = Field(min_length=1, max_length=MAX_FACT_CHARS)
    supports: bool


class ExceptionAnalysis(BaseModel):
    """The AI's classification of one exception."""

    model_config = ConfigDict(extra="forbid")

    category_code: str = Field(min_length=3, max_length=20)
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(min_length=1)
    evidence: list[Evidence] = Field(min_length=MIN_EVIDENCE, max_length=MAX_EVIDENCE)
    proposed_match_group_key: str | None = None
    cited_sources: list[str] = Field(default_factory=list, max_length=MAX_CITED_SOURCES)

    @field_validator("rationale")
    @classmethod
    def _rationale_is_short(cls, value: str) -> str:
        """Reject a rationale longer than the word limit and trim spaces."""
        text = value.strip()
        if not text:
            raise ValueError("rationale must not be blank")
        if len(text.split()) > MAX_RATIONALE_WORDS:
            raise ValueError(f"rationale must have at most {MAX_RATIONALE_WORDS} words")
        return text


def to_analysis(payload: dict[str, Any]) -> ExceptionAnalysis:
    """Convert a checked payload into an ``ExceptionAnalysis``.

    Args:
        payload: A dictionary that already passed ``analysis.check_payload``.

    Returns:
        The typed object.

    Raises:
        ValueError: If Pydantic rejects the payload; the message lists every field problem.
    """
    try:
        return ExceptionAnalysis.model_validate(payload)
    except ValidationError as error:
        problems = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()]
        raise ValueError("; ".join(problems)) from error


def analysis_json_schema() -> dict[str, Any]:
    """Return the JSON Schema of ``ExceptionAnalysis`` (for documentation and providers)."""
    return ExceptionAnalysis.model_json_schema()
