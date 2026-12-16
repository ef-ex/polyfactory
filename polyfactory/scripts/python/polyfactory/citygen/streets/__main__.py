"""python -m polyfactory.citygen.streets build <drawn.json> -o <network.json> [--png file] [--lots preset] | check <network.json>
python -m polyfactory.citygen.streets area <area.json> -o <network.json> [--png file] [--lots preset]
python -m polyfactory.citygen.streets street <street.json> -o <network.json> [--png file]

area.json is {"outline": [[x, z], ...], "streets": [drawn streets], "options": {see area.py}}.

--lots fills every block of the network with lots of that preset (blocks.py).
street.json is the spec of single.py: {"name", "points", "template", "left", "right", "options"}.
drawn.json is a list of {"name", "points": [[x, z], ...], "template": name or inline dict, "class"?}, or
{"streets": [...], "options": {"snap", "merge", "miter_limit"}}.
"""
import argparse
import json
import sys

from . import area, blocks, build, network, render, single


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
    t = sub.add_parser("street")
    t.add_argument("street")
    t.add_argument("-o", "--out", required=True)
    t.add_argument("--png")
    t.add_argument("--labels", action="store_true", help="draw ids for agents")
    c = sub.add_parser("check")
    c.add_argument("network")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        errs = network.errors(network.load(a.network))
        print("\n".join(errs) or "ok")
        return 1 if errs else 0
    if a.cmd == "area":
        net = area.generate(json.load(open(a.area)))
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


if __name__ == "__main__":
    sys.exit(main())
