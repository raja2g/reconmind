"""Deterministic checks on the model's answer. Plain Python: no model, no network.

The guards never change the model's raw answer. They produce flags, a validated proposed match key and a triage score.
Every AI-classified exception still goes to the SME (decision D13); flags tell the SME where to look first.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

HARD_FLAGS = frozenset({
    "PROPOSED_KEY_NOT_A_CANDIDATE", "PROPOSED_SET_DOES_NOT_NET", "KEY_ON_NON_E01",
    "E01_NO_MATCH_PROPOSED", "CONTRADICTING_EVIDENCE", "NO_RULE_HINT_BUT_CLASSIFIED", "CATEGORY_NOT_SUPPORTED_BY_LINES",
})
LEASING_ROLE = "LEASING"
INVOICE_SIDE_ROLES = frozenset({"INVOICE", "CREDIT", "ADJUSTMENT", "GOODSRECEIPT"})
POLICY_PREFIX = "policy_excerpts."
NETTING_LINE_KEYS = ("doc_no", "role", "amount", "currency")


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


def candidate_groups(agent_input: Any) -> list[dict[str, Any]]:
    """The candidate groups that carry their own lines (agent_input['candidate_lines'])."""
    groups = agent_input.get("candidate_lines") if isinstance(agent_input, dict) else None
    return [g for g in (groups or []) if isinstance(g, dict) and g.get("group_key") and g.get("lines")]


def netting_lines(agent_input: Any, group_key: str) -> list[dict[str, Any]] | None:
    """The set to test for a proposed match: the exception's own lines plus the candidate group's lines.

    Each line is reduced to the fields the validate_netting tool takes. None when the group is not a candidate.
    """
    own = agent_input.get("lines") if isinstance(agent_input, dict) else None
    for group in candidate_groups(agent_input):
        if group["group_key"] == group_key:
            merged = list(own or []) + list(group["lines"])
            return [{k: line[k] for k in NETTING_LINE_KEYS if k in line} for line in merged if isinstance(line, dict)]
    return None


def _source_file(source: object) -> str:
    """'policy_excerpts.Exception_Catalog.md#e03' -> 'exception_catalog.md' (the model cites sections, retrieval names files)."""
    name = str(source).split("#", 1)[0].strip().lower()
    return name[len(POLICY_PREFIX):] if name.startswith(POLICY_PREFIX) else name


def no_rule_hint(agent_input: Any) -> bool:
    """True when the rule engine could not suggest any category for this exception. 
    
    The input has an exception section and it carries no suggested_category.
    """
    exception = agent_input.get("exception") if isinstance(agent_input, dict) else None
    return isinstance(exception, dict) and not exception.get("suggested_category")


def _amount(line: dict[str, Any]) -> Decimal | None:
    try:
        return Decimal(str(line.get("amount")))
    except (InvalidOperation, ValueError, TypeError):
        return None


def category_support(code: Any, lines: Any) -> str | None:
    """Why the chosen category cannot be true for these lines, or None when it fits (or cannot be judged).

    Only facts about roles and signs are checked, taken from the catalog definitions. Amount sizes are not.
    """
    if not isinstance(lines, list) or not lines:
        return None
    rows = [line for line in lines if isinstance(line, dict)]
    lease = [r for r in rows if r.get("role") == LEASING_ROLE]
    side = [r for r in rows if r.get("role") in INVOICE_SIDE_ROLES]
    if code == "E01" and bool(lease) == bool(side):
        return "E01 needs a group with lines on one side only"
    if code == "E02" and not (lease and side):
        return "E02 needs both leasing and invoice-side lines"
    if code == "E03" and not (lease and not side):
        return "E03 needs a leasing line and no invoice-side line"
    if code == "E06" and not any(r.get("role") == "INVOICE" and (_amount(r) or 0) < 0 for r in rows):
        return "E06 needs an invoice-role line with a credit (negative) sign"
    if code == "E07" and not any(r.get("role") == "CREDIT" and (_amount(r) or 0) > 0 for r in rows):
        return "E07 needs a credit-role line with a debit (positive) sign"
    if code == "E08" and not (side and not lease):
        return "E08 needs invoice-side lines and no leasing line"
    if code == "E09":
        amounts = [_amount(r) for r in side]
        nets_out = len(side) >= 2 and None not in amounts and sum(amounts) == 0
        if not (any(r.get("role") == "ADJUSTMENT" for r in rows) or nets_out):
            return "E09 needs an adjustment line or invoice-side lines that net to zero among themselves"
    return None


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
             min_confidence: float = 0.5, netting: dict[str, dict[str, Any]] | None = None) -> Verdict:
    """Check one analysis and return flags, the validated match key and the triage score (0 to 1).

    ``netting`` maps a candidate group key to the validate_netting result for the exception plus that group.
    """
    flags: list[str] = []
    code = analysis.get("category_code")
    try:
        confidence = float(analysis.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0

    if code == "UNDETERMINED":
        flags.append("UNDETERMINED")
    elif no_rule_hint(agent_input):
        flags.append("NO_RULE_HINT_BUT_CLASSIFIED")  # the rules could not classify it; the model should not guess
    if code != "UNDETERMINED" and category_support(code, agent_input.get("lines") if isinstance(agent_input, dict) else None):
        flags.append("CATEGORY_NOT_SUPPORTED_BY_LINES")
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
        if key:
            result = (netting or {}).get(key)
            if result is None:
                flags.append("NETTING_UNCHECKED")
            elif result.get("valid") is not True:
                flags.append("PROPOSED_SET_DOES_NOT_NET")
                key = None
    elif key:
        flags.append("KEY_ON_NON_E01")
        key = None

    cited = analysis.get("cited_sources") or []
    known_sources = {_source_file(s) for s in (policy_sources or set())}
    cited_documents = [name for name in (_source_file(s) for s in cited) if name.endswith(".md")]  # ignore input fields
    if known_sources and any(name not in known_sources for name in cited_documents):
        flags.append("CITATION_NOT_RETRIEVED")

    total = supports + contradicts
    ratio = supports / total if total else 0.0
    score = confidence * ratio
    if HARD_FLAGS.intersection(flags):
        score *= 0.5
    return Verdict(flags=flags, proposed_match_group_key=key, score=round(score, 2))
