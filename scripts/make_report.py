"""Generate docs/evaluation_report.md from the saved evaluation runs in data/eval/run_*.json.

    python scripts/make_report.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    from reconmind.evaluation.report import build_report

    runs = []
    for path in sorted((ROOT / "data" / "eval").glob("run_*.json")):
        try:
            runs.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            print(f"skipped {path.name}: not valid JSON")
    if not runs:
        print("No saved runs in data/eval/. Run:  python scripts/run_eval.py --mode mock")
        return 1
    target = ROOT / "docs" / "evaluation_report.md"
    target.parent.mkdir(exist_ok=True)
    target.write_text(build_report(runs, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")), encoding="utf-8")
    print(f"wrote {target} from {len(runs)} run(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
