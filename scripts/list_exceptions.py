"""List exceptions so you can pick an id for scripts/run_agent.py.

Copy this file to scripts/list_exceptions.py and run:   python scripts/list_exceptions.py
Read-only. Prints the first 20 rows of the exceptions table with long values shortened.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    from reconmind.db.connection import connect
    from reconmind.settings import get_settings

    settings = get_settings()
    conn = connect(settings.db_path)
    try:
        total = conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0]
        rows = conn.execute("SELECT * FROM exceptions ORDER BY 1 LIMIT 20").fetchall()
    finally:
        conn.close()
    print(f"database: {settings.db_path}\nexceptions in table: {total}\n")
    if not rows:
        print("The table is empty. Run:\n"
              "  python scripts/seed_config.py --reset\n"
              "  python scripts/import_file.py data/samples/sample_01_transactions.csv\n"
              "  python scripts/reconcile.py")
        return 1
    columns = rows[0].keys()
    print(" | ".join(columns))
    for row in rows:
        print(" | ".join(str(row[c])[:28] for c in columns))
    print("\nThe first column is the id. Example:  python scripts/run_agent.py", rows[0][0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
