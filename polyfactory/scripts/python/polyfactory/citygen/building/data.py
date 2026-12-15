"""The data files (styles, construction systems, footprint shapes) and the seeded draws. A draw depends only on its key
(for example lot id, seed, purpose), never on other lots or on order, so the same lot id and seed give the same building."""
import hashlib
import json
import os
from pathlib import Path

DIR = Path(os.environ.get("PF_CITYGEN_LIB") or Path(__file__).parents[5] / "library/citygen")
KINDS = {"style": "building_styles", "system": "construction_systems", "shape": "footprints"}


def names(kind):
    return sorted(p.stem for p in (DIR / KINDS[kind]).glob("*.json"))


def load(kind, name):
    p = DIR / KINDS[kind] / (name + ".json")
    if not p.is_file():
        raise KeyError("unknown %s %r, have: %s" % (kind, name, ", ".join(names(kind))))
    return json.loads(p.read_text(encoding="utf-8"))


def draw(*key):
    """A number in [0, 1) from the key, the same on every machine."""
    return int.from_bytes(hashlib.sha256("|".join(map(str, key)).encode()).digest()[:8], "big") / 2 ** 64


def pick(weights, u):
    """The key of `weights` ({key: weight}) that the draw u in [0, 1) selects. Keys are sorted, so file order does not matter."""
    ks = sorted(k for k, w in weights.items() if w > 0)
    total = sum(weights[k] for k in ks)
    acc = 0.0
    for k in ks:
        acc += weights[k] / total
        if u < acc:
            return k
    return ks[-1]


def parse_mix(text):
    """'a:0.5,b:0.5' or 'a' becomes {'a': 0.5, 'b': 0.5}; no text means every style in the library, equal weights."""
    if not text:
        return {n: 1.0 for n in names("style")}
    out = {}
    for part in text.split(","):
        n, _, w = part.partition(":")
        load("style", n)  # fails for an unknown name
        out[n] = float(w) if w else 1.0
    return out
