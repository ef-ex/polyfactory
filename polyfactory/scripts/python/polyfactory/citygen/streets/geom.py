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
