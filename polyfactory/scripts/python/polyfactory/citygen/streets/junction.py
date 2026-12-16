"""The junction function: the single owner of junction size (plan section 0.5).

solve(arms) takes the arms of one node and returns the trim of each arm and the footprint polygon.
An arm is {"pts": centre line from the node outward, "wl", "wr": half widths left and right of the
outward heading, "r": corner radius}. Arms are sorted by angle. At each neighbour pair the left kerb
of one arm meets the right kerb of the next. Kerbs are offsets of the real centre line, so curved
arms are exact. The corner is filleted with the smaller radius of the two arms.
"""
import math
from bisect import bisect_right

from .geom import band_inner, dist, hull, inside, length, nearest, offset, overlap, point_at, seg_isect, simple, unit

EXT = 300.0  # straight extension of each arm past both ends, so kerbs that meet behind the node still meet


class _Arm:
    def __init__(self, a, reach):
        P, U = a["pts"], a.get("u")  # u: the distance along the real centre line of each point, if the line is a stand-in (see _straight)
        if U is None:
            U = [0.0]
            for p, q in zip(P, P[1:]):
                U.append(U[-1] + dist(p, q))
        pts, us = [P[0]], [0.0]
        for j in range(1, len(P)):  # cut the arm at `reach` metres for speed
            if U[j] >= reach:
                t = (reach - U[j - 1]) / (U[j] - U[j - 1])
                pts.append((P[j - 1][0] + t * (P[j][0] - P[j - 1][0]), P[j - 1][1] + t * (P[j][1] - P[j - 1][1])))
                us.append(reach)
                break
            pts.append(P[j])
            us.append(U[j])
        d0, d1 = unit(pts[0], pts[1]), unit(pts[-2], pts[-1])
        self.dir, self.ang = d0, math.atan2(d0[1], d0[0])
        self.pts = [(pts[0][0] - d0[0] * EXT, pts[0][1] - d0[1] * EXT)] + pts + [(pts[-1][0] + d1[0] * EXT, pts[-1][1] + d1[1] * EXT)]
        self.u = [-EXT] + us + [us[-1] + EXT]  # distance along the centre line, 0 at the node
        self.wl, self.wr, self.r, self.node = a["wl"], a["wr"], a["r"], a.get("node", P[0])  # node: a stand-in starts elsewhere
        self.cut, self.lines = reach, {}

    def line(self, d):
        if d not in self.lines:
            self.lines[d] = offset(self.pts, d)
        return self.lines[d]

    def at(self, line, u):
        j = min(max(bisect_right(self.u, u) - 1, 0), len(line) - 2)
        t = (u - self.u[j]) / (self.u[j + 1] - self.u[j])
        return (line[j][0] + t * (line[j + 1][0] - line[j][0]), line[j][1] + t * (line[j + 1][1] - line[j][1]))

    def between(self, line, a, b):
        """Kerb vertices strictly between distances a and b, in the direction a to b."""
        vs = [(u, p) for u, p in zip(self.u, line) if min(a, b) < u < max(a, b)]
        return [p for _, p in sorted(vs, reverse=a > b)]


def _cross(A, la, B, lb):
    """First crossing of two kerb lines (nearest the node): (uA, uB, point) or None."""
    best = None
    bb = [(min(p[0], q[0]), max(p[0], q[0]), min(p[1], q[1]), max(p[1], q[1])) for p, q in zip(lb, lb[1:])]
    for j in range(len(la) - 1):
        x0, x1, z0, z1 = min(la[j][0], la[j + 1][0]), max(la[j][0], la[j + 1][0]), min(la[j][1], la[j + 1][1]), max(la[j][1], la[j + 1][1])
        for k, (a, b, c, d) in enumerate(bb):
            if x1 < a or b < x0 or z1 < c or d < z0:
                continue
            h = seg_isect(la[j], la[j + 1], lb[k], lb[k + 1])
            if h:
                ua = A.u[j] + h[0] * (A.u[j + 1] - A.u[j])
                ub = B.u[k] + h[1] * (B.u[k + 1] - B.u[k])
                if best is None or abs(ua) + abs(ub) < best[0]:
                    best = (abs(ua) + abs(ub), ua, ub, h[2])
    return best and best[1:]


def _foot(A, line, c):
    """Distance along the arm of the kerb point nearest to c."""
    _, j, t, _ = nearest(line, c)
    return A.u[j] + t * (A.u[j + 1] - A.u[j])


def _corner(A, B, miter, gore_r):
    """Corner between the left kerb of A and the right kerb of B: dict with reach on A and on B."""
    LA, LB = A.line(A.wl), B.line(-B.wr)
    wedge = (A.ang - B.ang) % (2 * math.pi)
    k = _cross(A, LA, B, LB)
    bend = min(wedge, 2 * math.pi - wedge)  # the angle between the two arms
    if k is None:  # no meeting: a step between near-straight arms, or narrow arms whose kerbs never cross
        return {"wedge": wedge, "reach": (0, 0) if wedge > 0.05 else (A.wl + B.wr,) * 2, "k": None, "arc": None, "warn": bend < math.pi / 2}
    reflex = wedge > math.pi
    far = math.dist(k[2], A.node) / max(A.wl, B.wr) > miter  # the spike of a miter join, as in an SVG stroke
    if far and (bend >= math.pi / 2 or reflex):  # near-straight arms of unequal width, or the outer side of two close arms: a step (a bevel)
        return {"wedge": wedge, "reach": (0, 0), "k": None, "arc": None, "warn": False, "round": reflex}
    r = min(A.r, B.r)
    if far and not reflex:  # a gore nose, not a street corner
        r = max(gore_r, max(A.wl, A.wr, B.wl, B.wr) * math.tan(wedge / 2) ** 2)
    s = -1 if reflex else 1  # the arc lies in the block, or inside the road at an outer bend
    c = _cross(A, A.line(A.wl + s * r), B, B.line(-(B.wr + s * r)))
    out = {"wedge": wedge, "k": k[2], "reach": (k[0], k[1]), "arc": None}
    if c and r > 0:
        ta, tb = _foot(A, LA, c[2]), _foot(B, LB, c[2])
        pa, pb = A.at(LA, ta), B.at(LB, tb)
        a0, a1 = math.atan2(pa[1] - c[2][1], pa[0] - c[2][0]), math.atan2(pb[1] - c[2][1], pb[0] - c[2][0])
        sweep = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
        n = max(2, math.ceil(abs(sweep) / (math.pi / 18)))
        pts = [(c[2][0] + r * math.cos(a0 + sweep * i / n), c[2][1] + r * math.sin(a0 + sweep * i / n)) for i in range(n + 1)]
        out.update(reach=(ta, tb), arc={"centre": c[2], "radius": r, "points": pts, "t": (pa, pb)})
    return out


def bends(arms, limit=15.0):
    """Two arms that turn the street by more than `limit` degrees: a corner, not a straight piece."""
    if len(arms) != 2:
        return False
    (ax, az), (bx, bz) = (unit(x["pts"][0], x["pts"][1]) for x in arms)
    return ax * bx + az * bz > -math.cos(math.radians(limit))


def _at(pts, t):
    """(point at distance t, index of the first vertex more than 1e-6 m beyond it or None, distance of that vertex). The VEX cuts at the same 1e-6."""
    acc = 0.0
    for k in range(1, len(pts)):
        acc += dist(pts[k - 1], pts[k])
        if acc > t + 1e-6:
            return point_at(pts, t), k, acc
    return point_at(pts, t), None, acc


def _clean(a, t):
    """The trim, moved on to the next vertex while the piece up to it would fold on the inner side (shorter than half width x tan(turn / 2))."""
    pts = a["pts"]
    while True:
        c, k, s = _at(pts, t)
        if k is None or k == len(pts) - 1:
            return t
        u, v = unit(c, pts[k]), unit(pts[k], pts[k + 1])
        cr = u[0] * v[1] - u[1] * v[0]
        d = a["wl"] if cr < 0 else a["wr"]  # cr < 0: the street turns to its left, the left side is inside
        if s - t >= d * math.tan(abs(math.atan2(cr, u[0] * v[0] + u[1] * v[1])) / 2) - 1e-9:
            return t
        t = s


def _dir(pts, t):
    """The direction of the arm just beyond distance t (the VEX uses the same segment)."""
    c, k, _ = _at(pts, t)
    return unit(c, pts[k]) if k is not None else unit(pts[-2], pts[-1])


def _dedupe(pts):
    """The points without those within 1e-6 m of the point kept before them: a shorter segment has no direction (_at looks 1e-6 m ahead)."""
    out = [pts[0]]
    for q in pts[1:]:
        if dist(q, out[-1]) > 1e-6:
            out.append(q)
    return out


def _straight(a, t):
    """The arm with its line inside the trim replaced by the straight line through the trim point along the arm there (it starts at distance t
    before the trim point, not at the node). Each point keeps its distance along the real line in "u"."""
    if t <= 1e-9:
        return a
    c, k, _ = _at(a["pts"], t)
    v = _dir(a["pts"], t)
    pts, u = [(c[0] - v[0] * t, c[1] - v[1] * t), c], [0.0, t]
    for q in (a["pts"][k:] if k is not None else []):
        u.append(u[-1] + dist(pts[-1], q))
        pts.append(q)
    return dict(a, pts=pts, u=u, node=a["pts"][0])


def solve(arms, miter_limit=4.0, gore_radius=1.0):
    """Returns {"trims": [per input arm], "polygon", "corners", "mouths": [(left, right) per input arm], "ends": [mouth line direction per input
    arm], "cover": [[lo, hi] offsets per input arm that a raised surface beyond the mouth covers], "bands": [sidewalk corners], "flat": [corners
    left flat], "warnings", "valid"}. Offsets and directions are in the frame of the arm (pointing away from the node, left positive).
    A node with two arms that bend by more than 15 degrees is a corner and gets a footprint like a junction. Below that the two arms share one
    mouth line, the bisector through the node, and each raised run of one is covered by the other's."""
    n = len(arms)
    arms = [dict(a, pts=_dedupe(a["pts"])) for a in arms]
    if any(len(a["pts"]) < 2 for a in arms):  # an arm without length (the streets v2 audit, M-1): no junction, a square fallback, reported
        c, w = arms[0]["pts"][0], max(max(a["wl"], a["wr"]) for a in arms)
        v = [_dir(a["pts"], 0.0) if len(a["pts"]) > 1 else (1.0, 0.0) for a in arms]
        return {"trims": [0.0] * n, "polygon": [(c[0] + x * w, c[1] + z * w) for x, z in ((1, 1), (-1, 1), (-1, -1), (1, -1))], "corners": [], "mouths": [None] * n,
                "ends": [(d[1], -d[0]) for d in v], "cover": [[] for _ in arms], "bands": [], "flat": [], "valid": False,
                "warnings": ["arm %s has no length" % a.get("id", i) for i, a in enumerate(arms) if len(a["pts"]) < 2]}
    if n < 3 and not bends(arms):
        N = [(v[1], -v[0]) for v in (_dir(a["pts"], 0.0) for a in arms)]
        ends, cover = N, [[] for _ in arms]
        if n == 2:
            m = (N[0][0] - N[1][0], N[0][1] - N[1][1])
            h = math.hypot(*m)
            ends = [(m[0] / h, m[1] / h), (-m[0] / h, -m[1] / h)]
            cover = [[[-hi, -lo] for lo, hi in arms[1 - i].get("raised", [])] for i in range(2)]
        return {"trims": [0.0] * n, "polygon": [], "corners": [], "mouths": [None] * n, "ends": ends, "cover": cover, "bands": [], "flat": [],
                "warnings": [], "valid": True}
    reach = 150.0 + 6 * max(a["wl"] + a["wr"] for a in arms)
    while True:
        built = [_Arm(a, min(reach, length(a["pts"]))) for a in arms]
        order = sorted(range(n), key=lambda i: -built[i].ang)  # clockwise seen from +y: the neighbour sits on the left
        cs = [_corner(built[order[i]], built[order[(i + 1) % n]], miter_limit, gore_radius) for i in range(n)]
        trims = [0.0] * n
        for i, c in enumerate(cs):
            a, b = order[i], order[(i + 1) % n]
            trims[a], trims[b] = max(trims[a], c["reach"][0]), max(trims[b], c["reach"][1])
        if all(built[i].cut >= length(arms[i]["pts"]) or trims[i] < 0.8 * built[i].cut for i in range(n)):
            break
        reach *= 4
    st = arms
    settled = all(len(a["pts"]) == 2 or (t <= 1e-9 and _clean(a, t) == t) for a, t in zip(arms, trims))  # straight arms: the first solve is the last
    def fit(trims):  # the corners on the arms straightened inside the trims: (the reach each arm needs, (trims, arms, built arms, corners))
        st = [_straight(a, t) for a, t in zip(arms, trims)]
        built = [_Arm(a, min(reach, length(b["pts"]))) for a, b in zip(st, arms)]
        cs = [_corner(built[order[i]], built[order[(i + 1) % n]], miter_limit, gore_radius) for i in range(n)]
        need = [0.0] * n
        for i, c in enumerate(cs):
            a, b = order[i], order[(i + 1) % n]
            need[a], need[b] = max(need[a], c["reach"][0]), max(need[b], c["reach"][1])
        return need, (trims, st, built, cs)

    fits = lambda need, trims: all(g <= t + 1e-9 for g, t in zip(need, trims))

    def alone(i, t):  # tighten arm i alone to t, the others at their last fitting trims; its own need moves with its stand-in, so creep up
        for _ in range(4):  # to it, 1 mm over, as below. Returns (need, solution) or None
            t1 = [t if j == i else x for j, x in enumerate(best[0])]
            g1, got1 = fit(t1)
            if fits(g1, t1):
                return g1, got1
            if t >= best[0][i] - 1e-3 or not fits(g1[:i] + g1[i + 1:], t1[:i] + t1[i + 1:]):  # another arm does not fit: arm i cannot help
                return None
            t = min(max(t, g1[i] + 1e-3), best[0][i])
        return None

    best = room = None
    for _ in range(0 if settled else 20):  # solve again on the arms straightened inside their trims, until each trim is its largest corner reach
        trims = [_clean(a, t) for a, t in zip(arms, trims)]
        need, got = fit(trims)
        _, st, built, cs = got  # what the code after the loop uses when no trims fit
        if fits(need, trims):  # every corner fits: keep it, and try the tighter trims
            best, room = got, need
            if all(g >= t - 2e-3 for g, t in zip(need, trims)):
                break
            trims = need
        elif best:  # the tighter trims do not fit: half way back to the ones that did, until they are within 1 cm of them
            trims = [min(b, (b + max(g, t)) / 2) for b, g, t in zip(best[0], need, trims)]
            if all(b - t < 1e-2 for b, t in zip(best[0], trims)):
                # two arms can each fit a tighter trim alone and not together (a trim moved past a vertex turns the neighbour's corner):
                i = max(range(n), key=lambda i: best[0][i] - room[i])  # then tighten the arm with the most room alone
                step = alone(i, room[i]) if best[0][i] - room[i] > 1e-3 else None
                if step is None:
                    break
                (room, best), trims = step, step[0]
        else:
            trims = [g + 1e-3 if g > t + 1e-9 else t for g, t in zip(need, trims)]  # 1 mm more, so that a trim that creeps up settles in a few rounds
    if best:
        (trims, st, built, cs), settled = best, True
    corners, warnings, sides = [], [], []
    mouths = [(built[i].at(built[i].line(built[i].wl), trims[i]), built[i].at(built[i].line(-built[i].wr), trims[i])) for i in range(n)]
    for i, c in enumerate(cs):
        a, b = order[i], order[(i + 1) % n]
        A, B = built[a], built[b]
        LA, LB = A.line(A.wl), B.line(-B.wr)
        chain = [mouths[a][0]]
        if c["k"] is None:
            if c["warn"]:
                warnings.append("the kerbs of arms %s and %s do not meet" % (arms[a].get("id", a), arms[b].get("id", b)))
            if c.get("round"):  # the outer side of two close arms: along both kerbs back to the node, then across behind it
                chain += A.between(LA, trims[a], 0.0) + [A.at(LA, 0.0), B.at(LB, 0.0)] + B.between(LB, 0.0, trims[b])
        else:
            ua, ub = c["reach"]
            chain += A.between(LA, trims[a], ua)
            if c["arc"]:
                chain += c["arc"]["points"]
                corners.append({"arms": (a, b), "k": c["k"], "tangents": c["arc"]["t"], "centre": c["arc"]["centre"], "radius": c["arc"]["radius"]})
            else:
                chain.append(c["k"])
                corners.append({"arms": (a, b), "k": c["k"], "tangents": None, "centre": None, "radius": 0.0})
            chain += B.between(LB, ub, trims[b])
        chain.append(mouths[b][1])
        sides.append((a, b, [p for j, p in enumerate(chain) if j == 0 or dist(p, chain[j - 1]) > 1e-9]))
    out = [p for _, _, ch in sides for p in ch]
    out = [p for j, p in enumerate(out) if dist(p, out[j - 1]) > 1e-9]  # no point twice in a row, also the last against the first
    valid = settled and all(trims[i] <= length(arms[i]["pts"]) + 1e-9 for i in range(n)) and simple(out)  # a footprint past an arm's end is not a footprint
    node, bound = tuple(arms[0]["pts"][0]), max(t + max(a["wl"], a["wr"]) for a, t in zip(arms, trims)) + 1e-6
    valid = valid and all(dist(p, node) <= bound for p in out)  # every point lies on a mouth or between two kerbs inside the trims: an arm that turns back inside its trim breaks that
    ends = [(v[1], -v[0]) for v in (_dir(a["pts"], t) for a, t in zip(arms, trims))]
    bands, flat, cover = [], [], [[] for _ in range(n)]
    if not valid:  # no hole: the hull of the node and the arm mouths, each mouth cut at the arm's end
        sq = []  # each mouth square to its arm at the cut: an offset line can run far off on a fold that has no inner side
        for a, t in zip(arms, trims):
            c, v = _at(a["pts"], min(t, length(a["pts"])))[0], _dir(a["pts"], min(t, length(a["pts"])))
            sq += [(c[0] + w * v[1], c[1] - w * v[0]) for w in (a["wl"], -a["wr"])]
        out = hull([tuple(arms[0]["pts"][0])] + sq)
        return {"trims": trims, "polygon": out, "corners": corners, "mouths": mouths, "ends": ends, "cover": cover, "bands": [], "flat": [],
                "warnings": warnings, "valid": False}
    for i, (a, t) in enumerate(zip(arms, trims)):  # a trim that stays past its largest corner reach (and the next vertex) is not tight: say so
        if room and t > room[i] + 0.15:  # (no fixed point: a corner at the miter limit is a fillet for a shorter trim and a gore nose for a longer one)
            u = [0.0]
            for p, q in zip(a["pts"], a["pts"][1:]):
                u.append(u[-1] + dist(p, q))
            if t > min([x for x in u if x > room[i]] + [u[-1]]) + 0.15:
                warnings.append("the trim of arm %s is %.1f m but its corners reach only %.1f m: the curved arms allow no tighter trim" % (a.get("id", i), t, room[i]))
    ring = out + out[:1]
    for a, b, ch in sides:  # the sidewalk corners: a band along the chain of each corner, as wide as the narrower of the two sidewalks
        w = min(arms[a].get("sl", 0.0), arms[b].get("sr", 0.0))
        if w <= 0 or len(ch) < 2:  # a chain of one point: the two mouths meet, no corner to fill
            continue
        inner = band_inner(ch, w, (ends[a], ends[b]))  # the road is on the left of the chain
        band = ch + inner[::-1]
        band = [p for j, p in enumerate(band) if dist(p, band[j - 1]) > 1e-9]
        if len(band) >= 3 and simple(band) and all(inside(out, p) or nearest(ring, p)[0] < 1e-6 for p in inner) and not any(overlap(band, o["band"]) for o in bands):
            bands.append({"arms": (a, b), "chain": ch, "width": w, "ends": (ends[a], ends[b]), "band": band})
            cover[a].append([arms[a]["wl"] - w, arms[a]["wl"]])
            cover[b].append([-arms[b]["wr"], -arms[b]["wr"] + w])
        else:
            flat.append((a, b))
    return {"trims": trims, "polygon": out, "corners": corners, "mouths": mouths, "ends": ends, "cover": cover, "bands": bands, "flat": flat,
            "warnings": warnings, "valid": True}
