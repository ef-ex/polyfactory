"""2D helpers on (x, z) tuples. The left of a heading (dx, dz) is (dz, -dx): Houdini's left seen from +y."""
import math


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


def offset(pts, d):
    """Offset a polyline by d to its left (d < 0: right). Vertex j of the result belongs to vertex j of the input."""
    n = []
    for a, b in zip(pts, pts[1:]):
        u = unit(a, b)
        n.append((u[1], -u[0]))
    out = []
    for j, p in enumerate(pts):
        n0, n1 = n[max(j - 1, 0)], n[min(j, len(n) - 1)]
        k = 1 + n0[0] * n1[0] + n0[1] * n1[1]
        m = (n0[0] + n1[0], n0[1] + n1[1]) if k > 1e-6 else n0
        k = k if k > 1e-6 else 1.0
        out.append((p[0] + d * m[0] / k, p[1] + d * m[1] / k))
    return out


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
    for i, (a, b) in enumerate(ed):
        for j in range(i + 2, len(ed)):
            if i == 0 and j == len(ed) - 1:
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
        mid.append((sum(p[0] for p in P) / len(P), sum(p[1] for p in P) / len(P)))
        ring = Q + Q[:1]
        if any(inside(Q, p) and nearest(ring, p)[0] > eps for p in P + mid):
            return True
    for p, q in edges(A):
        for r, s in edges(B):
            h = seg_isect(p, q, r, s)
            if h and eps / dist(p, q) < h[0] < 1 - eps / dist(p, q) and eps / dist(r, s) < h[1] < 1 - eps / dist(r, s):
                return True
    return False
