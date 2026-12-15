"""The validator for a buildings file: readable error strings, an empty list means valid.

Every check reads the stored data and the library, never the code that made the data. What it cannot see: the look of the
masses, whether a footprint is a good one, and any style rule beyond setbacks, cover, shapes and storeys.
"""
import re

from . import data, lot as lotmod
from .footprint import ranges
from .geom import EPS, area, contains, edges, overlap, sarea, seg_seg, simple

TOPOLOGY = {"rect": (4, 0, 0), "L": (6, 1, 0), "U": (8, 2, 0), "O": (4, 0, 1), "T": (8, 2, 0), "H": (12, 4, 0), "podium_tower": (4, 0, 0)}  # corners, reflex corners, holes


def reflex(poly):
    s = 1 if sarea(poly) > 0 else -1
    return sum(1 for i in range(len(poly)) if s * ((poly[i][0] - poly[i - 1][0]) * (poly[(i + 1) % len(poly)][1] - poly[i][1]) - (poly[i][1] - poly[i - 1][1]) * (poly[(i + 1) % len(poly)][0] - poly[i][0])) < -1e-9)


def errors(city):
    out = []
    for k in ("version", "lots", "buildings"):
        if k not in city:
            return ["missing key " + k]
    lots = {l["id"]: l for l in city["lots"]}
    seen = set()
    for b in city["buildings"]:
        e = building_errors(b, lots.get(b.get("lot")))
        out += ["%s: %s" % (b.get("id"), m) for m in e]
        if b.get("id") in seen:
            out.append("%s: building id repeats" % b.get("id"))
        seen.add(b.get("id"))
    return out


def building_errors(b, lot):
    out = []
    if lot is None:
        return ["its lot %r is not in the file" % b.get("lot")]
    L = [tuple(p) for p in lot["polygon"]]
    kinds = [r.get("kind") for r in b["report"]]
    if "lot_invalid" in kinds:  # the claim must be true, and there is nothing else to check
        ok = b["footprint"] is None and not b["elements"] and lotmod.problem(L, lot["roles"])
        return [] if ok else ["the report says lot_invalid but the lot can be built or the building has a footprint"]
    if len(lot["roles"]) != len(L) or not simple(L) or sarea(L) <= 0:
        return ["the lot is not a simple counter-clockwise polygon with one role per edge"]
    try:
        style = data.load("style", b["style"])
        system = data.load("system", style["constructionSystem"])
    except KeyError as e:
        return [str(e)]
    fp = b["footprint"]
    if fp is None:
        bad = [r for r in b["report"] if r.get("kind") == "fp_invalid"]
        if bad:  # the claim must be true: the stored points cannot be a footprint
            return [] if not b["elements"] and all(lotmod.problem([tuple(p) for p in r.get("points", [])]) for r in bad) else ["the report says fp_invalid but the drawn footprint is fine or a building exists"]
        ok = {"fp_nofit", "inset_empty", "lot_error"} & set(kinds)
        return [] if ok and not b["elements"] else ["no footprint needs fp_nofit, inset_empty or lot_error in the report and no elements"]
    if b["id"] != "b:" + b["lot"]:
        out.append("id is not made from the lot id")
    outer = [tuple(p) for p in fp["outer"]]
    holes = [[tuple(p) for p in h] for h in fp["holes"]]
    if len(outer) < 3 or not simple(outer) or sarea(outer) <= 0:
        out.append("the footprint is not a simple counter-clockwise polygon")
        return out
    for h in holes:
        if len(h) < 3 or not simple(h) or sarea(h) >= 0 or not contains(outer, h):
            out.append("a courtyard is not a simple clockwise polygon inside the footprint")
    mode, ds = b["mode"], b["envelope"]["setbacks"]
    env = b["envelope"]["polygon"] and [tuple(p) for p in b["envelope"]["polygon"]]
    if mode == "given":
        if contains(L, outer) == ("fp_outside_lot" in kinds):
            out.append("the footprint %s the lot but the report says the opposite" % ("is inside" if contains(L, outer) else "is outside"))
    else:
        want = [float(style["footprint"]["setbackByRole"][r]) for r in lot["roles"]]
        if len(ds) != len(L) or any(abs(x - y) > 1e-9 for x, y in zip(ds, want)):
            out.append("setbacks differ from the style's setback per role")
        if not env or not simple(env) or not contains(L, env):
            out.append("the envelope is missing or not inside the lot")
        elif not contains(env, outer):
            out.append("the footprint is not inside the envelope")
        if mode == "lot" and env and (len(env) != len(outer) or any(abs(p[0] - q[0]) + abs(p[1] - q[1]) > EPS for p, q in zip(env, outer))):
            out.append("mode lot: the footprint is not the envelope")
        for ring in [outer] + holes:
            for (a, c), (p, q), d in ((x, y, d) for x in edges(ring) for y, d in zip(edges(L), ds)):
                if seg_seg(a, c, p, q) < d - EPS:
                    out.append("a footprint edge is closer than the setback %g to a lot edge" % d)
                    break
    cover = (area(outer) - sum(area(h) for h in holes)) / area(L)
    if cover > style["footprint"]["maxCover"] + 1e-9 and mode != "lot" and "cover_over_max" not in kinds:
        out.append("cover %.3f is over the maximum and the report does not say so" % cover)
    if mode == "fit":
        out += shape_errors(fp, outer, holes, style)
    elif fp.get("shape"):
        out.append("only mode fit has a shape")
    return out + element_errors(b, outer, holes, system, kinds)


def shape_errors(fp, outer, holes, style):
    s = fp.get("shape")
    if not s:
        return ["mode fit needs a shape"]
    out = []
    try:
        lib = data.load("shape", s["id"])
    except KeyError as e:
        return [str(e)]
    if not style["footprint"]["shapes"].get(s["id"]):
        out.append("shape %s is not allowed by the style" % s["id"])
    n, r, h = TOPOLOGY[lib["kind"]]
    if (len(outer), reflex(outer), len(holes)) != (n, r, h):
        out.append("shape %s has %d corners, %d reflex corners and %d courtyards, it needs %d, %d and %d" % ((s["id"], len(outer), reflex(outer), len(holes), n, r, h)))
    p = s["params"]
    wr = lib["params"].get("wing")
    wing = p.get("wing", style["volumeTopology"].get("courtyardDepthM") or 0)  # a shape without wings still keeps the tract depth as its least depth (rect)
    rg = ranges(lib, style["footprint"].get("params", {}), wing)
    if rg is None or not all(rg[k][0] - 1e-6 <= p[k] <= rg[k][1] + 1e-6 for k in ("width", "depth")):
        out.append("shape size %s is outside its min and max" % {k: p[k] for k in ("width", "depth")})
    if wr and not wr["min"] <= wing <= wr["max"]:
        out.append("wing %g is outside its min and max" % wing)
    o, u = s["origin"], s["u"]
    loc = [((q[0] - o[0]) * u[0] + (q[1] - o[1]) * u[1], -(q[0] - o[0]) * u[1] + (q[1] - o[1]) * u[0]) for q in outer]
    ext = (max(q[0] for q in loc) - min(q[0] for q in loc), max(q[1] for q in loc) - min(q[1] for q in loc))
    if abs(ext[0] - p["width"]) > 1e-6 or abs(ext[1] - p["depth"]) > 1e-6:
        out.append("the footprint is %.3f by %.3f m but the shape says %.3f by %.3f" % (ext + (p["width"], p["depth"])))
    return out


def element_errors(b, outer, holes, system, kinds):
    out, els = [], b["elements"]
    by = {e["id"]: e for e in els}
    if len(by) != len(els):
        return ["element ids repeat"]
    if [e["id"] for e in els if e["kind"] == "building"] != [b["id"]]:
        return ["there must be exactly one building element, with the building id"]
    for e in els:
        if e["level"] != "mass":
            out.append("%s: level %r is not mass" % (e["id"], e["level"]))
        if e["kind"] != "building" and e["parent"] not in by:
            out.append("%s: parent does not exist" % e["id"])
    top = 0.0
    ground = []
    vols = [e for e in els if e["kind"] == "volume"]
    for v in vols:
        k = re.fullmatch(re.escape(b["id"]) + r"/v(\d+)", v["id"])
        if not k or v["parent"] != b["id"]:
            out.append("%s: not a volume id of this building" % v["id"])
        poly = [tuple(p) for p in v["polygon"]]
        if not simple(poly) or sarea(poly) <= 0:
            out.append("%s: not a simple counter-clockwise polygon" % v["id"])
            continue
        if not contains(outer, poly):
            out.append("%s: not inside the footprint" % v["id"])
        if any(overlap(poly, h) for h in holes):
            out.append("%s: covers a courtyard" % v["id"])
        st = sorted((e for e in els if e["kind"] == "storey" and e["parent"] == v["id"]), key=lambda e: e["number"])
        if [s["number"] for s in st] != list(range(1, v["storeys"] + 1)):
            out.append("%s: storeys are not numbered 1 to %d" % (v["id"], v["storeys"]))
        z = v["z0"]
        for s in st:
            if s["id"] != "%s/s%d" % (v["id"], s["number"]) or s["polygon"] != v["polygon"] or s["height"] <= 0:
                out.append("%s: wrong id, polygon or height" % s["id"])
            if abs(s["z0"] - z) > EPS:
                out.append("%s: gap or overlap in the stack of storeys (starts at %.4f, the one below ends at %.4f)" % (s["id"], s["z0"], z))
            z = s["z0"] + s["height"]
        if abs(v["z0"] + v["height"] - z) > EPS:  # with no gaps in the stack, the top of the last storey is z0 plus the sum of the heights
            out.append("%s: height is not the sum of its storey heights" % v["id"])
        top = max(top, v["z0"] + v["height"])
        if v["z0"] == 0:
            ground.append((v, poly))
    for v in vols:
        if v["z0"] > 0 and not any(abs(g["z0"] + g["height"] - v["z0"]) < EPS and contains([tuple(p) for p in g["polygon"]], [tuple(p) for p in v["polygon"]]) for g in vols if g is not v):
            out.append("%s: stands on nothing" % v["id"])
    if not ground or abs(sum(area(p) for _, p in ground) - (area(outer) - sum(area(h) for h in holes))) > 1e-6 or any(overlap(p, q) for i, (_, p) in enumerate(ground) for _, q in ground[i + 1:]):
        out.append("the ground volumes do not tile the footprint")
    bd = by[b["id"]]
    if abs(bd["height"] - top) > EPS or bd["polygon"] != fp_list(outer):
        out.append("the building element does not match the footprint and the tallest volume")
    if any(v["storeys"] > system["maxStoreys"] for v in vols) and "storeys_over_max" not in kinds:
        out.append("storeys over the system maximum are not in the report")
    return out


def fp_list(poly):
    return [list(p) for p in poly]
