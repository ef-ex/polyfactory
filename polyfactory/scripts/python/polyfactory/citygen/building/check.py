"""The validator for a buildings file: readable error strings, an empty list means valid.

Every check reads the stored data and the library, never the code that made the data. What it cannot see: the look of the
masses, whether a footprint is a good one, and any style rule beyond setbacks, cover, shapes, storeys and the structure rules.
The structure checks measure the span with geom.clear_span, the same function that the builder uses: lines along the joists
cut across the slab. They do not see whether a spine wall is in a good place, only that no span is over the limit.
"""
import math
import re

from . import data, facade as fac, lot as lotmod, mix as mixmod, replace, shell, structure
from .footprint import ranges, too_small
from .structure import facade
from .geom import EPS, area, clear_span, contains, edges, feret, overlap_area, point_seg, ring_dist, sarea, seg_seg, simple

TOPOLOGY = {"rect": (4, 0, 0), "L": (6, 1, 0), "U": (8, 2, 0), "O": (4, 0, 1), "T": (8, 2, 0), "H": (12, 4, 0), "podium_tower": (4, 0, 0)}  # corners, reflex corners, holes


JOINT = 1e-6  # two walls overlap when they share more area than this (m2). Walls that meet at a joint share a line, and rounding to 1e-9 m on a 100 m line leaves 1e-7 m2
STRUCTURE = ("wall", "slab", "bay", "roof")
CONSTRUCTION = ("masonry", "member", "vault", "covering", "frame")
INTERIOR = ("room", "unit", "partition", "door", "stair", "flight", "landing", "hole", "floor")


def reflex(poly):
    s = 1 if sarea(poly) > 0 else -1
    return sum(1 for i in range(len(poly)) if s * ((poly[i][0] - poly[i - 1][0]) * (poly[(i + 1) % len(poly)][1] - poly[i][1]) - (poly[i][1] - poly[i - 1][1]) * (poly[(i + 1) % len(poly)][0] - poly[i][0])) < -1e-9)


def errors(city):
    out = []
    for k in ("version", "lots", "buildings"):
        if k not in city:
            return ["missing key " + k]
    lots = {l["id"]: l for l in city["lots"]}
    near = lotmod.neighbours(city["lots"])
    seen = set()
    for b in city["buildings"]:
        e = building_errors(b, lots.get(b.get("lot")), near.get(b.get("lot"), {}), fac.others_of(city["buildings"], b)) + party_errors(b, city, near.get(b.get("lot"), {}))
        out += ["%s: %s" % (b.get("id"), m) for m in e]
        if b.get("id") in seen:
            out.append("%s: building id repeats" % b.get("id"))
        seen.add(b.get("id"))
    return out + mix_errors(city, lots)


def mix_errors(city, lots):
    """The mix claims of a file made with `mixes` (BV4): each building's mix_from and mix_key are the most specific level that names a mix for its lot;
    its style is what the weights and the refusal rules give (a draw is recomputed for choice hash; for stratified only the set of styles is checked);
    every style_refused entry is true; the mix_report is the one that the buildings give. Cannot see: the rank of a lot under choice stratified, or
    whether keep gave the best storey option."""
    out = []
    mixes = city.get("mixes")
    flagged = [b for b in city["buildings"] if "mix_from" in b and not (b.get("pinned") or b.get("frozen"))]  # an edit (keep, set_*, freeze) can make a building that its mix does not give
    if mixes is None:
        return ["%s: mix_from but the file has no mixes" % b["id"] for b in flagged[:1]]
    for b in city["buildings"]:
        l = lots.get(b.get("lot"))
        if b.get("pinned") or b.get("frozen"):
            continue
        if "mix_from" not in b:
            out.append("%s: no mix_from in a file made with mixes" % b.get("id"))
        elif l is None:
            continue
        else:
            bad = any(r.get("kind") == "lot_invalid" for r in b["report"])  # the file lots drop the `invalid` flag, the report keeps it
            lv, key, sp = mixmod.source(l, mixes)
            if (b["mix_from"], b.get("mix_key")) != (lv, key):
                out.append("%s: mix_from %s %s but the lot reads %s %s" % (b["id"], b["mix_from"], b.get("mix_key"), lv, key))
                continue
            allowed = {n for e in sp["styles"] for n in mixmod.chain(e["style"], sp)}
            if b["style"] not in allowed:
                out.append("%s: style %s is not in the mix or its fallbacks" % (b["id"], b["style"]))
            wrong = [r for r in b["report"] if r.get("kind") == "style_refused" and not (mixmod.refusal(data.load("style", r["style"]), l, b["mode"] if r["why"].startswith("mode") else None) if not bad else True)]
            out += ["%s: style_refused says %s refuses the lot but it does not" % (b["id"], r["style"]) for r in wrong]
            if not bad and not any(r.get("kind") == "style_refused_all" for r in b["report"]) and mixmod.refusal(data.load("style", b["style"]), l, None):
                out.append("%s: style %s refuses the lot and no style_refused_all is reported" % (b["id"], b["style"]))
            order = mixmod.chain(data.pick({e["style"]: e["weight"] for e in sp["styles"]}, data.draw(l["id"], sp["seed"] if sp["seed"] is not None else city["seed"], "style")), sp)
            by_mode = any(b["mode"] in (data.load("style", n).get("refuse") or {}).get("modes", ()) for n in order)  # an explicit mode is not stored, so skip these
            if sp["choice"] == "hash" and not bad and b["style"] in allowed and not by_mode:
                want = next((n for n in order if not mixmod.refusal(data.load("style", n), l, None)), order[0])
                if b["style"] != want:
                    out.append("%s: style %s but the weights and the lot id give %s" % (b["id"], b["style"], want))
    if mixmod.report(city["buildings"], mixes, city["lots"]) != city.get("mix_report"):
        out.append("mix_report is not what the buildings give")
    return out


def building_errors(b, lot, near=None, others=()):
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
        style = data.styled(b["style"], b.get("override"))
        system = data.load("system", style["constructionSystem"])
    except KeyError as e:
        return [str(e)]
    fp = b["footprint"]
    if fp is None:
        bad = [r for r in b["report"] if r.get("kind") == "fp_invalid"]
        if bad:  # the claim must be true: the stored points cannot be a footprint
            return [] if not b["elements"] and all(lotmod.problem([tuple(p) for p in r.get("points", [])]) for r in bad) else ["the report says fp_invalid but the drawn footprint is fine or a building exists"]
        small = [r for r in b["report"] if r.get("kind") == "footprint_too_small"]
        if "inset_empty" in kinds and (style["footprint"].get("minAreaM2") or style["footprint"].get("minWidthM")) and not small:
            return ["inset_empty needs footprint_too_small too: no room is under the style's minimum"]
        if small:  # the claim must be true: under the style's minimum area or width
            r = small[0]
            return [] if not b["elements"] and (r["area"] < style["footprint"]["minAreaM2"] or r["width"] < style["footprint"]["minWidthM"]) else                 ["the report says footprint_too_small but the footprint is not under the minimum or a building exists"]
        ok = {"fp_nofit", "inset_empty", "lot_error", "building_deleted"} & set(kinds)
        return [] if ok and not b["elements"] else ["no footprint needs fp_nofit, inset_empty, lot_error or footprint_too_small in the report and no elements"]
    if b["id"] != "b:" + b["lot"]:
        out.append("id is not made from the lot id")
    if "minAreaM2" in style["footprint"] and too_small(fp, style["footprint"]):
        out.append("the footprint is under the style's minimum area or width (footprint_too_small)")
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
        part = [k for k in ("courtyard_l", "front_only") if k in kinds]  # a ring that folds is built as tracts: the footprint is a part of the envelope
        if mode == "lot" and env and (len(env) != len(outer) or any(abs(p[0] - q[0]) + abs(p[1] - q[1]) > EPS for p, q in zip(env, outer))) != bool(part):
            out.append("mode lot: the footprint %s the envelope%s" % (("is not", "") if not part else ("is", " but the report says " + part[0])))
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
    return out + block_errors(b, style, lot, kinds) + element_errors(b, outer, holes, system, kinds) + structure_errors(b, style, system, outer, holes, lot, near or {}) + shell_errors(b, style, lot) + trim_errors(b, style, others) + set_errors(b, style) + interior_errors(b) + construction_errors(b)


def set_errors(b, style):
    """The edits that a building stores (`set`, `replace`) against its elements: every set storey height is the height of that storey and inside the style's
    range, every replacement has the matrix that its file and its element give. Cannot see: whether a set module is the one that the edit asked for (the facade
    check rebuilds the pieces with the stored modules, so it sees only that they agree)."""
    by, out, s = {e["id"]: e for e in b["elements"]}, [], b.get("set", {})
    rng = style.get("storeyHeightRangeM", (0.0, 0.0))
    for sid, h in s.get("heights", {}).items():
        if sid not in by or abs(by[sid]["height"] - h) > EPS or not rng[0] - EPS <= h <= rng[1] + EPS:
            out.append("%s: set height %g is not the storey's height or is outside the range %s" % (sid, h, list(rng)))
    K = fac.kit(style["facade"]["kit"])["modules"] if "facade" in style else {}
    return out + [x for e in b["elements"] if "replace" in e for x in replace.errors(e, by, K)]


def block_errors(b, style, lot, kinds):
    """A ring style in mode lot has no volume with a corner farther than two tract depths (courtyardDepthM) from the street front that is also wider than one
    tract depth: that is a block with no courtyard. A long wing (narrow) and a tract along a curved front are fine. A report entry courtyard_none says that
    the lot could not be built any other way (no front edge, a strip that folds, no courtyard behind the tract), and then the block is allowed."""
    vt = style["volumeTopology"]
    D = vt.get("courtyardDepthM")
    L = [tuple(p) for p in lot["polygon"]]
    fronts = [e for e, r in zip(edges(L), lot["roles"]) if r == "front"]
    if b["mode"] != "lot" or vt["rails"] != "ring" or not D or "courtyard_none" in kinds or b.get("footprint") is None or not fronts:
        return []
    out = []
    for v in (e for e in b["elements"] if e["kind"] == "volume" and e["z0"] == 0):
        poly = [tuple(p) for p in v["polygon"]]
        far = max(min(point_seg(p, *f) for f in fronts) for p in poly)
        if far > 2 * D + 1e-6 and feret(poly) > D + 1e-6:
            out.append("%s: a block %.1f m from the street front and %.1f m wide with no courtyard (a tract is %g m, the limit is two tracts deep)" % (v["id"], far, feret(poly), D))
    return out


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
        if e["level"] != ("structure" if e["kind"] in STRUCTURE else "construction" if e["kind"] in CONSTRUCTION else "interior" if e["kind"] in INTERIOR else "shell" if e["kind"] == "opening" else "facade" if e["kind"] == "facade" else "mass"):
            out.append("%s: level %r is wrong for a %s" % (e["id"], e["level"], e["kind"]))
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
        if any(overlap_area(poly, h) > JOINT for h in holes):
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
    if not ground or abs(sum(area(p) for _, p in ground) - (area(outer) - sum(area(h) for h in holes))) > 1e-6 or any(overlap_area(p, q) > JOINT for i, (_, p) in enumerate(ground) for _, q in ground[i + 1:]):
        out.append("the ground volumes do not tile the footprint")
    bd = by[b["id"]]
    if abs(bd["height"] - top) > EPS or bd["polygon"] != fp_list(outer):
        out.append("the building element does not match the footprint and the tallest volume")
    if any(v["storeys"] > system["maxStoreys"] for v in vols) and "storeys_over_max" not in kinds:
        out.append("storeys over the system maximum are not in the report")
    return out


def fp_list(poly):
    return [list(p) for p in poly]


def pts(poly):
    return [tuple(p) for p in poly]


def structure_errors(b, style, system, outer, holes, lot, near):
    """The structure level against the library: bays tile their wall inside the band, walls have the table thickness of their counting
    direction and lie inside their storey, no span between bearing walls is over the limit unless the report says so, roofs match the style."""
    els = b["elements"]
    new = [e for e in els if e["kind"] in STRUCTURE]
    if bool(new) != ("structure" in b.get("levels", [])):
        return ["the levels list and the structure elements do not agree"]
    if not new:
        return []
    out, by = [], {e["id"]: e for e in els}
    vols = {e["id"]: e for e in els if e["kind"] == "volume"}
    sts = {e["id"]: e for e in els if e["kind"] == "storey"}
    parts = {e["role"]: e.get("partRole") for e in style["volumeTopology"]["volumes"]}
    def ladder(spec, n, count, deep=False):
        """The table thickness at storey n of `count` storeys. deep: the ladder starts at deepStartM (the rooms are deeper than deepRoomM)."""
        if count < spec.get("thinBelowStoreys", 0):
            return spec["thinM"]
        seq = [(spec["deepStartM"] if deep else spec["startM"]) + spec["stepM"] * (i // spec["everyStoreys"]) for i in range(count)]
        return (seq[::-1] if spec["countFrom"] == "top" else seq)[n - 1]
    slabs = {e["parent"]: e for e in new if e["kind"] == "slab"}
    if len(slabs) != len([e for e in new if e["kind"] == "slab"]):
        out.append("a storey has more than one slab")
    for sid, s in sts.items():
        sl = slabs.get(sid)
        if sl is None or sl["id"] != sid + "/slab" or sl["polygon"] != s["polygon"] or abs(sl["z0"] - s["z0"]) > EPS or abs(sl["thickness"] - system["slabThicknessM"]) > EPS:
            out.append("%s: needs one slab with its polygon, z0 and the system thickness" % sid)
    claimed = {r["volume"] for r in b["report"] if r["kind"] == "span_over_max"}
    over = set()
    for sid, sl in slabs.items():
        s, poly, d = sts[sid], pts(sl["polygon"]), sl["span_dir"]
        if abs(d[0] ** 2 + d[1] ** 2 - 1) > 1e-6:
            out.append("%s: span_dir is not a unit vector" % sl["id"])
            continue
        ext = lambda u: max(p[0] * u[0] + p[1] * u[1] for p in poly) - min(p[0] * u[0] + p[1] * u[1] for p in poly)
        if system["spine"].get("parallelTo") == "front":  # the Mittelmauer is parallel to the facade, so the joists run across it
            f = facade(poly, parts.get(vols[s["parent"]]["role"]), [e for e, r in zip(edges(pts(lot["polygon"])), lot["roles"]) if r == "front"])  # the same function as the builder, so a test must measure it apart
            if abs(d[0] * f[0] + d[1] * f[1]) > 1e-6:
                out.append("%s: the joists do not run across the facade edge of the tract (the system says the spine is parallel to it)" % sl["id"])
        elif ext(d) > ext((-d[1], d[0])) + 1e-6:
            out.append("%s: the joists do not run across the shorter extent" % sl["id"])
        gap = clear_span(poly, d, *([pts(w["polygon"]) for w in new if w["kind"] == "wall" and w["parent"] == sid and w["bearing"] == bear] for bear in (True, False)))
        if abs(gap - sl["span_m"]) > 1e-6:
            out.append("%s: span_m %.4f but the bearing walls leave %.4f" % (sl["id"], sl["span_m"], gap))
        wt = system["wallThickness"]
        if s["number"] == vols[s["parent"]]["storeys"] and "deepRoomM" in wt:  # Friedel: the top Hauptmauer is thicker when the room is deeper than deepRoomM
            room = sl.get("room_m")
            if room is None and gap > wt["deepRoomM"] + 1e-6:
                out.append("%s: the room is %.3f m deep, over %g, but the walls are not the deep ones" % (sl["id"], gap, wt["deepRoomM"]))
            if room is not None and not room > wt["deepRoomM"]:  # it cannot see whether room_m is the span of the build with the thin walls
                out.append("%s: room_m %.3f is not over %g, so the walls are not the deep ones" % (sl["id"], room, wt["deepRoomM"]))
        if system["maxSpanM"] > 0 and gap > system["maxSpanM"] + 1e-6:
            over.add(s["parent"])
            if s["parent"] not in claimed:
                out.append("%s: span %.3f is over %g and the report does not say so" % (sl["id"], gap, system["maxSpanM"]))
    out += ["%s: the report says span_over_max but no span is over the limit" % v for v in sorted(claimed - over)]
    rings = [outer] + holes
    thin, used = {(r["volume"], r["storey"], r["thickness"]) for r in b["report"] if r["kind"] == "wall_thin"}, set()
    for w in (e for e in new if e["kind"] == "wall"):
        s = sts.get(w["parent"])
        if s is None:
            out.append("%s: parent is not a storey" % w["id"])
            continue
        v, n, poly = vols[s["parent"]], s["number"], pts(w["polygon"])
        spec = system["spine"] if w["role"] == "spine" else system["wallThickness"]
        deep = "room_m" in slabs.get("%s/s%d" % (v["id"], v["storeys"]), {}) and w["role"] != "spine"
        want = ladder(spec, n, v["storeys"], deep)
        if w.get("party") and "partyWall" in system:  # the party wall (Feuermauer): the base, the bearing and the ground thickness of the system
            pw = system["partyWall"]
            want = pw["thicknessM"]
            want = max(want, pw["groundM"]) if n == 1 and v["storeys"] >= pw["groundFromStoreys"] else want
            want = max(want, pw["bearingM"], ladder(system["wallThickness"], n, v["storeys"], deep)) if w["bearing"] else want
        if w.get("thin"):  # the volume is narrower than two walls: a thinner wall, and the report says so
            table = ladder(spec, n, v["storeys"], deep)  # a party wall in a thin volume is thin too, so the bound is the table wall, not the party wall
            if not w["thickness"] < table or (v["id"], n, w["thickness"]) not in thin:
                out.append("%s: a thin wall must be thinner than the system's %g and have a wall_thin entry in the report" % (w["id"], table))
            used.add((v["id"], n, w["thickness"]))
        elif abs(w["thickness"] - want) > 1e-9:
            out.append("%s: thickness %g, the system says %g (%s)" % (w["id"], w["thickness"], want, "party wall" if w.get("party") else "counting from the " + spec["countFrom"]))
        if abs(w["z0"] - s["z0"]) > EPS or abs(w["height"] - s["height"]) > EPS:
            out.append("%s: a wall stands the full height of its storey" % w["id"])
        if w["role"] == "cross" and not style["volumeTopology"].get("crossWalls"):
            out.append("%s: the style asks for no cross walls" % w["id"])
        if w["role"] == "spine" and system["spine"]["max"] < 1:
            out.append("%s: the system allows no spine wall" % w["id"])
        if not simple(poly) or sarea(poly) <= 0 or not contains(pts(s["polygon"]), poly):
            out.append("%s: not a simple polygon inside its storey" % w["id"])
            continue
        a, c = pts(w["line"])
        L = ((c[0] - a[0]) ** 2 + (c[1] - a[1]) ** 2) ** 0.5
        u = ((c[0] - a[0]) / L, (c[1] - a[1]) / L)
        far = max(abs((p[0] - a[0]) * -u[1] + (p[1] - a[1]) * u[0]) for p in poly)
        if w.get("join"):  # a run of short pieces joined to its neighbour: its polygon starts with its outer points, and the neighbour is a wall of the storey
            if [list(p) for p in w["outer"]] != [list(p) for p in w["polygon"][:len(w["outer"])]] or not any(e["id"] == w["join"] and e["parent"] == w["parent"] for e in new if e["kind"] == "wall"):
                out.append("%s: a joined wall must start with its outer points and name a wall of its storey" % w["id"])
        elif abs(far - w["thickness"] * (0.5 if w["role"] == "spine" else 1)) > 1e-6:
            out.append("%s: the polygon is %.4f from its line but the thickness is %g" % (w["id"], far, w["thickness"]))
        sd = slabs.get(s["id"], {}).get("span_dir", (1, 0))  # a missing slab is reported above
        if w["bearing"] != (w["role"] == "spine" or abs(u[0] * sd[0] + u[1] * sd[1]) <= 0.35):
            out.append("%s: bearing does not follow its direction against the joists" % w["id"])
        if w["role"] == "outer":
            segs = edges(pts(w["outer"]))[:-1] if w.get("join") else [(a, c)]  # a joined wall: each piece of its run
            lot_e = list(edges(pts(lot["polygon"])))
            touch = any(role == "side" or i in near for i, role in enumerate(lot["roles"])
                        for q, r in segs if all(point_seg(p, *lot_e[i]) <= 1e-6 for p in (q, r)))  # a piece on a lot edge that touches a neighbour
            if bool(w.get("party")) != touch:
                out.append("%s: %s" % (w["id"], "stands on a lot edge that touches a neighbour and is no party wall" if touch else "is a party wall but its lot edge touches no neighbour"))
            on = lambda r, q, t: all(ring_dist(p, r) <= 1e-6 for p in (q, t, ((q[0] + t[0]) / 2, (q[1] + t[1]) / 2)))
            others = [pts(o["polygon"]) for o in vols.values() if o is not v] if w.get("join") else []  # a joined run may end on a cut to another volume
            if not all(on(pts(v["polygon"]), q, t) for q, t in segs) or (n == 1 and v["z0"] == 0 and not all(any(on(r, q, t) for r in rings + others) for q, t in segs)):
                out.append("%s: its outer face is not on the volume outline and, at the ground, on the footprint" % w["id"])
    out += ["%s: the report says wall_thin at storey %d but no wall is thin" % k[:2] for k in sorted(thin - used)]
    out += facade_errors(b, new, vols, sts)
    for sid in sts:
        ws = [pts(e["polygon"]) for e in new if e["kind"] == "wall" and e["parent"] == sid]
        if any(overlap_area(p, q) > JOINT for i, p in enumerate(ws) for q in ws[i + 1:]):  # shared area, not a joint
            out.append("%s: two walls overlap" % sid)
    return out + bay_errors(b, new, by, style, system) + roof_errors(new, vols, style)


GAP = 0.01  # a stretch of the outline with no wall is a gap when it is longer than this (m), BV3b: the slit fix closes every gap over 1 cm


def along(a, b, p):
    """(distance of p from the line ab, position of p along ab in metres)."""
    L = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
    return abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / L, ((b[0] - a[0]) * (p[0] - a[0]) + (b[1] - a[1]) * (p[1] - a[1])) / L


def facade_errors(b, new, vols, sts):
    """Every volume has a wall, and the walls of each storey close around its outline: the outline minus the stretches that another volume
    covers at the same height minus the walls has no gap over GAP, unless a wall_dropped entry of the volume has a line that holds the gap.
    It cannot see a wall that stands on the outline but is thinner than it says."""
    out = []
    drop = [(r["volume"], [tuple(p) for p in r["line"]], r.get("storeys")) for r in b["report"] if r["kind"] in ("wall_dropped", "party_shared")]  # storeys: the ones a party_shared entry lists, None for all
    for vid, v in vols.items():
        if not any(w["kind"] == "wall" and w["id"].startswith(vid + "/") for w in new):
            out.append("%s: the volume has no wall" % vid)
        poly = pts(v["polygon"])
        for s in (e for e in sts.values() if e["parent"] == vid):
            top = s["z0"] + s["height"]
            ws = [seg for w in new if w["kind"] == "wall" and w["parent"] == s["id"] and w["role"] != "spine" for seg in (edges(pts(w["outer"]))[:-1] if w.get("join") else [pts(w["line"])])]
            others = [pts(o["polygon"]) for o in vols.values() if o is not v and min(top, o["z0"] + o["height"]) - max(s["z0"], o["z0"]) > EPS]
            for a, c in edges(poly):
                L = along(a, c, c)[1]
                shut = [(along(a, c, d)[1], along(a, c, e)[1]) for q in others for e, d in edges(q) if along(a, c, e)[0] <= EPS and along(a, c, d)[0] <= EPS and along(a, c, d)[1] < along(a, c, e)[1]]
                shut += [tuple(sorted(along(a, c, p)[1] for p in w)) for w in ws if all(along(a, c, p)[0] <= EPS for p in w)]
                shut = [(max(0.0, lo), min(L, hi)) for lo, hi in shut if min(L, hi) > max(0.0, lo)]  # a line on the same straight line but beyond this edge shuts nothing
                at = 0.0
                for lo, hi in sorted(shut) + [(L, L)]:
                    if lo - at > GAP:
                        m = (a[0] + (c[0] - a[0]) * (at + lo) / 2 / L, a[1] + (c[1] - a[1]) * (at + lo) / 2 / L)
                        if not any(r == vid and along(*l, m)[0] <= EPS and 0 <= along(*l, m)[1] <= along(*l, l[1])[1] and (ns is None or s["number"] in ns) for r, l, ns in drop):
                            out.append("%s: a gap of %.2f m in the walls on the outline, and the report has no wall_dropped line there" % (s["id"], lo - at))
                    at = max(at, hi)
    return out


def party_errors(b, city, near):
    """The party walls of one building against its neighbours in the file, storey by storey: a party_shared entry names a smaller-id neighbour that
    has a party wall along the whole piece over the whole height of each storey it lists, and a building does not build a party wall where such a
    neighbour has one over the whole storey. A piece is covered when the walls on its line leave no gap. Walls on the same line are taken together;
    it cannot see a party wall with a gap smaller than 1e-6 m. A taller building thus owns the party wall above its lower neighbour; the open side
    that would be left otherwise is also found by facade_errors, which only excuses the storeys that a party_shared entry lists."""
    by = {x["id"]: x for x in city["buildings"]}
    pw = lambda x: [(pts(w["line"]), w["z0"], w["z0"] + w["height"]) for w in x["elements"] if w["kind"] == "wall" and w.get("party")]
    def along_one(a, c, walls, z):
        """True if the walls on the line ac that stand at height z, taken together, cover the segment ac (a party wall at an L or a U is made of one wall per volume)."""
        L, at = along(a, c, c)[1], 0.0
        spans = sorted(tuple(sorted(along(a, c, p)[1] for p in l)) for l, z0, z1 in walls if z0 - 1e-6 <= z <= z1 + 1e-6 and all(along(a, c, p)[0] <= 1e-6 for p in l))
        for lo, hi in spans:
            if lo <= at + 1e-6:
                at = max(at, hi)
        return at >= L - 1e-6
    full = lambda a, c, walls, z0, z1: along_one(a, c, walls, z0 + 1e-6) and along_one(a, c, walls, z1 - 1e-6)
    sts = {e["id"]: e for e in b["elements"] if e["kind"] == "storey"}
    out = []
    for r in (r for r in b["report"] if r["kind"] == "party_shared"):
        o = by.get(r["owner"])
        ss = [sts.get("%s/s%d" % (r["volume"], n)) for n in r.get("storeys", [])]
        if o is None or o["lot"] >= b["lot"] or not ss or not all(s and full(*pts(r["line"]), pw(o), s["z0"], s["z0"] + s["height"]) for s in ss):
            out.append("party_shared says %s builds the wall on %s but it has no party wall there over the storeys %s or its lot id is not smaller" % (r["owner"], [list(map(lambda x: round(x, 3), p)) for p in r["line"]], r.get("storeys")))
    for i, ids in near.items():
        for o in (by.get("b:" + x) for x in ids if x < b["lot"]):
            if o is not None and o["footprint"]:
                out += ["%s: a party wall that the smaller-id neighbour %s has too" % (w["id"], o["id"]) for w in b["elements"] if w["kind"] == "wall" and w.get("party") and full(*pts(w["line"]), pw(o), w["z0"], w["z0"] + w["height"])]
    return out


def bay_errors(b, new, by, style, system):
    out = []
    lo, hi = structure.band(style, system)
    narrow, wide = ({r["wall"] for r in b["report"] if r["kind"] == k} for k in ("bay_narrow", "bay_wide"))
    groups, pieces = {}, {}
    for e in new:
        if e["kind"] == "bay":
            groups.setdefault(e["id"].rsplit("/b", 1)[0], []).append(e)
        if e["kind"] == "wall" and e["role"] == "outer" and not e.get("party") and not e.get("join"):  # the lowest storey comes first; a party wall and a joined run have no bays
            pieces.setdefault(re.sub(r"/s\d+/", "/", e["id"]), e)
    out += ["%s: an outer wall piece has no bays" % k for k in pieces if k not in groups]
    for key, bs in groups.items():
        bs.sort(key=lambda e: e["index"])
        w = by.get(bs[0]["wall"])
        if w is None or pieces.get(key) is not w:
            out.append("%s: the bays name a wall that is not the lowest outer wall of the piece" % key)
            continue
        a, c = pts(w["line"])
        L = ((c[0] - a[0]) ** 2 + (c[1] - a[1]) ** 2) ** 0.5
        if [e["index"] for e in bs] != list(range(1, len(bs) + 1)) or abs(bs[0]["u0"]) > 1e-6 or abs(bs[-1]["u1"] - L) > 1e-6 \
                or any(abs(p["u1"] - q["u0"]) > 1e-6 for p, q in zip(bs, bs[1:])):
            out.append("%s: the bays do not tile the wall exactly" % key)
            continue
        wd = [e["u1"] - e["u0"] for e in bs]
        want = 1 if hi <= 0 else max(1, math.ceil(L / hi - 1e-9)) if lo <= 0 else min(range(1, int(L / lo) + 2), key=lambda n: (round(max(lo - L / n, L / n - hi, 0.0), 9), abs(L / n - (lo + hi) / 2)))
        if len(bs) != want or max(wd) - min(wd) > 1e-6:  # the count whose width is nearest the band (the band is the usual range, not a limit)
            out.append("%s: %d bays of %.3f to %.3f m, the count nearest the band %g to %g is %d, and bays are equal" % (key, len(bs), min(wd), max(wd), lo, hi, want))
        low, high = lo > 0 and min(wd) < lo * 0.8 - 1e-6, lo > 0 and max(wd) > hi * 1.2 + 1e-6  # a finding is a bay more than 20 percent outside the band
        for kind, flag, ids in (("bay_narrow", low, narrow), ("bay_wide", high, wide)):
            if flag != (w["id"] in ids):
                out.append("%s: %s is %s but the bays are %s" % (key, kind, "missing" if flag else "in the report", "more than 20 percent outside the band" if flag else "within 20 percent of it"))
    return out


def roof_errors(new, vols, style):
    out = []
    cap = {e["role"]: e.get("capGroup", 0) for e in reversed(style["volumeTopology"]["volumes"])}
    free = [v for v in vols.values() if not any(abs(w["z0"] - v["z0"] - v["height"]) < EPS for w in vols.values() if w is not v)]
    want, got = {}, {}
    for v in free:  # one roof per cap group and top height: a roof starts at the top of the walls under it
        g = (cap.get(v["role"], 0), round(v["z0"] + v["height"], 6))
        want[g] = want.get(g, 0.0) + area(pts(v["polygon"]))
    for r in (e for e in new if e["kind"] == "roof"):
        g = (r["group"], round(r["z0"], 6))
        got[g] = got.get(g, 0.0) + area(pts(r["polygon"])) - sum(area(pts(h)) for h in r["holes"])
        out += ["%s: %s is not the style's" % (r["id"], k) for k in ("family", "pitchDeg", "eaveM") if r[k] != style["roof"][k]]
        d = r["ridge_dir"]
        if abs(d[0] ** 2 + d[1] ** 2 - 1) > 1e-6 or not any(abs((q[0] - p[0]) * d[1] - (q[1] - p[1]) * d[0]) <= 1e-6 * (abs(q[0] - p[0]) + abs(q[1] - p[1])) for p, q in edges(pts(r["polygon"]))):
            out.append("%s: the ridge direction is not a unit vector along an edge of the outline" % r["id"])
    if set(want) != set(got) or any(abs(want[g] - got[g]) > 1e-6 for g in want):
        out.append("the roofs do not cover the volumes of each cap group and top height exactly")
    return out


def shell_errors(b, style, lot):
    """The shell level: every bay of a facade wall has its opening (the size of the style for its storey and type, centred on the bay) or an
    opening_dropped entry, no other opening exists, and there is one door on a ground storey or door_none. Cannot see: whether the door wall is the one
    nearest the front (the rule is in shell.make and only its outcome is checked)."""
    els, by = b["elements"], {e["id"]: e for e in b["elements"]}
    ops = [e for e in els if e["kind"] == "opening"]
    if "shell" not in b.get("levels", []):
        return ["openings but no shell level"] if ops else []
    kinds = [r["kind"] for r in b["report"]]
    try:
        le = edges([tuple(p) for p in lot["polygon"]])
        fronts = [e for e, r in zip(le, lot["roles"]) if r == "front"]
        want, _ = shell.make([e for e in els if e["kind"] != "opening"], style, fronts, le)
    except (KeyError, AttributeError, TypeError, ValueError) as e:  # broken structure data is reported by structure_errors
        return ["the shell cannot be checked on this structure (%s: %s)" % (type(e).__name__, e)]
    door = {o["bay"] for o in want if o["type"] == "door"}
    street = shell.street_walls(shell.facade_walls(els), fronts)[0]
    out = []
    for o in ops:
        w, bay = by.get(o["parent"]), by.get(o.get("bay"))
        if not w or w["kind"] != "wall" or w["role"] != "outer" or w.get("party") or not bay or o["id"] != "%s/o%d" % (w["id"], bay["index"]):
            out.append("%s: not an opening of a bay of a facade wall" % o["id"])
            continue
        s = by[w["parent"]]
        spec = shell.size(style, "door" if bay["id"] in door and s["number"] == 1 else "window", s["number"], o["parent"] in street,
                          s["number"] == by[s["parent"]]["storeys"])
        got = shell.place(w, bay, s, by[s["id"] + "/slab"], spec)
        if not isinstance(got, dict) or any(abs(got[k] - o[k]) > 1e-6 for k in got):
            out.append("%s: not the %s of the style centred on its bay (%s)" % (o["id"], o["type"], got if isinstance(got, str) else "numbers differ"))
    if sorted(o["id"] for o in ops) != sorted(o["id"] for o in want):
        out.append("the openings are not one per bay of every facade wall, less the opening_dropped entries")
    if sum(o["type"] == "door" for o in ops) != (0 if "door_none" in kinds else 1):
        out.append("a building needs one door, or door_none in the report")
    return out


CENTRED = ("frame", "surround", "sill", "hood", "keystone", "apron", "fanlight")


depth = fac.depth


def trim_errors(b, style, others=()):
    """The facade level against the shell, the kit and the style: every element in its place, read from the stored numbers and the kit, not from
    fac.make (only the ids are compared with a rebuild). Checks: ids and parents; every window has its frame and sashes, every door its leaves;
    hoods, sills, surrounds, aprons, keystones and frames centred on their opening; no piece leaves its wall or cuts into an opening it does not
    belong to (the frame, sashes, leaves and fanlight lie inside their own hole); bands lie on a facade wall (never a party wall), join the band of
    the same module that starts where they end (both ways) and leave a gap exactly where a hole or a piece crosses them; a top band ends at the wall
    top and fits the style's corniceZoneM; no module projects past the kit's legal limit unless it states overLimit; the colours are the palette's
    pick; no piece and no band stretch stands in a volume of another building (`others`, facade.others_of: the volumes of the other buildings of the
    file near this one) and a band has a gap exactly where such a volume is closer to its wall than the band projects, with no link round an end that a
    gap reaches. Cannot see: the geometry (the hython checks build it, and measure the neighbour test again with their own point test) and whether
    a hood looks right on its window."""
    fs = [e for e in b["elements"] if e["kind"] == "facade"]
    if "facade" not in b.get("levels", []):
        return ["facade elements but no facade level"] if fs else []
    if "facade" not in style:
        return ["a facade level but the style has no facade block"]
    out, by = [], {e["id"]: e for e in b["elements"]}
    K, limits = fac.kit(style["facade"]["kit"])["modules"], fac.kit(style["facade"]["kit"])["limits"]
    try:
        want, _ = fac.make([e for e in b["elements"] if e["kind"] != "facade"], style, b["lot"], b["seed"], others, b.get("set", {}).get("modules"))
    except (KeyError, AttributeError, TypeError, ValueError, IndexError) as x:  # broken structure or shell data is reported by their own checks
        return ["the facade cannot be checked on this shell (%s: %s)" % (type(x).__name__, x)]
    if sorted((e["id"], e["module"]) for e in fs) != sorted((e["id"], e["module"]) for e in want):
        out.append("the facade elements are not the ones the style's rules give (%d stored, %d wanted)" % (len(fs), len(want)))
    if b.get("colours") != fac.colours(style, b["lot"], b["seed"], b.get("set", {}).get("colours")):
        out.append("the colours are not the palette's pick for this lot and seed")
    holes = {}
    for o in (e for e in b["elements"] if e["kind"] == "opening"):
        holes.setdefault(o["parent"], []).append(o)
    for e in fs:
        m = K.get(e["module"])
        w = by.get(e.get("wall"))
        if not m or m["pc_role"] != e["part"] or not w or w["kind"] != "wall":
            out.append("%s: no module %r of role %s in the kit, or no wall" % (e["id"], e["module"], e["part"]))
            continue
        if depth(m) > limits[m["limit"]] + 1e-9 if "limit" in m and "overLimit" not in m else False:
            out.append("%s: %s projects %.3f m, over the limit %s without a reason" % (e["id"], e["module"], depth(m), m["limit"]))
        if e["part"] == "band":
            out += band_errors(e, w, by, holes, fs, style, K, others)
            continue
        o = by.get(e["parent"])
        L = sum(math.dist(p, q) for p, q in zip(fac.path_of(w), fac.path_of(w)[1:]))
        u0, u1, z0, z1 = e["u"] - e["width"] / 2, e["u"] + e["width"] / 2, e["z0"], e["z0"] + e["height"]
        if e["width"] <= 0 or e["height"] <= 0 or u0 < -1e-6 or u1 > L + 1e-6:
            out.append("%s: not on its wall (u %.3f to %.3f of %.3f m)" % (e["id"], u0, u1, L))
        if e["part"] not in fac.INSIDE and fac.stands_in(*w["line"], u0, u1, depth(m), others, z0, z1):
            out.append("%s: stands in a volume of another building" % e["id"])
        if e["part"] == "console":
            if e["parent"] != w["id"]:
                out.append("%s: a console belongs to its wall" % e["id"])
            continue
        if not o or o["kind"] != "opening" or o["parent"] != w["id"] or not e["id"].startswith(o["id"] + "/"):
            out.append("%s: not a part of an opening of its wall" % e["id"])
            continue
        c = (o["u0"] + o["u1"]) / 2
        if e["part"] in CENTRED and abs(e["u"] - c) > 1e-6:
            out.append("%s: not centred on its opening (%.4f m off)" % (e["id"], e["u"] - c))
        inside = o["u0"] - 1e-6 <= u0 and u1 <= o["u1"] + 1e-6 and o["z0"] - 1e-6 <= z0 and z1 <= o["z0"] + o["height"] + 1e-6
        if (e["part"] in fac.INSIDE) != inside:
            out.append("%s: %s its hole" % (e["id"], "not inside" if e["part"] in fac.INSIDE else "inside"))
        for h in holes.get(w["id"], []):
            if h is not o and fac.overlap(u0, u1, h["u0"], h["u1"]) and fac.overlap(z0, z1, h["z0"], h["z0"] + h["height"]):
                out.append("%s: cuts into the opening %s" % (e["id"], h["id"]))
    col = {}  # (volume, wall index) -> pieces of every storey in that wall column, which share the outer face line
    for e in fs:
        if e["part"] not in ("band", "console") and e["part"] not in fac.INSIDE and e.get("wall") in by:
            col.setdefault((e["wall"].split("/s")[0], fac.wall_index(e["wall"])), []).append(e)
    bz = {}
    for e in fs:
        if e["part"] == "band" and e.get("wall") in by:
            bz.setdefault((e["wall"].split("/s")[0], fac.wall_index(e["wall"])), []).append(e)
    for key, ps in col.items():  # the crown, the sill and the apron stop at a band (only a hole and its surround and frame cross one)
        for e in ps:
            for band in bz.get(key, []) if e["part"] in ("hood", "keystone", "bracket", "apron", "sill") else []:
                if fac.overlap(e["z0"], e["z0"] + e["height"], band["z0"], band["z0"] + band["height"]):
                    out.append("%s crosses the band %s" % (e["id"], band["id"]))
    for ps in col.values():  # pieces of two openings never overlap seen from the front (the crown below and the apron above stack)
        ps.sort(key=lambda e: e["u"] - e["width"] / 2)
        for i, e in enumerate(ps):
            for f in ps[i + 1:]:
                if f["u"] - f["width"] / 2 >= e["u"] + e["width"] / 2 - 1e-6:
                    break
                if f["parent"] != e["parent"] and fac.overlap(e["z0"], e["z0"] + e["height"], f["z0"], f["z0"] + f["height"]):
                    out.append("%s overlaps %s" % (e["id"], f["id"]))
    for o in (e for e in b["elements"] if e["kind"] == "opening"):
        got = {e["part"] for e in fs if e["parent"] == o["id"]}
        if not ({"frame", "sash"} <= got if o["type"] == "window" else "leaf" in got):
            out.append("%s: a %s needs %s" % (o["id"], o["type"], "its frame and sashes" if o["type"] == "window" else "its leaves"))
    return out


def band_errors(e, w, by, holes, fs, style, K, others=()):
    out = []
    s = by[w["parent"]]
    path = fac.path_of(w)
    if w["role"] != "outer" or w.get("party") or [tuple(p) for p in e["path"]] != path or e["parent"] != w["id"] or e["id"] != "%s/%s" % (w["id"], e["module"]):
        out.append("%s: not a band on the outer face of a facade wall" % e["id"])
        return out
    for key, end, other in (("next", -1, 0), ("prev", 0, -1)):
        nb = by.get(e[key]) if e[key] else None
        if e[key] and (not nb or nb.get(key == "next" and "prev" or "next") != e["id"] or nb["module"] != e["module"] or abs(nb["z0"] - e["z0"]) > 1e-6
                       or math.dist(nb["path"][other], path[end]) > 1e-6):
            out.append("%s: its %s band does not continue it" % (e["id"], key))
        cand = [f for f in fs if f["part"] == "band" and f is not e and f["module"] == e["module"] and abs(f["z0"] - e["z0"]) < 1e-6
                and math.dist(f["path"][other], path[end]) <= 1e-6]
        cand = [f for f in cand if (fac.joint_ok(path[-2], path[-1], f["path"][1]) if key == "next" else fac.joint_ok(f["path"][-2], path[0], path[1]))]
        stop = lambda f, side: bool(f["gaps"]) and (f["gaps"][0][0] <= 1e-9 if side == "prev" else f["gaps"][-1][1] >= sum(math.dist(*s) for s in zip(f["path"], f["path"][1:])) - 1e-9)  # a gap reaches this end
        if e[key] and stop(e, key):
            out.append("%s: linked to its %s band where a gap reaches the end of its path" % (e["id"], key))
        if cand and not e[key] and not stop(e, key) and not stop(cand[0], "next" if key == "prev" else "prev"):
            out.append("%s: open at a corner where %s continues it" % (e["id"], cand[0]["id"]))
    z0, z1 = e["z0"], e["z0"] + e["height"]
    if abs(e["height"] - K[e["module"]]["pc_size"][1]) > 1e-6:
        out.append("%s: not the height of its module" % e["id"])
    top = s["z0"] + s["height"]
    if z1 > top + 1e-6 or z0 < s["z0"] - 1e-6:
        out.append("%s: outside its storey" % e["id"])
    if abs(z1 - top) <= 1e-6 and style.get("corniceZoneM") and e["height"] > style["corniceZoneM"] + 1e-6:
        out.append("%s: the top band is higher than the cornice zone" % e["id"])
    cuts = [(h["u0"], h["u1"]) for h in holes.get(w["id"], []) if fac.overlap(h["z0"], h["z0"] + h["height"], z0, z1)]
    cuts += [(p["u"] - p["width"] / 2, p["u"] + p["width"] / 2) for p in fs if p.get("wall") == w["id"] and p["part"] not in ("band", "console")
             and fac.overlap(p["z0"], p["z0"] + p["height"], z0, z1)]
    cuts += fac.blocked(path, depth(K[e["module"]]), others, z0, z1)
    gaps = e["gaps"]
    if any(not any(g0 - 1e-6 <= a and c <= g1 + 1e-6 for g0, g1 in gaps) for a, c in cuts) or             any(not any(abs(g0 - a) < 1e-6 for a, _ in cuts) or not any(abs(g1 - c) < 1e-6 for _, c in cuts) for g0, g1 in gaps):
        out.append("%s: its gaps are not where holes and pieces cross it" % e["id"])
    return out


REST = 0.12  # m: a joist rests this far in its wall at least (HPT, Fachkunde Zimmerer: "Die Mindestauflagerlaenge muss beidseitig je 12 cm betragen")


def construction_errors(b):
    """The construction level (BV6): every element hangs under its wall, slab, opening or roof id; every joist and beam rests at both ends at least
    REST deep in a wall whose top is at or above its bottom and whose bottom is below it; each member and vault has mass = volume * density; the
    building's summary mass is the sum. Cannot see: the bricks (the asset lays them; tests/building/hython_construction.py measures them), the roof frame
    on the roof faces (also there)."""
    from . import construction as cons
    els = b["elements"]
    new = [e for e in els if e["kind"] in CONSTRUCTION]
    if bool(new) != ("construction" in b.get("levels", [])):
        return ["the levels list and the construction elements do not agree"]
    if not new:
        return []
    out, by = [], {e["id"]: e for e in els}
    walls = [e for e in els if e["kind"] == "wall"]
    for e in new:
        if not e["id"].startswith(e["parent"] + "/") or by.get(e["parent"], {}).get("kind") not in ("wall", "slab", "opening", "roof", "partition", "door"):
            out.append("%s: not under the id of a wall, slab, opening or roof" % e["id"])
        if e["kind"] == "member":
            vol = e["section"][0] * e["section"][1] * math.dist(e["a"], e["b"])
            if abs(e["mass"] - vol * e["density"]) > 1e-6 * max(1.0, e["mass"]):
                out.append("%s: mass %.3f kg is not volume * density %.3f" % (e["id"], e["mass"], vol * e["density"]))
        if e["kind"] == "vault":
            want = cons.arc_area(e["width"], e["rise"], e["shell"]) * math.dist(e["a"], e["b"]) * e["density"]
            if abs(e["mass"] - want) > 1e-6 * max(1.0, want):
                out.append("%s: mass %.3f kg is not volume * density %.3f" % (e["id"], e["mass"], want))
        if e["kind"] == "covering":
            want = sum(math.dist(q[:2], q[2:4]) * q[4] for q in e["strips"]) * e["thickness"] * e["density"]
            if abs(e["mass"] - want) > 1e-6 * max(1.0, want):
                out.append("%s: mass %.3f kg is not volume * density %.3f" % (e["id"], e["mass"], want))
        if e["kind"] == "member" and e["role"] in ("joist", "beam", "ceiling"):
            a, c = (e["a"][0], e["a"][2]), (e["b"][0], e["b"][2])
            L = math.dist(a, c)
            d = ((c[0] - a[0]) / L, (c[1] - a[1]) / L)
            n = (-d[1], d[0])
            bot = e["a"][1] - e["section"][1] / 2
            for end, sg in ((a, 1.0), (c, -1.0)):
                pts = [(end[0] + d[0] * sg * t + n[0] * x, end[1] + d[1] * sg * t + n[1] * x) for t in (1e-4, REST) for x in (-e["section"][0] / 2 + 1e-4, e["section"][0] / 2 - 1e-4)]
                if not any(w["z0"] < bot - 1e-6 and w["z0"] + w["height"] >= bot - 1e-6 and all(inside_poly(w["polygon"], p) for p in pts) for w in walls):
                    out.append("%s: the end at (%.2f, %.2f) does not rest %.2f m deep in a wall" % (e["id"], end[0], end[1], REST))
    if "construction" in b:
        tot = sum(e["estimate"]["mass"] for e in new if e["kind"] == "masonry") + sum(e["mass"] for e in new if "mass" in e)
        if abs(b["construction"]["mass_kg"] - tot) > 1e-6 * max(1.0, tot):
            out.append("the construction mass %.1f kg is not the sum of its elements %.1f kg" % (b["construction"]["mass_kg"], tot))
    return out


TOL = 1e-6


def flat_problems(new, era):
    """[(unit id or None, text)] of flats that are not flats (BV7 audit B1): a door between two flats; a flat has not exactly one door to a room of no flat (its
    entrance); a flat has no kitchen; its rooms are not joined by its own doors. interior.make reads the unit ids to fix a flat before the level is made."""
    out = []
    rooms = {e["id"]: e for e in new if e["kind"] == "room"}
    doors = [e for e in new if e["kind"] == "door" and all(x in rooms for x in e["rooms"])]
    for d in doors:
        ua, ub = (rooms[x]["unit"] for x in d["rooms"])
        if ua and ub and ua != ub:
            out.append((None, "%s: a door between the flats %s and %s" % (d["id"], ua, ub)))
    for u in (e for e in new if e["kind"] == "unit" and e["type"] == "flat"):
        mine = set(u["rooms"])
        ent = [d["id"] for d in doors if len(mine & set(d["rooms"])) == 1 and rooms[(set(d["rooms"]) - mine).pop()]["unit"] is None]
        if len(ent) != 1:
            out.append((u["id"], "%s: %d doors to public rooms, a flat has one entrance" % (u["id"], len(ent))))
        if not any(rooms[r]["type"] in (("kueche",) if era == "historical" else ("living_kitchen", "kueche")) for r in mine):
            out.append((u["id"], "%s: a flat of the %s era has no kitchen" % (u["id"], era)))
        seen, todo = set(sorted(mine)[:1]), sorted(mine)[:1]
        while todo:
            r = todo.pop()
            for d in doors:
                if r in d["rooms"] and all(x in mine for x in d["rooms"]):
                    for x in d["rooms"]:
                        if x not in seen:
                            seen.add(x)
                            todo.append(x)
        if seen != mine:
            out.append((u["id"], "%s: its rooms %s are not joined to the others by its own doors" % (u["id"], sorted(mine - seen))))
    return out


def flat_errors(new, era):
    """The texts of flat_problems. Cannot see: whether the plan is a good one."""
    return [t for _, t in flat_problems(new, era)]


def interior_errors(b):
    """The interior level (BV7). The rooms and partitions of each volume storey tile what the structure walls leave of its outline (the areas add up, nothing overlaps);
    every opening of the shell lies on a room and no partition cuts it; a room whose type needs a window has one; each door is in a wall, inside the stretch that its two
    rooms share, with its head under the joist pockets at the wall top; every room is reached from the stair hall (or the room of the shell door) through doors and open
    links; each stair has the riser and tread of the rules, treads inside the well, the well inside the hall, a hole in the slab above that equals the well, and head height
    over every tread under solid slab; with the construction level on no joist crosses a stair hole and every door has a hole in its masonry. Cannot see: whether a
    layout is a good plan, the look of doors and treads (the asset), the geometry the asset builds (tests/building/hython_interior.py)."""
    from . import interior as it
    from .geom import overlap as ovl
    els = b["elements"]
    new = [e for e in els if e["kind"] in INTERIOR]
    if bool(new) != ("interior" in b.get("levels", [])):
        return ["the levels list and the interior elements do not agree"]
    if not new:
        return ["a building without an interior elements has an interior summary"] if "interior" in b else []
    by = {e["id"]: e for e in els}
    style = data.styled(b["style"], b.get("override"))
    rules, _ = it.rules_of(style)
    out = []
    if not rules or b["interior"]["era"] not in rules:
        return ["the interior has an era that the rules of style %s do not have" % b["style"]]
    R, types = rules, rules["types"]
    frm = b["interior"]["era_from"]
    if frm == "style" and b["interior"]["era"] != style["interior"]["era"]:
        out.append("the era %s is not the era %s of the style" % (b["interior"]["era"], style["interior"]["era"]))
    if frm == "mix" and b["interior"]["era"] != (b.get("override", {}).get("interior") or {}).get("era"):
        out.append("the era %s is not the era of the mix override" % b["interior"]["era"])
    cnt = {}
    for e in new:
        cnt[e["kind"]] = cnt.get(e["kind"], 0) + 1
        if not e["id"].startswith(e["parent"] + "/"):
            out.append("%s: not under the id of its parent" % e["id"])
    if b["interior"]["counts"] != cnt:
        out.append("the interior counts %s are not the elements %s" % (b["interior"]["counts"], cnt))
    rooms = [e for e in new if e["kind"] == "room"]
    parts = [e for e in new if e["kind"] == "partition"]
    walls = [e for e in els if e["kind"] == "wall"]
    ops = [e for e in els if e["kind"] == "opening"]
    for r in rooms:
        s = by[r["parent"]]
        sl = by[s["id"] + "/slab"]
        if r["type"] not in types or r["floor"] != types[r["type"]]["floor"]:
            out.append("%s: type %s or its floor %s is not in the rules" % (r["id"], r["type"], r["floor"]))
        if abs(r["z0"] - (s["z0"] + sl["thickness"])) > TOL or abs(r["z0"] + r["height"] - (s["z0"] + s["height"])) > TOL:
            out.append("%s: the room is not between the floor and the ceiling of its storey" % r["id"])
        if types.get(r["type"], {}).get("window") == "need" and not r["window"]:
            out.append("%s: a %s needs a window and has none" % (r["id"], r["type"]))
    for s in (e for e in els if e["kind"] == "storey"):
        v = by[s["parent"]]
        mine = [r for r in rooms if r["parent"] == s["id"]] + [p for p in parts if p["parent"] == s["id"]]
        if not mine:
            continue
        P = [tuple(p) for p in v["polygon"]]
        ws = [w for w in walls if w["parent"] == s["id"]]
        tot = sum(abs(sarea([tuple(p) for p in e["polygon"]])) for e in mine + ws)
        if abs(tot - area(P)) > 1e-6 * area(P) + 1e-6:
            out.append("%s: the rooms, partitions and walls cover %.4f m2 of the %.4f m2 of the storey" % (s["id"], tot, area(P)))
        polys = [(e["id"], [tuple(p) for p in e["polygon"]]) for e in mine + ws]
        for i, (ia, a) in enumerate(polys):
            for ib, c in polys[i + 1:]:
                if ovl(a, c, 1e-6):
                    out.append("%s and %s overlap" % (ia, ib))
        for o in (o for o in ops if by[o["parent"]]["parent"] == s["id"]):
            w = by[o["parent"]]
            if w["role"] == "spine":
                continue
            q = it.inner_points(w, o)
            if not any(it.opens_into(q, [tuple(p) for p in r["polygon"]]) and o["id"] in r["window"] for r in mine if r["kind"] == "room"):
                out.append("%s: the opening is on no room (or the room does not list it)" % o["id"])
            foot = it.foot(w, o)  # the opening in the plane of its wall: a partition that ends on the wall under it cuts it, whatever its thickness
            for p in (p for p in parts if p["parent"] == s["id"]):
                if ovl(foot, [tuple(q) for q in p["polygon"]], 1e-6):
                    out.append("%s: the partition %s cuts this opening" % (o["id"], p["id"]))
            for m in (m for m in walls if m["role"] == "spine" and m["parent"] == s["id"]):  # a spine wall is the shell's: it may end on an opening, but the report must say so (fallback of audit M2)
                if ovl(foot, [tuple(q) for q in m["polygon"]], 1e-6) and not any(r["kind"] == "window_on_spine" and r.get("opening") == o["id"] for r in b["report"]):
                    out.append("%s: the spine wall %s ends on this opening and the report has no window_on_spine note" % (o["id"], m["id"]))
    wall = {e["id"]: e for e in walls + parts}
    per = {}
    D = R["door"]
    wide = {"flat": D.get("flatM", D["innerM"]), "inner": D["innerM"], "stable": D.get("stableM", 1.0), "gate": D.get("gateM", 1.6)}
    for d in (e for e in new if e["kind"] == "door"):
        w = wall.get(d["parent"])
        if not w:
            out.append("%s: not in a wall of the building or a partition" % d["id"])
            continue
        per.setdefault(w["id"], []).append(d)
        s = by[w["parent"]]
        fw = it.faces(w)
        if not fw:
            out.append("%s: the wall %s is no quad, it cannot hold a door" % (d["id"], w["id"]))
            continue
        sh, L = it.shift_of(w), fw[4]
        if d["u0"] < sh - TOL or d["u1"] > sh + L + TOL:
            out.append("%s: the door is not inside the wall" % d["id"])
        wd = d["u1"] - d["u0"]
        if d["leaf"] and abs(wd - wide[d["type"]]) > TOL:
            out.append("%s: width %.3f is not the width of door type %s in the rules" % (d["id"], wd, d["type"]))
        if not d["leaf"] and not (0.8 - TOL <= wd <= D.get("openM", 1.6) + TOL):
            out.append("%s: an open passage of %.3f m is outside 0.8 m to openM of the rules" % (d["id"], wd))
        sl = by[s["id"] + "/slab"]
        if abs(d["z0"] - (s["z0"] + sl["thickness"])) > TOL or abs(d["height"] - D["heightM"]) > TOL or d["z0"] + d["height"] > s["z0"] + s["height"] - 0.5 + TOL:
            out.append("%s: the door is not on the floor with the height of the rules and a head 0.5 m under the wall top (the joist pockets)" % d["id"])
        ra, rb = (by.get(x) for x in d["rooms"])
        if not ra or not rb or ra is rb:
            out.append("%s: it joins rooms that do not exist or one room twice" % d["id"])
            continue
        sa, sb = it.on_faces([{**ra, "poly": [tuple(p) for p in ra["polygon"]]}, {**rb, "poly": [tuple(p) for p in rb["polygon"]]}], fw)
        got = [(max(lo, lo2), min(hi, hi2)) for r1, lo, hi in sa for r2, lo2, hi2 in sb if {r1["id"], r2["id"]} == set(d["rooms"]) and min(hi, hi2) > max(lo, lo2)]
        jamb = D["jambM"] if d["leaf"] else 0.0  # a leaf door keeps jambM of masonry from the corner of a room (an open passage has no jamb)
        if not any(lo + sh + jamb - TOL <= d["u0"] and d["u1"] <= hi + sh - jamb + TOL for lo, hi in got):
            out.append("%s: the door is not inside the stretch of the wall that its two rooms share, %.2f m from each end (the jamb)" % (d["id"], jamb))
    if R.get("layout") == "zinshaus":
        out += flat_errors(new, b["interior"]["era"])
    for ds in per.values():
        ds.sort(key=lambda d: d["u0"])
        for x, y in zip(ds, ds[1:]):
            if y["u0"] < x["u1"] - TOL:
                out.append("%s and %s overlap" % (x["id"], y["id"]))
    levels = {}
    for r in rooms:
        levels.setdefault(round(r["z0"], 3), []).append(r)
    for z, rs in levels.items():
        have = {r["id"] for r in rs}
        joined = [tuple(d["rooms"]) for d in new if d["kind"] == "door" and d["rooms"][0] in have]
        roots = [r["id"] for r in rs if r["type"] in ("stairhall", "entry") or any(by[x]["type"] == "door" for x in r["window"])]
        if not roots:
            if not any(x["kind"] == "interior_no_stair" for x in b["report"]):
                out.append("level %.2f: no stair hall and no door of the shell, the rooms cannot be reached" % z)
            continue
        seen = it.reach(joined, it.open_links([{**r, "poly": [tuple(p) for p in r["polygon"]]} for r in rs]), roots)
        out += ["%s: no door or open link reaches this room from the stair hall or the entrance" % r["id"] for r in rs if r["id"] not in seen and abs(sarea([tuple(p) for p in r["polygon"]])) >= it.MIN_AREA]
    St = R.get("stair")
    for st in (e for e in new if e["kind"] == "stair" and e["type"] == "u"):
        s, nx = by[st["parent"]], by[st["to"]]
        fl = [e for e in new if e["kind"] == "flight" and e["parent"] == st["id"]]
        h = nx["z0"] - s["z0"]
        if abs(st["rise"] - h) > TOL or abs(st["risers"] * st["riser"] - h) > TOL:
            out.append("%s: the risers do not add up to the rise %.3f of the storey" % (st["id"], h))
        if st["riser"] > St["riserMaxM"] + TOL or st["tread"] < St["treadM"] - TOL:
            out.append("%s: riser %.4f or tread %.4f is outside the rules (riser at most %.2f, tread at least %.2f)" % (st["id"], st["riser"], st["tread"], St["riserMaxM"], St["treadM"]))
        if st["width"] < St["widthTopM"] - TOL or st["rail"] < St["railM"] - TOL:
            out.append("%s: the width %.2f or the rail %.2f is under the rules" % (st["id"], st["width"], st["rail"]))
        if sum(f["risers"] for f in fl) != st["risers"] or len(fl) != 2:
            out.append("%s: the flights do not have %d risers together" % (st["id"], st["risers"]))
        well = [tuple(p) for p in st["well"]]
        hall = next((r for r in rooms if r["parent"] == s["id"] and r["type"] == "stairhall"), None)
        if not hall or not contains([tuple(p) for p in hall["polygon"]], well):
            out.append("%s: the well is not inside a stair hall" % st["id"])
        holes = [e for e in new if e["kind"] == "hole" and e["parent"] == nx["id"] + "/slab"]
        if len(holes) != 1 or holes[0]["stair"] != st["id"] or abs(sarea([tuple(p) for p in holes[0]["polygon"]]) - sarea(well)) > TOL or not contains([tuple(p) for p in holes[0]["polygon"]], well):
            out.append("%s: the slab above has no hole that equals the well" % st["id"])
        sl = by[nx["id"] + "/slab"]
        if holes and abs(sum(abs(sarea([tuple(p) for p in q])) for q in holes[0]["pieces"]) - (abs(sarea([tuple(p) for p in sl["polygon"]])) - abs(sarea(well)))) > TOL:
            out.append("%s: the pieces of the slab around the hole do not add up to the slab minus the well" % holes[0]["id"])
        la = next((e for e in new if e["kind"] == "landing" and e["parent"] == st["id"]), None)
        f1, f2 = sorted(fl, key=lambda f: f["z0"])[:2] if len(fl) == 2 else (None, None)
        if f1 and (not la or abs(la["z0"] - (f1["z0"] + f1["risers"] * f1["riser"])) > TOL or abs(f2["z0"] - la["z0"]) > TOL or abs(f2["z0"] + f2["risers"] * f2["riser"] - (st["z0"] + st["rise"])) > TOL):
            out.append("%s: the landing is not at the top of the first flight and the foot of the second, which ends at the rise of the stair" % st["id"])
        for f in fl:
            a, dr = f["a"], f["dir"]
            for k in range(1, f["risers"]):
                q = (a[0] + dr[0] * f["tread"] * (k - 0.5), a[1] + dr[1] * f["tread"] * (k - 0.5))
                top = f["z0"] + k * f["riser"]
                if not (inside_poly(well, q) or ring_dist(q, well) < TOL):
                    out.append("%s: tread %d is outside the well" % (f["id"], k))
                if inside_poly(sl["polygon"], q) and not any(inside_poly(hh["polygon"], q) for hh in holes) and nx["z0"] - top < St["headM"] - TOL:
                    out.append("%s: tread %d has %.2f m under the slab above, the rules say at least %.2f" % (f["id"], k, nx["z0"] - top, St["headM"]))
    if "construction" in b.get("levels", []):
        for hh in (e for e in new if e["kind"] == "hole"):
            hp = [tuple(p) for p in hh["polygon"]]
            for j in (e for e in els if e["kind"] == "member" and e["parent"] == hh["parent"] and e["role"] in ("joist", "beam")):
                a, c = (j["a"][0], j["a"][2]), (j["b"][0], j["b"][2])
                if any(seg_seg(a, c, p, q) < j["section"][0] / 2 - TOL for p, q in edges(hp)) or inside_poly(hp, a) or inside_poly(hp, c) or inside_poly(hp, ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)):
                    out.append("%s: crosses the stair hole %s" % (j["id"], hh["id"]))
        for hh in (e for e in new if e["kind"] == "hole"):
            for v in (e for e in els if e["kind"] == "vault" and e["parent"] == hh["parent"]):
                a_, c_ = (v["a"][0], v["a"][2]), (v["b"][0], v["b"][2])
                L_ = math.dist(a_, c_)
                d_ = ((c_[0] - a_[0]) / L_, (c_[1] - a_[1]) / L_)
                n_ = (-d_[1], d_[0])
                box = [(p[0] + n_[0] * s_ * v["width"] / 2, p[1] + n_[1] * s_ * v["width"] / 2) for p, s_ in ((a_, -1), (c_, -1), (c_, 1), (a_, 1))]
                if overlap_area(box, [tuple(p) for p in hh["polygon"]]) > TOL:
                    out.append("%s: a vault lies over the stair hole %s" % (v["id"], hh["id"]))
        mas = {e["parent"]: e for e in els if e["kind"] == "masonry"}
        for d in (e for e in new if e["kind"] == "door"):
            if d["parent"] not in mas or d["parent"] not in {e["id"] for e in walls}:
                continue
            if not any(h[0] <= d["u0"] + TOL and h[1] >= d["u1"] - TOL and h[2] <= d["z0"] + TOL and h[3] >= d["z0"] + d["height"] - TOL for h in mas[d["parent"]]["holes"]):
                out.append("%s: the masonry of %s has no hole for it" % (d["id"], d["parent"]))
    return out


def inside_poly(poly, p):
    from .geom import inside
    return inside([tuple(q) for q in poly], p)
