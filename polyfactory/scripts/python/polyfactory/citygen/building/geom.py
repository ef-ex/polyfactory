"""2D helpers on (x, z) tuples. A polygon is a list of points, not closed. Lots and footprints run counter-clockwise
(positive signed area with x right and z up), holes run clockwise. Copied in part from the streets package (not imported)."""
import math

EPS = 1e-6


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def edges(poly):
    return list(zip(poly, poly[1:] + poly[:1]))


def sarea(poly):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in edges(poly)) / 2


def area(poly):
    return abs(sarea(poly))


def bbox(poly):
    return min(p[0] for p in poly), min(p[1] for p in poly), max(p[0] for p in poly), max(p[1] for p in poly)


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


def point_seg(p, a, b):
    """Distance from point p to the segment ab."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dz * dz
    t = 0.0 if l2 == 0 else min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / l2))
    return dist(p, (a[0] + t * dx, a[1] + t * dz))


def seg_seg(p, q, r, s):
    """Smallest distance between segments pq and rs (0 if they touch or cross)."""
    if seg_isect(p, q, r, s):
        return 0.0
    return min(point_seg(p, r, s), point_seg(q, r, s), point_seg(r, p, q), point_seg(s, p, q))


def ring_dist(p, ring):
    return min(point_seg(p, a, b) for a, b in edges(ring))


def inside(poly, p):
    """True if p lies inside the polygon (even-odd rule; a point on the border counts either way)."""
    odd = False
    for a, b in edges(poly):
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < a[0] + (p[1] - a[1]) / (b[1] - a[1]) * (b[0] - a[0]):
            odd = not odd
    return odd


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


def contains(outer, inner, eps=EPS):
    """True if the polygon `inner` lies inside the polygon `outer` (touching the border is fine). Not a bounding box test:
    every piece of every inner edge, cut at all its contacts with the outer border, must lie inside, and no outer corner
    may lie strictly inside `inner`."""
    for a, b in edges(inner):
        ts = {0.0, 1.0}
        for c, d in edges(outer):
            h = seg_isect(a, b, c, d)
            if h:
                ts.add(min(1.0, max(0.0, h[0])))
        ts = sorted(ts)
        for t0, t1 in zip(ts, ts[1:]):
            tm = (t0 + t1) / 2
            m = (a[0] + tm * (b[0] - a[0]), a[1] + tm * (b[1] - a[1]))
            if not inside(outer, m) and ring_dist(m, outer) > eps:
                return False
    return not any(inside(inner, p) and ring_dist(p, inner) > eps for p in outer)


def tidy(poly, eps=1e-9):
    """The polygon without repeated points and without corners on a straight line."""
    out = []
    for p in poly:
        if not out or dist(p, out[-1]) > eps:
            out.append(p)
    while len(out) > 1 and dist(out[0], out[-1]) <= eps:
        out.pop()
    keep = True
    while keep and len(out) > 3:
        keep = False
        for i in range(len(out)):
            a, b, c = out[i - 1], out[i], out[(i + 1) % len(out)]
            if abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) <= eps * (dist(a, b) + dist(b, c)):
                del out[i]
                keep = True
                break
    return out


def offset_raw(poly, ds):
    """Mitre offset of a counter-clockwise polygon: edge i moves inward by ds[i], and neighbouring moved lines meet at a
    corner. Where two neighbours are parallel with different distances the corner becomes two points. An edge whose moved
    line runs backwards has vanished (a short edge at a sharp corner): it is dropped and its neighbours meet instead, until none
    is left. The result can still cross itself, and can have fewer points than the polygon."""
    lines = []
    for (a, b), d in zip(edges(poly), ds):
        e = dist(a, b)
        u = ((b[0] - a[0]) / e, (b[1] - a[1]) / e)
        lines.append(((a[0] - d * u[1], a[1] + d * u[0]), (b[0] - d * u[1], b[1] + d * u[0]), u))

    def corner(p, q):
        (sp, ep, up), (sq, _, uq) = p, q
        den = up[0] * uq[1] - up[1] * uq[0]
        if abs(den) < 1e-9:  # parallel: one point on a shared line, else a step across
            return [sq] if abs(up[0] * (sq[1] - sp[1]) - up[1] * (sq[0] - sp[0])) < 1e-12 else [ep, sq]
        s = ((sq[0] - sp[0]) * uq[1] - (sq[1] - sp[1]) * uq[0]) / den
        return [(sp[0] + s * up[0], sp[1] + s * up[1])]

    while len(lines) >= 3:
        cs = [corner(lines[i - 1], lines[i]) for i in range(len(lines))]
        back = lambda i: (cs[(i + 1) % len(cs)][0][0] - cs[i][-1][0]) * lines[i][2][0] + (cs[(i + 1) % len(cs)][0][1] - cs[i][-1][1]) * lines[i][2][1]
        worst = min(range(len(lines)), key=back)
        if back(worst) >= -1e-9:
            return [p for c in cs for p in c]
        del lines[worst]
    return []


def split_loops(pts):
    """Cut a closed polyline that crosses or touches itself into simple loops (any orientation, none with zero area)."""
    n = len(pts)
    seq = []
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        hits = [(h[0], h[2]) for j in range(n) if j != i and (j + 1) % n != i and (i + 1) % n != j and (h := seg_isect(a, b, pts[j], pts[(j + 1) % n]))]
        seq += [a] + [p for _, p in sorted(hits)]
    key = lambda p: (round(p[0], 7), round(p[1], 7))
    stack, at, loops = [], {}, []
    for p in seq:
        k = key(p)
        if k in at:
            loop = stack[at[k]:]
            for q in stack[at[k] + 1:]:
                del at[key(q)]
            del stack[at[k] + 1:]
            loops.append(loop)
        else:
            at[k] = len(stack)
            stack.append(p)
    loops.append(stack)
    return [t for t in (tidy(l) for l in loops) if len(t) >= 3 and area(t) > 1e-9]


def feasible(lot, ds, loop, eps=1e-7):
    """True if the loop lies in the lot and keeps at least ds[i] from lot edge i (distance to the edge segment)."""
    return contains(lot, loop, eps) and all(seg_seg(a, b, *e) >= d - eps for a, b in edges(loop) for e, d in zip(edges(lot), ds))


def inset(lot, ds):
    """The lot moved inward by ds[i] at edge i: the valid simple loops of the mitre offset, largest first (one or more
    pieces, or none). Every loop stays inside the lot and at least ds[i] from edge i. It is a subset of the exact inset:
    at a reflex corner of the lot the exact border is an arc and this one is the sharp corner of the two moved lines."""
    loops = [l if sarea(l) > 0 else None for l in split_loops(offset_raw(lot, ds))]
    return sorted((l for l in loops if l and feasible(lot, ds, l)), key=area, reverse=True)


def clip_half(pts, p, q, sign):
    """The part of a polygon on the side `sign` (1 or -1) of the line through p and q (Sutherland and Hodgman). For a polygon that
    is not convex the result can touch itself along the line; split_loops separates it."""
    side = lambda a: sign * ((q[0] - p[0]) * (a[1] - p[1]) - (q[1] - p[1]) * (a[0] - p[0]))
    out = []
    for a, b in edges(pts):
        sa, sb = side(a), side(b)
        if sa >= 0:
            out.append(a)
        if sa * sb < 0:
            out.append((a[0] + sa / (sa - sb) * (b[0] - a[0]), a[1] + sa / (sa - sb) * (b[1] - a[1])))
    return [x for i, x in enumerate(out) if i == 0 or dist(x, out[i - 1]) > 1e-9]


def cut(poly, p, q):
    """A counter-clockwise polygon cut by the line through p and q: the pieces on the left, then the pieces on the right."""
    out = []
    for sign in (1, -1):
        half = clip_half(poly, p, q, sign)
        out.append([l for l in split_loops(half) if sarea(l) > 0] if len(half) >= 3 else [])
    return out


def overlap(A, B, eps=EPS):
    """True if two polygons share area: two edges cross inside both, or a corner, an edge middle or the corner average of one
    lies strictly inside the other (more than eps from its border). Polygons that touch along an edge or at a corner do not overlap."""
    a, b = bbox(A), bbox(B)
    if a[0] >= b[2] - eps or b[0] >= a[2] - eps or a[1] >= b[3] - eps or b[1] >= a[3] - eps:
        return False
    for P, Q in ((A, B), (B, A)):
        pts = P + [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for p, q in edges(P)] + [(sum(p[0] for p in P) / len(P), sum(p[1] for p in P) / len(P))]
        if any(inside(Q, p) and ring_dist(p, Q) > eps for p in pts):
            return True
    for p, q in edges(A):
        for r, s in edges(B):
            h = seg_isect(p, q, r, s)
            # two edges that lie along each other with rounding noise cross at a tiny angle; that is a shared edge, not a crossing
            sin = abs((q[0] - p[0]) * (s[1] - r[1]) - (q[1] - p[1]) * (s[0] - r[0])) / (dist(p, q) * dist(r, s))
            if h and sin > 1e-7 and eps / dist(p, q) < h[0] < 1 - eps / dist(p, q) and eps / dist(r, s) < h[1] < 1 - eps / dist(r, s):
                return True
    return False
