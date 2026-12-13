"""Actions the screens trigger that are not review decisions: import a file, reconcile, run the agent."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Any

UPLOAD_DIR = Path("data") / "uploads"
IMPORT_TIMEOUT_SECONDS = 300


def safe_file_name(name: str) -> str:
    """Keep only the file name and replace anything unusual."""
    base = Path(name.replace("\\", "/")).name or "upload"
    return re.sub(r"[^A-Za-z0-9._ -]", "_", base)


def save_upload(name: str, content: bytes, root: Path) -> Path:
    folder = root / UPLOAD_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / safe_file_name(name)
    path.write_bytes(content)
    return path


def import_file(path: Path, root: Path) -> tuple[int, str]:
    """Run scripts/import_file.py on a file. Returns (exit code, combined output)."""
    done = subprocess.run(
        [sys.executable, str(root / "scripts" / "import_file.py"), str(path)],
        capture_output=True, text=True, cwd=str(root), timeout=IMPORT_TIMEOUT_SECONDS,
    )
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def reconcile(conn) -> dict[str, Any]:
    from reconmind.rules.reconcile import run_reconciliation

    return run_reconciliation(conn).as_dict()


def analyse(conn, settings, exception_ids: list[int]) -> list[tuple[int, str, dict[str, Any]]]:
    """Run the agent on exceptions and save the results. One failure does not stop the others."""
    from reconmind.agent.deps import make_deps
    from reconmind.review import service

    deps = make_deps(settings, conn)
    results = []
    for exception_id in exception_ids:
        try:
            outcome, state = service.analyse_and_save(conn, deps, exception_id)
            results.append((exception_id, outcome, state.get("final") or {}))
        except Exception as exc:  # noqa: BLE001
            results.append((exception_id, "CRASHED", {"error": f"{type(exc).__name__}: {exc}"}))
    return results
