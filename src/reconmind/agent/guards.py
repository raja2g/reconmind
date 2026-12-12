"""Deterministic checks on the model's answer. Plain Python: no model, no network.

The guards never change the model's raw answer. They produce flags, a validated proposed match key and a triage score.
Every AI-classified exception still goes to the SME (decision D13); flags tell the SME where to look first.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

HARD_FLAGS = frozenset({
    "PROPOSED_KEY_NOT_A_CANDIDATE", "KEY_ON_NON_E01", "E01_NO_MATCH_PROPOSED", "CONTRADICTING_EVIDENCE",
})


def find_value(obj: Any, key: str) -> Any:
    """Return the first value stored under ``key`` anywhere inside nested dicts and lists (None if absent)."""
    if isinstance(obj, dict):
        if key in obj and obj[key] not in (None, "", [], ()):
            return obj[key]
        for value in obj.values():
            found = find_value(value, key)
            if found is not None:
                return found
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            found = find_value(item, key)
            if found is not None:
                return found
    return None


def candidate_keys(agent_input: Any) -> set[str]:
    """Collect the group keys of every candidate list in the model input."""
    keys: set[str] = set()

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for name, value in obj.items():
                if "candidate" in str(name).lower() and isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict) and item.get("group_key"):
                            keys.add(str(item["group_key"]))
                walk(value)
        elif isinstance(obj, (list, tuple)):
            for item in obj:
                walk(item)

    walk(agent_input)
    return keys


def _source_file(source: object) -> str:
    """'Exception_Catalog.md#e03-section' -> 'exception_catalog.md' (the model cites sections, retrieval names files)."""
    return str(source).split("#", 1)[0].strip().lower()


@dataclass
class Verdict:
    flags: list[str] = field(default_factory=list)
    proposed_match_group_key: str | None = None
    score: float = 0.0


def _evidence_counts(evidence: Any) -> tuple[int, int]:
    supports = contradicts = 0
    for item in evidence or []:
        flag = item.get("supports") if isinstance(item, dict) else getattr(item, "supports", None)
        if flag is True:
            supports += 1
        elif flag is False:
            contradicts += 1
    return supports, contradicts


def evaluate(analysis: dict[str, Any], agent_input: Any, policy_sources: set[str] | None = None,
             min_confidence: float = 0.5) -> Verdict:
    """Check one analysis and return flags, the validated match key and the triage score (0 to 1)."""
    flags: list[str] = []
    code = analysis.get("category_code")
    try:
        confidence = float(analysis.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0

    if code == "UNDETERMINED":
        flags.append("UNDETERMINED")
    if confidence < min_confidence:
        flags.append("LOW_CONFIDENCE")

    supports, contradicts = _evidence_counts(analysis.get("evidence"))
    if supports == 0:
        flags.append("NO_SUPPORTING_EVIDENCE")
    if contradicts and contradicts >= supports:
        flags.append("CONTRADICTING_EVIDENCE")

    key = analysis.get("proposed_match_group_key") or None
    if code == "E01":
        if not key:
            flags.append("E01_NO_MATCH_PROPOSED")
        else:
            known = candidate_keys(agent_input)
            if known and key not in known:
                flags.append("PROPOSED_KEY_NOT_A_CANDIDATE")
                key = None
            elif not known:
                flags.append("CANDIDATES_UNCHECKED")
    elif key:
        flags.append("KEY_ON_NON_E01")
        key = None

    cited = analysis.get("cited_sources") or []
    known = {_source_file(s) for s in (policy_sources or set())}
    if known and any(_source_file(source) not in known for source in cited):
        flags.append("CITATION_NOT_RETRIEVED")

    total = supports + contradicts
    ratio = supports / total if total else 0.0
    score = confidence * ratio
    if HARD_FLAGS.intersection(flags):
        score *= 0.5
    return Verdict(flags=flags, proposed_match_group_key=key, score=round(score, 2))
