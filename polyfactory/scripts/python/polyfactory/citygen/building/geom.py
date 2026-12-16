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
    every piece of every inner edge, cut at all its contacts with the outer border, must lie inside. That is enough for a
    simple `outer`: a closed curve inside it encloses only points of it."""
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
    return True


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


ARC = 6  # a half circle of a capsule end has this many tangent pieces


def capsule(a, b, d):
    """The edge ab grown by d on every side: a clockwise polygon, its round ends made of ARC tangent pieces each (so the polygon
    lies outside the true shape, never inside)."""
    e = dist(a, b)
    n = (-(b[1] - a[1]) / e, (b[0] - a[0]) / e)
    r, t0 = d / math.cos(math.pi / ARC / 2), math.atan2(n[1], n[0])
    cap = lambda c, t: [(c[0] + r * math.cos(t - math.pi * (j + .5) / ARC), c[1] + r * math.sin(t - math.pi * (j + .5) / ARC)) for j in range(ARC)]
    return [(a[0] + d * n[0], a[1] + d * n[1]), (b[0] + d * n[0], b[1] + d * n[1])] + cap(b, t0) + [(b[0] - d * n[0], b[1] - d * n[1]), (a[0] - d * n[0], a[1] - d * n[1])] + cap(a, t0 + math.pi)


def inset_round(lot, ds):
    """The lot minus the capsules of all its edges (edge i grown by ds[i]), as loops, largest first. The border is made of
    pieces of the capsule borders. Each capsule border is cut at all crossings, a piece is kept if its middle is inside the lot
    and not inside another capsule, and the kept pieces are linked into loops. Corners at a reflex lot corner are rounded
    (a polygon outside the true circle), so every loop keeps ds[i] from edge i. Slower than `inset` and no mitre corners."""
    caps = [capsule(a, b, d) if d > 1e-9 else None for (a, b), d in zip(edges(lot), ds)]
    segs = [(p, q, k) for k, ((a, b), c) in enumerate(zip(edges(lot), caps)) for p, q in (edges(c) if c else [(a, b)])]
    snap = {}

    def key(p):  # one key for points that differ by rounding noise
        c = (round(p[0] * 1e6), round(p[1] * 1e6))
        return next((snap[k] for k in ((c[0] + i, c[1] + j) for i in (0, -1, 1) for j in (0, -1, 1)) if k in snap), snap.setdefault(c, c))

    pcs = []  # kept pieces: (key of start, key of end, start, end)
    for a, b, k in segs:
        ts = sorted({0.0, 1.0} | {min(1.0, max(0.0, h[0])) for c, d, _ in segs if (c, d) != (a, b) and (h := seg_isect(a, b, c, d))})
        for t0, t1 in zip(ts, ts[1:]):
            p, q = [(a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])) for t in (t0, t1)]
            m = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
            if dist(p, q) > 1e-9 and (inside(lot, m) or ring_dist(m, lot) < 1e-7) and not any(c and j != k and inside(c, m) and ring_dist(m, c) > 1e-9 for j, c in enumerate(caps)):
                pcs.append((key(p), key(q), p, q))
    starts = {}
    for i, c in enumerate(pcs):
        starts.setdefault(c[0], []).append(i)
    turn = lambda i, j: math.atan2((pcs[i][3][0] - pcs[i][2][0]) * (pcs[j][3][1] - pcs[j][2][1]) - (pcs[i][3][1] - pcs[i][2][1]) * (pcs[j][3][0] - pcs[j][2][0]),
                                   (pcs[i][3][0] - pcs[i][2][0]) * (pcs[j][3][0] - pcs[j][2][0]) + (pcs[i][3][1] - pcs[i][2][1]) * (pcs[j][3][1] - pcs[j][2][1]))
    used, loops = set(), []
    for i0 in range(len(pcs)):
        if i0 in used:
            continue
        chain = [i0]
        used.add(i0)
        while pcs[chain[-1]][1] != pcs[i0][0]:
            nxt = [j for j in starts.get(pcs[chain[-1]][1], []) if j not in used]
            if not nxt:
                chain = []
                break
            chain.append(max(nxt, key=lambda j: turn(chain[-1], j)))  # the leftmost turn keeps a loop tight where two pieces of the region touch
            used.add(chain[-1])
        if chain:
            loops.append([pcs[j][2] for j in chain])
    return sorted((l for l in (tidy(l) for l in loops) if len(l) >= 3 and sarea(l) > 1e-9 and feasible(lot, ds, l)), key=area, reverse=True)


def inset(lot, ds):
    """The lot moved inward by ds[i] at edge i: the valid simple loops of the mitre offset, largest first (one or more
    pieces, or none). Every loop stays inside the lot and at least ds[i] from edge i. It is a subset of the exact inset:
    at a reflex corner of the lot the exact border is an arc and this one is the sharp corner of the two moved lines.
    The mitre offset goes wrong near short edges and near reflex corners with two different distances: a loop that is not
    valid is dropped. If any loop dropped out, `inset_round` runs too and the result with the larger loop wins."""
    loops = [l for l in split_loops(offset_raw(lot, ds)) if sarea(l) > 0]
    good = sorted((l for l in loops if feasible(lot, ds, l)), key=area, reverse=True)
    if len(good) < len(loops) or not good:
        alt = inset_round(lot, ds)
        if alt and (not good or area(alt[0]) > area(good[0])):
            return alt
    return good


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


def convex(poly):
    """True if a counter-clockwise polygon has no reflex corner."""
    return all((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) >= -1e-9 for a, b, c in zip(poly, poly[1:] + poly[:1], poly[2:] + poly[:2]))


def feret(poly):
    """The least width of a polygon: the smallest extent across one of its edge directions (exact for a convex polygon)."""
    best = None
    for a, c in edges(poly):
        L = ((c[0] - a[0]) ** 2 + (c[1] - a[1]) ** 2) ** 0.5
        n = (-(c[1] - a[1]) / L, (c[0] - a[0]) / L)
        w = max(p[0] * n[0] + p[1] * n[1] for p in poly) - min(p[0] * n[0] + p[1] * n[1] for p in poly)
        best = w if best is None else min(best, w)
    return best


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


def triangles(poly):
    """A simple polygon cut into counter-clockwise triangles by ear clipping. A point on a straight line or a repeated point adds no area."""
    p = tidy(list(poly if sarea(poly) > 0 else poly[::-1]))
    out = []
    cross = lambda a, b, c: (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
    while len(p) > 3:
        ears = [i for i in range(len(p)) if cross(p[i - 1], p[i], p[(i + 1) % len(p)]) > 1e-12 and not any(
            min(cross(p[i - 1], p[i], q), cross(p[i], p[(i + 1) % len(p)], q), cross(p[(i + 1) % len(p)], p[i - 1], q)) > 1e-12 for q in p if q not in (p[i - 1], p[i], p[(i + 1) % len(p)]))]
        i = ears[0] if ears else min(range(len(p)), key=lambda i: abs(cross(p[i - 1], p[i], p[(i + 1) % len(p)])))  # no ear: the point that adds the least area
        if ears:
            out.append([p[i - 1], p[i], p[(i + 1) % len(p)]])
        del p[i]
    return out + [p] if len(p) == 3 else out


def overlap_area(A, B):
    """The area that two simple polygons share (each is cut into triangles, every pair of triangles is clipped against each other)."""
    total = 0.0
    for s in triangles(A):
        for t in triangles(B):
            c = t
            for a, b in edges(s):
                c = clip_half(c, a, b, 1) if len(c) >= 3 else []
            total += sarea(c) if len(c) >= 3 else 0.0
    return total


BRIDGE = 2.5  # m: a line that crosses a wall 0.75 m thick at 17 degrees or more is inside it for less than this
LINE = 0.05  # m: a joist needs this much floor beside a corner, so a strip of floor narrower than 2 * LINE carries no joist


def chords(poly, d, s):
    """The pieces [t0, t1] of the line {p : p . n = s} (n is d turned left) that lie inside the polygon, t along d. A corner on the line counts as
    above it (half open), so a line through a corner is cut once."""
    n = (-d[1], d[0])
    ts = []
    for a, b in edges(poly):
        sa, sb = a[0] * n[0] + a[1] * n[1], b[0] * n[0] + b[1] * n[1]
        if (sa <= s) != (sb <= s):
            ta, tb = a[0] * d[0] + a[1] * d[1], b[0] * d[0] + b[1] * d[1]
            ts.append(ta + (s - sa) / (sb - sa) * (tb - ta))
    ts.sort()
    return list(zip(ts[::2], ts[1::2]))


def clear_span(poly, d, bearing, others=()):
    """The longest clear span along the direction d inside the slab polygon: the real distance, not a projection. A span runs from a bearing wall
    (or the slab edge) to the next bearing wall (or the slab edge). A wall that does not bear (`others`) does not end it when the line crosses
    the wall (the joists pass over it): a stretch of the line inside walls that is longer than BRIDGE runs along a wall, not across it,
    and ends the span like a bearing wall does (the line is then no joist line). The slab is cut by lines along d. The span of a line changes
    linearly between two corners of the slab or of a wall, so the longest span is on a line beside a corner, LINE from it. A strip of floor
    between two corners that is narrower than 2 * LINE is skipped: a gap of 0.1 m between a wall end and the slab edge is no place for a joist,
    and next to an edge that runs almost along d the length would grow without limit."""
    n = (-d[1], d[0])
    walls = list(bearing) + list(others)
    ev = sorted({round(p[0] * n[0] + p[1] * n[1], 9) for q in [poly] + walls for p in q})
    best = 0.0
    for e0, e1 in zip(ev, ev[1:]):
        if e1 - e0 < 2 * LINE:
            continue
        for s in (e0 + LINE, e1 - LINE):
            sup = sorted(c for w in bearing for c in chords(w, d, s))
            solid = []  # the stretches of the line inside walls, joined where they touch
            for c0, c1 in sorted(c for w in walls for c in chords(w, d, s)):
                if solid and c0 <= solid[-1][1] + 1e-9:
                    solid[-1][1] = max(solid[-1][1], c1)
                else:
                    solid.append([c0, c1])
            stop = sup + [c for c in solid if c[1] - c[0] > BRIDGE]
            for a, b in chords(poly, d, s):
                at, free = a, []  # the stretches of this line inside the slab and outside every wall
                for c0, c1 in solid:
                    if c1 > at and c0 < b:
                        if c0 > at + 1e-9:
                            free.append((at, c0))
                        at = max(at, c1)
                if b > at + 1e-9:
                    free.append((at, b))
                for x0, x1 in free:
                    left = max([a] + [c1 for c0, c1 in stop if c1 <= x0 + 1e-9])
                    right = min([b] + [c0 for c0, c1 in stop if c0 >= x1 - 1e-9])
                    best = max(best, right - left)
    return best
