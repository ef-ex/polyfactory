import sys
from pathlib import Path

root = Path(__file__).parents[2]
sys.path[:0] = [str(root), str(root / "polyfactory/scripts/python")]

from hypothesis import Phase, settings  # noqa: E402

settings.register_profile("no_shrink", phases=[Phase.explicit, Phase.generate], database=None)  # for mutation runs: red is enough
settings.load_profile(__import__("os").environ.get("HYPOTHESIS_PROFILE", "default"))
