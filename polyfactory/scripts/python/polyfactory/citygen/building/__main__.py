"""python -m polyfactory.citygen.building build <lot.json or network.json> -o <buildings.json> [--png file] [--style S] [--mode lot|fit] [--seed N]
python -m polyfactory.citygen.building check <buildings.json>
python -m polyfactory.citygen.building edit <input.json> <op> [target] [--args] [--note text] [-o buildings.json] [--png file] [build options]
python -m polyfactory.citygen.building find <input.json> --at X Z [--n 5] [--y H]

Style mixes (mix.py): --style is the city mix, "a:0.7,b:0.3" (options after ";": choice=stratified, keep=eave:3, seed=7). --zone-mix ID=MIX, --block-mix ID=MIX
and --lot-mix ID=MIX (each can repeat; MIX "inherit" says no mix at that id) name the mix of a zone, a block or a lot. --mix FILE is a json {"city", "zone", "block",
"lot"} with full specs (overrides per style). The input file can hold the same as its key `mixes`; the command line wins over --mix, which wins over the input.

edit appends one entry to <input>.buildings_edits.json and rebuilds (edits.py has the format and the ops). op is a command of edits.OPS, or list (print the edits), undo
(remove the last edit) or replay (rebuild only). Build options given to edit or replay (--style, --mix, --zone-mix, --block-mix, --lot-mix, --mode, --seed, --levels) are
kept in the list, so every later command builds the same city; `build` uses them too and its own flags win. `build` replays the list when it exists.
find prints the nearest buildings and elements to a point, so that "this window" becomes an id.

The input is a lot {"id", "polygon": [[x, z], ...], "roles"?: [one per edge], "style"?, "footprint"?: [[x, z], ...]}, a list of lots,
or a streets network file with a `lots` list. --style is a style name or a mix "a:0.5,b:0.5"; a lot that names a style has a lot-level mix of it: if that style refuses the lot, its fallback is built (see style_refused in the report).
Without --mode the style decides by its weights. The same lot ids and seed always give the same buildings.
"""
import argparse
import json
import sys
from pathlib import Path

from . import build, check, data, edits, lot, replace


def share(d):
    return " ".join("%s %.0f%%" % (k, 100 * v) for k, v in d.items())


BUILD_KEYS = ("style", "mix", "zone_mix", "block_mix", "lot_mix", "mode", "seed", "levels")


def add_build_args(p):
    p.add_argument("--style", help="the city mix: a style name or \"a:0.5,b:0.5\"")
    p.add_argument("--mix", help="a json file with the key set of `mixes` (city, zone, block, lot)")
    for lv in ("zone", "block", "lot"):
        p.add_argument("--%s-mix" % lv, action="append", default=[], metavar="ID=MIX", help="the mix of one %s" % lv)
    p.add_argument("--mode", choices=("lot", "fit"))
    p.add_argument("--seed", type=int)
    p.add_argument("--levels", help="mass, mass,structure, mass,structure,shell or mass,structure,shell,facade (the default; each level makes the ones before it)")


def options(a, doc):
    """(the build options of the run, the ones that the command line gave): the options kept in the edit list, over which the flags win."""
    got = {k: getattr(a, k) for k in BUILD_KEYS if getattr(a, k, None) not in (None, [])}
    if "mix" in got:
        got["mix"] = str(Path(got["mix"]).resolve())
    return {**doc.get("build", {}), **got}, got


def prepare(path, o):
    """(raw input, lots, opts for edits.replay) for the input file and the build options."""
    raw = json.load(open(path))
    lots = lot.load_lots(raw)
    mixes = {k: dict(v) if isinstance(v, dict) else v for k, v in (raw.get("mixes", {}) if isinstance(raw, dict) else {}).items()}
    for src in [json.load(open(o["mix"]))] if o.get("mix") else []:
        mixes.update({k: {**mixes.get(k, {}), **v} if k != "city" else v for k, v in src.items()})
    for lv in ("zone", "block", "lot"):
        for item in o.get(lv + "_mix", []):
            k, _, v = item.partition("=")
            mixes.setdefault(lv, {})[k] = v
    if o.get("style"):
        mixes["city"] = o["style"]
    used = bool(mixes) or any(l.get("style") or l.get("mix") for l in lots)  # no mix given anywhere: the BV1 to BV3b way, no new keys in the file
    return raw, lots, {"mix": {} if used else data.parse_mix(None), "mode": o.get("mode"), "seed": o.get("seed", 0), "mixes": mixes if used else None,
                       "levels": tuple(o["levels"].split(",")) if o.get("levels") else build.LEVELS}


def report(city, errs):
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


def main(argv=None):
    ap = argparse.ArgumentParser(prog="building")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("lots")
    b.add_argument("-o", "--out", required=True)
    b.add_argument("--png")
    b.add_argument("--structure-png", help="floor plans and a section of the structure level (one building) or a plan of all (a city)")
    add_build_args(b)
    c = sub.add_parser("check")
    c.add_argument("buildings")
    x = sub.add_parser("edit", formatter_class=argparse.RawDescriptionHelpFormatter,
                       description="Append one edit to <input>.buildings_edits.json and rebuild the buildings. It prints what the edit changed and exits 1 if it did damage (a new check error, "
                                   "a missed edit, a lost footprint, a broken freeze). The edit stays in the list: run undo to remove it.",
                       epilog="ops (op, the target, its arguments, what it does; [] is optional):\n" + edits.ops_help() + "\n  list: print the edits   undo: remove the last edit   replay: rebuild only")
    x.add_argument("input")
    x.add_argument("op", help="one of the ops below, or list, undo, replay")
    x.add_argument("target", nargs="?", help="the id that the op works on (a building id, or a pattern over element ids)")
    x.add_argument("-o", "--out")
    x.add_argument("--png")
    x.add_argument("--note", default="")
    x.add_argument("--to", help="the value of set_style, set_storeys, set_mode and set_seed")
    x.add_argument("--field")
    x.add_argument("--value")
    x.add_argument("--module")
    x.add_argument("--file")
    x.add_argument("--shape", nargs="+", type=float)
    x.add_argument("--ids", nargs="+")
    x.add_argument("--exact", action="store_true", default=None)
    add_build_args(x)
    f = sub.add_parser("find", description="Print the nearest buildings and elements to a point.")
    f.add_argument("input")
    f.add_argument("--at", nargs=2, type=float, required=True, metavar=("X", "Z"))
    f.add_argument("--n", type=int, default=5)
    f.add_argument("--y", type=float, help="a height: elements that do not reach it count as farther")
    add_build_args(f)
    a = ap.parse_args(argv)
    if a.cmd == "check":
        errs = check.errors(json.load(open(a.buildings)))
        print("\n".join(errs) or "ok")
        return 1 if errs else 0
    if a.cmd == "edit":
        return _edit(a)
    if a.cmd == "find":
        return _find(a)
    doc = edits.load_doc(edits.doc_path(a.lots))
    o, _ = options(a, doc)
    raw, lots, opts = prepare(a.lots, o)
    city = edits.replay(lots, opts, doc, Path(a.lots).parent, edits.streets_frozen(raw))
    build.save(city, a.out)
    if a.png:
        from . import render  # Pillow is only needed for the picture
        render.render(city, a.png)
    if a.structure_png:
        from . import render
        render.render_structure(city, a.structure_png)
    errs = check.errors(json.loads(json.dumps(city)))
    report(city, errs)
    if doc["edits"]:
        print("replayed %d edits of %s" % (len(doc["edits"]), edits.doc_path(a.lots)))
    for r in city.get("edit_report", []):
        print(("WARNING " if r["kind"] in edits.BAD else "") + json.dumps(r))
    print("\n".join(errs))
    return 1 if errs else 0


def _find(a):
    doc = edits.load_doc(edits.doc_path(a.input))
    raw, lots, opts = prepare(a.input, options(a, doc)[0])
    city = edits.replay(lots, opts, doc, Path(a.input).parent, edits.streets_frozen(raw))
    bl, els = edits.nearest(city, tuple(a.at), a.n, a.y)
    print("buildings near (%g, %g):" % tuple(a.at))
    for d, i, text in bl:
        print("  %.1f m  %s  (%s)" % (d, i, text))
    print("elements near:")
    for d, i, text in els:
        print("  %.1f m  %s  (%s)" % (d, i, text))
    return 0


def _pairs(v):
    if len(v) % 2:
        raise SystemExit("a point list needs an even number of numbers: X Z X Z ...")
    return [list(v[i:i + 2]) for i in range(0, len(v), 2)]


def _entry(a, doc, city, lots):
    """The edit entry that the command line arguments make. city: the build before it (keep and freeze_area store what they find there)."""
    need, may = edits.OPS[a.op]
    got = {"field": a.field, "value": a.value, "module": a.module, "file": a.file, "shape": a.shape and _pairs(a.shape), "ids": a.ids, "exact": a.exact}
    if a.op.startswith("set_") and a.op != "set":
        got[a.op[4:]] = a.to if a.op in ("set_style", "set_mode") else a.to and int(a.to)
    elif a.to is not None:
        raise SystemExit("%s does not take: --to" % a.op)
    extra = [k for k, v in got.items() if v is not None and k not in need + may]
    if extra:
        raise SystemExit("%s does not take: %s" % (a.op, ", ".join("--" + k for k in extra)))
    e = {"id": edits.next_id(doc), "op": a.op, **({"target": a.target} if a.target else {}), **{k: v for k, v in got.items() if v is not None}}
    if a.note:
        e["note"] = a.note
    try:
        if a.op == "set" and e.get("field") == "storey_height":
            e["value"] = float(e["value"])
        if a.op == "swap_module":
            e["role"] = edits.module_role(e["module"])
        if a.op == "replace":
            e["file"] = str(Path(e["file"]).resolve()).replace("\\", "/")
            replace.obj_box(e["file"])
        if a.op == "keep":
            b = next((b for b in city["buildings"] if b["id"] == "b:" + edits.lot_of(a.target or "")), None)
            if not b:
                raise ValueError("no building %s" % a.target)
            e["pin"] = edits.pin_of(b)
        if a.op == "freeze_area":
            e.update(edits.freeze_make(city, lots, e["id"], e.get("shape"), e.get("ids"), bool(e.get("exact"))))
        edits.check(e)
    except (ValueError, OSError) as err:
        raise SystemExit("%s refused, nothing was added: %s" % (a.op, err))
    return e


def _edit(a):
    if a.op not in edits.OPS and a.op not in ("list", "undo", "replay"):
        raise SystemExit("unknown op %r; the ops are:\n%s\n  list, undo, replay" % (a.op, edits.ops_help()))
    path = edits.doc_path(a.input)
    doc = edits.load_doc(path)
    if a.op == "list":
        for e in doc["edits"]:
            print(e["id"], e["op"], e.get("target", ""), json.dumps({k: v for k, v in e.items() if k not in ("id", "op", "target", "note", "pin", "snapshot", "lot_snapshot", "pins")}), ("# " + e["note"]) if e.get("note") else "")
        return 0
    o, given = options(a, doc)
    raw, lots, opts = prepare(a.input, o)
    base, hold = Path(a.input).parent, edits.streets_frozen(raw)
    out = a.out or str(Path(a.input).with_name(Path(a.input).stem + ".buildings.json"))
    prev = edits.replay(*prepare(a.input, doc.get("build", {}))[1:], doc, base, hold) if given and a.op == "replay" else edits.replay(lots, opts, doc, base, hold)  # what the changes are measured against: for a replay that gives options, the build with the options as the list held them
    doc["build"] = o
    held = sorted({n["lot"] for n in prev.get("edit_report", []) if n["kind"] == "streets_freeze_open"})
    if held and a.op != "undo":  # the buildings of the streets freeze are frozen as they are now, before this command changes anything
        e = {"id": edits.next_id(doc), "op": "freeze_area", "ids": held, "note": "the buildings of the streets freeze " + ", ".join(sorted({hold[i] for i in held}))}
        e.update(edits.freeze_make(prev, lots, e["id"], None, held, False))
        doc["edits"].append(e)
        prev = edits.replay(lots, opts, doc, base, hold)
        print("froze %d buildings of the streets freeze (edit %s)" % (len(held), e["id"]))
    new = None
    if a.op == "undo":
        if not doc["edits"]:
            raise SystemExit("the edit list is empty")
        doc["edits"].pop()
    elif a.op != "replay":
        new = _entry(a, doc, prev, lots)
        doc["edits"].append(new)
    city = edits.replay(lots, opts, doc, base, hold)
    if a.op == "freeze_area" and (why := edits.freeze_problem(lots, opts, doc, base, hold, city)):
        raise SystemExit("freeze_area refused, nothing was added: " + why)
    errs = check.errors(json.loads(json.dumps(city)))
    lines, bad = edits.changes(prev, city, errs)
    edits.save_doc(doc, path)
    build.save(city, out)
    if a.png:
        from . import render
        render.render(city, a.png)
    print("%d buildings, %d with no footprint, %d errors; %d edits in %s" % (len(city["buildings"]), sum(b["footprint"] is None for b in city["buildings"]), len(errs), len(doc["edits"]), path))
    print("\n".join(lines + errs[:20]))
    for r in city.get("edit_report", []):
        if new is None or r.get("edit") in (None, new["id"]):
            print(json.dumps(r))
    if bad and a.op not in ("undo", "replay"):
        print("the edit was kept in the list; run undo to remove it")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
