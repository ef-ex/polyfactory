"""python -m polyfactory.citygen.building build <lot.json or network.json> -o <buildings.json> [--png file] [--style S] [--mode lot|fit] [--seed N]
python -m polyfactory.citygen.building check <buildings.json>

The input is a lot {"id", "polygon": [[x, z], ...], "roles"?: [one per edge], "style"?, "footprint"?: [[x, z], ...]}, a list of lots,
or a streets network file with a `lots` list. --style is a style name or a mix "a:0.5,b:0.5"; a lot that names a style keeps it.
Without --mode the style decides by its weights. The same lot ids and seed always give the same buildings.
"""
import argparse
import json
import sys

from . import build, check, data, lot


def main(argv=None):
    ap = argparse.ArgumentParser(prog="building")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("lots")
    b.add_argument("-o", "--out", required=True)
    b.add_argument("--png")
    b.add_argument("--structure-png", help="floor plans and a section of the structure level (one building) or a plan of all (a city)")
    b.add_argument("--style")
    b.add_argument("--mode", choices=("lot", "fit"))
    b.add_argument("--seed", type=int, default=0)
    b.add_argument("--levels", default=",".join(build.LEVELS), help="mass, mass,structure, mass,structure,shell or mass,structure,shell,facade (the default; each level makes the ones before it)")
    c = sub.add_parser("check")
    c.add_argument("buildings")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        errs = check.errors(json.load(open(a.buildings)))
        print("\n".join(errs) or "ok")
        return 1 if errs else 0
    city = build.city(lot.load_lots(json.load(open(a.lots))), data.parse_mix(a.style), a.mode, a.seed, tuple(a.levels.split(",")))
    build.save(city, a.out)
    if a.png:
        from . import render  # Pillow is only needed for the picture
        render.render(city, a.png)
    if a.structure_png:
        from . import render
        render.render_structure(city, a.structure_png)
    errs = check.errors(json.loads(json.dumps(city)))
    kinds = {}
    for bd in city["buildings"]:
        for r in bd["report"]:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    print("%d buildings, %d with no footprint, report entries %s, %d errors" % (len(city["buildings"]), sum(bd["footprint"] is None for bd in city["buildings"]), kinds, len(errs)))
    print("\n".join(errs))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
