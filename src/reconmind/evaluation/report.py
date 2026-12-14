"""Build the evaluation report (Markdown) from the saved evaluation runs. Pure Python: no database, no model.

The report is generated, not written by hand, so its numbers always match data/eval/*.json.
"""
from __future__ import annotations

from collections import OrderedDict
from typing import Any

CLIP = 260


def _cell(text: Any) -> str:
    return str(text if text not in (None, "") else "-").replace("|", "\\|").replace("\n", " ")


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def _clip(text: Any, limit: int = CLIP) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def label(run: dict[str, Any]) -> str:
    """'mock' or 'live v2.0'."""
    return "mock" if run.get("mode") == "mock" else f"live {run.get('prompt_version') or 'unknown'}"


def _part(summary: dict[str, Any], key: str) -> str:
    part = summary[key]
    return f"{part['ok']}/{part['total']}"


def group_full_runs(runs: list[dict[str, Any]]) -> "OrderedDict[str, list[dict[str, Any]]]":
    groups: "OrderedDict[str, list[dict[str, Any]]]" = OrderedDict()
    for run in sorted(runs, key=lambda r: r.get("created_at") or ""):
        if not run.get("partial"):
            groups.setdefault(label(run), []).append(run)
    return groups


def build_report(runs: list[dict[str, Any]], generated: str) -> str:
    runs = sorted(runs, key=lambda r: r.get("created_at") or "")
    groups = group_full_runs(runs)
    out = ["# Evaluation report", "",
           f"Generated {generated} from {len(runs)} saved run(s) in `data/eval/`. Regenerate with "
           "`python scripts/make_report.py`; nothing in this file is typed by hand.", ""]

    out += ["## 1. What was measured", "",
            "- **Hard cases** (12 exceptions from 10 cases in `data/golden/golden_set.json`): the right answer is *not* the rule "
            "engine's hint. They cover contract-number formats, prompt injection, an unknown document type, and SME "
            "instructions that select E04, E05 and E10.",
            "- **Baseline** (the sample exceptions): the expected answer is the rule engine's own suggestion, or UNDETERMINED "
            "when it has none. This set mostly shows whether the agent follows the rules; it is not independent ground truth.",
            "- A hard case is right when the category matches and the proposed match is the expected one (or none is proposed "
            "when none is expected). *Valid answers* counts replies that passed the structure checks.",
            "- `mock` is a rule-based stand-in, not an AI. It shows what the rules alone would answer.", ""]

    out += ["## 2. Every saved run", ""]
    rows = []
    for run in runs:
        s = run["summary"]
        rows.append([run.get("created_at"), label(run), run.get("model"), "partial" if run.get("partial") else "full",
                     _part(s, "hard"), _part(s, "baseline"), _part(s, "valid_outputs"), f"${float(run.get('cost_usd') or 0):.4f}"])
    out += [_table(["run (UTC)", "setting", "model", "scope", "hard right", "baseline right", "valid answers", "cost"], rows), ""]

    out += ["## 3. How much the results vary", ""]
    if not groups:
        out += ["No full run saved yet.", ""]
    else:
        rows = []
        for name, items in groups.items():
            hard = [r["summary"]["hard"]["ok"] for r in items]
            base = [r["summary"]["baseline"]["ok"] for r in items]
            total_h, total_b = items[0]["summary"]["hard"]["total"], items[0]["summary"]["baseline"]["total"]
            rows.append([name, len(items), f"{', '.join(map(str, hard))} of {total_h}", f"{', '.join(map(str, base))} of {total_b}"])
        out += [_table(["setting", "full runs", "hard cases right (each run)", "baseline right (each run)"], rows), "",
                "With this few cases and runs, a difference of one or two cases is within run-to-run noise. A setting is only "
                "better than another if its range clearly sits above the other's.", ""]

    out += ["## 4. Hard cases, per setting", ""]
    if groups:
        names = list(groups)
        cases: "OrderedDict[tuple, dict[str, Any]]" = OrderedDict()
        for name in names:
            for run in groups[name]:
                for item in run["items"]:
                    if item["set"] != "hard":
                        continue
                    key = (item["case"], tuple(item.get("documents") or []))
                    entry = cases.setdefault(key, {"item": item, "cells": {}})
                    cell = entry["cells"].setdefault(name, {"ok": 0, "n": 0, "last": None})
                    cell["n"] += 1
                    cell["ok"] += 1 if item.get("ok") else 0
                    cell["last"] = item.get("answer_category")
        rows = []
        for (case, _docs), entry in cases.items():
            item = entry["item"]
            expected = item["expected_category"] + (f" -> {item['expected_group_key'].split('|')[-1]}" if item.get("expected_group_key") else "")
            rows.append([case, ", ".join(item.get("tags") or []), expected] +
                        [f"{entry['cells'][n]['ok']}/{entry['cells'][n]['n']} ok, last {entry['cells'][n]['last']}"
                         if n in entry["cells"] else "-" for n in names])
        out += [_table(["case", "kind", "expected"] + names, rows), ""]
    else:
        out += ["No full run saved yet.", ""]

    out += ["## 5. Wrong or missing answers in the latest full run of each setting", ""]
    for name, items in groups.items():
        latest = items[-1]
        wrong = [i for i in latest["items"] if not i.get("ok")]
        out += [f"### {name} (run {latest.get('created_at')}): {len(wrong)} wrong or missing", ""]
        if wrong:
            out += [_table(["set", "case", "exception (evaluation database)", "expected", "answered", "confidence", "flags", "the model's reasoning"],
                           [[i["set"], i.get("case"), i.get("exception_id"), i["expected_category"], i.get("answer_category"),
                             i.get("confidence"), ", ".join(i.get("flags") or []), _clip(i.get("rationale") or "; ".join(i.get("problems") or []))]
                            for i in wrong]), ""]
        else:
            out += ["None.", ""]
    out += ["Exception numbers belong to the throwaway evaluation database, so they differ from the demo database. "
            "The model's reasoning is empty for runs saved before the reasoning was recorded.", ""]

    out += ["## 6. Cost", ""]
    live = [r for r in runs if r.get("mode") == "live"]
    out += [_table(["run (UTC)", "setting", "scope", "cost"],
                   [[r.get("created_at"), label(r), "partial" if r.get("partial") else "full", f"${float(r.get('cost_usd') or 0):.4f}"] for r in live]) if live else "No live run saved yet.", "",
            f"Total spent on live evaluation runs: **${sum(float(r.get('cost_usd') or 0) for r in live):.4f}**. The app's own spend is shown on "
            "screen 5 and is not part of this total.", ""]

    out += ["## 7. How to read these numbers", "",
            "- The hard cases were written by the project owner and used to tune the instruction and no-hint handling, so they are "
            "**not** a fair test of the tuned behaviour. A fresh holdout set has not been written yet.",
            "- One model, one prompt family, synthetic data, a handful of cases: these are indications, not measurements of production accuracy.",
            "- The model's confidence is not calibrated (wrong answers were given with 0.88 to 0.96). Use the flags and the triage score.",
            "- Every answer still goes to an SME, who sees the flags and decides. See `docs/failure_analysis.md` and `docs/model_card.md`.", ""]
    return "\n".join(out)
