"""python -m polyfactory.citygen.building build <lot.json or network.json> -o <buildings.json> [--png file] [--style S] [--mode lot|fit] [--seed N]
python -m polyfactory.citygen.building check <buildings.json>

Style mixes (mix.py): --style is the city mix, "a:0.7,b:0.3" (options after ";": choice=stratified, keep=eave:3, seed=7). --zone-mix ID=MIX, --block-mix ID=MIX
and --lot-mix ID=MIX (each can repeat; MIX "inherit" says no mix at that id) name the mix of a zone, a block or a lot. --mix FILE is a json {"city", "zone", "block",
"lot"} with full specs (overrides per style). The input file can hold the same as its key `mixes`; the command line wins over --mix, which wins over the input.

The input is a lot {"id", "polygon": [[x, z], ...], "roles"?: [one per edge], "style"?, "footprint"?: [[x, z], ...]}, a list of lots,
or a streets network file with a `lots` list. --style is a style name or a mix "a:0.5,b:0.5"; a lot that names a style has a lot-level mix of it: if that style refuses the lot, its fallback is built (see style_refused in the report).
Without --mode the style decides by its weights. The same lot ids and seed always give the same buildings.
"""
import argparse
import json
import sys

from . import build, check, data, lot


def share(d):
    return " ".join("%s %.0f%%" % (k, 100 * v) for k, v in d.items())


def main(argv=None):
    ap = argparse.ArgumentParser(prog="building")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("lots")
    b.add_argument("-o", "--out", required=True)
    b.add_argument("--png")
    b.add_argument("--structure-png", help="floor plans and a section of the structure level (one building) or a plan of all (a city)")
    b.add_argument("--style", help="the city mix: a style name or \"a:0.5,b:0.5\"")
    b.add_argument("--mix", help="a json file with the key set of `mixes` (city, zone, block, lot)")
    for lv in ("zone", "block", "lot"):
        b.add_argument("--%s-mix" % lv, action="append", default=[], metavar="ID=MIX", help="the mix of one %s" % lv)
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
    raw = json.load(open(a.lots))
    lots = lot.load_lots(raw)
    mixes = {k: dict(v) if isinstance(v, dict) else v for k, v in (raw.get("mixes", {}) if isinstance(raw, dict) else {}).items()}
    for src in [json.load(open(a.mix))] if a.mix else []:
        mixes.update({k: {**mixes.get(k, {}), **v} if k != "city" else v for k, v in src.items()})
    for lv in ("zone", "block", "lot"):
        for item in getattr(a, lv + "_mix"):
            k, _, v = item.partition("=")
            mixes.setdefault(lv, {})[k] = v
    if a.style:
        mixes["city"] = a.style
    used = bool(mixes) or any(l.get("style") or l.get("mix") for l in lots)  # no mix given anywhere: the BV1 to BV3b way, no new keys in the file
    city = build.city(lots, {} if used else data.parse_mix(None), a.mode, a.seed, tuple(a.levels.split(",")), mixes if used else None)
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
    for r in city.get("mix_report", []):
        if r.get("unused"):
            print("WARNING mix for %s %s: no lot has this id, the mix is not used" % (r["level"], r["key"]))
            continue
        print("mix %s%s: %d lots, asked %s, got %s%s" % (r["level"], " " + r["key"] if r["key"] else "", r["lots"], share(r["asked"]), share(r["got"]), ", %d refused a style" % r["refused"] if r["refused"] else ""))
    print("%d buildings, %d with no footprint, report entries %s, %d errors" % (len(city["buildings"]), sum(bd["footprint"] is None for bd in city["buildings"]), kinds, len(errs)))
    print("\n".join(errs))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
