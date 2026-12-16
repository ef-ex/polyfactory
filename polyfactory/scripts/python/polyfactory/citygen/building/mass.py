"""Mass: the volumes of a building from the style's volume layout over the footprint, each with storeys.

rails "bar": the footprint is cut across its long axis at the fractions `cutsAt`, one volume per entry, the first nearest the street.
rails "ring": a footprint without shape parts (not a drawn one) gets a courtyard and wings of the tract depth (volumeTopology.courtyardDepthM).
  When the ring folds, a style with ringFallback "tracts" is built as a front tract with one side wing and a courtyard beside it (report
  courtyard_l), or as the front tract alone (report front_only). The full lot is the last fallback (courtyard_none).
  A footprint with shape parts (mode fit) uses the parts as the wings.
any other rails: one volume.
"""
import math

from . import data
from .footprint import front_frame
from .geom import area, cut, dist, edges, convex, feasible, feret, inset, offset_raw, point_seg, sarea, simple, split_loops, tidy
from .structure import union

COURT_HALF = 3.0  # a courtyard must still exist after it is moved inward by this much, so it is at least 6 m wide
MIN_EDGE = 1.0  # a wing with an edge shorter than this (a jog where two cuts nearly meet) is no wing: its walls cannot meet
WING_ROLE = {"front": "front", "rear": "rear", "alley": "rear", "side": "side", "side_street": "side"}


def edge_roles(poly, lot):
    """The lot role of each edge of a footprint ring: the role of the nearest lot edge that runs about parallel to it."""
    ed = edges(lot["polygon"])
    out = []
    for a, b in edges(poly):
        m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        d = dist(a, b)
        par = [i for i, (c, e) in enumerate(ed) if abs((b[0] - a[0]) * (e[1] - c[1]) - (b[1] - a[1]) * (e[0] - c[0])) <= 0.2 * d * dist(c, e)] or range(len(ed))
        out.append(lot["roles"][min(par, key=lambda i: point_seg(m, *ed[i]))])
    return out


def courtyard(outer, lot, depth, min_m2):
    """(hole, wings, why): the ring of wings of the given depth inside `outer`. The wings are the quads between a corner of
    the outer ring and the matching corner of the courtyard, so they tile the ring exactly. Without courtyard: (None, None, reason)."""
    ds = [depth] * len(outer)
    hole = offset_raw(outer, ds)
    if len(split_loops(hole)) != 1 or len(hole) != len(outer) or sarea(hole) <= 0 or not simple(hole) or not feasible(outer, ds, hole):
        return None, None, "the ring of wings folds at a corner"
    if area(hole) < min_m2:
        return None, None, "courtyard of %.0f m2 is smaller than %g m2" % (area(hole), min_m2)
    if not inset(hole, [COURT_HALF] * len(hole)):
        return None, None, "courtyard is narrower than %g m" % (2 * COURT_HALF)
    roles = edge_roles(outer, lot)
    n = len(outer)
    wings = [(WING_ROLE[roles[i]], [outer[i], outer[(i + 1) % n], hole[(i + 1) % n], hole[i]]) for i in range(n)]
    return hole[::-1], [{"role": r, "polygon": p} for r, p in wings], None


def court_ok(poly, min_m2):
    """None if the open ground `poly` can be a courtyard (it keeps COURT_HALF from every edge, so it is 2 * COURT_HALF wide, and has min_m2 of area), else why not."""
    if area(poly) < min_m2:
        return "an open court of %.0f m2 is smaller than %g m2" % (area(poly), min_m2)
    if not inset(poly, [COURT_HALF] * len(poly)):
        return "an open court would be narrower than %g m" % (2 * COURT_HALF)


def one(loops):
    """The only loop of a cut, tidied, or None."""
    return tidy(loops[0]) if len(loops) == 1 else None


def tracts(outer, lot, depth, wing_min, min_m2, draw):
    """(footprint ring, parts, entry): the lot as a front tract, one side wing next to it and an open courtyard beside the wing.
    The tract is the strip of the given depth along the front: a cut parallel to one front edge, or, for a front of several edges, the lot moved inward by
    `depth` at the front edges and not at the others, so a curved front gives a curved tract. The wing is the strip along a side edge next to the front, behind the tract: as deep as the tract, or less
    when the courtyard would get narrower than 2 * COURT_HALF, but not under wing_min, and it is one convex piece (a jog shorter than MIN_EDGE, or a lot
    that is not convex, gives no wing). If no wing fits, the front tract alone (front_only). If the ground behind the tract is no
    courtyard either: (None, None, why). draw in [0, 1) picks the side when both are as good (a side edge on a street is better)."""
    roles = edge_roles(outer, lot)
    ed, n = edges(outer), len(outer)
    fronts = [i for i in range(n) if roles[i] == "front"]
    if not fronts:
        return None, None, "the lot has no front edge"
    line = lambda c, e, d: ((c[0] - e[1] * d, c[1] + e[0] * d), (c[0] - e[1] * d + e[0], c[1] + e[0] * d + e[1]))  # the line along e, moved d to the left of e
    if len(fronts) == 1:  # one straight front: a cut parallel to it (this also works on a lot with sharp corners, where an offset folds)
        a, b = ed[fronts[0]]
        rear, front = (one(x) for x in cut(outer, *line(a, ((b[0] - a[0]) / dist(a, b), (b[1] - a[1]) / dist(a, b)), depth)))
    else:  # a front of several edges (a curve): the lot moved inward at the front edges only, and the tract is the strip between
        ds = [depth if r == "front" else 0.0 for r in roles]
        hole = offset_raw(outer, ds)
        if len(hole) != n or len(split_loops(hole)) != 1 or sarea(hole) <= 0 or not simple(hole) or not feasible(outer, ds, hole):
            return None, None, "the strip of %g m along the front folds at a corner" % depth
        loops, holes = union([[outer[i], outer[(i + 1) % n], hole[(i + 1) % n], hole[i]] for i in fronts])
        front, rear = (tidy(loops[0]) if len(loops) == 1 and not holes else None), tidy(hole)
    if front is None or rear is None or abs(area(front) + area(rear) - area(outer)) > 1e-6 * area(outer):
        return None, None, "the lot is not deeper than the tract (%g m) or the front tract is not one piece" % depth
    why = court_ok(rear, min_m2)
    parts = [{"role": "front", "polygon": front}]
    opts = []
    for j in (j for j in range(n) if roles[j] != "front" and ((j + 1) % n in fronts or (j - 1) % n in fronts)):
        c, d = ed[j]
        e = ((d[0] - c[0]) / dist(c, d), (d[1] - c[1]) / dist(c, d))
        w = depth
        while w >= wing_min - 1e-9:  # the widest wing that leaves a courtyard
            court, wing = cut(rear, *line(c, e, w))
            court, wing = one(court), one(wing)
            if court and wing and convex(wing) and min(dist(*e) for e in edges(wing)) >= MIN_EDGE and not court_ok(court, min_m2):
                opts.append((roles[j] not in ("front", "side_street"), draw if (j - 1) % n in fronts else 1 - draw, j, w, wing))
                break
            w -= 0.5
    if opts:
        _, _, j, w, wing = min(opts, key=lambda o: o[:2])
        ps = parts + [{"role": "side", "polygon": wing}]
        loops, holes = union([p["polygon"] for p in ps])
        if len(loops) == 1 and not holes:
            return tidy(loops[0]), ps, {"kind": "courtyard_l", "tractM": depth, "wingM": w, "wingEdge": j}
    if why:
        return None, None, "no courtyard behind the front tract: " + why
    return front, parts, {"kind": "front_only", "tractM": depth}


def bar_cut(outer, lot, fractions):
    """Pieces of `outer` cut across its longest edge at the fractions of its extent: one list of polygons per volume, nearest the front first."""
    a, b = max(edges(outer), key=lambda e: dist(*e))
    ax = ((b[0] - a[0]) / dist(a, b), (b[1] - a[1]) / dist(a, b))
    o, u, _, d = front_frame(lot)
    fm = (o[0] + u[0] * d / 2, o[1] + u[1] * d / 2)
    s = lambda p: p[0] * ax[0] + p[1] * ax[1]
    if s(fm) > sum(s(p) for p in outer) / len(outer):
        ax = (-ax[0], -ax[1])
    lo, hi = min(s(p) for p in outer), max(s(p) for p in outer)
    out, rest = [], [outer]
    for f in fractions:
        pt = (ax[0] * (lo + f * (hi - lo)), ax[1] * (lo + f * (hi - lo)))
        q = (pt[0] - ax[1], pt[1] + ax[0])  # the line runs across the axis; its left side is the lower end
        pair = [cut(p, pt, q) for p in rest]
        out.append([x for l, _ in pair for x in l])
        rest = [x for _, r in pair for x in r]
    return out + [rest]


def volumes(style, system, fp, lot, key, height=None):
    """(volumes, report). A volume is {role, part, polygon, z0, storeys, heights}. fp["holes"] gets the courtyard of a ring. height(k, n): the height set by an
    edit for storey n of volume k (k counts from 1 in the order of the result), or None."""
    vt = style["volumeTopology"]
    ents, report = vt["volumes"], []
    parts = fp.get("parts")
    if parts is None or vt["rails"] == "bar" and len(parts) == 1:
        if vt["rails"] == "bar":
            pieces = bar_cut(fp["outer"], lot, vt["cutsAt"])
            if len(pieces) != len(ents):
                raise ValueError("style %s: cutsAt has %d cuts for %d volumes" % (style["styleId"], len(vt["cutsAt"]), len(ents)))
            return _stack(style, system, [(e, "main", p) for e, ps in zip(ents, pieces) for p in ps], key, height), report
        parts = [{"role": "main", "polygon": fp["outer"]}]
        if vt["rails"] == "ring" and not fp.get("given"):  # a drawn footprint is used as drawn: no courtyard is asked for
            hole, wings, why = courtyard(fp["outer"], lot, vt["courtyardDepthM"], vt.get("minCourtyardM2", 0))
            if hole:
                fp["holes"], parts = [hole], wings
            else:
                ring, tparts, entry = tracts(fp["outer"], lot, vt["courtyardDepthM"], vt["wingMinM"], vt.get("minCourtyardM2", 0), data.draw(*key, "wing")) if vt.get("ringFallback") == "tracts" else (None, None, None)
                if ring:
                    fp["outer"], parts = ring, tparts
                    report.append({**entry, "why": why})
                else:
                    report.append({"kind": "courtyard_none", "why": why + (": " + entry if entry else "")})
    by_part = lambda role: next((e for e in ents if e.get("partRole") == role), ents[0])
    return _stack(style, system, [(by_part(p["role"]), p["role"], p["polygon"], p.get("on")) for p in parts], key, height), report


def _stack(style, system, items, key, height=None):
    """Give each piece its storeys and heights. A piece that stands `on` a part starts at the top of the first volume of that part."""
    table = {e["n"]: e["hM"] for e in system.get("storeyHeightsM", [])}
    out = []
    for it in items:
        ent, part, poly = it[:3]
        opts = ent.get("storeysOptions")
        n = int(data.pick(opts, data.draw(*key, "storeys", ent.get("capGroup", 0)))) if opts else ent["storeys"]
        base = ent.get("storeyHeightM", style["storeyHeightM"])
        hs = [(height and height(len(out) + 1, i)) or table.get(i, base) for i in range(1, n + 1)]
        on = it[3] if len(it) > 3 else None
        z0 = next((v["z0"] + sum(v["heights"]) for v in out if on and v["part"] == on), 0.0)
        out.append({"role": ent["role"], "part": part, "polygon": poly, "z0": z0, "storeys": n, "heights": hs})
    return out
