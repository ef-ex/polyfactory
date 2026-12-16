"""Convert the August citygen style and construction system .geo files (ASCII JSON, one dict in the global
attribute pf_style_template) to plain JSON for citygen buildings v2.

python devScripts/citygen_geo_to_json.py [--force] [name ...]    names: at_einhof at_vienna_perimeter at_lehm_massiv at_ziegel_gruenderzeit

The August fields keep their names, values and `sources` lines. The v2 fields (footprint rules, storey options) are added
by hand afterwards, so an existing output file is never overwritten without --force.
"""
import json
import sys
from pathlib import Path

LIB = Path(__file__).parents[1] / "polyfactory/library/citygen"
FILES = {"at_einhof": "styles", "at_vienna_perimeter": "styles", "at_lehm_massiv": "systems", "at_ziegel_gruenderzeit": "systems"}
OUT = {"styles": "building_styles", "systems": "construction_systems"}
# The August at_einhof became the v2 style at_streckhof (Hannes, 2026-12-16): its output file name, and the August values it changes on purpose
# (the BV3a audit fix, measured Streckhof and High Gruenderzeit values; see the styles' sources).
NAME = {"at_einhof": "at_streckhof"}
CHANGED = {"at_einhof": {"styleId": "at_streckhof", "storeyHeightM": 3.3}, "at_vienna_perimeter": {"storeyHeightM": 4.0}}
# August sources lines restated on purpose (the line index, and a phrase of the new text): a mark that the BV3a re-check found missing or wrong.
RESTATED = {"at_einhof": {0: "gable to the street: SOURCED.", 6: "In the August file the ANGLE was UNSOURCED"}}


def pairs(flat):
    return dict(zip(flat[0::2], flat[1::2]))


def unwrap(x):
    """Houdini writes a dict value as {"type": ..., "value": ...}; take the value."""
    if isinstance(x, dict):
        return unwrap(x["value"]) if set(x) == {"type", "value"} else {k: unwrap(v) for k, v in x.items()}
    return [unwrap(v) for v in x] if isinstance(x, list) else x


def convert(src):
    geo = pairs(json.loads(Path(src).read_text()))
    attrs = pairs(geo["attributes"])["globalattributes"]
    (attr,) = [a for a in attrs if a[0][5] == "pf_style_template"]
    (d,) = unwrap(pairs(attr[1])["dicts"])
    return d


def main(argv):
    force = "--force" in argv
    names = [a for a in argv if not a.startswith("--")] or list(FILES)
    for n in names:
        src = LIB / FILES[n] / (n + ".geo")
        dst = LIB / OUT[FILES[n]] / (NAME.get(n, n) + ".json")
        if dst.exists() and not force:
            print("kept", dst.name, "(exists, use --force)")
            continue
        dst.parent.mkdir(exist_ok=True)
        dst.write_text(json.dumps(convert(src), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print("wrote", dst)


if __name__ == "__main__":
    main(sys.argv[1:])
