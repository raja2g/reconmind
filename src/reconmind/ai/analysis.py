"""Find the JSON in an LLM reply and check it against the business rules.

Purpose:
    Models sometimes wrap their answer in stray words or code fences, or return values
    that look right but break a rule (a category that does not exist, a confidence of 1.4,
    a rationale of 200 words). This module is the strict gate between the model's text and
    the rest of the application.

Concepts used (good interview topics):
    * Never trust model output: extract, parse, then validate every field.
    * Defence in depth with ``schemas.py``: this module enforces business rules in plain
      Python (catalog codes, undetectable categories need an SME instruction, a confidence
      ceiling for UNDETERMINED); the Pydantic model then gives the typed object.
    * Specific, readable error messages: the same messages are fed back to the model on
      the retry, so it can correct itself.
    * Pure functions: no I/O, trivial to test, including with deliberately bad input.

Finance example:
    The model answers {"category_code": "E11", ...}. There is no E11 in the catalog, so the
    reply is rejected with "category_code 'E11' is not in the catalog" and never reaches the
    SME screen.

Used by:
    ``reconmind.ai.analyze`` and ``reconmind.ai.schemas`` (word limit).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

UNDETERMINED = "UNDETERMINED"
MAX_RATIONALE_WORDS = 60
UNDETERMINED_MAX_CONFIDENCE = 0.30
MIN_EVIDENCE = 1
MAX_EVIDENCE = 6
MAX_CITED_SOURCES = 6
MAX_FACT_CHARS = 300
ALLOWED_KEYS = frozenset(
    {"category_code", "confidence", "rationale", "evidence", "proposed_match_group_key",
     "cited_sources"}
)
REQUIRED_KEYS = ALLOWED_KEYS - {"cited_sources"}
EXPECTED_JSON_SHAPE = (
    '{"category_code": "E03", "confidence": 0.0, "rationale": "", '
    '"evidence": [{"fact": "", "supports": true}], "proposed_match_group_key": null, '
    '"cited_sources": []}'
)


@dataclass(frozen=True)
class CatalogRules:
    """The parts of the catalog the checks need.

    Attributes:
        valid_codes: All catalog codes (E01 to E10).
        undetectable_codes: Codes that may be chosen only on an SME instruction.
    """

    valid_codes: frozenset[str]
    undetectable_codes: frozenset[str]


def extract_json(text: str) -> str | None:
    """Cut the JSON object out of a reply.

    Takes everything from the first "{" to the last "}", which removes stray words and
    code fences around the object.

    Args:
        text: The model's reply.

    Returns:
        The text of the object, or None if there is no object.
    """
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    return text[start : end + 1]


def _is_number(value: Any) -> bool:
    """True for int and float, but not for bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_payload(
    payload: Any, rules: CatalogRules, sme_instruction: str = ""
) -> tuple[dict[str, Any] | None, list[str]]:
    """Check a parsed reply against the structure and the business rules.

    Args:
        payload: The parsed JSON value.
        rules: Catalog codes and undetectable codes.
        sme_instruction: The SME's instruction, if any. Undetectable categories (E04, E05,
            E10) are accepted only when it is not empty.

    Returns:
        (clean payload, problems). The payload is None when there are problems. The clean
        payload always contains ``cited_sources``.
    """
    if not isinstance(payload, dict):
        return None, ["reply must be a JSON object"]
    problems: list[str] = []
    for key in sorted(REQUIRED_KEYS - payload.keys()):
        problems.append(f"missing field {key!r}")
    for key in sorted(payload.keys() - ALLOWED_KEYS):
        problems.append(f"unexpected field {key!r}")
    if problems:
        return None, problems

    code = payload["category_code"]
    if not isinstance(code, str) or code != UNDETERMINED and code not in rules.valid_codes:
        problems.append(f"category_code {code!r} is not in the catalog (or UNDETERMINED)")
    elif code in rules.undetectable_codes and not sme_instruction.strip():
        problems.append(f"category {code} cannot be detected from the data; choose it only if "
                        "the SME instruction says so")

    confidence = payload["confidence"]
    if not _is_number(confidence) or not 0 <= confidence <= 1:
        problems.append("confidence must be a number from 0 to 1")
    elif code == UNDETERMINED and confidence > UNDETERMINED_MAX_CONFIDENCE:
        problems.append(f"UNDETERMINED needs a confidence of {UNDETERMINED_MAX_CONFIDENCE} or less")

    rationale = payload["rationale"]
    if not isinstance(rationale, str) or not rationale.strip():
        problems.append("rationale must be a non-empty text")
    elif len(rationale.split()) > MAX_RATIONALE_WORDS:
        problems.append(f"rationale has {len(rationale.split())} words; the limit is "
                        f"{MAX_RATIONALE_WORDS}")

    evidence = payload["evidence"]
    if not isinstance(evidence, list) or not MIN_EVIDENCE <= len(evidence) <= MAX_EVIDENCE:
        problems.append(f"evidence must be a list of {MIN_EVIDENCE} to {MAX_EVIDENCE} items")
    else:
        for index, item in enumerate(evidence, start=1):
            if (
                not isinstance(item, dict)
                or set(item) != {"fact", "supports"}
                or not isinstance(item["fact"], str)
                or not item["fact"].strip()
                or len(item["fact"]) > MAX_FACT_CHARS
                or not isinstance(item["supports"], bool)
            ):
                problems.append(f"evidence item {index} must be "
                                '{"fact": short text, "supports": true or false}')

    proposed = payload["proposed_match_group_key"]
    if proposed is not None and (not isinstance(proposed, str) or not proposed.strip()):
        problems.append("proposed_match_group_key must be a text or null")
    elif proposed is not None and code != "E01":
        problems.append("proposed_match_group_key may be set only for category E01")

    sources = payload.get("cited_sources", [])
    if (
        not isinstance(sources, list)
        or len(sources) > MAX_CITED_SOURCES
        or not all(isinstance(s, str) and s.strip() for s in sources)
    ):
        problems.append(f"cited_sources must be a list of at most {MAX_CITED_SOURCES} texts")

    if problems:
        return None, problems
    clean = dict(payload)
    clean["cited_sources"] = list(sources)
    return clean, []


def parse_payload(
    text: str, rules: CatalogRules, sme_instruction: str = ""
) -> tuple[dict[str, Any] | None, list[str]]:
    """Extract, parse and check a reply in one step.

    Args:
        text: The model's reply.
        rules: Catalog codes and undetectable codes.
        sme_instruction: The SME's instruction, if any.

    Returns:
        (clean payload, problems), as ``check_payload``.
    """
    raw = extract_json(text)
    if raw is None:
        return None, ["no JSON object found in the reply"]
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        return None, [f"the reply is not valid JSON ({error.msg} at position {error.pos})"]
    return check_payload(payload, rules, sme_instruction)
