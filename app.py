"""Start the ReconMind screens:   streamlit run app.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from reconmind.ui.pages import main  # noqa: E402

main(ROOT)
