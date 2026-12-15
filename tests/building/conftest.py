import sys
from pathlib import Path

root = Path(__file__).parents[2]
sys.path[:0] = [str(root), str(root / "polyfactory/scripts/python")]
