import sys
from pathlib import Path

pytest_plugins: list[str] = []
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
