"""Scoring and reporting. Pure Python, no database and no model."""
from __future__ import annotations

from typing import Any


def score_item(item: dict[str, Any]) -> dict[str, Any]:
    """Add category_ok, match_ok and ok to one evaluated item.

    A hard case also checks the proposed match (check_match): the answer's group key must equal the expected one, and when
    none is expected, none may be proposed.
    """
    scored = dict(item)
    if not item.get("found", True):
        scored.update(category_ok=False, match_ok=None, ok=False)
        return scored
    scored["category_ok"] = item.get("answer_category") == item.get("expected_category")
    if item.get("check_match"):
        scored["match_ok"] = item.get("answer_group_key") == item.get("expected_group_key")
    else:
        scored["match_ok"] = None
    scored["ok"] = bool(scored["category_ok"]) and scored["match_ok"] is not False
    return scored


def _tally(items: list[dict[str, Any]]) -> dict[str, int]:
    return {"total": len(items), "ok": sum(1 for i in items if i.get("ok"))}


def summarise(items: list[dict[str, Any]]) -> dict[str, Any]:
    hard = [i for i in items if i["set"] == "hard"]
    baseline = [i for i in items if i["set"] == "baseline"]
    by_category: dict[str, dict[str, int]] = {}
    for item in hard:
        by_category.setdefault(item["expected_category"], {"total": 0, "ok": 0})
        by_category[item["expected_category"]]["total"] += 1
        by_category[item["expected_category"]]["ok"] += 1 if item.get("ok") else 0
    by_tag: dict[str, dict[str, int]] = {}
    for item in hard:
        for tag in item.get("tags", []):
            by_tag.setdefault(tag, {"total": 0, "ok": 0})
            by_tag[tag]["total"] += 1
            by_tag[tag]["ok"] += 1 if item.get("ok") else 0
    found = [i for i in items if i.get("found", True)]
    return {
        "hard": _tally(hard), "baseline": _tally(baseline), "by_category": by_category, "by_tag": by_tag,
        "not_raised": sum(1 for i in items if not i.get("found", True)),
        "valid_outputs": {"total": len(found), "ok": sum(1 for i in found if i.get("route") == "AWAITING_SME")},
        "cost_usd": round(sum(float(i.get("cost_usd") or 0) for i in items), 6),
    }


def _pct(part: dict[str, int]) -> str:
    return f"{part['ok']}/{part['total']}" + (f" ({100 * part['ok'] / part['total']:.0f}%)" if part["total"] else "")


def format_report(result: dict[str, Any]) -> str:
    summary = result["summary"]
    lines = [
        f"mode {result['mode']}   model {result.get('model')}   prompt {result.get('prompt_version')}   run {result.get('created_at')}",
        f"hard cases   {_pct(summary['hard'])}",
        f"baseline     {_pct(summary['baseline'])}   (expected = the rule engine's own hint)",
        f"valid answers {_pct(summary['valid_outputs'])}   exceptions not raised by the rules: {summary['not_raised']}",
        f"cost         ${summary['cost_usd']:.6f}",
        "", "hard cases by tag:",
    ]
    for tag, part in sorted(summary["by_tag"].items()):
        lines.append(f"  {tag:<14} {_pct(part)}")
    lines += ["", f"{'case':<6}{'exc':>4}  {'expected':<13}{'answer':<13}{'proposed match':<30}{'ok':<4} flags"]
    for item in result["items"]:
        if item["set"] != "hard":
            continue
        proposed = (item.get("answer_group_key") or "-").split("|")[-1]
        lines.append(f"{item['case']:<6}{str(item.get('exception_id') or '-'):>4}  {item['expected_category']:<13}"
                     f"{str(item.get('answer_category')):<13}{proposed:<30}{'yes' if item.get('ok') else 'NO':<4} "
                     f"{', '.join(item.get('flags') or []) or '-'}")
    wrong = [i for i in result["items"] if i["set"] == "baseline" and not i.get("ok")]
    if wrong:
        lines += ["", "baseline differences:"]
        lines += [f"  exception {i.get('exception_id')}: expected {i['expected_category']}, answered {i.get('answer_category')}"
                  for i in wrong]
    return "\n".join(lines)


def format_variation(results: list[dict[str, Any]]) -> str:
    """How much the repeated runs differ: one line per measure with every run's value and the range."""
    def line(label: str, values: list[int], total: int) -> str:
        return f"{label:<26}{', '.join(str(v) for v in values):<14} range {min(values)} to {max(values)} of {total}"

    first = results[0]["summary"]
    rows = [
        line("hard cases right", [r["summary"]["hard"]["ok"] for r in results], first["hard"]["total"]),
        line("baseline right", [r["summary"]["baseline"]["ok"] for r in results], first["baseline"]["total"]),
        line("valid answers", [r["summary"]["valid_outputs"]["ok"] for r in results], first["valid_outputs"]["total"]),
    ]
    cost = sum(float(r.get("cost_usd") or 0) for r in results)
    flipped = {}
    for _index, result in enumerate(results):
        for item in result["items"]:
            key = (item.get("case") or "baseline", item.get("exception_id"))
            flipped.setdefault(key, []).append(bool(item.get("ok")))
    unstable = sorted(f"{case}:{exc}" for (case, exc), oks in flipped.items() if len(set(oks)) > 1)
    rows.append(f"cases that changed between runs: {', '.join(unstable) if unstable else 'none'}")
    rows.append(f"total cost of {len(results)} runs: ${cost:.4f}")
    return "\n".join([f"variation over {len(results)} runs (prompt {results[0].get('prompt_version')}):"] + rows)
