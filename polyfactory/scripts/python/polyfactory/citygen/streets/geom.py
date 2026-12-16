"""2D helpers on (x, z) tuples. The left of a heading (dx, dz) is (dz, -dx): Houdini's left seen from +y."""
import math

MITER = 4.0  # an offset point lies at most MITER x |d| from its own vertex: the miter limit (SVG 2 stroke-miterlimit, default 4; Clipper2 MiterLimit)


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def length(pts):
    return sum(dist(p, q) for p, q in zip(pts, pts[1:]))


def unit(a, b):
    d = dist(a, b)
    return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)


def seg_isect(p, q, r, s):
    """Intersection of segments pq and rs as (t, u, point), or None. Parallel segments give None."""
    d1 = (q[0] - p[0], q[1] - p[1])
    d2 = (s[0] - r[0], s[1] - r[1])
    den = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(den) <= 1e-12 * math.hypot(*d1) * math.hypot(*d2):
        return None
    w = (r[0] - p[0], r[1] - p[1])
    t = (w[0] * d2[1] - w[1] * d2[0]) / den
    u = (w[0] * d1[1] - w[1] * d1[0]) / den
    e = 1e-9
    if -e <= t <= 1 + e and -e <= u <= 1 + e:
        return t, u, (p[0] + t * d1[0], p[1] + t * d1[1])
    return None


def nearest(pts, p):
    """Closest point of a polyline to p: (distance, segment index, t, point)."""
    best = None
    for j in range(len(pts) - 1):
        a, b = pts[j], pts[j + 1]
        dx, dz = b[0] - a[0], b[1] - a[1]
        l2 = dx * dx + dz * dz
        t = 0.0 if l2 == 0 else min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / l2))
        q = (a[0] + t * dx, a[1] + t * dz)
        d = dist(p, q)
        if best is None or d < best[0]:
            best = (d, j, t, q)
    return best


def _meet(P, U, N, ends, i, j, d):
    """Where the offset lines i and j meet. Line -1 is the start line (through the first point along ends[0]), line len(U) the end line."""
    def line(k):
        return (P[0], ends[0]) if k < 0 else (P[-1], ends[1]) if k >= len(U) else ((P[k][0] + d * N[k][0], P[k][1] + d * N[k][1]), U[k])
    (p, a), (q, b) = line(i), line(j)
    den = a[0] * b[1] - a[1] * b[0]
    if abs(den) < 1e-12:  # parallel: the offset of the shared point
        v, n = (P[0], N[j]) if i < 0 else (P[-1], N[i]) if j >= len(U) else (P[j], N[i])
        return (v[0] + d * n[0], v[1] + d * n[1])
    s = ((q[0] - p[0]) * b[1] - (q[1] - p[1]) * b[0]) / den
    return (p[0] + s * a[0], p[1] + s * a[1])


def offset(pts, d, ends=None):
    """Offset a polyline by d to its left (d < 0: right). Vertex j of the result belongs to vertex j of the input: the point where the offset lines
    of its two segments meet (a miter). The ends lie on the end lines, by default square to the end segments; ends = (a, b) gives their directions.
    A segment whose offset runs backwards (on the inner side of a bend it is shorter than about d x tan(turn / 2)) is removed, the one that
    folds first before the others, and its vertices share the point where the segments around it meet: the line has no fold-back loop.
    A point farther than MITER x |d| from its own vertex is pulled back to that distance, towards the vertex (a miter limit as in SVG 2 and Clipper2,
    with one point instead of a bevel): an end line nearly parallel to the segment it meets put a point 3e6 m away (the streets v2 audit, B-1).
    The same rule is in the VEX of the pf_citygen_streets HDA (devScripts/create_pf_citygen_streets_hda.py, offset)."""
    U = [unit(a, b) for a, b in zip(pts, pts[1:])]
    N = [(u[1], -u[0]) for u in U]
    ends = ends or (N[0], N[-1])
    # fast path: the plain miters, when no segment runs backwards (the common case)
    J = [_meet(pts, U, N, ends, -1, 0, d)]
    for v in range(1, len(pts) - 1):
        a, b = N[v - 1], N[v]
        k = 1 + a[0] * b[0] + a[1] * b[1]
        if k < 1e-9:
            break
        J.append((pts[v][0] + d * (a[0] + b[0]) / k, pts[v][1] + d * (a[1] + b[1]) / k))
    else:
        J.append(_meet(pts, U, N, ends, len(U) - 1, len(U), d))
        if all((J[i + 1][0] - J[i][0]) * U[i][0] + (J[i + 1][1] - J[i][1]) * U[i][1] >= -1e-9 for i in range(len(U))):
            return _limit(pts, J, d)
    act = list(range(len(U)))
    while True:
        sides = [-1] + act + [len(U)]
        J = [_meet(pts, U, N, ends, i, j, d) for i, j in zip(sides, sides[1:])]
        back = [k for k, i in enumerate(act) if (J[k + 1][0] - J[k][0]) * U[i][0] + (J[k + 1][1] - J[k][1]) * U[i][1] < -1e-9]
        worst = None
        for k in back:  # the length of segment i along its direction, at offset d and at 0; it changes linearly in between
            i = act[k]
            j0, j1 = _meet(pts, U, N, ends, sides[k], i, 0.0), _meet(pts, U, N, ends, i, sides[k + 2], 0.0)
            ld = (J[k + 1][0] - J[k][0]) * U[i][0] + (J[k + 1][1] - J[k][1]) * U[i][1]
            l0 = (j1[0] - j0[0]) * U[i][0] + (j1[1] - j0[1]) * U[i][1]
            x = l0 / (l0 - ld) if l0 > 0 else 0.0  # the part of d at which it folds
            if worst is None or x < worst[0]:
                worst = (x, k)
        if worst is None:
            break
        del act[worst[1]]
    out, k = [], 0
    for v in range(len(pts)):  # vertex v lies between segments v - 1 and v
        while k < len(act) and act[k] < v:
            k += 1
        out.append(J[k])
    return _limit(pts, out, d)


def _limit(pts, J, d):
    """The miter limit of offset(): each point at most MITER x |d| from its vertex."""
    lim, out = MITER * abs(d), []
    for p, q in zip(pts, J):
        r = dist(p, q)
        out.append(q if r <= lim else (p[0] + (q[0] - p[0]) * lim / r, p[1] + (q[1] - p[1]) * lim / r))
    return out


def band_inner(ch, w, ends):
    """The inner line of a sidewalk corner: the chain offset by w to its left (towards the road), with its two ends exactly w along the mouth
    lines ends (the chain starts on a left kerb and ends on a right kerb). The VEX of the pf_citygen_streets HDA does the same."""
    o = offset(ch, w, ends)
    o[0], o[-1] = (ch[0][0] - w * ends[0][0], ch[0][1] - w * ends[0][1]), (ch[-1][0] + w * ends[1][0], ch[-1][1] + w * ends[1][1])
    return o


def cut_line(pts, a, b):
    """The centre line of a street between distances a and b along it: the two cut points and the vertices more than 1e-6 m inside (the VEX does the same)."""
    S = [0.0]
    for p, q in zip(pts, pts[1:]):
        S.append(S[-1] + dist(p, q))
    return [point_at(pts, a)] + [tuple(p) for p, s in zip(pts, S) if a + 1e-6 < s < b - 1e-6] + [point_at(pts, b)]


def strip_line(s):
    """(centre line between the trims, end line directions) of a street of the network, or None if its junctions eat it."""
    pts = [tuple(p) for p in s["points"]]
    a, b = s.get("trim_a", 0.0), length(pts) - s.get("trim_b", 0.0)
    if a >= b - 1e-6:  # less than 1 micrometre left: eaten (the VEX does the same)
        return None
    c = cut_line(pts, a, b)
    n0, n1 = unit(c[0], c[1]), unit(c[-2], c[-1])
    return c, (tuple(s.get("mouth_a") or (n0[1], -n0[0])), tuple(s.get("mouth_b") or (n1[1], -n1[0])))


def hull(pts):
    """Convex hull of points, counter-clockwise (Andrew's monotone chain)."""
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts
    cross = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    out = []
    for run in (pts, pts[::-1]):
        half = []
        for p in run:
            while len(half) >= 2 and cross(half[-2], half[-1], p) <= 0:
                half.pop()
            half.append(p)
        out += half[:-1]
    return out


def inside(poly, p):
    """True if p lies inside the closed polygon (even-odd rule; a point on the border counts either way)."""
    odd = False
    for a, b in zip(poly, poly[1:] + poly[:1]):
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < a[0] + (p[1] - a[1]) / (b[1] - a[1]) * (b[0] - a[0]):
            odd = not odd
    return odd


def clip_line(poly, pts):
    """The parts of the polyline pts inside the polygon: [(index of the segment where a part starts, points)], in order along pts."""
    ev = [(k, k, p, False) for k, p in enumerate(pts)]  # (position along pts, tie break, point, is a crossing)
    for i, (p, q) in enumerate(zip(pts, pts[1:])):
        ev += [(i + h[0], i + h[0], h[2], True) for a, b in zip(poly, poly[1:] + poly[:1]) if (h := seg_isect(p, q, a, b))]
    ev.sort(key=lambda e: e[:2])
    subs, cur, at = [], [], 0
    for s, _, p, cut in ev:
        if cur and dist(p, cur[-1]) < 1e-9:  # the same point, as a vertex and as a crossing
            cut = cut and len(cur) > 1
        else:
            cur.append(p)
        if cut and len(cur) > 1:
            subs.append((at, cur))
            cur, at = [p], min(int(s), len(pts) - 2)
    if len(cur) > 1:
        subs.append((at, cur))
    out, joined = [], False
    for at, s in subs:
        if inside(poly, ((s[0][0] + s[1][0]) / 2, (s[0][1] + s[1][1]) / 2)):
            if joined:
                out[-1][1].extend(s[1:])
            else:
                out.append((at, list(s)))
            joined = True
        else:
            joined = False
    return out


def point_at(pts, s):
    """The point at distance s along a polyline."""
    for p, q in zip(pts, pts[1:]):
        d = dist(p, q)
        if s <= d or q == pts[-1]:
            t = min(s / d, 1.0) if d else 0.0
            return (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]))
        s -= d


def sub_line(pts, a, b):
    """The part of a polyline between distances a and b along it."""
    out, acc = [point_at(pts, a)], 0.0
    for p, q in zip(pts, pts[1:]):
        acc += dist(p, q)
        if a < acc < b:
            out.append(q)
    out.append(point_at(pts, b))
    return [p for i, p in enumerate(out) if i == len(out) - 1 or dist(p, out[i + 1]) > 1e-9]  # no point twice, also when rounding moved it


def area(poly):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in edges(poly))) / 2


def edges(poly):
    return list(zip(poly, poly[1:] + poly[:1]))


def clip_half(pts, p, q, sign, closed=True):
    """The part of a polygon (closed) or polyline on the side `sign` (1 or -1) of the line through p and q, with the points where it crosses the line."""
    side = lambda a: sign * ((q[0] - p[0]) * (a[1] - p[1]) - (q[1] - p[1]) * (a[0] - p[0]))
    out = []
    for a, b in zip(pts, pts[1:] + pts[:1] if closed else pts[1:]):
        sa, sb = side(a), side(b)
        if sa >= 0:
            out.append(a)
        if sa * sb < 0:
            out.append((a[0] + sa / (sa - sb) * (b[0] - a[0]), a[1] + sa / (sa - sb) * (b[1] - a[1])))
    if not closed and side(pts[-1]) >= 0:
        out.append(pts[-1])
    return [x for i, x in enumerate(out) if i == 0 or dist(x, out[i - 1]) > 1e-9]


def bbox(poly):
    return min(p[0] for p in poly), min(p[1] for p in poly), max(p[0] for p in poly), max(p[1] for p in poly)


def simple(poly, eps=1e-9):
    """True if no two edges of the polygon cross. Edges that only touch at a corner do not count."""
    ed = edges(poly)
    box = [(min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])) for a, b in ed]
    for i, (a, b) in enumerate(ed):
        x0, x1, z0, z1 = box[i]
        for j in range(i + 2, len(ed)):
            c = box[j]
            if (i == 0 and j == len(ed) - 1) or c[0] > x1 or c[1] < x0 or c[2] > z1 or c[3] < z0:
                continue
            h = seg_isect(a, b, *ed[j])
            if h and eps < h[0] < 1 - eps and eps < h[1] < 1 - eps:
                return False
    return True


def overlap(A, B, eps=1e-6):
    """True if two polygons share area: two edges cross inside both, or a corner, an edge middle or the middle of one lies strictly inside
    the other (more than eps from its border). Polygons that touch along an edge or at a corner do not overlap."""
    a, b = bbox(A), bbox(B)
    if a[0] >= b[2] - eps or b[0] >= a[2] - eps or a[1] >= b[3] - eps or b[1] >= a[3] - eps:
        return False
    for P, Q in ((A, B), (B, A)):
        mid = [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for p, q in edges(P)]
        c = (sum(p[0] for p in P) / len(P), sum(p[1] for p in P) / len(P))
        mid += [c] if inside(P, c) else []  # the mean of a bent polygon can lie outside it
        ring = Q + Q[:1]
        if any(inside(Q, p) and nearest(ring, p)[0] > eps for p in P + mid):
            return True
    for p, q in edges(A):
        for r, s in edges(B):
            h = seg_isect(p, q, r, s)
            if not h or abs((q[0] - p[0]) * (s[1] - r[1]) - (q[1] - p[1]) * (s[0] - r[0])) < 1e-6 * dist(p, q) * dist(r, s):
                continue  # collinear edges (a T-joint) do not cross; their crossing point is noise, and a shared area shows above
            if eps / dist(p, q) < h[0] < 1 - eps / dist(p, q) and eps / dist(r, s) < h[1] < 1 - eps / dist(r, s):
                return True
    return False
