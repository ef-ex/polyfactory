"""The interior level (plan 0.3, BV7): rooms, inner walls, doors, stairs and floors of a building, made only on request (build --interior, edit op interior).

The level is a description, not geometry: the asset (pf_citygen_buildings, level interior) builds the boxes. Kinds (level "interior"), each under its storey:
  room       IfcSpace           <storey>/rm<k>  polygon, type, unit, floor finish, z0 (top of the floor), height (clear), window (ids of the openings that light it)
  unit       IfcZone            <storey>/u<k>   a flat or a house: its rooms
  partition  IfcWall            <storey>/p<k>   an inner wall: quad [a, b, b2, a2] with the face line ab, thickness, kind (flat wall, inner wall, divider)
  door       IfcDoor            <wall>/d<k>     a door in a partition or in a structure wall: u0, u1 along the wall line, z0, height, leaf (true: a box), the rooms it joins
  stair      IfcStair           <storey>/st1    the stair from this storey up to the next: type u (well, risers, treads) or ladder (outside, Streckhof)
  flight     IfcStairFlight     <stair>/f<k>    one flight: start, direction, width, risers, riser and tread sizes
  landing    IfcSlab            <stair>/l1      the half landing of a stair of type u
  hole       IfcOpeningElement  <slab>/h<k>     a stair hole in the slab above the stair (the construction level cuts its joists too)
  floor      IfcCovering        <room>/fl       the finish of a room (its polygon, a plate in the top of the slab)
The layout is made in the frame of each volume (x along the walls that carry the joists, y across them) from the rules in library/citygen/interior_rules for the era of the
building. The rooms and partitions tile the free area of each volume storey, the outline inside its outer and cross walls and beside its spine wall: nothing is left over.
"""
import math

from . import data
from .geom import clip_half, contains, convex, dist, edges, inside, overlap, point_seg, ring_dist, sarea, tidy
from .structure import dot, unit

MARGIN = 0.1  # m: a partition keeps this far from an opening of an outer wall, so that the reveal of a window is not cut. UNSOURCED
MIN_AREA = 0.5  # m2: a room smaller than this is a wedge between a slanted wall and the grid: it needs no door (the check does not ask for one)
STEP = 0.05  # m: the search step when a partition moves off a window
TOL = 1e-5
BYTES = 900  # bytes per piece in Houdini: UNSOURCED first guess, replaced by the measure in BV7 REPORT.md
NEED = "need"
RANK = ["kueche", "hall", "living_kitchen", "zimmer", "living", "bedroom", "kabinett", "entry", "bath", "wc", "store"]  # which type a merged room keeps
SMALL_PUBLIC = ("wc", "bassena")  # public cells at the end of the corridor that a slanted wall can cut to a sliver
HALL_MIN = 0.7  # a stair hall that a slanted wall cuts to less than this share of its rectangle is too small for the stair: it is a corridor. UNSOURCED
SLIVER, SLIVER_M2 = 0.35, 0.8  # a cell that a slanted wall cuts to less than this share of its rectangle, or to less than this many m2, joins the cell beside it. UNSOURCED
MAX_TURN = 4  # rooms: the most that a corridor takes to turn a corner of the plot (link_corridors)
ENTRANCE_MIN = 1.7  # m: the room that holds the entrance door of a flat is at least this wide (door 1.0 m and a jamb of 0.1 m on each side, and a leaf that opens). UNSOURCED


def rules_of(style):
    """(rules, name) of the interior rules of a style, or (None, None) when the style has none."""
    k = style.get("interior")
    return (data.load("interior", k["rules"]), k["rules"]) if k else (None, None)


def era_of(b, build_era=None, edit_era=None):
    """(era, where it came from): the edit (edit:e3) over the build option over the mix override of the building over the style."""
    if edit_era:
        return edit_era[1], "edit:" + edit_era[0]
    if build_era:
        return build_era, "build"
    style = data.styled(b["style"], b.get("override"))
    return style["interior"]["era"], "mix" if "era" in (b.get("override", {}).get("interior") or {}) else "style"


class Fr:
    """The frame of a volume: x along the walls that carry the joists (along), y across them (span_dir). Right handed, so counter-clockwise stays so."""
    def __init__(s, span):
        s.c, s.a = (span[0], span[1]), (span[1], -span[0])

    def loc(s, p):
        return (p[0] * s.a[0] + p[1] * s.a[1], p[0] * s.c[0] + p[1] * s.c[1])

    def w(s, p):
        return (p[0] * s.a[0] + p[1] * s.c[0], p[0] * s.a[1] + p[1] * s.c[1])


def clip_rect(F, x0, x1, y0, y1):
    """The part of the convex polygon F inside the rectangle, or []."""
    r = F
    for p, q in edges([(x0, y0), (x1, y0), (x1, y1), (x0, y1)]):
        r = clip_half(r, p, q, 1) if len(r) >= 3 else []
    r = tidy(r) if len(r) >= 3 else []
    return r if len(r) >= 3 and sarea(r) > 1e-9 else []


def face_first(poly, along_x, x1, y0):
    """The polygon turned so that its first edge is the face line of a partition: along x the edge on y = y0 going +x, along y the edge on x = x1 going +y."""
    for i, (p, q) in enumerate(edges(poly)):
        if along_x and abs(p[1] - y0) < 1e-7 and abs(q[1] - y0) < 1e-7 and q[0] > p[0] or not along_x and abs(p[0] - x1) < 1e-7 and abs(q[0] - x1) < 1e-7 and q[1] > p[1]:
            return poly[i:] + poly[:i]
    return poly


def quad(w):
    """The polygon of a wall turned so that its first edge is a long face that runs along the wall line the same way: [a, b, ., .], or None."""
    P = [tuple(p) for p in w["polygon"]]
    if len(P) != 4:
        return None
    l0, l1 = w["line"]
    ld = unit(l0, l1)
    for i in range(4):
        a, b = P[i], P[(i + 1) % 4]
        if dist(a, b) > 0.5 * dist(l0, l1) and abs(unit(a, b)[0] * ld[1] - unit(a, b)[1] * ld[0]) < 1e-6 and dot(unit(a, b), ld) > 0:
            return P[i:] + P[:i]
    return None


def shift_of(w):
    """How far the first face of quad(w) starts along the wall line from line[0] (0 for a wall whose polygon starts on its line)."""
    q = quad(w)
    l0, l1 = w["line"]
    return dot(unit(l0, l1), (q[0][0] - l0[0], q[0][1] - l0[1])) if q else 0.0


def inner_points(w, o, k=9):
    """k points along an opening on the inner face of its wall (world), from u0 to u1."""
    l0, l1 = w["line"]
    u = unit(l0, l1)
    return [(l0[0] + u[0] * c - u[1] * w["thickness"], l0[1] + u[1] * c + u[0] * w["thickness"]) for c in (o["u0"] + (o["u1"] - o["u0"]) * i / (k - 1) for i in range(k))]


OPEN_MARGIN = 0.05  # m: a partition keeps this far from an opening of an outer wall (the layout keeps MARGIN). The check reads this value.


def foot(w, o):
    """The opening in the plane of its wall, from OPEN_MARGIN beside it and 0.3 m into the room: a partition or a spine wall that ends on the wall under it cuts it, whatever its thickness."""
    l0, l1 = w["line"]
    u = unit(l0, l1)
    n = (-u[1], u[0])
    return [(l0[0] + u[0] * s + n[0] * t, l0[1] + u[1] * s + n[1] * t) for s, t in ((o["u0"] - OPEN_MARGIN, 0.0), (o["u1"] + OPEN_MARGIN, 0.0), (o["u1"] + OPEN_MARGIN, w["thickness"] + 0.3), (o["u0"] - OPEN_MARGIN, w["thickness"] + 0.3))]


def inner_point(w, o):
    """The middle of an opening on the inner face of its wall (world)."""
    return inner_points(w, o, 3)[1]


def opens_into(pts, poly, tol=0.02):
    """True if an opening (its points on the inner face, any frame as the polygon) lies on the border of the room polygon for a stretch: at least 2 of its 9 points (0.2 m of a 1.3 m window).
    A window that sits half on a spine wall still opens into the room beside it."""
    return sum(ring_dist(p, poly) < tol for p in pts) >= 2


# ---------------------------------------------------------------- the free area

def free_area(P, walls, fr):
    """The outline of a volume storey inside its outer and cross walls (local, counter-clockwise), or None: a join, a wall that is no quad, a concave outline."""
    if not convex(P):
        return None
    F = [fr.loc(p) for p in P]
    for w in walls:
        if w["role"] == "spine":
            continue
        if "join" in w or len(w["polygon"]) != 4:
            return None
        poly = [fr.loc(p) for p in w["polygon"]]
        p, q = poly[2], poly[3]
        cen = (sum(x[0] for x in poly) / 4, sum(x[1] for x in poly) / 4)
        side = (q[0] - p[0]) * (cen[1] - p[1]) - (q[1] - p[1]) * (cen[0] - p[0])
        F = clip_half(F, p, q, -1 if side > 0 else 1) if len(F) >= 3 else []
        if len(F) < 3:
            return None
    return tidy(F)


def blockers(walls, ops, fr):
    """[(axis, lo, hi, at)]: the openings of the outer walls of a volume storey in its frame (axis x: a wall along x, the opening takes lo..hi of x at y = at), and the foot of the opening that the check tests (in the frame)."""
    out = []
    for w in walls:
        if w["role"] == "spine":
            continue
        l0, l1 = w["line"]
        u = unit(l0, l1)
        n = (-u[1], u[0])
        for o in ops.get(w["id"], []):
            pts = [fr.loc((l0[0] + u[0] * s + n[0] * t, l0[1] + u[1] * s + n[1] * t)) for s in (o["u0"], o["u1"]) for t in (0.0, w["thickness"])]
            ft = [fr.loc(p) for p in foot(w, o)]  # the check's picture of the opening in the frame
            if abs(u[0] * fr.c[0] + u[1] * fr.c[1]) < 0.5:
                out.append(("x", min(p[0] for p in pts), max(p[0] for p in pts), sum(p[1] for p in pts) / 4, ft))
            else:
                out.append(("y", min(p[1] for p in pts), max(p[1] for p in pts), sum(p[0] for p in pts) / 4, ft))
    return out


# ---------------------------------------------------------------- layout: rectangles

class Lay:
    """The rooms and partitions of one volume storey as rectangles (x0, x1, y0, y1) of its frame; the clip against the free area comes later."""
    def __init__(s, blk, F):
        s.blk, s.F, s.rooms, s.parts, s.report, s.stair, s.forced = blk, F, [], [], [], None, []  # forced: (room, room) pairs that get a flat door (merge_flats)

    def room(s, typ, r, unit_=None, **kw):
        s.rooms.append({"type": typ, "r": r, "unit": unit_, "idx": len(s.rooms), **kw})
        return len(s.rooms) - 1

    def part(s, kind, t, r, a=None, b=None):
        s.parts.append({"kind": kind, "t": t, "r": r, "a": a, "b": b, "idx": len(s.parts)})

    def clear(s, p, t, y0, y1, axis="y"):
        """True if a partition of thickness t with its middle at p, running along axis from y0 to y1 (a MARGIN wider than the check's OPEN_MARGIN), does not overlap the foot of an
        opening of an outer wall: the partition as the level will make it, clipped by the free area."""
        h = t / 2 + MARGIN - OPEN_MARGIN
        poly = clip_rect(s.F, p - h, p + h, y0, y1) if axis == "y" else clip_rect(s.F, y0, y1, p - h, p + h)
        return not poly or not any(overlap(poly, ft, 1e-6) for *_, ft in s.blk)

    def cut(s, pos, t, y0, y1, what, reach=0.8, axis="y", lim=(None, None)):
        """The position nearest pos where a partition of thickness t that runs along axis (from y0 to y1 of that axis) does not cut an opening of a wall that it meets
        (a wall along the other axis within a metre of y0..y1). If there is none the partition stays at pos and the report says so. lim: the least and the greatest place."""
        ok = lambda p: s.clear(p, t, y0, y1, axis)
        for k in range(int(2 * reach / STEP) + 1):
            for p in sorted({pos + k * STEP, pos - k * STEP}, key=lambda v: (abs(v - pos), v)):
                if abs(p - pos) <= reach and (lim[0] is None or p >= lim[0] - 1e-9) and (lim[1] is None or p <= lim[1] + 1e-9) and ok(p):
                    return p
        s.report.append({"kind": "interior_wall_blocked", "why": "no place for %s within %.1f m of %.2f that keeps off the windows" % (what, reach, pos)})
        return pos

    def merge(s, i, j):
        """Room j joins room i, the partitions between them go (their area goes to room i)."""
        r = list(s.rooms[i]["r"])
        for q in [s.rooms[j]["r"]] + [p["r"] for p in s.parts if {p["a"], p["b"]} == {i, j}]:
            r = [min(r[0], q[0]), max(r[1], q[1]), min(r[2], q[2]), max(r[3], q[3])]
        s.rooms[i]["r"] = tuple(r)
        s.parts = [p for p in s.parts if {p["a"], p["b"]} != {i, j}]
        for p in s.parts:
            p["a"], p["b"] = (i if p["a"] == j else p["a"]), (i if p["b"] == j else p["b"])
        s.rooms[j]["gone"] = True


def cells(spec, lo, hi, mirror=False):
    """[(type, x0, x1)] for the spec [[type, share or {"fixedM": m}]] over lo..hi: the fixed cells keep their length, the rest is shared."""
    spec = spec[::-1] if mirror else spec
    rest = max(0.0, hi - lo - sum(s["fixedM"] for _, s in spec if isinstance(s, dict)))
    tot = sum(s for _, s in spec if not isinstance(s, dict)) or 1.0
    out, x = [], lo
    for typ, s in spec:
        w = s["fixedM"] if isinstance(s, dict) else rest * s / tot
        out.append((typ, x, x + w))
        x += w
    return out


def row(lay, spec, lo, hi, y0, y1, P, mirror, unit_, pub=(), ent=()):
    """One row of rooms from lo to hi (x) between y0 and y1 with partitions of thickness P between them. Returns the room numbers. A cell of a type in pub belongs to no flat."""
    cs = cells(spec, lo, hi, mirror)
    cut = [lo]
    for k, c in enumerate(cs[1:]):  # a wall keeps half of each room beside it, and the windows of the wall that it meets, within 1.4 m of its place
        cut.append(lay.cut(c[1], P, y0, y1, "a wall between %s and %s" % (cs[k][0], c[0]), 1.4, "y", (cut[-1] + max(0.3 * (cs[k][2] - cs[k][1]), ENTRANCE_MIN if cs[k][0] in ent else 0.0), c[1] + min(0.7 * (c[2] - c[1]), (c[2] - c[1]) - ENTRANCE_MIN if c[0] in ent else 9.0))))
    cut.append(hi)
    ids = [lay.room(typ, (cut[k] + (P / 2 if k else 0.0), cut[k + 1] - (P / 2 if k + 1 < len(cs) else 0.0), y0, y1), None if typ in pub else unit_) for k, (typ, _, _) in enumerate(cs)]
    for k in range(1, len(ids)):
        lay.part("inner", P, (cut[k] - P / 2, cut[k] + P / 2, y0, y1), ids[k - 1], ids[k])
    return ids


class Skip(Exception):
    """The layout cannot be made for a volume: the building gets no interior and the report says why."""


def flat_sequence(n, pats):
    """The flat patterns that fill exactly n window axes, the patterns in turn when that works and else the first sequence that adds up. When no sequence adds up (n is
    less than the least pattern, or one too few) the patterns that fit are used and the flats are a little wider."""
    def fill(n, k):
        if n == 0:
            return []
        for p in pats[k % len(pats):] + pats[:k % len(pats)]:
            if p["axes"] <= n:
                rest = fill(n - p["axes"], k + 1)
                if rest is not None:
                    return [p] + rest
        return None
    for m in (n, n - 1, n - 2):
        got = fill(m, 0) if m > 0 else None
        if got:
            return got
    return []


def flat_bounds(lay, lo, hi, R, E, allY, one_row):
    """[(pattern, x0, x1)]: the flats between lo and hi (wall centres at the ends); the walls between them keep off the windows of the walls that they meet."""
    ax = R["axisM"] * (2 if one_row else 1)
    seq = flat_sequence(max(1, round((hi - lo) / ax)), E["flats"])
    if not seq:
        raise Skip("no room for a flat in %.1f m" % (hi - lo))
    tot = sum(p["axes"] for p in seq)
    xs = [lo + (hi - lo) * sum(q["axes"] for q in seq[:k]) / tot for k in range(len(seq) + 1)]
    cut = [xs[0]]
    for k in range(1, len(xs) - 1):  # a wall keeps at least a third of the nominal width of the flat on each side
        cut.append(lay.cut(xs[k], R["wall"]["flatM"], allY[0], allY[1], "a wall between two flats", 1.4, "y", (cut[-1] + 0.3 * (xs[k] - xs[k - 1]), xs[k] + 0.7 * (xs[k + 1] - xs[k]))))
    xs = cut + [xs[-1]]
    return [(p, xs[k], xs[k + 1]) for k, p in enumerate(seq)]


def zinshaus(V, R, E, lay):
    """The layout of a Vienna house volume, after the plan of Bobek and Lichtenberger (OEAW figure 3.1/1, Bassena type): from the street wall the rooms (Zimmer,
    Kabinett), the Mittelmauer, the kitchens, one partition, the corridor (Gang) along the court wall. Each flat is a column of this section: its kitchen beside the
    corridor with the flat's only door, its rooms to the street behind the kitchen. The stair hall takes one end of the kitchen row and is open to the corridor; a shared wc and a
    Bassena are at the other end of the corridor. A wing has the same section: its corridor runs along the outer wall of its darker tract, the rooms lie in the other tract.
    A volume with one tract has a corridor strip and one row, the kitchen and the rooms of a flat side by side. The house door (ground storey) opens into an entry
    that crosses the rows to the corridor or the hall. The wall between two flats is FT thick, all other walls P."""
    P, FT, C = R["wall"]["partitionM"], R["wall"]["flatM"], R["corridor"]["widthM"]
    tr, pub = V["tr"], R.get("public", ())
    X0, X1 = min(t["box"][0] for t in tr), max(t["box"][1] for t in tr)
    allY = (min(t["box"][2] for t in tr), max(t["box"][3] for t in tr))
    ky = None  # the kitchen row (two tracts)
    if len(tr) == 2:
        (na, nb), (da, db) = V["win"], V["front"]
        lane = (0 if da > db else 1) if abs(da - db) > 1.0 else 0 if na < nb else 1
        L, M = tr[lane], tr[1 - lane]
        my, y0, y1 = (M["box"][2], M["box"][3]), L["box"][2], L["box"][3]
        high = lane == 0  # the Mittelmauer is on the high y side of the lane tract: the corridor is on its low side, along the outer wall
        if y1 - y0 < C + P + 2.4:  # too shallow for a kitchen row: the corridor takes the tract (the Mittelmauer is its wall), the kitchens stand in the row of rooms
            cy, py = (y0, y1), None
        else:
            at = (y0 + C + P / 2) if high else (y1 - C - P / 2)
            d = lay.cut(at, P, X0, X1, "the corridor wall", 0.4, "x") - at
            if high:
                cy, py, ky = (y0, y0 + C + d), (y0 + C + d, y0 + C + d + P), (y0 + C + d + P, y1)
            else:
                ky, py, cy = (y0, y1 - C + d - P), (y1 - C + d - P, y1 - C + d), (y1 - C + d, y1)
        corr_high, street = not high, (my[1] if high else my[0])
    else:
        y0, y1 = tr[0]["box"][2], tr[0]["box"][3]
        if y1 - y0 < C + P + 3.0:
            raise Skip("the tract is %.1f m deep: a corridor, a wall and a row of rooms of 3 m need %.1f m" % (y1 - y0, C + P + 3.0))
        low = V["win_y"][0] < V["win_y"][1] or V["win_y"][0] == V["win_y"][1] and not V["front_lo"]
        cy, py, my = ((y0, y0 + C), (y0 + C, y0 + C + P), (y0 + C + P, y1)) if low else ((y1 - C, y1), (y1 - C - P, y1 - C), (y0, y1 - C - P))
        corr_high, street = not low, (my[1] if low else my[0])
    ci = lay.room("corridor", (X0, X1, cy[0], cy[1]))
    allY = (min(my[0], ky[0]), max(my[1], ky[1])) if ky else my  # a wall between flats runs over the rows, not over the corridor
    hall = V["hall"] if ky else None
    lo_end = bool(hall) and hall["end"] == "lo"
    dx = V["door_x"] if V["door_x"] is not None and V["door_y"] is not None and abs(V["door_y"] - street) < 1.5 else None  # the house door is in the row of rooms
    least = min(p["axes"] for p in E["flats"]) * R["axisM"] * 0.8 * (1 if ky else 2) + FT / 2  # the least width of a flat
    f0, f1, xb, in_hall = X0, X1, None, False
    if hall:
        want = min(X0 + hall["len"], X1) if lo_end else max(X1 - hall["len"], X0)
        xb = lay.cut(want, FT, allY[0], allY[1], "the wall of the stair hall", 1.2)
        rest = X1 - xb if lo_end else xb - X0
        if rest < least:
            raise Skip("the stair hall of %.1f m leaves %.1f m of the %.1f m for a flat: the lot is too narrow" % (hall["len"], rest, X1 - X0))
        f0, f1 = (xb, X1) if lo_end else (X0, xb)
        in_hall = dx is not None and (dx < xb if lo_end else dx > xb)
    mid = [("flats", f0, f1)]
    if dx is not None and not in_hall:
        e0, e1 = (lay.cut(dx + k * E["entryM"] / 2, FT, allY[0], allY[1], "a wall of the entry", 1.0) for k in (-1, 1))
        e0, e1 = (f0 if e0 - f0 < least else e0), (f1 if f1 - e1 < least else e1)  # a piece too short for a flat joins the entry
        mid = ([("flats", f0, e0)] if e0 > f0 else []) + [("entry", e0, e1)] + ([("flats", e1, f1)] if e1 < f1 else [])
    segs = []  # (kind, x0, x1, pattern): the wall between two segments stands at their shared x
    for kind, a, b in mid:
        segs += [("flat", x0, x1, p) for p, x0, x1 in flat_bounds(lay, a, b, R, E, allY, ky is None)] if kind == "flats" else [("entry", a, b, None)]
    if hall:
        segs = [("hall", X0, xb, None)] + segs if lo_end else segs + [("hall", xb, X1, None)]
    nxt = (1 if lo_end else len(segs) - 2) if hall else None  # the segment beside the hall
    flats = [i for i, x in enumerate(segs) if x[0] == "flat"]
    if hall and not lo_end:
        flats.reverse()  # the flat numbers run away from the hall
    label = {i: "u%d" % (k + 1) for k, i in enumerate(flats)}
    far = 0 if V["far"] == "lo" else len(segs) - 1
    hy = (min(ky[0], py[0]), max(ky[1], py[1])) if ky else None
    rows = []  # per segment: its rooms in the rooms row (my) and in the kitchen row (ky)
    for i, (kind, lo, hi, pat) in enumerate(segs):
        a, b = lo + (FT / 2 if i else 0.0), hi - (FT / 2 if i < len(segs) - 1 else 0.0)
        if kind == "hall":
            hr = lay.room("stairhall", (a, b, hy[0], hy[1]))
            lay.stair = {"room": hr, "end": hall["end"], "x": (a, b), "y": hy, "corr_high": corr_high}
            above = ["entry", None] if in_hall or segs[nxt][0] != "flat" else E["above"]
            rows.append({"ky": [hr], "my": [lay.room(above[0], (a, b, my[0], my[1]), label[nxt] if above[1] else None)]})
        elif kind == "entry":
            rows.append({"my": [lay.room("entry", (a, b, my[0], my[1]))], "ky": [lay.room("entry", (a, b, ky[0], ky[1]))] if ky else []})
        elif ky:
            rear = [list(c) for c in pat["rear"]]
            fixed = sum(c[1]["fixedM"] for c in rear if isinstance(c[1], dict))
            if i == far and E["wcM"] and (b - a) - fixed - E["wcM"] - E["bassenaM"] >= 1.8:  # the shared wc and Bassena at the far end of the corridor
                end = [["wc", {"fixedM": E["wcM"]}], ["bassena", {"fixedM": E["bassenaM"]}]]
                rear = rear + end[::-1] if V["far"] == "hi" else end + rear
            rows.append({"my": row(lay, pat["front"], a, b, my[0], my[1], P, False, label[i], pub, R["entrance"]), "ky": row(lay, rear, a, b, ky[0], ky[1], P, False, label[i], pub, R["entrance"])})
        else:  # one row: the kitchen first (beside the corridor), then the rooms
            one = [[t, s] for t, s in pat["rear"] if t != "store"]
            one = [c for c in one if c[0] not in R["entrance"]] + [c for c in one if c[0] in R["entrance"]]  # the entrance (kitchen, hall) is the cell beside the rooms
            one = [[t, s if isinstance(s, dict) else {"fixedM": 2.0}] for t, s in one]  # in one row a cell of the kitchen row is a small fixed cell
            rows.append({"my": row(lay, one + [list(c) for c in pat["front"]], a, b, my[0], my[1], P, False, label[i], pub, R["entrance"]), "ky": []})
    for i in range(1, len(segs)):
        for key, yy in (("my", my), ("ky", hy if "hall" in (segs[i - 1][0], segs[i][0]) else ky)):
            if rows[i - 1][key] and rows[i][key]:
                lay.part("flat", FT, (segs[i][1] - FT / 2, segs[i][1] + FT / 2, yy[0], yy[1]), rows[i - 1][key][-1], rows[i][key][0])
    px = ((xb + FT / 2, X1) if lo_end else (X0, xb - FT / 2)) if hall else (X0, X1)
    if py:
        lay.part("inner" if ky else "divider", P, (px[0], px[1], py[0], py[1]), ci, None)


def row_layout(V, R, E, lay):
    """The layout of a Streckhof volume: one room, or for the dwelling the rooms in a row from the street gable (Haiden fig. 36). A volume with a spine wall has the row in
    each tract (the same cuts), and a door through the spine between the two rooms of a kind."""
    P = R["wall"]["partitionM"]
    if V["part"] != "dwelling":
        for k, T in enumerate(V["tr"]):
            lay.room(E["stable"] if V["part"] == "stable" else E["barn"], tuple(T["box"]))
        return
    X0, X1 = min(T["box"][0] for T in V["tr"]), max(T["box"][1] for T in V["tr"])
    sh, L, lo = E["shares"], X1 - X0, V["street_lo"]
    kw = max(E["kuecheMinM"], sh[1] * L)  # the kitchen is centred on the door of the dwelling
    dc = V["door_x"] if V["door_x"] is not None else (X0 + (sh[0] + sh[1] / 2) * L if lo else X1 - (sh[0] + sh[1] / 2) * L)
    y0, y1 = min(T["box"][2] for T in V["tr"]), max(T["box"][3] for T in V["tr"])
    k0 = min(max(dc - kw / 2, X0 + 2.4), X1 - 2.4 - kw)
    k0 = lay.cut(k0, P, y0, y1, "the front wall of the kitchen", 0.6)
    k1 = lay.cut(k0 + kw, P, y0, y1, "the rear wall of the kitchen", 0.6)
    spans = [(X0, k0 - P / 2), (k0 + P / 2, k1 - P / 2), (k1 + P / 2, X1)]
    names = E["row"] if lo else E["row"][::-1]
    door_tract = 0 if V["door_low"] else len(V["tr"]) - 1
    for ti, T in enumerate(V["tr"]):
        _, _, ty0, ty1 = T["box"]
        ids = []
        for nm, (a, b) in zip(names, spans):
            if nm == "hall" and ti == door_tract:  # today: the kitchen zone is a hall at the yard wall and a bath
                ys = (ty0, ty0 + E["hallM"]) if V["door_low"] else (ty1 - E["hallM"], ty1)
                rest = (ys[1] + P, ty1) if V["door_low"] else (ty0, ys[0] - P)
                h, q = lay.room("hall", (a, b, ys[0], ys[1]), "u1"), lay.room("bath", (a, b, rest[0], rest[1]), "u1")
                lay.part("inner", P, (a, b, ys[1], ys[1] + P) if V["door_low"] else (a, b, ys[0] - P, ys[0]), h, q)
                ids.append(h)
            else:
                ids.append(lay.room("store" if nm == "hall" else nm, (a, b, ty0, ty1), "u1", **({"feature": E["hearth"]} if nm == "kueche" and E["hearth"] else {})))
        for (i, j), pos in zip(((0, 1), (1, 2)), (k0, k1)):
            lay.part("inner", P, (pos - P / 2, pos + P / 2, ty0, ty1), ids[i], ids[j])


# ---------------------------------------------------------------- edits

def rect_union_ok(a, b, p):
    """True if the rectangles a, b and p (the wall between them) together are a rectangle."""
    u = (min(a[0], b[0], p[0]), max(a[1], b[1], p[1]), min(a[2], b[2], p[2]), max(a[3], b[3], p[3]))
    ar = lambda r: (r[1] - r[0]) * (r[3] - r[2])
    return abs(ar(u) - ar(a) - ar(b) - ar(p)) < 1e-6


def apply_edits(plan, bid, sid, lay, types, rules, report):
    """The edits of the list that change the layout of storey sid (plan.layout: (edit id, op, pattern, argument)): room_type (a set), delete_wall, move_wall, merge_flats.
    A wall that is gone takes its place in the ids with it: ids are the place in the layout, so the other ids stay. An edit that cannot be done is rejected with its reason."""
    from fnmatch import fnmatchcase
    pid = lambda p: "%s/p%d" % (sid, p["idx"] + 1)
    rid = lambda r: "%s/rm%d" % (sid, r["idx"] + 1)
    size = lambda r: [round(r["r"][1] - r["r"][0], 2), round(r["r"][3] - r["r"][2], 2)]

    def see(eid, tid, sig):
        """The ids are places in the layout (p3, rm1, u2): when the input changes they name other walls and rooms. The first build of an edit keeps the sizes and types of what it met
        (plan.sig_out, the edit entry takes them); a later build that meets other sizes or types says so (edit_retargeted)."""
        plan.sig_out.setdefault(eid, {})[tid] = sig
        old = plan.sig_in.get(eid)
        if old is not None and old.get(tid) != sig:
            plan.notes.append({"kind": "edit_retargeted", "edit": eid, "target": tid, "why": "the id %s names %s now, the edit was made with %s: check that it still edits what you meant" % (tid, sig, old.get(tid, "no such place")), "building": bid})
    for eid, pat, field, value in plan.mine(bid, ("room_type",)):
        for r in lay.rooms:
            if fnmatchcase(rid(r), pat) and not r.get("gone"):
                see(eid, rid(r), [r["type"], size(r)])
                if value not in types:
                    plan.reject(eid, bid, "room_type %r is not a room type of the rules: %s" % (value, ", ".join(sorted(types))))
                else:
                    r["type"] = value
                    plan.hit(eid, bid, rid(r))
    for eid, op, pat, arg in plan.layout:
        if op in ("delete_wall", "move_wall"):
            for p in list(lay.parts):
                if not fnmatchcase(pid(p), pat) or p not in lay.parts:
                    continue
                a, c = p["a"], p["b"]
                if a is None or c is None or lay.rooms[a].get("gone") or lay.rooms[c].get("gone"):
                    plan.reject(eid, bid, "%s does not stand between two rooms" % pid(p))
                    continue
                ra, rc = lay.rooms[a], lay.rooms[c]
                see(eid, pid(p), [[ra["type"], size(ra)], [rc["type"], size(rc)], size(p)])
                if op == "delete_wall":
                    if ra["unit"] != rc["unit"]:
                        plan.reject(eid, bid, "%s stands between two flats or a flat and a public room: merge_flats joins flats" % pid(p))
                        continue
                    if not rect_union_ok(ra["r"], rc["r"], p["r"]):
                        plan.reject(eid, bid, "the rooms beside %s would not make one rectangle" % pid(p))
                        continue
                    keep = min((ra["type"], rc["type"]), key=lambda t: RANK.index(t) if t in RANK else len(RANK))
                    lay.merge(a, c)
                    ra["type"] = keep  # the merged room is the more important of the two (a kitchen with its store stays a kitchen)
                else:
                    x0, x1, y0, y1 = p["r"]
                    ax = 0 if x1 - x0 < y1 - y0 else 2  # the wall is thin along x (axis 0) or along y (axis 2)
                    lo, hi = (ra, rc) if ra["r"][ax + 1] <= p["r"][ax] + 1e-6 else (rc, ra)
                    if abs(lo["r"][ax + 1] - p["r"][ax]) > 1e-6 or abs(hi["r"][ax] - p["r"][ax + 1]) > 1e-6:
                        plan.reject(eid, bid, "%s does not lie between two rooms in a row" % pid(p))
                        continue
                    nl, nh = lo["r"][ax + 1] + arg, hi["r"][ax] + arg
                    if nl - lo["r"][ax] < 1.0 or hi["r"][ax + 1] - nh < 1.0:
                        plan.reject(eid, bid, "a room beside %s would be narrower than 1 m" % pid(p))
                        continue
                    q0, q1 = p["r"][ax] + arg, p["r"][ax + 1] + arg
                    if not lay.clear((q0 + q1) / 2, q1 - q0, p["r"][2 - ax], p["r"][3 - ax], "y" if ax == 0 else "x"):
                        plan.reject(eid, bid, "%s would end on a window or a door of an outer wall at that place" % pid(p))
                        continue
                    ch = lambda r, k, v: tuple(v if i == k else x for i, x in enumerate(r))
                    lo["r"], hi["r"], p["r"] = ch(lo["r"], ax + 1, nl), ch(hi["r"], ax, nh), ch(ch(p["r"], ax, p["r"][ax] + arg), ax + 1, p["r"][ax + 1] + arg)
                plan.hit(eid, bid, pid(p))
        elif op == "merge_flats":
            ua, ub = "%s/u%s" % (sid, pat.rsplit("/u", 1)[1]) if fnmatchcase(pat, sid + "/u*") else None, arg
            if not ua or not fnmatchcase(arg, sid + "/u*"):
                continue
            la, lb = pat.rsplit("/", 1)[1], arg.rsplit("/", 1)[1]
            ra = [r for r in lay.rooms if r["unit"] == la and not r.get("gone")]
            rb = [r for r in lay.rooms if r["unit"] == lb and not r.get("gone")]
            walls = [p for p in lay.parts if p["kind"] == "flat" and p["a"] is not None and p["b"] is not None and {lay.rooms[p["a"]]["unit"], lay.rooms[p["b"]]["unit"]} == {la, lb}]
            if not ra or not rb or not walls:
                plan.reject(eid, bid, "the flats %s and %s share no flat wall" % (pat, arg))
                continue
            w = max(walls, key=lambda p: max(p["r"][1] - p["r"][0], p["r"][3] - p["r"][2]))
            see(eid, ua, [sorted([r["type"], size(r)] for r in ra), sorted([r["type"], size(r)] for r in rb)])
            lay.forced.append((w["a"], w["b"]))
            for r in rb:
                r["unit"] = la
            plan.hit(eid, bid, pat)


# ---------------------------------------------------------------- volume storeys

def prep(b, rules, front, notes):
    """([volume storey], report): for every storey of every volume its frame, free area, tracts and the facts that the layout rules read. The report says why a
    building gets no interior (a volume that the layout cannot handle)."""
    els = b["elements"]
    by = {e["id"]: e for e in els}
    ops = {}
    for o in (e for e in els if e["kind"] == "opening"):
        ops.setdefault(o["parent"], []).append(o)
    vols = [e for e in els if e["kind"] == "volume"]
    polys = {v["id"]: [tuple(p) for p in v["polygon"]] for v in vols}
    fd = lambda p: min((point_seg(p, *f) for f in front), default=0.0)
    style = data.styled(b["style"], b.get("override"))
    parts = {v["role"]: v.get("partRole") for v in style["volumeTopology"]["volumes"]}
    out = []
    for v in vols:
        for s in sorted((e for e in els if e["kind"] == "storey" and e["parent"] == v["id"]), key=lambda e: e["number"]):
            walls = [e for e in els if e["kind"] == "wall" and e["parent"] == s["id"]]
            slab = by[s["id"] + "/slab"]
            fr = Fr(slab["span_dir"])
            F = free_area(polys[v["id"]], walls, fr)
            sp = [w for w in walls if w["role"] == "spine"]
            if F is None or len(sp) > 1:
                why = ("the outline of the volume is not convex (an L or U shape: the layout works in a convex outline)" if not convex(polys[v["id"]]) else
                       "a wall of the volume is joined to another wall (a mitre)" if any("join" in w for w in walls if w["role"] != "spine") else
                       "a wall of the volume is no quad" if any(len(w["polygon"]) != 4 for w in walls if w["role"] != "spine") else
                       "the free area of the volume is empty" if F is None else "the storey has two spine walls")
                return [], [{"kind": "interior_skipped", "volume": v["id"], "why": "%s (storey %s)" % (why, s["id"])}]
            tr = [F]
            if sp:
                loc = [fr.loc(p) for p in sp[0]["polygon"]]
                ya, yb = min(p[1] for p in loc), max(p[1] for p in loc)
                lo, hi = clip_half(F, (0.0, ya), (1.0, ya), -1), clip_half(F, (0.0, yb), (1.0, yb), 1)
                tr = [tidy(t) for t in (lo, hi) if len(t) >= 3 and sarea(t) > 1e-6]
            T = [{"poly": t, "box": (min(p[0] for p in t), max(p[0] for p in t), min(p[1] for p in t), max(p[1] for p in t)), "win": 0} for t in tr]
            blk = blockers(walls, ops, fr)
            lit = []  # the openings of this storey with the point on the inner face
            for w in walls:
                for o in ops.get(w["id"], []) if w["role"] != "spine" else []:
                    q = inner_point(w, o)
                    pts = [fr.loc(x) for x in inner_points(w, o)]
                    if any(overlap(foot(w, o), [tuple(p) for p in m["polygon"]], 1e-6) for m in sp):
                        notes.append({"kind": "window_on_spine", "opening": o["id"], "why": "a spine wall ends on the inside of this window; the shell level put it there, it lights the rooms beside the wall"})
                    lit.append((o, pts))
                    for t in T:
                        t["win"] += opens_into(pts, t["poly"])
            for t in T:
                t["front"] = fd(fr.w(((t["box"][0] + t["box"][1]) / 2, (t["box"][2] + t["box"][3]) / 2)))
            x0, x1, y0, y1 = min(p[0] for p in F), max(p[0] for p in F), min(p[1] for p in F), max(p[1] for p in F)
            ym, xm = (y0 + y1) / 2, (x0 + x1) / 2
            others = [Q for k, Q in polys.items() if k != v["id"]]
            hit = lambda p: any(inside(Q, fr.w(p)) for Q in others)
            linked = {e for e, p in (("lo", (x0 - 0.5, ym)), ("hi", (x1 + 0.5, ym))) if hit(p)}
            lateral = {e for e, x in (("lo", x0 + 1.0), ("hi", x1 - 1.0)) if hit((x, y0 - 1.2)) or hit((x, y1 + 1.2))}
            door = next(((o, q) for o, q in lit if o["type"] == "door"), None)
            out.append({"storey": s, "volume": v, "slab": slab, "walls": walls, "ops": ops, "fr": fr, "F": F, "tr": T, "spine": sp, "blk": blk, "lit": lit,
                        "win": [t["win"] for t in T], "front": [t["front"] for t in T],
                        "win_y": (sum(a == "x" and at < ym for a, lo_, hi_, at, _ in blk), sum(a == "x" and at >= ym for a, lo_, hi_, at, _ in blk)),
                        "front_lo": fd(fr.w((xm, y0))) <= fd(fr.w((xm, y1))), "part": parts.get(v["role"]) or v["role"],
                        "street_lo": fd(fr.w((x0, ym))) <= fd(fr.w((x1, ym))), "door_x": door[1][4][0] if door else None, "door_y": door[1][4][1] if door else None, "door_low": door[1][4][1] < ym if door else True,
                        "far": "hi" if "lo" in linked and "hi" not in linked else "lo" if "hi" in linked and "lo" not in linked else "hi",
                        "hall_end": "lo" if "lo" in lateral or not lateral else "hi"})
    return out, []


def absorb_slivers(lay, vs, pub, report):
    """A cell that a slanted wall cuts to a sliver (under SLIVER of its rectangle, or under SLIVER_M2) joins the cell beside it in its row, the partition between them goes:
    no flat has a kitchen that no one can enter. The cell of its own flat is preferred, else the larger one. The corridor stays. A stair hall cut to less than HALL_MIN becomes a corridor (no stair there)."""
    for _ in range(len(lay.rooms)):
        for i, r in enumerate(lay.rooms):
            hall = r["type"] == "stairhall"
            if r.get("gone") or r["type"] in pub and not hall and r["type"] not in SMALL_PUBLIC:
                continue
            x0, x1, y0, y1 = r["r"]
            poly = clip_rect(vs["F"], x0, x1, y0, y1)
            a = abs(sarea(poly)) if poly else 0.0
            if hall and a >= HALL_MIN * (x1 - x0) * (y1 - y0) or not hall and a >= SLIVER * (x1 - x0) * (y1 - y0) and a >= SLIVER_M2:
                continue
            if hall:  # the hall is not a cell of a row (its rectangle is taller than the cells beside it): it is a wider corridor, and no stair is made
                r["type"], lay.stair = "corridor", None
                report.append({"kind": "room_absorbed", "room": i, "type": "stairhall", "why": "a slanted wall leaves %.2f m2 of this stair hall: too small for the stair, it is a corridor" % a})
                continue
            nb = [(p["b"] if p["a"] == i else p["a"]) for p in lay.parts if i in (p["a"], p["b"])]
            nb = [j for j in nb if j is not None and not lay.rooms[j].get("gone") and lay.rooms[j]["type"] not in ("corridor", "stairhall", "entry")]
            if not nb:
                continue
            j = max(nb, key=lambda j: (lay.rooms[j]["unit"] == r["unit"], (lay.rooms[j]["r"][1] - lay.rooms[j]["r"][0]) * (lay.rooms[j]["r"][3] - lay.rooms[j]["r"][2])))
            report.append({"kind": "room_absorbed", "room": i, "type": r["type"], "why": "a slanted wall leaves %.2f m2 of this %s: it joins the room beside it" % (a, r["type"])})
            lay.merge(j, i)
            break
        else:
            return


def fix_windows(lay, vs, types, report):
    """A room that needs a window and has none joins the room beside it that has one (the partition between them goes)."""
    def lit(r):
        poly = clip_rect(vs["F"], *r["r"])
        return poly, [o for o, q in vs["lit"] if poly and opens_into(q, poly)]
    for _ in range(8):
        for i, r in enumerate(lay.rooms):
            if r.get("gone") or types[r["type"]]["window"] != NEED or lit(r)[1]:
                continue
            nb = [(p["b"] if p["a"] == i else p["a"]) for p in lay.parts if i in (p["a"], p["b"]) and (p["b"] if p["a"] == i else p["a"]) is not None]
            nb = [j for j in nb if not lay.rooms[j].get("gone") and types[lay.rooms[j]["type"]]["window"] != "none" and lit(lay.rooms[j])[1] and lay.rooms[j]["unit"] == r["unit"]]
            if nb:
                lay.merge(nb[0], i)
                break
            if r["type"] != "store":  # no room of its flat to join: a cell without a window is a store (the layout is not a good plan here, and says so)
                lay.report.append({"kind": "room_demoted", "room": i, "type": r["type"], "why": "no window lights this %s and no room of its flat is beside it: it becomes a store" % r["type"]})
                r["type"] = "store"
        else:
            return


def emit(vs, lay, rules, rep):
    """The rooms (with polygon in the world) and partitions of one volume storey: dicts for the elements, in the order of the layout."""
    s, fr, F = vs["storey"], vs["fr"], vs["F"]
    sl = vs["slab"]["thickness"]
    rooms, parts = [], []
    for k, r in enumerate(x for x in lay.rooms if not x.get("gone")):
        poly = clip_rect(F, *r["r"])
        if not poly:
            continue
        r = {**r, "poly": [fr.w(p) for p in poly], "id": "%s/rm%d" % (s["id"], r["idx"] + 1)}  # the id is the place in the layout: it stays when a wall goes
        r["win"] = sorted(o["id"] for o, q in vs["lit"] if opens_into(q, poly))
        rooms.append(r)
    for p in lay.parts:
        x0, x1, y0, y1 = p["r"]
        poly = clip_rect(F, x0, x1, y0, y1)
        if poly:
            poly = face_first(poly, x1 - x0 >= y1 - y0, x1, y0)
            parts.append({**p, "poly": [fr.w(q) for q in poly], "id": "%s/p%d" % (s["id"], p["idx"] + 1)})
    return rooms, parts


# ---------------------------------------------------------------- doors

def faces(w):
    """(a, u, m, t, L) of a wall: the start of its first face, the unit direction, the normal into the wall, the thickness, the length of the face; or None."""
    q = quad(w)
    if not q:
        return None
    u = unit(q[0], q[1])
    m = (-u[1], u[0])
    return q[0], u, m, dot((q[3][0] - q[0][0], q[3][1] - q[0][1]), m), dist(q[0], q[1])


def on_faces(rooms, fw):
    """([(room, s0, s1)] on the first face, [...] on the second face) of a wall: the rooms whose edges lie on the face, with the stretch along the face."""
    a, u, m, t, L = fw
    out = ([], [])
    for r in rooms:
        for p, q in edges(r["poly"]):
            op, oq = dot((p[0] - a[0], p[1] - a[1]), m), dot((q[0] - a[0], q[1] - a[1]), m)
            if abs(op - oq) > TOL:
                continue
            k = 0 if abs(op) < TOL else 1 if abs(op - t) < TOL else None
            if k is None:
                continue
            sp, sq = dot((p[0] - a[0], p[1] - a[1]), u), dot((q[0] - a[0], q[1] - a[1]), u)
            lo, hi = max(min(sp, sq), 0.0), min(max(sp, sq), L)
            if hi - lo > 1e-6:
                out[k].append((r, lo, hi))
    return out


def open_links(rooms):
    """[(room, room, length)] of the room pairs that touch along an edge with no wall between them."""
    out = []
    for i, ra in enumerate(rooms):
        for rb in rooms[i + 1:]:
            best = 0.0
            for p, q in edges(ra["poly"]):
                d = unit(p, q)
                for r, s in edges(rb["poly"]):
                    if abs(d[0] * (s[1] - r[1]) - d[1] * (s[0] - r[0])) > TOL * dist(r, s) or dot(d, unit(r, s)) > -0.9999 or point_seg(r, p, q) > TOL and point_seg(s, p, q) > TOL and point_seg(p, r, s) > TOL:
                        continue
                    if abs(d[0] * (r[1] - p[1]) - d[1] * (r[0] - p[0])) > TOL:
                        continue
                    t = sorted((dot(d, (r[0] - p[0], r[1] - p[1])), dot(d, (s[0] - p[0], s[1] - p[1]))))
                    best = max(best, min(t[1], dist(p, q)) - max(t[0], 0.0))
            if best > 0.8:
                out.append((ra, rb, best))
    return out


def place_doors(rooms, walls, R, forced=None):
    """The doors of one level of the building. For each wall (structure or partition) every pair of rooms on its two faces that the door rules join gets one door in
    the middle of the stretch they share. Returns ([door], [(room id, room id)])."""
    kinds = {tuple(sorted(x[:2])): x[2] for x in R["doors"]}
    flats, entrance = R["layout"] == "zinshaus", set(R.get("entrance", ()))  # a flat has doors between its own rooms and one entrance from the corridor
    entered = set()
    D = R["door"]
    width = {"flat": D.get("flatM", D["innerM"]), "inner": D["innerM"], "open": D.get("openM", 1.6), "stable": D.get("stableM", 1.0), "gate": D.get("gateM", 1.6)}
    doors, joined, done = [], [], set()
    for w in sorted(walls, key=lambda e: e["id"]):
        fw = faces(w)
        if not fw or fw[3] < 0.05:
            continue
        sa, sb = on_faces(rooms, fw)
        for ra, a0, a1 in sa:
            for rb, b0, b1 in sb:
                kind = (forced or {}).get(frozenset((ra["id"], rb["id"]))) or kinds.get(tuple(sorted((ra["type"], rb["type"]))))
                if flats and not (forced or {}).get(frozenset((ra["id"], rb["id"]))):
                    ua, ub = ra.get("uid"), rb.get("uid")
                    if ua and ub and ua != ub or (ua or ub) and not (ua and ub):
                        room, other = (ra, rb) if ua else (rb, ra)
                        kind = "flat" if other["type"] == "corridor" and room["type"] in entrance and room["uid"] not in entered else None
                lo, hi = max(a0, b0), min(a1, b1)
                if not kind or (ra["id"], rb["id"]) in done or hi - lo < 0.5 or ra["vol"] != rb["vol"] and kind not in ("open", "stable", "gate"):
                    continue  # two volumes are joined by an open passage (the corridors, the hall) or by the stable and barn doors
                wd = width[kind] if kind != "open" else min(width["open"], hi - lo - 0.2)
                if wd < 0.8 or kind != "open" and hi - lo < wd + 2 * D["jambM"] - 1e-9:
                    continue
                done.add((ra["id"], rb["id"]))
                entered |= {x["uid"] for x in (ra, rb) if x.get("uid") and kind == "flat" and x["type"] in entrance and not (ra.get("uid") and rb.get("uid"))}  # a door between two rooms of one flat is no entrance
                c = (lo + hi) / 2 + shift_of(w)
                doors.append({"wall": w, "ra": ra, "rb": rb, "kind": kind, "u0": c - wd / 2, "u1": c + wd / 2, "leaf": kind != "open"})
                joined.append((ra["id"], rb["id"]))
    return doors, joined


def join_bad_flats(g, ds, era, rep, forced, R):
    """Fix one flat of a level that is no flat (check.flat_problems: no entrance, no kitchen, rooms that its doors do not join), the corners of a plot cut flats like this.
    Rooms of the flat that are apart get a door through a flat wall between two of its own rooms; else the flat joins the flat beside it (its rooms get that flat's unit)
    and a door goes through the wall between them (forced). A neighbour that is itself fine is preferred. Returns True if it changed something, so the doors must be made again.
    If no flat is beside it the building is skipped (Skip)."""
    from . import check
    rooms = g["rooms"]
    units = {}
    for r in rooms:
        if r["uid"]:
            units.setdefault(r["uid"], []).append(r["id"])
    new = [{"id": r["id"], "kind": "room", "unit": r["uid"], "type": r["type"]} for r in rooms]
    new += [{"id": "d%d" % k, "kind": "door", "rooms": [d["ra"]["id"], d["rb"]["id"]]} for k, d in enumerate(ds)]
    new += [{"id": u, "kind": "unit", "type": "flat", "rooms": ids} for u, ids in units.items()]
    probs = check.flat_problems(new, era)
    bad = sorted({u for u, _ in probs if u})
    if not bad:
        return False
    u = bad[0]
    comp = {}  # room id -> the number of its group of rooms joined by the doors of the flat
    for i, rid_ in enumerate(units[u]):
        comp.setdefault(rid_, i)
    for _ in units[u]:
        for d in ds:
            if d["ra"]["id"] in comp and d["rb"]["id"] in comp and d["ra"]["uid"] == d["rb"]["uid"] == u:
                comp[d["ra"]["id"]] = comp[d["rb"]["id"]] = min(comp[d["ra"]["id"]], comp[d["rb"]["id"]])
    only_apart = all("are not joined" in t for x, t in probs if x == u)
    if only_apart:  # a door through any wall between two rooms of the flat that are apart (the longest stretch first, rooms that no one may pass through last)
        best = None
        for w in g["walls"]:
            fw = faces(w)
            if not fw or fw[3] < 0.05:
                continue
            sa, sb = on_faces(rooms, fw)
            for ra, a0, a1 in sa:
                for rb, b0, b1 in sb:
                    ln = min(a1, b1) - max(a0, b0)
                    if ra["uid"] == rb["uid"] == u and comp[ra["id"]] != comp[rb["id"]] and ln >= 1.3 and frozenset((ra["id"], rb["id"])) not in forced:
                        key = (not any(x["type"] in R.get("noThrough", ()) for x in (ra, rb)), ln)
                        if not best or key > best[0]:
                            best = (key, ra["id"], rb["id"])
        if best:
            forced[frozenset(best[1:])] = "inner"
            return True
    adj = adjacent(rooms, g["walls"])
    by = {r["id"]: r for r in rooms}
    near = []  # (stretch, unit beside, room of u, room beside): every wall (a partition or a wall of the building) between a room of u and a room of another flat in its volume
    for ia in units[u]:
        for ib, ln in adj.get(ia, {}).items():
            if by[ib]["uid"] and by[ib]["uid"] != u and by[ib]["vol"] == by[ia]["vol"] and ln >= 1.3 and frozenset((ia, ib)) not in forced:
                near.append((ln, by[ib]["uid"], ia, ib))
    near.sort(key=lambda x: -x[0])
    if not near:  # nothing of a flat is left beside it (the corridor took the cells around it): its rooms are stores off the corridor
        for r in rooms:
            if r["uid"] == u:
                r["type"], r["uid"], r["unit"] = "store", None, None
        rep.append({"kind": "flat_dissolved", "unit": u, "why": "the flat %s has no entrance or no kitchen and no flat beside it to join: its rooms are public stores" % u})
        return True
    tot = {}
    for ln, v, _, _ in near:
        tot[v] = tot.get(v, 0.0) + ln
    v = max(tot, key=lambda k: (k not in bad, tot[k]))
    ln, _, ia, ib = next(x for x in near if x[1] == v)
    forced[frozenset((ia, ib))] = "flat"
    for r in rooms:
        if r["uid"] == u:
            r["uid"], r["unit"] = v, v.rsplit("/", 1)[1]
    rep.append({"kind": "flat_joined", "units": [u, v], "why": "the flat %s has no entrance, no kitchen or rooms that its doors do not join (the corner of the plot cuts it): it joins the flat %s" % (u, v)})
    return True


def adjacent(rooms, walls):
    """{room id: {room id: length}}: the length of the wall stretch that two rooms share, the rooms on the two faces of every wall (a quad)."""
    adj = {}
    for w in walls:
        fw = faces(w)
        if not fw or fw[3] < 0.05:
            continue
        sa, sb = on_faces(rooms, fw)
        for ra, a0, a1 in sa:
            for rb, b0, b1 in sb:
                ln = min(a1, b1) - max(a0, b0)
                if ln > 0 and ra["id"] != rb["id"]:
                    for x, y in ((ra, rb), (rb, ra)):
                        adj.setdefault(x["id"], {})[y["id"]] = max(ln, adj.get(x["id"], {}).get(y["id"], 0.0))
    return adj


def link_corridors(g, joined, links, roots, R, rep):
    """The corridors of two volumes do not always meet at the corner of a plot (the corridor of a wing runs on the side of its darker tract). A corridor that the stair hall or the
    entrance does not reach turns the corner: the shortest chain of at most MAX_TURN rooms that touch each other over 1.3 m, from this corridor to a reached one, becomes
    corridor (public, no flat). Returns True if it did."""
    rooms = g["rooms"]
    seen = reach(joined, links, roots)
    lost = [r for r in rooms if r["type"] == "corridor" and r["id"] not in seen and abs(sarea(r["poly"])) >= MIN_AREA]
    if not lost:
        return False
    adj = adjacent(rooms, g["walls"])
    by = {r["id"]: r for r in rooms}
    pub = set(R.get("public", ()))
    for A in lost:
        todo, prev = [A["id"]], {A["id"]: None}
        while todo:
            cur = todo.pop(0)
            chain, x = [], cur
            while prev[x]:
                chain.append(x)
                x = prev[x]
            if by[cur]["type"] == "corridor" and cur in seen:
                for rid_ in chain[1:]:
                    B = by[rid_]
                    rep.append({"kind": "corridor_corner", "room": rid_, "was": B["type"], "why": "the corridor %s meets no corridor at the corner: the %s %s becomes a corridor and joins them" % (A["id"], B["type"], rid_)})
                    B["type"], B["uid"], B["unit"] = "corridor", None, None
                return True
            if len(chain) > MAX_TURN + 1:
                continue
            for nid, ln in sorted(adj.get(cur, {}).items()):
                if nid not in prev and ln >= 1.3 and (by[nid]["type"] not in pub or by[nid]["type"] == "corridor" and nid in seen):
                    prev[nid] = cur
                    todo.append(nid)
    return False


def reach(joined, links, roots):
    """The set of room ids that the roots reach through doors and open links."""
    g = {}
    for a, b in joined + [(x["id"], y["id"]) for x, y, _ in links]:
        g.setdefault(a, set()).add(b)
        g.setdefault(b, set()).add(a)
    seen, todo = set(roots), list(roots)
    while todo:
        for n in g.get(todo.pop(), ()):
            if n not in seen:
                seen.add(n)
                todo.append(n)
    return seen


def fallback_doors(rooms, walls, joined, links, roots, R, report):
    """A room that no door reaches gets one door to a reached room on the other side of a wall (door_fallback in the report). Returns the new doors."""
    D, new = R["door"], []
    for _ in range(len(rooms)):
        seen = reach(joined, links, roots)
        lost = [r for r in rooms if r["id"] not in seen and abs(sarea(r["poly"])) >= MIN_AREA]  # a wedge under MIN_AREA between a slanted wall and the grid is no room: it needs no door
        got = None
        for w in sorted(walls, key=lambda e: e["id"]):
            fw = faces(w)
            if not fw or fw[3] < 0.05:
                continue
            sa, sb = on_faces(rooms, fw)
            for ra, a0, a1 in sa:
                for rb, b0, b1 in sb:
                    lo, hi = max(a0, b0), min(a1, b1)
                    if (ra["id"] in seen) != (rb["id"] in seen) and hi - lo >= D["innerM"] + 2 * D["jambM"] and ra.get("uid") == rb.get("uid") and (ra if ra["id"] in seen else rb)["type"] not in R.get("noThrough", ()):
                        got = got or (hi - lo, w["id"], w, ra, rb, lo, hi)
        if not lost or not got:
            if lost:
                report.append({"kind": "room_unreachable", "rooms": [r["id"] for r in lost], "why": "no wall shared with a reached room is wide enough for a door"})
            return new
        _, _, w, ra, rb, lo, hi = got
        c = (lo + hi) / 2 + shift_of(w)
        new.append({"wall": w, "ra": ra, "rb": rb, "kind": "inner", "u0": c - D["innerM"] / 2, "u1": c + D["innerM"] / 2, "leaf": True})
        joined.append((ra["id"], rb["id"]))
        report.append({"kind": "door_fallback", "wall": w["id"], "rooms": [ra["id"], rb["id"]], "why": "no door rule joins these rooms, one door keeps the flat reachable"})
    return new


# ---------------------------------------------------------------- stairs

def stair_size(rules, vol_storeys):
    """(Wp, Wq, hall length): the well of the stair is the same in every storey, so that the holes of the slabs line up. The flights of a lower rise are shorter and
    the half landing longer. vol_storeys: the storeys of the stair volume."""
    St = rules["stair"]
    risers = lambda h: 2 * math.ceil(h / St["riserMaxM"] / 2 - 1e-9)  # an even count: both flights have as many risers, so the flights end where they began
    n1 = max(risers(s["height"]) // 2 for s in vol_storeys[:-1]) if len(vol_storeys) > 1 else 1
    wp = (n1 - 1) * St["treadM"] + St["landingM"]
    return wp, 2 * St["widthLowM"] + St["eyeM"], St["hallLandingM"] + wp


def stairs(vs, lay, rooms, rules, nxt, N, report, slab_above):
    """(stair, flights, landing, hole) elements of the stair from this storey to the next, in the well that the hall room gives, or None."""
    St, st = rules["stair"], lay.stair
    s, fr, sl = vs["storey"], vs["fr"], vs["slab"]["thickness"]
    h = nxt["z0"] - s["z0"]
    nr = 2 * math.ceil(h / St["riserMaxM"] / 2 - 1e-9)
    n1, r, T = nr // 2, h / nr, St["treadM"]
    w = St["widthTopM"] if N <= 2 or s["number"] + 1 > N - St["topStoreys"] else St["widthLowM"]
    wp, wq = vs["wp"], 2 * St["widthLowM"] + St["eyeM"]
    (hx0, hx1), (hy0, hy1) = st["x"], st["y"]
    if hx1 - hx0 < wp + 0.3 or hy1 - hy0 < wq + 0.2:
        report.append({"kind": "interior_no_stair", "storey": s["id"], "why": "the stair hall %.2f x %.2f m is smaller than the well %.2f x %.2f m" % (hx1 - hx0, hy1 - hy0, wp, wq)})
        return None
    lo = st["end"] == "lo"
    xa, d = (hx0 + wp, -1.0) if lo else (hx1 - wp, 1.0)  # the arrival edge of the floors and the direction of the first flight
    yc = (hy0 + hy1) / 2
    y0, y1 = yc - wq / 2, yc + wq / 2
    hi = st["corr_high"] if st["corr_high"] is not None else True  # the first flight is on the corridor side
    q1, q2 = ((y1 - w / 2), (y0 + w / 2)) if hi else ((y0 + w / 2), (y1 - w / 2))
    xs = sorted((xa, xa + d * wp))
    well = [fr.w(p) for p in ((xs[0], y0), (xs[1], y0), (xs[1], y1), (xs[0], y1))]
    hall = next((r for r in rooms if r["type"] == "stairhall"), None)
    if not hall or not contains([tuple(p) for p in hall["poly"]], well):
        report.append({"kind": "interior_no_stair", "storey": s["id"], "why": "the well does not fit inside the stair hall room (a slanted wall cuts the hall)"})
        return None
    z = s["z0"] + sl
    land = (n1 - 1) * T
    at = lambda p, q: fr.w((xa + d * p, q))
    sid = s["id"] + "/st1"
    stair = {"id": sid, "kind": "stair", "parent": s["id"], "level": "interior", "type": "u", "to": nxt["id"], "well": well, "z0": z, "rise": h, "risers": nr, "riser": r, "tread": T,
             "width": w, "eye": wq - 2 * w, "rail": St["railM"], "landing": St["landingM"]}
    dw = fr.w((d, 0.0))
    dw = (dw[0] - fr.w((0.0, 0.0))[0], dw[1] - fr.w((0.0, 0.0))[1])
    f1 = {"id": sid + "/f1", "kind": "flight", "parent": sid, "level": "interior", "a": at(0.0, q1), "dir": dw, "width": w, "risers": n1, "riser": r, "tread": T, "z0": z}
    f2 = {"id": sid + "/f2", "kind": "flight", "parent": sid, "level": "interior", "a": at(land, q2), "dir": (-dw[0], -dw[1]), "width": w, "risers": nr - n1, "riser": r, "tread": T, "z0": z + n1 * r}
    px = sorted((xa + d * land, xa + d * wp))
    landing = {"id": sid + "/l1", "kind": "landing", "parent": sid, "level": "interior", "polygon": [fr.w(p) for p in ((px[0], y0), (px[1], y0), (px[1], y1), (px[0], y1))], "z0": z + n1 * r, "thickness": 0.1}
    pieces, rest = [], [tuple(p) for p in slab_above["polygon"]]  # the slab above without the well, as convex pieces: the asset draws these as its plates
    for p, q in edges([tuple(x) for x in well]):
        part = clip_half(rest, p, q, -1)
        if len(part) >= 3 and sarea(part) > 1e-9:
            pieces.append([list(x) for x in tidy(part)])
        rest = clip_half(rest, p, q, 1)
    hole = {"id": nxt["id"] + "/slab/h1", "kind": "hole", "parent": nxt["id"] + "/slab", "level": "interior", "polygon": well, "stair": sid, "pieces": pieces}
    return stair, [f1, f2], landing, hole


def ladder(vs, rules, lay):
    """The attic ladder of the Streckhof (Haiden 2024): on the yard wall (the wall of the door) near its rear end, outside, from the ground to the wall top."""
    w = next((w for w in vs["walls"] if any(o["type"] == "door" for o in vs["ops"].get(w["id"], []))), None)
    if not w:
        return None
    L = rules["ladder"]
    s = vs["storey"]
    l0, l1 = w["line"]
    u = unit(l0, l1)
    m = (-u[1], u[0])
    at = dist(l0, l1) - 0.9 if vs["street_lo"] else 0.9
    base = (l0[0] + u[0] * at - m[0] * 0.45, l0[1] + u[1] * at - m[1] * 0.45)
    top = (l0[0] + u[0] * at - m[0] * 0.05, l0[1] + u[1] * at - m[1] * 0.05)
    h = s["height"]
    return {"id": s["id"] + "/st1", "kind": "stair", "parent": s["id"], "level": "interior", "type": "ladder", "wall": w["id"], "a": [base[0], s["z0"], base[1]], "b": [top[0], s["z0"] + h, top[1]],
            "width": L["widthM"], "rungs": math.ceil(h / L["rungM"]), "rise": h}


# ---------------------------------------------------------------- the level of a building

def make(b, front, era, era_from, rules, plan=None):
    """(elements, report, summary) of the interior level of one building made with the shell level. front: the lot edges of role front. hooks: the edits that
    change the rooms (edits.py), applied to the layout of each storey before the doors are made."""
    els = b["elements"]
    by = {e["id"]: e for e in els}
    notes = []
    vss, rep = prep(b, rules, front, notes)
    if rep:
        return [], rep, None
    rep = notes
    E, types, R = rules[era], rules["types"], rules
    style = data.styled(b["style"], b.get("override"))
    vols = [e for e in els if e["kind"] == "volume"]
    fronts = [v for v in vols if next((x for x in style["volumeTopology"]["volumes"] if x["role"] == v["role"]), {}).get("partRole") == "front"]
    stair_id = (fronts or vols)[0]["id"] if rules["layout"] == "zinshaus" and "stair" in rules else None
    wp = hall_len = None
    if stair_id:
        wp, wq, hall_len = stair_size(rules, sorted((e for e in els if e["kind"] == "storey" and e["parent"] == stair_id), key=lambda e: e["number"]))
    forced = {}
    edited = bool(plan and (plan.layout or plan.mine(b["id"], ("room_type",))))  # an edit of rooms or walls: a flat that it breaks is reported, not mended by joining it to a neighbour
    out, level = [], {}  # level: z0 rounded -> {"rooms": [], "walls": [], "storeys": []}
    for vs in vss:
        s = vs["storey"]
        V = {k: vs[k] for k in ("tr", "win", "front", "win_y", "front_lo", "part", "street_lo", "door_x", "door_y", "door_low", "far")}
        V["hall"] = {"end": vs["hall_end"], "len": hall_len} if stair_id == vs["volume"]["id"] and len(vs["tr"]) == 2 else None
        vs["wp"] = wp
        lay = Lay(vs["blk"], vs["F"])
        try:
            (zinshaus if rules["layout"] == "zinshaus" else row_layout)(V, R, E, lay)
        except Skip as why:
            return [], [{"kind": "interior_skipped", "volume": vs["volume"]["id"], "why": str(why)}], None
        absorb_slivers(lay, vs, R.get("public", ()), lay.report)
        fix_windows(lay, vs, types, lay.report)
        if plan:
            apply_edits(plan, b["id"], s["id"], lay, types, rules, lay.report)
        vs["lay"] = lay
        rep += [{**r, "storey": s["id"]} for r in lay.report if r["kind"] != "room_absorbed" or s["number"] == 1]  # the storeys of a volume are cut the same way: one note
        rooms, parts = emit(vs, lay, rules, rep)
        z, hgt = s["z0"] + vs["slab"]["thickness"], s["height"] - vs["slab"]["thickness"]
        for r in rooms:
            r.update(z0=z, height=hgt, vol=vs["volume"]["id"], uid=("%s/%s" % (s["id"], r["unit"])) if r["unit"] else None)
        forced.update({frozenset((a["id"], c["id"])): "flat" for a, c in ((x, y) for i, j in lay.forced for x in rooms if x["idx"] == i for y in rooms if y["idx"] == j)})
        vs["rooms"], vs["parts"] = rooms, parts
        g = level.setdefault(round(s["z0"], 3), {"rooms": [], "walls": [], "vs": []})
        g["rooms"] += rooms
        g["vs"].append(vs)
        g["walls"] += [w for w in vs["walls"]] + [{"id": p["id"], "polygon": p["poly"], "line": [p["poly"][0], p["poly"][1]], "thickness": p["t"]} for p in parts]
    # the doors, level by level
    doors = []
    for z in sorted(level):
        g = level[z]
        links = open_links(g["rooms"])
        roots = [r["id"] for r in g["rooms"] if r["type"] in ("stairhall", "entry") or any(by[x]["type"] == "door" for x in r["win"])]
        while True:  # the doors, then the flats that the doors show to be no flats join their neighbour (a corner of the plot cuts them) and the doors are made again
            note = []
            ds, joined = place_doors(g["rooms"], g["walls"], R, forced)
            ds += fallback_doors(g["rooms"], g["walls"], joined, links, roots, R, note) if roots else []
            if rules["layout"] == "zinshaus" and link_corridors(g, joined, links, roots, R, rep):
                continue
            try:
                if rules["layout"] != "zinshaus" or edited or not join_bad_flats(g, ds, era, rep, forced, R):
                    break
            except Skip as why:
                return [], [{"kind": "interior_skipped", "why": str(why)}], None
        rep += note
        doors += ds
        g["joined"], g["links"], g["roots"] = joined, links, roots
    # the elements
    for vs in vss:
        s = vs["storey"]
        for r in vs["rooms"]:
            out.append({"id": r["id"], "kind": "room", "parent": s["id"], "level": "interior", "type": r["type"], "unit": ("%s/%s" % (s["id"], r["unit"])) if r["unit"] else None,
                        "polygon": r["poly"], "z0": r["z0"], "height": r["height"], "window": r["win"], "floor": types[r["type"]]["floor"] if r["type"] in types else "boards",
                        **({"feature": r["feature"]} if r.get("feature") else {})})
            if types.get(r["type"], {}).get("window") == NEED and not r["win"]:
                rep.append({"kind": "room_no_window", "room": r["id"], "type": r["type"], "why": "no window of the shell lights this room"})
        for u in sorted({r["unit"] for r in vs["rooms"] if r["unit"]}):
            out.append({"id": "%s/%s" % (s["id"], u), "kind": "unit", "parent": s["id"], "level": "interior", "type": "house" if rules["layout"] == "row" else "flat",
                        "rooms": [r["id"] for r in vs["rooms"] if r["unit"] == u]})
        for p in vs["parts"]:
            out.append({"id": p["id"], "kind": "partition", "parent": s["id"], "level": "interior", "role": p["kind"], "polygon": p["poly"], "line": [p["poly"][0], p["poly"][1]],
                        "z0": s["z0"] + vs["slab"]["thickness"], "height": s["height"] - vs["slab"]["thickness"], "thickness": p["t"], "bearing": False})
        for r in vs["rooms"]:
            out.append({"id": r["id"] + "/fl", "kind": "floor", "parent": s["id"], "level": "interior", "room": r["id"], "polygon": r["poly"], "z0": r["z0"] - 0.03, "thickness": 0.03,
                        "material": types[r["type"]]["floor"] if r["type"] in types else "boards"})
    wall = {e["id"]: e for e in els if e["kind"] == "wall"} | {e["id"]: e for e in out if e["kind"] == "partition"}
    per = {}
    for d in doors:
        per.setdefault(d["wall"]["id"], []).append(d)
    top_z = {s["id"]: s for s in els if s["kind"] == "storey"}
    for wid, ds in sorted(per.items()):
        w = wall[wid]
        st = top_z[w["parent"]]
        for k, d in enumerate(sorted(ds, key=lambda d: d["u0"]), 1):
            out.append({"id": "%s/d%d" % (wid, k), "kind": "door", "parent": wid, "level": "interior", "u0": d["u0"], "u1": d["u1"], "z0": st["z0"] + by[st["id"] + "/slab"]["thickness"],
                        "height": R["door"]["heightM"], "leaf": d["leaf"], "type": d["kind"], "rooms": [d["ra"]["id"], d["rb"]["id"]]})
    # the stairs
    n_st = 0
    if stair_id:
        sv = sorted((vs for vs in vss if vs["volume"]["id"] == stair_id), key=lambda v: v["storey"]["number"])
        for vs, nxt in zip(sv, sv[1:]):
            if vs["lay"].stair and len(vs["tr"]) == 2:
                got = stairs(vs, vs["lay"], vs["rooms"], rules, nxt["storey"], len(sv), rep, nxt["slab"])
                if got:
                    st, fl, la, ho = got
                    out += [st] + fl + [la, ho]
                    n_st += 1
            elif not vs["lay"].stair and vs is sv[0]:
                rep.append({"kind": "interior_no_stair", "volume": stair_id, "why": "the stair volume has no outer strip for a stair hall"})
    elif rules.get("ladder"):
        for vs in vss:
            if vs["part"] == "dwelling":
                lad = ladder(vs, rules, vs["lay"])
                if lad:
                    out.append(lad)
                    n_st += 1
    kinds = {}
    for e in out:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    treads = sum(f["risers"] - 1 for e in out if e["kind"] == "flight" for f in [e])
    pieces = kinds.get("room", 0) + kinds.get("partition", 0) + 2 * kinds.get("door", 0) + treads + kinds.get("landing", 0) + 4 * kinds.get("hole", 0) + sum(e.get("rungs", 0) for e in out if e["kind"] == "stair")
    summary = {"era": era, "era_from": era_from, "rules": style["interior"]["rules"], "counts": kinds, "stairs": n_st, "pieces": pieces, "memory_mb": round(pieces * BYTES / 2 ** 20, 2),
               "area_m2": sum(abs(sarea(e["polygon"])) for e in out if e["kind"] == "room")}
    return out, rep, summary


def add(b, front, build_era=None, edit_era=None, plan=None):
    """Add the interior level to a building made with the shell level."""
    if not b.get("footprint"):
        return
    if "shell" not in b.get("levels", []):
        b["report"].append({"kind": "interior_needs_shell", "why": "the interior level needs the openings of the shell level (--levels with shell)"})
        return
    rules, _ = rules_of(data.styled(b["style"], b.get("override")))
    if not rules:
        b["report"].append({"kind": "interior_no_rules", "why": "the style %s has no interior rules" % b["style"]})
        return
    era, frm = era_of(b, build_era, edit_era)
    if era not in rules:
        b["report"].append({"kind": "interior_no_era", "era": era, "why": "the rules have no era %s, they have: %s" % (era, ", ".join(k for k in ("historical", "today") if k in rules))})
        return
    els, rep, summary = make(b, front, era, frm, rules, plan)
    b["report"] += rep
    if els:
        from . import check
        from .build import clean
        b["elements"] += clean(els)  # as the file holds them: rounded to 1e-9
        b["levels"].append("interior")
        b["interior"] = clean(summary)
        bad = check.interior_errors(b)  # the level promises what the check measures: if it cannot keep that for this lot it is not made
        if bad:
            b["elements"] = [e for e in b["elements"] if e["level"] != "interior"]
            b["levels"].remove("interior")
            del b["interior"]
            b["report"].append({"kind": "interior_skipped", "why": "the layout breaks %d checks (%s)" % (len(bad), bad[0][:160]), "errors": len(bad)})
