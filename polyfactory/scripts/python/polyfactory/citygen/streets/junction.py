"""The junction function: the single owner of junction size (plan section 0.5).

solve(arms) takes the arms of one node and returns the trim of each arm and the footprint polygon.
An arm is {"pts": centre line from the node outward, "wl", "wr": half widths left and right of the
outward heading, "r": corner radius}. Arms are sorted by angle. At each neighbour pair the left kerb
of one arm meets the right kerb of the next. Kerbs are offsets of the real centre line, so curved
arms are exact. The corner is filleted with the smaller radius of the two arms.
"""
import math
from bisect import bisect_right

from .geom import dist, hull, length, nearest, offset, seg_isect, unit

EXT = 300.0  # straight extension of each arm past both ends, so kerbs that meet behind the node still meet


class _Arm:
    def __init__(self, a, reach):
        pts, acc = [a["pts"][0]], 0.0
        for p, q in zip(a["pts"], a["pts"][1:]):  # cut the arm at `reach` metres for speed
            d = dist(p, q)
            if acc + d >= reach:
                t = (reach - acc) / d
                pts.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
                break
            pts.append(q)
            acc += d
        d0, d1 = unit(pts[0], pts[1]), unit(pts[-2], pts[-1])
        self.dir, self.ang = d0, math.atan2(d0[1], d0[0])
        self.pts = [(pts[0][0] - d0[0] * EXT, pts[0][1] - d0[1] * EXT)] + pts + [(pts[-1][0] + d1[0] * EXT, pts[-1][1] + d1[1] * EXT)]
        self.u = [-EXT]  # distance along the centre line, 0 at the node
        for p, q in zip(self.pts, self.pts[1:]):
            self.u.append(self.u[-1] + dist(p, q))
        self.wl, self.wr, self.r = a["wl"], a["wr"], a["r"]
        self.cut = reach

    def line(self, d):
        return offset(self.pts, d)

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
    far = math.dist(k[2], A.pts[1]) / max(A.wl, B.wr) > miter  # the spike of a miter join, as in an SVG stroke
    if far and bend >= math.pi / 2:  # near-straight arms of unequal width: a step, not a corner
        return {"wedge": wedge, "reach": (0, 0), "k": None, "arc": None, "warn": False}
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


def solve(arms, miter_limit=4.0, gore_radius=1.0):
    """Returns {"trims": [per input arm], "polygon", "corners", "mouths": [(left, right) per input arm], "warnings"}.
    A node with two arms that bend by more than 15 degrees is a corner and gets a footprint like a junction."""
    n = len(arms)
    if n < 3 and not bends(arms):
        return {"trims": [0.0] * n, "polygon": [], "corners": [], "mouths": [None] * n, "warnings": [], "valid": True}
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
    poly, corners, warnings = [], [], []
    mouths = [(built[i].at(built[i].line(built[i].wl), trims[i]), built[i].at(built[i].line(-built[i].wr), trims[i])) for i in range(n)]
    for i, c in enumerate(cs):
        a, b = order[i], order[(i + 1) % n]
        A, B = built[a], built[b]
        LA, LB = A.line(A.wl), B.line(-B.wr)
        poly.append(mouths[a][0])
        if c["k"] is None:
            if c["warn"]:
                warnings.append("the kerbs of arms %s and %s do not meet" % (arms[a].get("id", a), arms[b].get("id", b)))
        else:
            ua, ub = c["reach"]
            poly += A.between(LA, trims[a], ua)
            if c["arc"]:
                poly += c["arc"]["points"]
                corners.append({"arms": (a, b), "k": c["k"], "tangents": c["arc"]["t"], "centre": c["arc"]["centre"], "radius": c["arc"]["radius"]})
            else:
                poly.append(c["k"])
                corners.append({"arms": (a, b), "k": c["k"], "tangents": None, "centre": None, "radius": 0.0})
            poly += B.between(LB, ub, trims[b])
        poly.append(mouths[b][1])
    out = []
    for p in poly:  # drop repeated points
        if not out or dist(out[-1], p) > 1e-9:
            out.append(p)
    if dist(out[0], out[-1]) <= 1e-9:
        out.pop()
    valid = all(trims[i] <= length(arms[i]["pts"]) + 1e-9 for i in range(n))  # a footprint past an arm's end is not a footprint
    if not valid:  # no hole: the hull of the node and the arm mouths, each mouth cut at the arm's end
        cut = [min(trims[i], length(arms[i]["pts"])) for i in range(n)]
        out = hull([tuple(arms[0]["pts"][0])] + [built[i].at(built[i].line(w), cut[i]) for i in range(n) for w in (built[i].wl, -built[i].wr)])
    return {"trims": trims, "polygon": out, "corners": corners, "mouths": mouths, "warnings": warnings, "valid": valid}
