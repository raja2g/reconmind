"""Run the evaluation: build a throwaway database, reconcile, run the agent on every exception, score, save.

Nothing here touches your real database: the throwaway one is chosen with the DB_PATH environment variable.
"""
from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from reconmind.evaluation import golden as golden_module
from reconmind.evaluation.scoring import format_report, score_item, summarise

SAMPLE_FILE = Path("data") / "samples" / "sample_01_transactions.csv"
GOLDEN_FILE = Path("data") / "golden" / "golden_set.json"
RESULTS_DIR = Path("data") / "eval"
DEFAULT_BUDGET_USD = 0.50


class EvaluationError(RuntimeError):
    pass


def default_db_path() -> Path:
    return Path(tempfile.gettempdir()) / "reconmind_eval" / "eval.db"


def build_database(root: Path, db_path: Path, golden: dict[str, Any], run=subprocess.run) -> None:
    """Seed an empty database and import the sample file and the golden cases."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "DB_PATH": str(db_path)}
    golden_csv = golden_module.write_csv(golden, db_path.parent / "golden_cases.csv")
    steps = [
        ["scripts/seed_config.py", "--reset"],
        ["scripts/import_file.py", str(root / SAMPLE_FILE)],
        ["scripts/import_file.py", str(golden_csv)],
    ]
    for step in steps:
        done = run([sys.executable, str(root / step[0]), *step[1:]], cwd=str(root), env=env,
                   capture_output=True, text=True, timeout=300)
        if done.returncode != 0:
            raise EvaluationError(f"{step[0]} failed ({done.returncode}): {(done.stdout or '')[-400:]}{(done.stderr or '')[-400:]}")


def find_exception(conn, documents: list[str]) -> int | None:
    """The newest exception whose lines contain all the given document numbers."""
    marks = ",".join("?" * len(documents))
    row = conn.execute(
        f"SELECT e.id FROM exceptions e JOIN exception_lines l ON l.exception_id = e.id "
        f"JOIN transactions t ON t.id = l.transaction_id WHERE t.document_number IN ({marks}) "
        f"GROUP BY e.id HAVING COUNT(DISTINCT t.document_number) = ? ORDER BY e.id DESC LIMIT 1",
        (*documents, len(documents))).fetchone()
    return int(row[0]) if row else None


def _answer(state: dict[str, Any]) -> dict[str, Any]:
    final = state.get("final") or {}
    analysis = state.get("analysis") or {}
    return {
        "rationale": analysis.get("rationale"), "evidence": analysis.get("evidence") or [],
        "cited_sources": analysis.get("cited_sources") or [], "raw_group_key": analysis.get("proposed_match_group_key"),
        "policy_sources": (state.get("policy") or {}).get("sources") or [],
        "answer_category": final.get("category_code"), "answer_group_key": final.get("proposed_match_group_key"),
        "confidence": final.get("confidence"), "flags": final.get("flags") or state.get("flags") or [],
        "route": state.get("route"), "status": state.get("status"), "tool_calls": state.get("tool_calls"),
        "cost_usd": float(state.get("cost_usd") or 0), "problems": state.get("problems") or [],
    }


def evaluate(conn, golden: dict[str, Any], run_agent_fn: Callable[..., dict[str, Any]], deps: Any,
             only_cases: set[str] | None = None, include_baseline: bool = True) -> list[dict[str, Any]]:
    """Run the agent on the hard cases (all, or only the named ones) and, optionally, on every other exception."""
    targets: list[dict[str, Any]] = []
    hard_ids: set[int] = set()
    for entry in golden_module.expected_entries(golden):
        exception_id = find_exception(conn, entry["documents"])
        if exception_id is not None:
            hard_ids.add(exception_id)
        targets.append({
            "set": "hard", "case": entry["case"], "tags": entry["tags"], "documents": entry["documents"],
            "description": entry["description"], "exception_id": exception_id, "found": exception_id is not None,
            "expected_category": entry["category"], "expected_group_key": entry["group_key"], "check_match": True,
            "instruction": entry["instruction"],
        })
    if only_cases:
        targets = [t for t in targets if t["case"] in only_cases]
    for row in (conn.execute("SELECT id, suggested_category FROM exceptions ORDER BY id") if include_baseline else []):
        if row["id"] not in hard_ids:
            targets.append({
                "set": "baseline", "case": None, "tags": ["baseline"], "documents": [], "description": "", "found": True,
                "exception_id": int(row["id"]), "expected_category": row["suggested_category"] or "UNDETERMINED",
                "expected_group_key": None, "check_match": False, "instruction": "",
            })
    items = []
    for target in targets:
        item = dict(target)
        if target["found"]:
            try:
                state = run_agent_fn(deps, target["exception_id"], target["instruction"], 1 if target["instruction"] else 0)
                item.update(_answer(state))
            except Exception as exc:  # noqa: BLE001 - one crash must not stop the evaluation
                item.update(answer_category=None, answer_group_key=None, confidence=None, flags=[], route="CRASHED",
                            status="CRASHED", tool_calls=None, cost_usd=0.0, problems=[f"{type(exc).__name__}: {exc}"])
        items.append(score_item(item))
    return items


def save_result(result: dict[str, Any], results_dir: Path) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    path = results_dir / f"run_{result['mode']}_{stamp}.json"
    text = json.dumps(result, indent=2, default=str)
    path.write_text(text, encoding="utf-8")
    if not result.get("partial"):  # a partial run never replaces the latest full result
        (results_dir / f"latest_{result['mode']}.json").write_text(text, encoding="utf-8")
    return path


def with_prompt_version(config: Any, prompt_version: str | None) -> Any:
    """The analysis configuration with another prompt version (only for this run; the app's configuration is untouched)."""
    if not prompt_version:
        return config
    if not dataclasses.is_dataclass(config):
        raise EvaluationError("the prompt version of this analysis configuration cannot be changed")
    return dataclasses.replace(config, prompt_version=prompt_version)


def check_settings(settings: Any, mode: str, db_path: Path, budget_usd: float) -> None:
    """Refuse to run unless the settings really point at the throwaway database, the right mode and the spending cap."""
    if settings.llm_mode != mode or Path(settings.db_path) != Path(db_path):
        raise EvaluationError("the settings did not pick up the evaluation environment; nothing was run")
    if mode == "live" and abs(float(settings.llm_budget_usd) - budget_usd) > 1e-9:
        raise EvaluationError("LLM_BUDGET_USD could not be set for this run, so the spending cap is not guaranteed; "
                              "nothing was run")


def run_evaluation(root: Path, mode: str, budget_usd: float = DEFAULT_BUDGET_USD, db_path: Path | None = None,
                   say: Callable[[str], None] = print, only_cases: set[str] | None = None,
                   prompt_version: str | None = None) -> dict[str, Any]:
    """Build the throwaway database, run every exception through the agent in the given mode, score and save."""
    from reconmind.agent.deps import make_deps
    from reconmind.agent.graph import run_agent
    from reconmind.db.connection import connect
    from reconmind.settings import load_settings
    from reconmind.ui.pipeline import reconcile

    if mode not in ("mock", "live"):
        raise EvaluationError("mode must be mock or live")
    if prompt_version:
        from reconmind.ai.prompts import load_exception_prompt

        try:
            load_exception_prompt(prompt_version)
        except (ValueError, FileNotFoundError) as exc:
            raise EvaluationError(f"prompt version {prompt_version!r} cannot be loaded: {exc}") from exc
    golden = golden_module.load_golden(root / GOLDEN_FILE)
    db_path = db_path or default_db_path()
    say(f"building a throwaway database at {db_path}")
    build_database(root, db_path, golden)

    env = {**os.environ, "DB_PATH": str(db_path), "LLM_MODE": mode, "LLM_BUDGET_USD": str(budget_usd)}
    settings = load_settings(env)
    check_settings(settings, mode, db_path, budget_usd)

    conn = connect(settings.db_path)
    try:
        summary = reconcile(conn)
        say(f"reconciliation: {summary.get('exceptions_created')} exceptions created")
        deps = make_deps(settings, conn)
        deps.config = with_prompt_version(deps.config, prompt_version)
        items = evaluate(conn, golden, run_agent, deps, only_cases=only_cases, include_baseline=not only_cases)
    finally:
        conn.close()
    result = {
        "mode": mode, "model": settings.llm_model if mode == "live" else "mock (rule-based baseline)",
        "prompt_version": getattr(deps.config, "prompt_version", None),
        "created_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%SZ"), "golden_version": golden.get("version"),
        "budget_cap_usd": budget_usd if mode == "live" else 0, "items": items, "summary": summarise(items),
        "partial": bool(only_cases), "cases": sorted(only_cases) if only_cases else None,
    }
    result["cost_usd"] = result["summary"]["cost_usd"]
    save_result(result, root / RESULTS_DIR)
    say(format_report(result))
    return result
