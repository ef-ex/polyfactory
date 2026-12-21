"""python -m polyfactory.citygen.streets build <drawn.json> -o <network.json> [--png file] [--lots preset] | check <network.json>
python -m polyfactory.citygen.streets area <area.json> -o <network.json> [--png file] [--lots preset]
python -m polyfactory.citygen.streets district <district.json> -o <network.json> [--png file] [--lots preset]
python -m polyfactory.citygen.streets street <street.json> -o <network.json> [--png file]
python -m polyfactory.citygen.streets edit <input.json> <op> [target] [--args] [--note text] [-o network.json] [--png file] [--lots preset]
python -m polyfactory.citygen.streets find <input.json> --at X Z [--kind street|node|lot] [--n 5]
python -m polyfactory.citygen.streets analyse <network.json> [--osm extract.json [--window LAT LON SIDE]] [--centre X Z] [--half H] [--region poly.json]

area.json is {"outline": [[x, z], ...], "streets": [drawn streets], "options": {see area.py}}, or with "zones" (area.py has the zone format).

district.json is {"outline", "streets": [drawn arterials], "style": preset name, ...} (district.py has the format and the rules). It writes the
area file with the zones it chose next to the network (<network>.area.json): edit a zone there and run area on it. It prints why it chose each zone.
An edit changes the streets near that zone (about one block round its border) and a few farther away, as district.py says; the other zones keep their phase.

--lots fills every block of the network with lots of that preset (blocks.py).
street.json is the spec of single.py: {"name", "points", "template", "left", "right", "options"}.
edit appends one entry to <input>.edits.json and rebuilds (edits.py has the format and the ops). The input is an area, a street or a drawn
file. op is a command of edits.OPS, or list (print the edits), undo (remove the last edit) or replay (rebuild only). Arguments: --to X Z,
--through X Z X Z ..., --with ID ..., --at X Z, --dist D, --template NAME or JSON, --class NAME, --points X Z ..., --shape X Z ..., --ids ID ...,
--exact, --every D, --length D.
analyse prints the numbers of the Vienna street study (analyse.py): orientation entropy and order phi, junction shares, blocks, and the flow
numbers (block elongation, share of streets over 300 m, wiggle). --region measures inside a polygon instead of the window. With --osm it
measures an Overpass extract in the same window next to the network (the network is then in metres around the window centre, z = -north).
find prints the nearest ids to a point, with the distance and a short description, so that "this street here" becomes an id.
Seed: the `seed` of an area changes the generated streets. An edit whose target is a generated id outside a freeze is then missed (edit_missed): freeze the part first (freeze_area), or make the edit again.
drawn.json is a list of {"name", "points": [[x, z], ...], "template": name or inline dict, "class"?}, or
{"streets": [...], "options": {"snap", "merge", "miter_limit"}}.
"""
import argparse
import json
import sys
from pathlib import Path

from . import analyse, area, blocks, build, district, edits, freeze, network, render, single


def main(argv=None):
    ap = argparse.ArgumentParser(prog="streets")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("drawn")
    b.add_argument("-o", "--out", required=True)
    b.add_argument("--png")
    b.add_argument("--labels", action="store_true", help="draw ids for agents")
    for k, v in build.DEFAULTS.items():
        b.add_argument("--" + k.replace("_", "-"), type=float, default=None, help="default %g" % v)
    g = sub.add_parser("area")
    g.add_argument("area")
    g.add_argument("-o", "--out", required=True)
    g.add_argument("--png")
    g.add_argument("--labels", action="store_true", help="draw ids for agents")
    for p in (b, g):
        p.add_argument("--lots", help="fill the blocks with lots of this preset")
    dd = sub.add_parser("district", description="Choose the zones of a district from its outline and arterials, write them as an area file next to the network, and build it. If you edit one zone of that file and run area, the streets within about one block of that zone change, and a few farther away (district.py has the measured rule).")
    dd.add_argument("district")
    dd.add_argument("-o", "--out", required=True)
    dd.add_argument("--png")
    dd.add_argument("--labels", action="store_true", help="draw ids for agents")
    dd.add_argument("--lots", help="fill the blocks with lots of this preset")
    t = sub.add_parser("street")
    t.add_argument("street")
    t.add_argument("-o", "--out", required=True)
    t.add_argument("--png")
    t.add_argument("--labels", action="store_true", help="draw ids for agents")
    c = sub.add_parser("check")
    c.add_argument("network")
    x = sub.add_parser("edit", formatter_class=argparse.RawDescriptionHelpFormatter, description="Append one edit to <input>.edits.json and rebuild the network. It prints what the edit changed and exits 1 if it made an error, an invalid junction or was missed (the edit stays in the list: run undo).\nSeed: an edit whose target is a generated id outside a freeze is missed after a seed change; freeze the part first or make the edit again.",
                       epilog="ops (op, the target, its arguments, what it does; [] is optional):\n" + edits.ops_help() + "\n  list: print the edits   undo: remove the last edit   replay: rebuild only")
    x.add_argument("input")
    x.add_argument("op", help="one of the ops below, or list, undo, replay")
    x.add_argument("target", nargs="?", help="the id that the op works on (add_street: the name of the NEW street)")
    f = sub.add_parser("find", description="Print the nearest ids to a point.")
    f.add_argument("input")
    f.add_argument("--at", nargs=2, type=float, required=True, metavar=("X", "Z"))
    f.add_argument("--kind", choices=("street", "node", "lot"), help="default: all three")
    f.add_argument("--n", type=int, default=5)
    y = sub.add_parser("analyse", description="Print the street study numbers of a network, and of an OSM extract in the same window.")
    y.add_argument("network")
    y.add_argument("--osm", help="an Overpass JSON extract")
    y.add_argument("--window", nargs=3, type=float, metavar=("LAT", "LON", "SIDE"), help="the extract's window (default: the study's window of that file name)")
    y.add_argument("--centre", nargs=2, type=float, metavar=("X", "Z"), help="window centre in the network (default: 0 0 with --osm, else the middle of the streets)")
    y.add_argument("--half", type=float, help="half the window side (default: half the extract's window, else all streets)")
    y.add_argument("--region", help="a JSON polygon [[x, y], ...] in the window's metres (x east, y north): measure inside it instead of the window square")
    x.add_argument("-o", "--out")
    x.add_argument("--png")
    x.add_argument("--labels", action="store_true")
    x.add_argument("--lots")
    x.add_argument("--note", default="")
    for k, n in (("to", 2), ("at", 2)):
        x.add_argument("--" + k, nargs=n, type=float)
    for k in ("through", "points", "shape"):
        x.add_argument("--" + k, nargs="+", type=float)
    x.add_argument("--with", dest="with_", nargs="+")
    x.add_argument("--ids", nargs="+")
    x.add_argument("--template")
    x.add_argument("--class", dest="class_")
    x.add_argument("--exact", action="store_true", default=None)
    for k in ("dist", "every", "length"):
        x.add_argument("--" + k, type=float)
    a = ap.parse_args(argv)
    if a.cmd == "check":
        errs = network.errors(network.load(a.network))
        print("\n".join(errs) or "ok")
        return 1 if errs else 0
    if a.cmd == "edit":
        return _edit(a)
    if a.cmd == "find":
        return _find(a)
    if a.cmd == "analyse":
        return _analyse(a)
    if a.cmd == "area":
        net = area.generate(json.load(open(a.area)))
    elif a.cmd == "district":
        spec, net = district.run(json.loads(Path(a.district).read_text(encoding="utf-8")))
        ap_ = Path(a.out).with_suffix(".area.json")
        ap_.write_text(json.dumps(spec, indent=1, ensure_ascii=False), encoding="utf-8")
        for z in spec["district"]["zones"]:
            print("%s (%s): %s" % (z["id"], z["pattern"], z["why"]))
        print("area file: %s" % ap_)
    elif a.cmd == "street":
        net = single.street(json.load(open(a.street)))
    else:
        data = json.load(open(a.drawn))
        streets, opt = (data, {}) if isinstance(data, list) else (data["streets"], data.get("options", {}))
        opt.update({k: getattr(a, k) for k in build.DEFAULTS if getattr(a, k) is not None})
        net = build.build(streets, **opt)
    if a.cmd != "street" and a.lots:
        blocks.fill(net, a.lots)
    network.save(net, a.out)
    if a.png:
        render.render(net, a.png, labels=a.labels)
    errs = network.errors(net)
    print("%d nodes, %d streets, %d lots, %d report entries, %d errors" % (len(net["nodes"]), len(net["streets"]), len(net.get("lots", [])), len(net["report"]), len(errs)))
    print("\n".join(errs))
    return 1 if errs else 0


def _pairs(v):
    if len(v) % 2:
        raise SystemExit("a point list needs an even number of numbers: X Z X Z ...")
    return [list(v[i:i + 2]) for i in range(0, len(v), 2)]


def _entry(a, doc):
    """The edit entry that the command line arguments make."""
    got = {"to": a.to, "at": a.at, "through": a.through and _pairs(a.through), "points": a.points and _pairs(a.points), "shape": a.shape and _pairs(a.shape),
           "with": a.with_, "ids": a.ids, "template": a.template and (json.loads(a.template) if a.template.lstrip().startswith("{") else a.template),
           "class": a.class_, "exact": a.exact, "dist": a.dist, "every": a.every, "length": a.length}
    need, may = edits.OPS[a.op]
    extra = [k for k, v in got.items() if v is not None and k not in need + may]
    if extra:
        raise SystemExit("%s does not take: %s" % (a.op, ", ".join("--" + k for k in extra)))
    e = {"id": edits.next_id(doc), "op": a.op}
    if a.target:
        e["target"] = a.target
    e.update({k: v for k, v in got.items() if v is not None})
    if a.note:
        e["note"] = a.note
    try:
        edits.check(e)
    except ValueError as err:
        raise SystemExit(str(err))
    return e


def _analyse(a):
    net = network.load(a.network)
    cx, cz, half = analyse.window_of(net)
    rows = []
    if a.osm:
        lat, lon, side = a.window or analyse.WINDOWS.get(Path(a.osm).stem) or (None, None, None)
        if lat is None:
            raise SystemExit("give the window of %s: --window LAT LON SIDE" % a.osm)
        cx, cz, half = 0.0, 0.0, side / 2
    region = [tuple(p) for p in json.loads(Path(a.region).read_text(encoding="utf-8"))] if a.region else None
    if a.osm:
        rows.append(("osm", analyse.metrics(analyse.osm_ways(a.osm, lat, lon), side / 2, region)))
    cx, cz = a.centre or (cx, cz)
    half = a.half or half
    rows.insert(0, ("network", analyse.metrics(analyse.net_ways(net, (cx, cz)), half, region)))
    if a.osm:
        rows.append(("difference", {k: rows[0][1][k] - rows[1][1][k] for k in analyse.KEYS + analyse.FLOW_KEYS}))
    print("window: centre (%g, %g), side %g m" % (cx, cz, 2 * half))
    print(analyse.table(rows))
    return 0


def _find(a):
    spec = json.loads(Path(a.input).read_text())
    net = edits.rebuild(spec, edits.load_doc(edits.doc_path(a.input)))
    for kind in [a.kind] if a.kind else ("street", "node", "lot"):
        got = edits.nearest_ids(net, kind, tuple(a.at), a.n)
        print("%ss near (%g, %g):" % (kind, *a.at) + ("" if got else " none" + (" (the edit list has no lots preset: add --lots PRESET to an edit or replay)" if kind == "lot" else "")))
        for d, i, text in got:
            print("  %.1f m  %s  (%s)" % (d, i, text))
    return 0


def _edit(a):
    if a.op not in edits.OPS and a.op not in ("list", "undo", "replay"):
        raise SystemExit("unknown op %r; the ops are:\n%s\n  list, undo, replay" % (a.op, edits.ops_help()))
    spec, path = json.loads(Path(a.input).read_text()), edits.doc_path(a.input)
    doc = edits.load_doc(path)
    out = a.out or str(Path(a.input).with_name(Path(a.input).stem + ".network.json"))
    log = []
    if a.op == "list":
        for e in doc["edits"]:
            print(e["id"], e["op"], e.get("target", ""), json.dumps({k: v for k, v in e.items() if k not in ("id", "op", "target", "note", "snapshot")}), ("# " + e["note"]) if e.get("note") else "")
        return 0
    prev = (network.load(out) if Path(out).is_file() else None) if a.op == "replay" else edits.rebuild(spec, doc, log)  # the build that the changes are measured against
    if a.lots:
        doc["lots"] = a.lots
    new = None
    if a.op == "undo":
        if not doc["edits"]:
            raise SystemExit("the edit list is empty")
        doc["edits"].pop()
    elif a.op != "replay":
        new = _entry(a, doc)
        if a.op == "freeze_area":
            try:
                new.update(freeze.make(prev, new["id"], new.get("shape"), new.get("ids"), bool(new.get("exact")), log))
            except ValueError as err:
                raise SystemExit("freeze_area refused, nothing was added: %s" % err)
        doc["edits"].append(new)
    net = edits.rebuild(spec, doc)
    if a.op == "freeze_area" and (why := edits.freeze_problem(spec, doc, net)):
        raise SystemExit("freeze_area refused, nothing was added: " + why)
    lines, bad = edits.changes(prev, net)
    errs = network.errors(net)
    if a.op == "add_street" and any(x.startswith("WARNING error") for x in lines):  # a street that gives lots over a street surface is not kept (audit N5 S7)
        if a.png:
            render.render(net, a.png, labels=a.labels)
        print(chr(10).join(lines))
        print("add_street refused, nothing was changed: the new street makes the network invalid, for example lots over a street surface (a street that lies inside a block and is not part of its edge does this)")
        return 1
    edits.save_doc(doc, path)
    network.save(net, out)
    if a.png:
        render.render(net, a.png, labels=a.labels)
    print("%d nodes, %d streets, %d lots, %d report entries, %d errors; %d edits in %s" % (len(net["nodes"]), len(net["streets"]), len(net.get("lots", [])), len(net["report"]), len(errs), len(doc["edits"]), path))
    print(chr(10).join(lines + errs))  # the summary first, then the detail of the edit and freeze entries
    for r in net["report"]:
        if r["kind"].startswith(("edit_", "in_frozen", "freeze_")) and (new is None or r.get("edit", new["id"]) == new["id"]):
            print(json.dumps(r))
    if bad and a.op not in ("undo", "replay"):
        print("the edit was kept in the list; run undo to remove it")
    return 1 if errs or bad else 0


if __name__ == "__main__":
    sys.exit(main())
