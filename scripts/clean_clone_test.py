"""Clone the committed repository into a temp folder and run the quick start there."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

src = Path.cwd()
dst = Path(tempfile.mkdtemp(prefix="reconmind_clean_"))
env = {k: v for k, v in os.environ.items() if k not in ("DB_PATH", "PYTHONPATH")}


def run(args, cwd=dst):
    print(">", " ".join(map(str, args)), flush=True)
    subprocess.run(args, cwd=cwd, env=env, check=True)


run(["git", "clone", "--quiet", str(src), str(dst)], cwd=src)
run([sys.executable, "-m", "venv", ".venv"])
py = dst / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
run([py, "-m", "pip", "install", "--quiet", "-r", "requirements.txt"])
run([py, "-m", "pip", "install", "--quiet", "-e", "."])
run([py, "scripts/seed_config.py", "--reset"])
run([py, "scripts/import_file.py", "data/samples/sample_01_transactions.csv"])
run([py, "scripts/reconcile.py"])
run([py, "-m", "pytest", "-q"])
print("Passed. Check above: 23 rows cleared, 15 exceptions.")
print("Now run by hand:", py, "-m streamlit run app.py   in", dst)
