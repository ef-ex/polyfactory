"""G1 patterns made directly as geometry: "radial" and "natural". A pattern is f(outline, options) -> [{"name", "points", "template", "step"}].

radial: rings around a centre and straight spokes, clipped to the outline. Spokes split outwards, so the arc between two stays near the ring spacing.
natural: the cell edges of a Voronoi diagram of Poisson-disk points, each edge bent a little. The points come from a hash of their lattice cell, so
the same seed gives the same points and a small move of the outline does not change the points far from it.
"""
import math

from .geom import area, clip_line, dist, inside, length, nearest, point_at, seg_isect, sub_line, unit

SAGITTA = 0.25  # largest distance between a ring and its chord (m)
ARC_TOL = 0.25  # the arc between two spokes at the middle ring is within this share of ring_spacing
SPLIT = 1.6  # a spoke is added between two when their arc passes this many ring spacings
DISK = 0.72  # Poisson-disk distance as a fraction of `block`: it gives a median cell size of about `block`
LLOYD = 10  # relaxation steps at regularity 1
SHORT = 0.3  # Voronoi corners closer than this many blocks become one corner
BEND_TURN = 12  # degrees: a bent edge has so many segments that no vertex turns more than this (the bow turns fastest at its ends, 2 pi^2 bend per edge length)
SQUARE_STEPS = 32  # segments of the bend that squares an end to the outline: with fewer, a vertex of it turns more than BEND_TURN
SNAP = 0.3  # a corner that lies this close to the outline (in blocks) moves onto it


# --- radial -----------------------------------------------------------------------------------------
def rings(o, rmax):
    """[(k, radius)]: ring 0 is the plaza ring (when plaza > 0), ring k is at k times ring_spacing and outside the plaza."""
    sp, pl = o["ring_spacing"], o["plaza"]
    return ([(0, pl)] if pl > 0 else []) + [(k, k * sp) for k in range(1, int(rmax / sp) + 1) if k * sp > pl + 1e-9]


def splits(radii, n, o):
    """Indices into radii where the number of spokes doubles: a spoke is added between each two."""
    out, count = [], n
    for i, (_, r) in enumerate(radii):
        while o["spoke_split"] and i > 0 and r * 2 * math.pi / count > SPLIT * o["ring_spacing"]:
            out.append(i)
            count *= 2
    return out


def spokes_at(radii, n, o):
    """The number of spokes at each ring, for n spokes at the first ring."""
    sp = splits(radii, n, o)
    return [n * 2 ** sum(s <= i for s in sp) for i in range(len(radii))]


def radial(poly, o):
    sp, c = o["ring_spacing"], o["centre"]
    th0 = math.radians(o["angle"] or 0.0)
    rmax = max(dist(c, p) for p in poly)
    radii = rings(o, rmax)
    if not radii:
        return []
    mid = min(range(len(radii)), key=lambda i: (abs(radii[i][1] - rmax / 2), i))
    err = lambda n: abs(2 * math.pi * radii[mid][1] / spokes_at(radii, n, o)[mid] / sp - 1)  # how far the arc at the middle ring is from one ring spacing
    n = o["spokes"] or next((n for n in range(3, 400) if err(n) <= ARC_TOL), None) or min(range(3, 400), key=lambda n: (round(err(n), 6), n))  # the fewest spokes that fit: the centre is not crowded
    sps = splits(radii, n, o)
    fine = n * 2 ** len(sps)
    out, at = [], lambda r, a: (c[0] + r * math.cos(a), c[1] + r * math.sin(a))
    for k, r in radii:
        step = 2 * math.acos(max(0.0, 1 - SAGITTA / r)) if r > SAGITTA else math.pi
        m = fine * max(1, math.ceil(2 * math.pi / (fine * min(step, math.radians(6)))))  # a vertex at every spoke angle
        ring = [at(r, th0 + 2 * math.pi * i / m) for i in range(m)]
        ring.append(ring[0])
        parts = clip_line(poly, ring)
        if len(parts) == 1 and parts[0][1] == ring:  # a ring that lies whole inside is two streets: the cleaning needs open lines
            parts = [(0, ring[:m // 2 + 1]), (m // 2, ring[m // 2:])]
        out += [{"name": "g:radial:ring:%d:%d" % (k, i), "points": pts, "template": o["template"][0], "step": sp} for i, pts in parts]
    for j in range(fine):
        gen = 0 if j % 2 ** len(sps) == 0 else len(sps) - ((j & -j).bit_length() - 1)  # the doubling that made this spoke
        a = th0 + 2 * math.pi * j / fine
        for i, (_, pts) in enumerate(clip_line(poly, [at(radii[sps[gen - 1] if gen else 0][1], a), at(rmax + 1.0, a)])):
            out.append({"name": "g:radial:spoke:%d:%d" % (j, i), "points": pts, "template": o["template"][1], "step": sp})
    return out


# --- natural ------------------------------------------------------------------------------------------
def _hash(*v):
    """A number in [0, 1) from integers (splitmix64): the same on every Python."""
    x, m = 0x9E3779B97F4A7C15, (1 << 64) - 1
    for a in v:
        x = (x + (a & m) + 0x9E3779B97F4A7C15) & m
        x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & m
        x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & m
        x ^= x >> 31
    return x / 2.0 ** 64


def seed_points(lo, hi, block, seed):
    """{cell id: (x, z)}: Poisson-disk points in the box. One candidate per lattice cell (half a block wide) with a random place and a random
    priority from a hash of the cell; a candidate is kept when no kept candidate of higher priority is within DISK * block."""
    c, r = block / 2, DISK * block
    cand = []
    for i in range(math.floor(lo[0] / c), math.floor(hi[0] / c) + 1):
        for j in range(math.floor(lo[1] / c), math.floor(hi[1] / c) + 1):
            cand.append((-_hash(seed, i, j, 2), i, j, ((i + _hash(seed, i, j, 0)) * c, (j + _hash(seed, i, j, 1)) * c)))
    cand.sort()
    kept, bucket = {}, {}
    for _, i, j, p in cand:
        bx, bz = math.floor(p[0] / r), math.floor(p[1] / r)
        if not any(dist(p, q) < r for u in (-1, 0, 1) for v in (-1, 0, 1) for q in bucket.get((bx + u, bz + v), ())):
            kept[(i, j)] = p
            bucket.setdefault((bx, bz), []).append(p)
    return kept


def delaunay(pts):
    """Bowyer-Watson with neighbour links. pts: list of (x, z). Returns {triangle: (a, b, c) counter-clockwise}, {triangle: neighbours across ab, bc, ca
    (None on the border)} and {triangle: (x, z, r squared) of the circumcircle}, without the triangles of the outer frame. Each insertion walks to the
    triangle that holds the point and grows the hole from there, so a few thousand points take a second or so."""
    xs, zs = [p[0] for p in pts], [p[1] for p in pts]
    cx, cz, s = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2, 1000 * max(max(xs) - min(xs), max(zs) - min(zs), 1.0)
    n = len(pts)
    P = list(pts) + [(cx - 2 * s, cz - s), (cx + 2 * s, cz - s), (cx, cz + 2 * s)]
    T, N, C = {0: (n, n + 1, n + 2)}, {0: [None, None, None]}, {}
    orient = lambda a, b, p: (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

    def circle(t):
        a, b, c = (P[k] for k in T[t])
        d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
        if abs(d) < 1e-12:
            return (0.0, 0.0, math.inf)
        sa, sb, sc = a[0] ** 2 + a[1] ** 2, b[0] ** 2 + b[1] ** 2, c[0] ** 2 + c[1] ** 2
        ux = (sa * (b[1] - c[1]) + sb * (c[1] - a[1]) + sc * (a[1] - b[1])) / d
        uz = (sa * (c[0] - b[0]) + sb * (a[0] - c[0]) + sc * (b[0] - a[0])) / d
        return (ux, uz, (ux - a[0]) ** 2 + (uz - a[1]) ** 2)

    C[0] = circle(0)
    last, nid = 0, 1
    for k in sorted(range(n), key=lambda k: (math.floor(pts[k][1] / 50), pts[k][0] if math.floor(pts[k][1] / 50) % 2 == 0 else -pts[k][0])):  # snake order: short walks
        p, t = P[k], last
        for _ in range(4 * len(T) + 10):  # walk to the triangle that holds p
            a, b, c = (P[i] for i in T[t])
            nxt = next((N[t][e] for e, (u, v) in enumerate(((a, b), (b, c), (c, a))) if orient(u, v, p) < 0 and N[t][e] is not None), None)
            if nxt is None:
                break
            t = nxt
        bad, todo = {t}, [t]
        while todo:
            for m in N[todo.pop()]:
                if m is not None and m not in bad and (p[0] - C[m][0]) ** 2 + (p[1] - C[m][1]) ** 2 < C[m][2] * (1 - 1e-12):
                    bad.add(m)
                    todo.append(m)
        rim = [(T[b][e], T[b][(e + 1) % 3], N[b][e], b) for b in sorted(bad) for e in range(3) if N[b][e] not in bad]
        for b in bad:
            del T[b], N[b], C[b]
        start, end = {}, {}
        for u, v, out, old in rim:
            T[nid], N[nid], start[u], end[v] = (u, v, k), [out, None, None], nid, nid
            C[nid] = circle(nid)
            if out is not None:
                N[out][N[out].index(old)] = nid
            nid += 1
        for u, t in start.items():  # the new triangle (u, v, k) meets the one that starts at v along v-k, and the one that ends at u along k-u
            N[t][1], N[t][2] = start[T[t][1]], end[u]
        last = nid - 1
    keep = {t for t in T if max(T[t]) < n}
    return {t: T[t] for t in keep}, {t: [m if m in keep else None for m in N[t]] for t in keep}, {t: C[t] for t in keep}


def _centroid(cell):
    a = cx = cz = 0.0
    for p, q in zip(cell, cell[1:] + cell[:1]):
        w = p[0] * q[1] - q[0] * p[1]
        a, cx, cz = a + w, cx + (p[0] + q[0]) * w, cz + (p[1] + q[1]) * w
    return (cx / (3 * a), cz / (3 * a))


def relax(pts):
    """Every point whose Voronoi cell is closed moves to the centre of its cell (one Lloyd step)."""
    T, N, C = delaunay(pts)
    around = {}
    for t, tri in T.items():
        for k in tri:
            around.setdefault(k, []).append(t)
    out = list(pts)
    for k, ts in around.items():
        if all(m is not None for t in ts for m in N[t]):
            out[k] = _centroid([C[t][:2] for t in sorted(ts, key=lambda t: math.atan2(C[t][1] - pts[k][1], C[t][0] - pts[k][0]))])
    return out


def square_up(poly, pts, reach):
    """Bend the last `reach` m of a piece that ends on the outline so that it meets the outline at a right angle. The end stays where it is.
    A piece that would leave the outline when bent, or that already meets the outline near a right angle, stays as it is."""
    ring, L = poly + poly[:1], length(pts)
    reach = min(reach, L / 2)
    d, j, _, e = nearest(ring, pts[-1])
    if d > 1e-6 or reach < 1.0:
        return pts
    a, b = ring[j], ring[j + 1]
    tx, tz = (b[0] - a[0]) / dist(a, b), (b[1] - a[1]) / dist(a, b)
    ux, uz = (pts[-1][0] - pts[-2][0]) / dist(pts[-1], pts[-2]), (pts[-1][1] - pts[-2][1]) / dist(pts[-1], pts[-2])
    if abs(ux * tz - uz * tx) > 0.97:
        return pts
    n = (-tz, tx) if -tz * ux + tx * uz < 0 else (tz, -tx)  # the normal that points into the outline
    p0, q = point_at(pts, L - reach), point_at(pts, max(L - reach - 1.0, 0.0))
    k = dist(p0, q)
    p1 = (p0[0] + (p0[0] - q[0]) / k * reach / 3, p0[1] + (p0[1] - q[1]) / k * reach / 3)
    p2 = (e[0] + n[0] * reach / 3, e[1] + n[1] * reach / 3)
    bez = [tuple((1 - u) ** 3 * p0[i] + 3 * (1 - u) ** 2 * u * p1[i] + 3 * (1 - u) * u * u * p2[i] + u ** 3 * e[i] for i in (0, 1)) for u in (i / SQUARE_STEPS for i in range(1, SQUARE_STEPS + 1))]
    new = sub_line(pts, 0, L - reach) + bez[:-1] + [pts[-1]]
    kept = clip_line(poly, new)
    return new if len(kept) == 1 and len(kept[0][1]) == len(new) else pts  # a bend that crosses the outline is not used


def points(box, block, seed, regularity):
    """The Voronoi points for an outline with this bounding box (x0, z0, x1, z1): [cell id], [position]. A frame of 2.5 blocks round the box lets the cells at the outline close."""
    pad = 2.5 * block
    seeds = seed_points((box[0] - pad, box[1] - pad), (box[2] + pad, box[3] + pad), block, seed)
    ids = sorted(seeds)
    pts = [seeds[i] for i in ids]
    for _ in range(round(LLOYD * regularity)):
        pts = relax(pts)
    return ids, pts


def natural(poly, o):
    block, seed = o["block"][0], int(o["seed"])
    box = (min(p[0] for p in poly), min(p[1] for p in poly), max(p[0] for p in poly), max(p[1] for p in poly))
    ids, pts = points(box, block, seed, o["regularity"])
    T, N, C = delaunay(pts)
    root = {t: t for t in T}  # corners joined by a short edge become one corner at their mean

    def find(t):
        while root[t] != t:
            root[t] = t = root[root[t]]
        return t

    taken = set()
    for d, t, m in sorted((dist(C[t][:2], C[m][:2]), t, m) for t in T for m in N[t] if m is not None and t < m):  # shortest first; a corner joins one other at most, so no fan of 3 or more
        if d < SHORT * block and not {t, m} & taken:
            taken |= {t, m}
            root[m] = t
    group = {}
    for t in sorted(T):
        group.setdefault(find(t), []).append(C[t][:2])
    ring, near = poly + poly[:1], {}
    for r, g in group.items():  # a corner within SNAP blocks of the outline moves onto it: its edges then end at the outline, none leaves a stub of a few metres
        m = (sum(p[0] for p in g) / len(g), sum(p[1] for p in g) / len(g))
        d, _, _, x = nearest(ring, m)
        near[r] = (x, True) if d < SNAP * block else (m, False)
    at = {t: near[find(t)][0] for t in T}
    out, done = [], set()
    for t, tri in T.items():
        for e in range(3):
            m, u, v = N[t][e], tri[e], tri[(e + 1) % 3]
            if m is None or (m, t) in done:
                continue
            done.add((t, m))
            a, b = sorted((u, v), key=lambda k: ids[k])
            p, q = at[t], at[m]
            if (q[0] - p[0]) * (pts[b][1] - pts[a][1]) - (q[1] - p[1]) * (pts[b][0] - pts[a][0]) > 0:  # one direction per edge, whatever the order of the triangles
                p, q = q, p
            L = dist(p, q)
            if L < 1e-9 or max(p[0], q[0]) < box[0] or min(p[0], q[0]) > box[2] or max(p[1], q[1]) < box[1] or min(p[1], q[1]) > box[3]:
                continue
            if near[find(t)][1] and near[find(m)][1] and nearest(ring, ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))[0] < 1e-6:
                continue  # an edge along the outline is the outline
            name = "g:natural:%d_%d|%d_%d" % (ids[a] + ids[b])
            nseg = max(12, math.ceil(L / 20), math.ceil(2 * math.pi ** 2 * o["bend"] / math.radians(BEND_TURN)))
            amp = o["bend"] * L * (1 if _hash(seed, *ids[a], *ids[b]) < 0.5 else -1)  # bows to one side, sin squared: straight at both ends
            nx, nz = (q[1] - p[1]) / L, -(q[0] - p[0]) / L
            line = [(p[0] + (q[0] - p[0]) * i / nseg + nx * amp * math.sin(math.pi * i / nseg) ** 2, p[1] + (q[1] - p[1]) * i / nseg + nz * amp * math.sin(math.pi * i / nseg) ** 2) for i in range(nseg + 1)]
            parts = clip_line(poly, line)
            out += [{"name": name if len(parts) == 1 else "%s:%d" % (name, i), "points": part, "template": o["template"][0], "step": 0.4 * block} for i, (_, part) in enumerate(parts)]
    ends = {}
    for s in out:
        for e in (0, -1):
            ends[tuple(round(x, 3) for x in s["points"][e])] = ends.get(tuple(round(x, 3) for x in s["points"][e]), 0) + 1
    for s in out:  # an end that is alone on the outline meets it at a right angle; where two meet, they stay as they are
        alone = lambda e: ends[tuple(round(x, 3) for x in s["points"][e])] == 1
        pts = square_up(poly, s["points"], 0.3 * block) if alone(-1) else s["points"]
        s["points"] = square_up(poly, pts[::-1], 0.3 * block)[::-1] if alone(0) else pts
    return sorted(out, key=lambda s: s["name"])


# --- organic ------------------------------------------------------------------------------------------
STEP = 8.0  # m per trace step
ROOM = 0.4  # a seed needs this many lane spacings of free room half a spacing ahead of it
NEAR = 0.45  # a lane stops where a street runs parallel to it closer than this many spacings
PARALLEL = math.radians(30)  # "parallel" for NEAR
SHALLOW = math.radians(45)  # a lane never meets a street at less than this angle: it stops before it and is cut back
AHEAD = 0.3  # a lane looks this many spacings ahead and ends on a street that it would reach there
REACH = 0.6  # a lane that stops in the open ends on a street this many spacings away, if it can turn to it
JOINT = 0.35  # no two junctions closer than this many spacings: a lane ends on a junction nearby instead
SQUARE_GAP = 6  # by default a core gets one square per (6 spacings)^2 of its area: one for a small town (Baden, Moedling, Grinzing), ten for the Innere Stadt (1.8 km2 at 70 m)
SPREAD_NOISE = 0.8  # N6d: the squares are spread with this much noise (0.2 before), so their spacing is uneven as in the Innere Stadt
SQUARE_SIZE = (0.6, 1.4)  # N6d: a market square after the first is market times a seeded factor in this range (the first is market)
CROSSING = 0.35  # N6d: the chance that a square after the first has no market square: its lanes meet at a crossing (Innere Stadt: Hoher Markt, Freyung, Am Hof differ)
MAIN_BEND = 1.0  # N6d: a main lane turns from the way to its square by up to MAIN_BEND * jitter radians (0.4 before), so main lanes bend
EDGE_W = 2  # a square counts its distance to the outline twice when it is spread: the squares keep inside, away from the gates


def _rot(v, a):
    c, s = math.cos(a), math.sin(a)
    return (v[0] * c - v[1] * s, v[0] * s + v[1] * c)


def _ang(u, v):
    """The signed angle from u to v."""
    return math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])


def _dot(u, v):
    return u[0] * v[0] + u[1] * v[1]


def _meet_angle(h, s):
    """The angle (0 to pi/2) between a heading and the segment s."""
    a = abs(_ang(h, (s[1][0] - s[0][0], s[1][1] - s[0][1]))) % math.pi
    return min(a, math.pi - a)


def _noise(seed, p, wave):
    """Smooth value noise in [-1, 1] on a lattice `wave` m wide."""
    gx, gz = p[0] / wave, p[1] / wave
    i, j = math.floor(gx), math.floor(gz)
    sx, sz = (gx - i) ** 2 * (3 - 2 * (gx - i)), (gz - j) ** 2 * (3 - 2 * (gz - j))
    h = lambda a, b: 2 * _hash(seed, a, b, 7) - 1
    top, bot = h(i, j) + (h(i + 1, j) - h(i, j)) * sx, h(i, j + 1) + (h(i + 1, j + 1) - h(i, j + 1)) * sx
    return top + (bot - top) * sz


def _simplify(pts, tol=0.2):
    """Douglas-Peucker: the vertices that keep the line within tol m."""
    keep, todo = {0, len(pts) - 1}, [(0, len(pts) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a > 1:
            d, k = max((nearest([pts[a], pts[b]], pts[k])[0], k) for k in range(a + 1, b))
            if d > tol:
                keep.add(k)
                todo += [(a, k), (k, b)]
    return [pts[k] for k in sorted(keep)]


class _Streets:
    """Placed street segments in a bucket grid (segments longer than a cell are split), for crossing and distance queries."""

    def __init__(self, cell):
        self.cell, self.grid, self.segs = cell, {}, []

    def add(self, pts, sid):
        for p, q in zip(pts, pts[1:]):
            n = max(1, math.ceil(dist(p, q) / self.cell))
            for i in range(n):
                a = (p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n)
                b = q if i == n - 1 else (p[0] + (q[0] - p[0]) * (i + 1) / n, p[1] + (q[1] - p[1]) * (i + 1) / n)
                for c in self._cells(a, b, 0.0):
                    self.grid.setdefault(c, []).append(len(self.segs))
                self.segs.append((a, b, sid))

    def _cells(self, p, q, r):
        c = self.cell
        return [(i, j) for i in range(math.floor((min(p[0], q[0]) - r) / c), math.floor((max(p[0], q[0]) + r) / c) + 1)
                for j in range(math.floor((min(p[1], q[1]) - r) / c), math.floor((max(p[1], q[1]) + r) / c) + 1)]

    def near(self, p, q, r=0.0):
        return [self.segs[k] for k in sorted({k for c in self._cells(p, q, r) for k in self.grid.get(c, ())})]

    def hit(self, p, q, skip=0.5):
        """The first segment that pq crosses more than `skip` m from p: (distance from p, point, segment), or None."""
        best = None
        for s in self.near(p, q):
            h = seg_isect(p, q, s[0], s[1])
            if h and dist(p, h[2]) > skip and (best is None or dist(p, h[2]) < best[0]):
                best = (dist(p, h[2]), h[2], s)
        return best

    def close(self, p, r, skip=()):
        """The segments within r of p, with their distance, except those of the streets in skip."""
        return [(d, s) for s in self.near(p, p, r) if s[2] not in skip and (d := nearest(s[:2], p)[0]) < r]


class _Joints:
    """The junctions of a traced pattern in a bucket grid of r m: [point, arms]. A lane that reaches a street within r of a junction ends on it."""

    def __init__(self, r, four_way, rnd, open_edge):
        self.r, self.grid, self.four_way, self.rnd, self.open_edge = r, {}, four_way, rnd, open_edge

    def near(self, x, r=None):
        """The junction within r (default the grid size) of x, or None."""
        r = self.r if r is None else r
        cell = (math.floor(x[0] / self.r), math.floor(x[1] / self.r))
        near = [(dist(x, j[0]), j) for i in (-1, 0, 1) for k in (-1, 0, 1) for j in self.grid.get((cell[0] + i, cell[1] + k), ()) if dist(x, j[0]) < r]
        return min(near, key=lambda m: (m[0], m[1][0]))[1] if near else None

    def arm(self, x, arms=3):
        """One more arm at x: a new junction with `arms` arms, or one more at the junction there."""
        j = self.near(x, 1e-6)
        if j:
            j[1] += 1
        else:
            self.grid.setdefault((math.floor(x[0] / self.r), math.floor(x[1] / self.r)), []).append([x, arms])

    def snap(self, x, on_edge):
        """Where a lane that reaches x ends: x, the junction nearby, or None. A junction with 3 arms takes a fourth with the chance four_way
        (decided once per junction); on the open edge (no outline street) a lane does not end on a junction."""
        j = self.near(x)
        full = j and (j[1] >= 4 or j[1] == 3 and self.rnd(round(j[0][0] * 8), round(j[0][1] * 8), 9) >= self.four_way)
        return x if j is None else None if on_edge and self.open_edge or full else j[0]


def _field(lines, lo, hi, cell, decay, base=None, fold=2):
    """A tensor field from street lines (Chen 2008): every piece of a line adds the tensor (cos 2a, sin 2a) of its direction a, weighted by its
    length and by exp(-(d / decay)^2) at distance d. A tensor has no sign, so the directions of different lines add up instead of cancelling.
    Sampled on a raster of `cell` m; returns f(p) -> the major direction (radians, modulo pi), parallel to the nearby lines.
    base(p) -> an angle: a field of its own under the lines, as strong as a straight line at the distance `decay` (Chen 2008, basis fields).
    fold 4 makes a cross field (cos 4a, sin 4a): a line then sets its direction and the one at right angles alike, and f(p) is modulo pi / 2."""
    pieces = []
    for pts, w in lines:
        for p, q in zip(pts, pts[1:]):
            n, a = max(1, math.ceil(dist(p, q) / cell)), fold * math.atan2(q[1] - p[1], q[0] - p[0])
            pieces += [(p[0] + (q[0] - p[0]) * (i + 0.5) / n, p[1] + (q[1] - p[1]) * (i + 0.5) / n, w * dist(p, q) / n * math.cos(a), w * dist(p, q) / n * math.sin(a)) for i in range(n)]
    base0 = (sum(x[2] for x in pieces) * math.exp(-9), sum(x[3] for x in pieces) * math.exp(-9))  # far from every line: the mean direction
    nx, nz = math.ceil((hi[0] - lo[0]) / cell) + 1, math.ceil((hi[1] - lo[1]) / cell) + 1
    if base is None:
        T = [[list(base0) for _ in range(nz)] for _ in range(nx)]
    else:
        w = decay * math.sqrt(math.pi) * math.exp(-1)
        T = [[[w * f(fold * base((lo[0] + i * cell, lo[1] + j * cell))) for f in (math.cos, math.sin)] for j in range(nz)] for i in range(nx)]
    r = 3 * decay
    for x, z, c, s in pieces:
        for i in range(max(0, math.floor((x - r - lo[0]) / cell)), min(nx, math.ceil((x + r - lo[0]) / cell) + 1)):
            for j in range(max(0, math.floor((z - r - lo[1]) / cell)), min(nz, math.ceil((z + r - lo[1]) / cell) + 1)):
                g = math.exp(-((lo[0] + i * cell - x) ** 2 + (lo[1] + j * cell - z) ** 2) / decay ** 2)
                T[i][j][0] += g * c
                T[i][j][1] += g * s

    def at(p):
        u, v = min(max((p[0] - lo[0]) / cell, 0.0), nx - 1.001), min(max((p[1] - lo[1]) / cell, 0.0), nz - 1.001)
        i, j = int(u), int(v)
        fu, fv = u - i, v - j
        c, s = ((T[i][j][k] * (1 - fu) + T[i + 1][j][k] * fu) * (1 - fv) + (T[i][j + 1][k] * (1 - fu) + T[i + 1][j + 1][k] * fu) * fv for k in (0, 1))
        return math.atan2(s, c) / fold
    return at


def _trace(p, h, want, streets, edge, sp, turn, cross, snap, parallel=True, goal=None, steps=None, join_open=True, goal_r=None, goal_hit=False, land=None):
    """Grow a lane from p with heading h in steps of STEP m. Each step turns towards want(p, h) by at most `turn` radians (or turn(p)). The lane ends on the first
    street it crosses or sees AHEAD spacings in front of it, unless cross(segment) lets it go on, and it ends on the outline (`edge`). snap(x, on_edge)
    gives the point where it ends instead of x (a junction nearby), or None where it cannot end. It stops in the open where it would meet a street at
    less than SHALLOW, or (when `parallel`) where a street runs parallel to it closer than NEAR spacings. A lane with a goal ends on it there (or within goal_r m).
    It takes at most `steps` steps (default 12 spacings). With join_open false, a lane that stops in the open stays there (no join).
    With goal_hit, a street met within half a spacing of the goal ends the lane on the goal (a lane that runs on through a square meets the end of another
    there; not at a market square, where a lane ends on its ring). With land(q) false the lane stops in the open before q: a lane that runs along an edge
    crosses none, and at a corner it went on outside (N6d audit S-3).
    Returns (points, how it ends: "street", "outline" or None for the open, [(distance along it, point) where it crossed a street])."""
    pts, crossed, L, seen = [p], [], 0.0, {}

    def join():  # stopped in the open: end on the nearest street within REACH spacings ahead, square to it (Parish 2001, the local constraints)
        e = pts[-1]
        for d, s in sorted(streets.close(e, REACH * sp) if join_open else (), key=lambda m: (m[0], m[1][:2])):
            x = snap(nearest(s[:2], e)[3], False)
            if x and dist(e, x) > 1.0 and abs(_ang(h, unit(e, x))) < math.radians(60) and _meet_angle(unit(e, x), s) > SHALLOW and not edge.hit(e, x, 0.0):
                k = streets.hit(e, x, 0.0)
                if k is None or k[0] > dist(e, x) - 0.5:
                    return pts + [x], "street", crossed
        return pts, None, crossed

    for _ in range(steps or int(12 * sp / STEP)):
        cx = None
        t = turn(p) if callable(turn) else turn
        h = _rot(h, max(-t, min(t, _ang(h, want(p, h)))))
        q = (p[0] + h[0] * STEP, p[1] + h[1] * STEP)
        out, hit = edge.hit(p, q, 0.5 if L == 0 else 0.0), streets.hit(p, (p[0] + h[0] * (STEP + AHEAD * sp), p[1] + h[1] * (STEP + AHEAD * sp)))
        lawn = out if out and out[2][2] == "lawn" else hit and next((g for g in [edge.hit(p, hit[1], 0.0)] if g and g[2][2] == "lawn"), None)
        if lawn and (not hit or lawn[0] <= hit[0]):  # a lawn of flow stops a lane in the open, also before a street that it sees across the lawn: it joins a street nearby or stays open
            return join()
        if out and (not hit or out[0] <= hit[0]):
            x = snap(out[1], True)
            return (pts + [x], "outline", crossed) if x else (pts, None, crossed)
        if hit and goal_hit and dist(hit[1], goal) < max(STEP, 0.5 * sp):
            return pts + [goal], "street", crossed
        if hit:
            x = snap(hit[1], False)
            if x is None or _meet_angle(h, hit[2]) < SHALLOW:
                return join()
            if x is not hit[1] or not seen.setdefault(hit[2][2], cross(hit[2])):  # a junction nearby is where it ends; one decision per street met
                return pts + [x], "street", crossed
            if out and out[2][2] == "lawn":  # the lane crosses this street and the lawn's edge in one step: it stops here, it would go on inside the lawn (N6d fix 2, seed 9157)
                return join()
            if hit[0] <= STEP:
                cx = (L + hit[0], hit[1])
        if goal and dist(q, goal) < (goal_r or max(STEP, 0.5 * sp)):  # within half a spacing (goal_r): a lane that turns slowly would circle round the goal
            return pts + [goal], "street", crossed
        if parallel and any(_meet_angle(h, s) < PARALLEL for _, s in streets.close(q, NEAR * sp)):
            return join()
        if land and not land(q):
            return pts, None, crossed
        pts.append(q)
        if cx:  # only a crossing that the lane reaches counts: one past its last point would be a cut beyond its end
            crossed.append(cx)
        L, p = L + STEP, q
    return join()


def _spread(poly, ring, S, n, sp, rnd):
    """n more square points: each in turn the grid point (half a spacing) inside the outline that lies farthest from the squares so far and from
    the outline (EDGE_W counts the outline more), with a little noise from the seed (farthest point sampling)."""
    lo, hi = (min(q[0] for q in poly), min(q[1] for q in poly)), (max(q[0] for q in poly), max(q[1] for q in poly))
    cand = [(nearest(ring, q)[0], q) for i in range(math.ceil((hi[0] - lo[0]) / (0.5 * sp)) + 1) for j in range(math.ceil((hi[1] - lo[1]) / (0.5 * sp)) + 1)
            for q in [(lo[0] + i * 0.5 * sp, lo[1] + j * 0.5 * sp)] if inside(poly, q)]
    out = list(S)
    for _ in range(n if cand else 0):
        q = max(cand, key=lambda e: (min(min(dist(e[1], s) for s in out), EDGE_W * e[0]) * (1 + SPREAD_NOISE * (rnd(round(e[1][0]), round(e[1][1]), 12) - 0.5)), e[1]))[1]
        if min(dist(q, s) for s in out) < 0.25 * sp:  # no free place is left (the places lie half a spacing apart): fewer squares
            break
        out.append(q)
    return out[len(S):]


def organic(poly, o):
    """An old town core. Main lanes run from the gates (where drawn streets end inside, the given gate points, or points spread along the outline)
    towards the centre or the market square, gently curved (Parish 2001: major roads first). Minor lanes grow from them one after the other along a
    tensor field of the main lanes, the drawn streets and the outline (Chen 2008), from seeds about a lane spacing apart on both sides of every
    street. A lane ends on the first street it meets (a T junction); with the chance `four_way` it crosses it instead. Lanes keep their heading
    (`straightness`), stop before they run parallel and close to a street, and are cut back to their last crossing when they stop in the open.
    A lane that reaches a street within JOINT spacings of a junction ends on that junction, so no two junctions lie closer than that.
    The lane directions come from a tensor field and not from a plain direction field: a tensor (cos 2a, sin 2a) has no sign, so two lines at right angles or
    running opposite ways add up to one smooth field with a parallel and an across direction everywhere, the two families of an old core (Chen 2008).
    Several squares (N6c, the Innere Stadt): the squares are spread unevenly (SPREAD_NOISE), each market square has its own size (SQUARE_SIZE), and
    a square after the first has none with the chance CROSSING, so its lanes meet at a plain crossing (N6d). The squares are joined first, along their relative neighbourhood graph (it holds the
    minimum spanning tree and a few loops), and each gate lane runs to its nearest square, so the
    main lanes run from gate to gate past each other through the squares instead of all to one centre. With one square it is the old core: the first lane goes on
    through the centre to the gate opposite. With several squares the main lanes bend: their way to the square turns by up to MAIN_BEND * jitter radians of smooth noise (N6d; one
    square keeps 0.4, the small towns were tuned with it).
    Courtyard lanes (dead_ends): from seeds half way between the lane seeds of every street but the outline (no courtyard lane on the Ring, N6d), with that chance, a short lane (0.4 to 0.8
    spacings) that is kept only where it stops in the open: a dead end (marked "dead_end": the clean-up of area.py keeps it); no lane grows from it.
    Options (area options): block (lane spacing, 80 m), centre (the first square, default: the centroid), squares (a number, or a list of [x, z] points inside the
    outline; default one per (SQUARE_GAP spacings)^2 of area, at least 1, spread by _spread), market (side of an open square at each square in m, 0: none;
    if it does not fit, 0.8, 0.6 or 0.4 of it, else none, with a note), dead_ends (0 to 1, 0: the chance of a courtyard lane at a seed half way between two lane seeds),
    gates (default: 3 to 8 points spread along the outline, away from drawn streets that cross it; a number, or a list of [x, z] points), straightness (0 to 1, 0.7:
    how fast a lane may turn), regularity (0 to 1, 0.5: how far the main lanes and the outline set the lane directions), jitter (0 to 1, 0.3: noise in the
    directions and in the seed spacing), four_way (0 to 1, 0.25: the chance that a lane crosses a street, and that a 3-way junction takes a fourth arm), seed (1),
    template ([main, lane], default ["local_residential", "alley"]). Ids: g:organic:main:<k> (main lanes, <k>a for the lane on through the centre),
    g:organic:lane:<n>, g:organic:court:<n> (courtyard lanes), g:organic:market:<2 i or 2 i + 1> (the two halves of the market square at square i)."""
    if not all(0 <= o[k] <= 1 for k in ("regularity", "straightness", "jitter", "four_way", "dead_ends")) or o["market"] < 0:
        raise ValueError("regularity, straightness, jitter, four_way and dead_ends go from 0 to 1; market is a size in m (0: none)")
    sp, seed, jit = o["block"][0], int(o["seed"]), o["jitter"]
    rnd = lambda *k: _hash(seed, *k)
    ring = poly + poly[:1]
    c = tuple(o["centre"]) if o["centre"] is not None else _centroid(poly)
    if o["centre"] is None and not inside(poly, c):  # a bent outline: the inside point of a 24 x 24 raster nearest the centroid, as in flow
        lo, hi = (min(q[0] for q in poly), min(q[1] for q in poly)), (max(q[0] for q in poly), max(q[1] for q in poly))
        c = min((q for i in range(24) for j in range(24) if inside(poly, q := (lo[0] + (hi[0] - lo[0]) * (i + 0.5) / 24, lo[1] + (hi[1] - lo[1]) * (j + 0.5) / 24))),
                key=lambda q: (dist(q, c), q), default=c)
    if not inside(poly, c):
        raise ValueError("the centre lies outside the outline: give one inside it")
    if isinstance(o["squares"], list):
        S = [(float(q[0]), float(q[1])) for q in o["squares"]]
        if not S or not all(inside(poly, q) for q in S):
            raise ValueError("squares is a number or a list of [x, z] points inside the outline")
        c = S[0]
    else:
        n = max(1, round(area(poly) / (SQUARE_GAP * sp) ** 2)) if o["squares"] is None else int(o["squares"])
        if n < 1:
            raise ValueError("squares is a number of at least 1 or a list of [x, z] points inside the outline")
        S = [c] + _spread(poly, ring, [c], n - 1, sp, rnd)
        if len(S) < n:  # a valid option never raises: fewer squares, and a note
            o.get("notes", []).append({"kind": "gen_squares", "squares": n, "made": len(S),
                                        "msg": "%d squares do not fit inside the outline: made %d, a quarter spacing or more apart" % (n, len(S))})
    edge, streets = _Streets(0.5 * sp), _Streets(0.5 * sp)
    J = _Joints(JOINT * sp, o["four_way"], rnd, not o["outline_street"])
    joint, arm, snap = J.near, J.arm, J.snap
    edge.add(ring, "outline")
    out, seeds = [], []
    if o["outline_street"]:
        streets.add(ring, "outline")
    seeds.append(("outline", ring, (1,)))  # lanes from the edge fill what the lanes from inside leave; without the outline street they are open ends

    def place(name, pts, tpl, ends=(3, 3), crossed=(), sides=(1, -1)):
        out.append({"name": name, "points": [list(q) for q in _simplify(pts)], "template": tpl, "step": 0.5 * sp})
        streets.add(pts, name)
        seeds.append((name, pts, sides))
        for e, a in zip((pts[0], pts[-1]), ends):
            if a:
                arm(e, a)
        for x in crossed:
            arm(x, 4)

    drawn = [pts for line in sorted(o.get("drawn") or []) for _, pts in clip_line(poly, [tuple(q) for q in line])]  # sorted: the input order does not matter
    for k, pts in enumerate(drawn):
        streets.add(pts, "drawn:%d" % k)
        seeds.append(("drawn:%d" % k, pts, (1, -1)))
    starts = [(pts[e], unit(pts[1 if e == 0 else -2], pts[e]), 2) for pts in drawn for e in (0, -1) if nearest(ring, pts[e])[0] > 1e-6]  # a drawn street that ends inside goes on
    gates = o["gates"]
    if isinstance(gates, list):
        gp = [nearest(ring, g)[3] for g in gates]
    else:
        P, cr = length(ring), [e for pts in drawn for e in (pts[0], pts[-1]) if nearest(ring, e)[0] <= 1e-6]
        n = max(3, min(8, round(P / (8 * sp)))) if gates is None else int(gates)
        gp = [point_at(ring, P * (i + rnd(11)) / n) for i in range(n)]
        gp = [g for g in gp if gates is not None or all(dist(g, e) > 1.5 * sp for e in cr)]  # a drawn street that crosses the outline is a gate already
    for g in gp:
        _, j, _, _ = nearest(ring, g)
        a, b = ring[j], ring[j + 1]
        starts.append((g, (-(b[1] - a[1]) / dist(a, b), (b[0] - a[0]) / dist(a, b)), 3 if o["outline_street"] else 4))  # the outline runs counter-clockwise: its left is inside
    rings = {}  # square index -> the closed ring of its market square
    for i, sc in enumerate(S if o["market"] > 0 else ()):
        t = starts[0][0] if i == 0 and starts else S[0] if i else None
        a = math.atan2(t[1] - sc[1], t[0] - sc[0]) if t else 0.0
        square = lambda m: [tuple(sc[i] + _rot((x * m / 2, z * m / 2), a)[i] for i in (0, 1)) for x, z in ((1, 1), (-1, 1), (-1, -1), (1, -1))]
        fits = lambda q: all(inside(poly, x) for x in q) and not any(streets.hit(x, y, 0.0) for x, y in zip(q, q[1:] + q[:1]))  # inside, over no street or square
        want_m = o["market"] if i == 0 else 0.0 if rnd(i, 14) < CROSSING else o["market"] * (SQUARE_SIZE[0] + (SQUARE_SIZE[1] - SQUARE_SIZE[0]) * rnd(i, 13))
        m = next((m for m in (want_m * f for f in (1, 0.8, 0.6, 0.4)) if fits(square(m))), 0)
        if m < want_m:  # an outline too small or thin for the square: a smaller one, or none, and a note (never an error on a valid outline)
            o.get("notes", []).append({"kind": "gen_market", "market": o["market"], "made": m,
                                        "msg": "the market square of %.0f m does not fit inside the outline: %s" % (want_m, "made %.0f m" % m if m else "left out")})
        if m:
            sq = square(m)
            place("g:organic:market:%d" % (2 * i), sq[:3], o["template"][0], (2, 2), sides=(-1,))
            place("g:organic:market:%d" % (2 * i + 1), sq[2:] + sq[:1], o["template"][0], (0, 0), sides=(-1,))
            arm(sq[1], 2), arm(sq[3], 2)
            rings[i] = sq + sq[:1]
    starts = [st + (min(range(len(S)), key=lambda i: (dist(st[0], S[i]), i)), False) for st in starts]  # a gate lane runs to its nearest square
    links = []
    for i, j in sorted(((i, j) for i in range(len(S)) for j in range(i + 1, len(S))  # the squares are joined first, shortest first: the relative neighbourhood graph
                        if not any(max(dist(S[i], S[k]), dist(S[j], S[k])) < dist(S[i], S[j]) for k in range(len(S)))), key=lambda e: (dist(S[e[0]], S[e[1]]), e)):
        r = rings.get(i, [])
        p = next((x[2] for x in (seg_isect(S[i], S[j], u, v) for u, v in zip(r, r[1:])) if x), S[i])  # a link leaves a market square on its ring
        links.append((p, unit(S[i], S[j]), 3 if i in rings else 1, j, True))
    starts = links + starts
    turn = math.radians(1 + 6 * (1 - o["straightness"]))
    k = 0
    while starts:  # the main lanes: the links between the squares, then from the gates to their squares
        p, h, a0, t, link = starts.pop(0)
        g0 = S[t]
        main = [s["points"] for s in out if ":main:" in s["name"]]

        def want(q, _, main=main, g0=g0, link=link):  # towards the square; a gate lane bends towards the nearest main lane already made (Parish 2001: a road joins a road nearby)
            v, near = unit(q, g0) if dist(q, g0) > 1e-9 else (1.0, 0.0), None if link else min((nearest(m, q) for m in main), default=None)
            w = min(1.0, max(0.0, 1.5 - near[0] / sp)) if near and near[0] > 1e-9 else 0.0  # from 1.5 spacings on, fully at one half
            v = (v[0] + w * (near[3][0] - q[0]) / near[0], v[1] + w * (near[3][1] - q[1]) / near[0]) if w else v
            return _rot(v, (MAIN_BEND if len(S) > 1 else 0.4) * jit * _noise(seed + 1, q, 4 * sp))  # one square (a small town): the N6c bend
        reach = lambda q, g0=g0: max(turn, 2 * STEP / max(dist(q, g0), STEP))  # near the square a main lane may turn as fast as it must to get there, so it does not circle round it
        pts, end, _ = _trace(p, h, want, streets, edge, sp, reach, lambda s: False, snap, parallel=False, goal=g0, goal_hit=len(S) > 1 and t not in rings,
                              goal_r=STEP if any(g0 in (tuple(m[0]), tuple(m[-1])) for m in main) else None)  # a later lane ends at a square only if it passes right by it
        if end is not None and length(pts) > 0.35 * sp:
            place("g:organic:main:%d" % k, pts, o["template"][0], (a0, 1 if pts[-1] == g0 else 3 if end == "street" or o["outline_street"] else 4))
            if not main and starts and pts[-1] == c and len(S) == 1:  # one square: the first lane goes on through the centre to the gate opposite, the main axis of the town
                g = max(starts, key=lambda st: _dot(unit(p, c), unit(c, st[0])))
                starts.remove(g)
                more, end, _ = _trace(c, unit(p, c), lambda q, _: unit(q, g[0]) if dist(q, g[0]) > 1e-9 else (1.0, 0.0), streets, edge, sp, turn, lambda s: False, snap, parallel=False)
                if end is not None:
                    place("g:organic:main:%da" % k, more, o["template"][0], (1, 3 if end == "street" or o["outline_street"] else 4))
        k += 1
    lo, hi = (min(q[0] for q in poly) - sp, min(q[1] for q in poly) - sp), (max(q[0] for q in poly) + sp, max(q[1] for q in poly) + sp)
    major = _field([(s["points"], 1.0) for s in out] + [(pts, 1.0) for pts in drawn] + [(ring, 0.5)], lo, hi, 0.5 * sp, sp * (0.8 + 9.2 * o["regularity"] ** 2))
    field = lambda q: major(q) + jit * math.radians(45) * _noise(seed + 2, q, 2 * sp)
    turn = math.radians(1 + 12 * (1 - o["straightness"]))
    axes = lambda q: [(math.cos(field(q) + f), math.sin(field(q) + f)) for f in (0, math.pi / 2, math.pi, 1.5 * math.pi)]
    want = lambda q, h: max(axes(q), key=lambda v: v[0] * h[0] + v[1] * h[1])
    n = 0

    def grow(name, pts, sides, L, s, court):
        """The lanes from the seed s m along a street (on the given sides); a courtyard lane (court) is only kept where it stops in the open."""
        nonlocal n
        q = point_at(pts, s)
        t = unit(point_at(pts, max(0.0, s - 1)), point_at(pts, min(L, s + 1)))
        for side in sides:
            d = max(axes(q), key=lambda v: side * (t[0] * v[1] - t[1] * v[0]))  # the axis that leaves the street most steeply on this side
            r = (q[0] + d[0] * 0.5 * sp, q[1] + d[1] * 0.5 * sp)
            if side * (t[0] * d[1] - t[1] * d[0]) < math.sin(math.radians(50)) or not inside(poly, r) or joint(q) or streets.close(r, ROOM * sp, {name}):
                continue
            n += 1
            if court and rnd(n, 6) >= o["dead_ends"]:
                continue
            cross = lambda seg, n=n, k=[0]: (k.__setitem__(0, k[0] + 1) or seg[2] != "outline" and not seg[2].startswith("g:organic:market")
                                             and rnd(n, k[0], 5) < o["four_way"])
            lane, end, crossed = _trace(q, d, want, streets, edge, sp, turn, cross, snap,
                                        steps=max(2, round(sp * (0.4 + 0.4 * rnd(n, 7)) / STEP)) if court else None, join_open=not court)
            if court:  # short, no join where it stops: a dead end, or nothing (a lane to a street here would split the block)
                if end is None and length(lane) > 0.35 * sp:
                    place("g:organic:court:%d" % n, lane, o["template"][1], (3 if name != "outline" or o["outline_street"] else 4, 0), [x for _, x in crossed], sides=())
                    out[-1]["dead_end"] = True
                continue
            if end is None:  # it stopped in the open: back to its last crossing, which is its end now
                lane, crossed, end = (sub_line(lane, 0, crossed[-1][0]), crossed[:-1], "street") if crossed else ([], [], None)
            if end and length(lane) > 0.35 * sp:
                place("g:organic:lane:%d" % n, lane, o["template"][1], (3 if name != "outline" or o["outline_street"] else 4, 4 if end == "outline" and not o["outline_street"] else 3),
                      [x for _, x in crossed])

    while seeds and n < 20000:
        name, pts, sides = seeds.pop(0)
        L, s = length(pts), sp * (0.5 + jit * (rnd(len(out), 3) - 0.5))
        while s < L - 0.25 * sp:
            grow(name, pts, sides, L, s, False)
            s, last = s + sp * (1 + jit * (rnd(n, 4, round(s)) - 0.5)), s
            if o["dead_ends"] and name != "outline" and (last + s) / 2 < L - 0.25 * sp:  # courtyard lanes from seeds half way between the lane seeds, not from the outline (N6d)
                grow(name, pts, sides, L, (last + s) / 2, True)
    return out


# --- flow (natural) -----------------------------------------------------------------------------------
SWING = math.radians(35)  # the rotation noise turns the flow by up to about this much: a flow, not a maze
CURVE_K = 0.53  # turn per metre of a flow street for a rotation noise of amplitude 1 rad and wavelength 1 m (measured on 1.4 km squares, n6c/REPORT.md)
MAJOR_TURN = math.radians(6)  # the most a flow street turns per trace step: enough to follow the field, too little to wiggle
LINK_TURN = math.radians(4)
SEED_ROOM = 0.8  # a new flow street starts where no street is closer than this many `across` spacings (Jobard and Lefer: d_sep)
LINK_ROOM = 0.5  # a cross street needs this many `along` spacings of room from the next cross street in the same gap
FAN_STEP = math.radians(50)  # the angle between two streets of a fan at its point: the flow adds more between them as they part
FAN_SPREAD = math.radians(75)  # a fan opens this far to each side of the flow, both ways along it
FAN_REACH = 3  # the radial field of a fan reaches this many `along` spacings (Chen 2008, a radial basis field): farther out the flow takes over
FAN_RING = 0.35  # the roundabout at a fan point has a radius of this many `across` spacings (OSM: the Prater paths meet at small roundabouts of 10 to 15 m)


def _long_axis(poly):
    """The direction (radians) of the long axis of the outline: the main axis of its border points, sampled every 5 m."""
    ring = poly + poly[:1]
    L = length(ring)
    P = [point_at(ring, L * i / max(4, round(L / 5))) for i in range(max(4, round(L / 5)))]
    mx, mz = sum(p[0] for p in P) / len(P), sum(p[1] for p in P) / len(P)
    sxx, szz, sxz = (sum((p[0] - mx) ** 2 for p in P), sum((p[1] - mz) ** 2 for p in P), sum((p[0] - mx) * (p[1] - mz) for p in P))
    return 0.5 * math.atan2(2 * sxz, sxx - szz)


def flow(poly, o):
    """Natural streets: long flow streets that follow a smooth field side by side, linked by fewer, shorter cross streets, so the blocks are
    long along the flow (Hannes, 2026-12-17, the Prater south-east of Praterstern). After Chen 2008: a base direction (`angle`) that a
    low-frequency rotation noise bends (`curvature`), under a cross field of the drawn streets and the outline street: near a drawn street the
    flow runs along it or square to it, whichever is nearer the base direction. The flow streets are
    evenly spaced streamlines (Jobard and Lefer 1997, as Chen 2008 places its hyperstreamlines): the first runs through the middle, each new
    one starts `across` m beside a placed street where there is room, both ways, and stops at the outline, at a street, or where it comes
    closer than NEAR spacings to a street beside it. Cross streets follow the minor direction from a flow street to the next one (a T),
    from candidate points every `along` m on alternate sides, each kept with the chance `links`; with the chance four_way one goes on over
    the street that it meets. The lanes are traced with the tracer of the organic pattern (_trace). In a zone, the borders of the higher
    zones (o["holes"]) stop the streets like the outline.
    Options: block ([across, along], default [70, 170]; one number B is [0.6 B, 1.7 B]: blocks of about B), angle (degrees, default the long
    axis of the outline), curvature (degrees the flow turns per 100 m, 10), links (0 to 1, 0.8), four_way (0 to 1, 0.25), jitter (0 to 1,
    0.3: noise in the cross street spacing), seed (1), template ([flow, cross], default local_residential), fans (a list of [x, z] points, for
    example the end of a drawn street: a small roundabout of FAN_RING `across` round each point, and streets that fan out from it round the
    flow, FAN_STEP apart; the field turns radial near the point and gives way to the flow over FAN_REACH `along`; Chen 2008, radial basis field.
    Wide templates crowd the roundabout: the build then drops some of its streets; the Prater paths use "alley". All roundabouts are placed before the rays,
    and a ray that ends on another street (the next roundabout) may be shorter than `along`), guides (a list of lines of [x, z] points that turn the field like a drawn street but are no street: a river, N7), lawns (a list of polygons of [x, z] points: open land, N6d. No
    street starts or runs inside a lawn: a street that meets a lawn stops there in the open and the clean-up cuts it back to its last junction, so the curving
    streets that pass the lawn bound it. Chen 2008 treats parks the same way, as regions that the streamlines do not enter).
    Ids: g:natural:flow:<k>, g:natural:link:<n>, g:natural:fan:<2 i or 2 i + 1> (the two halves of the roundabout of fan i)."""
    if not all(0 <= o[k] <= 1 for k in ("links", "four_way", "jitter")) or not 0 <= o["curvature"] <= 60:
        raise ValueError("links, four_way and jitter go from 0 to 1; curvature goes from 0 to 60 degrees per 100 m")
    fans = [(float(p[0]), float(p[1])) for p in o["fans"] or []]
    lawns = [[(float(p[0]), float(p[1])) for p in L] for L in o["lawns"] or []]
    if any(len(L) < 3 for L in lawns):
        raise ValueError("a lawn is a list of at least three [x, z] points")
    if any(not inside(poly, p) and nearest(poly + poly[:1], p)[0] > 1.0 for p in fans):
        raise ValueError("a fan point lies outside the outline")
    across, along = o["block"]
    seed = int(o["seed"])
    rnd = lambda *k: _hash(seed, *k)
    ring = poly + poly[:1]
    th0 = math.radians(o["angle"]) if o["angle"] is not None else _long_axis(poly)
    curv = math.radians(o["curvature"]) / 100  # radians per m
    wave = min(1000.0, max(along, SWING * CURVE_K / curv)) if curv else 1000.0  # the turn per m is CURVE_K * amp / wave
    amp = min(2 * SWING, curv * wave / CURVE_K)  # a curvature that needs more swing than this comes from the drawn streets, not from the noise
    drawn = [pts for line in sorted(o.get("drawn") or []) for _, pts in clip_line(poly, [tuple(q) for q in line])]
    lo, hi = (min(q[0] for q in poly) - across, min(q[1] for q in poly) - across), (max(q[0] for q in poly) + across, max(q[1] for q in poly) + across)
    reach = FAN_REACH * along

    base = lambda q: th0 + amp * _noise(seed + 3, q, wave)
    guides = [[tuple(q) for q in g] for g in sorted(o.get("guides") or [])]  # lines that turn the flow but are no street (a river bank, N7)
    cross = _field([(pts, 1.0) for pts in drawn + guides] + ([(ring, 0.5)] if o["outline_street"] else []), lo, hi, 0.5 * across, 2 * across, base=base, fold=4)
    flow0 = lambda q: (lambda b, f: f + math.pi / 2 * round((b - f) / (math.pi / 2)))(base(q), cross(q))  # of the two cross directions, the one nearer the base

    def field(q):
        """The flow direction, turned towards the rays of each fan near it (a radial basis field, Chen 2008; tensors, so a ray and its reverse add up)."""
        if not fans:
            return flow0(q)
        a = flow0(q)
        c, s = math.cos(2 * a), math.sin(2 * a)
        for f in fans:
            w = 3 * math.exp(-(dist(q, f) / reach) ** 2) if dist(q, f) > 1e-6 else 0.0
            r = 2 * math.atan2(q[1] - f[1], q[0] - f[0])
            c, s = c + w * math.cos(r), s + w * math.sin(r)
        return math.atan2(s, c) / 2
    axis = lambda q, f: (lambda a: max(((math.cos(a), math.sin(a)), (-math.cos(a), -math.sin(a))), key=lambda v: v[0] * f[0] + v[1] * f[1]))
    major = lambda q, h: axis(q, h)(field(q))
    minor = lambda q, h: axis(q, h)(field(q) + math.pi / 2)
    edge, streets = _Streets(0.5 * across), _Streets(0.5 * across)
    J = _Joints(JOINT * across, o["four_way"], rnd, not o["outline_street"])
    holes = [h for h in o.get("holes") or [] if any(inside(poly, q) for q in h) or any(inside(h, q) for q in poly)]
    edge.add(ring, "outline")
    for h in holes:  # a higher zone: its border stops the streets like the outline, so they end at the seam and not as cut stubs
        edge.add(h + h[:1], "outline")
    for L in lawns:  # a lawn stops a street in the open: the clean-up cuts it back, so the streets that pass the lawn bound it
        edge.add(L + L[:1], "lawn")
    within = lambda q: inside(poly, q) and not any(inside(h, q) for h in holes + lawns)
    on_land = lambda q: inside(poly, q) or nearest(poly + poly[:1], q)[0] < 0.5
    if o["outline_street"]:
        streets.add(ring, "outline")
    for k, pts in enumerate(drawn):
        streets.add(pts, "drawn:%d" % k)
    out, flows, links, open_ends = [], [], {}, []
    steps = int(2 * max(dist(p, q) for p in poly for q in poly) / STEP) + 1

    def place(name, pts, tpl, ends, crossed=()):
        out.append({"name": name, "points": [list(q) for q in _simplify(pts)], "template": tpl, "step": across})
        streets.add(pts, name)
        for e, a in zip((pts[0], pts[-1]), ends):
            if a:
                J.arm(e, a)
        for x in crossed:
            J.arm(x, 4)

    end_arms = lambda end: 3 if end == "street" or end == "outline" and o["outline_street"] else 4 if end == "outline" else 0

    def through(r):
        """The flow street through r, traced both ways."""
        f = field(r)
        d = (math.cos(f), math.sin(f))
        # a way whose first step leaves the land stays at r, open: the trace skips an edge within 0.5 m of its start, so a seed beside a lawn would run into it (N6d audit B-2)
        go = lambda d: _trace(r, d, major, streets, edge, across, MAJOR_TURN, lambda s: False, J.snap, steps=steps, join_open=False, land=on_land) if within((r[0] + STEP * d[0], r[1] + STEP * d[1])) else ([r], None, [])
        (a, ea, _), (b, eb, _) = go(d), go((-d[0], -d[1]))
        return b[::-1] + a[1:], eb, ea

    c = _centroid(poly)
    if not within(c):  # a bent outline: the inside point of a 24 x 24 raster nearest the centroid
        c = min((q for i in range(24) for j in range(24) if within(q := (lo[0] + (hi[0] - lo[0]) * (i + 0.5) / 24, lo[1] + (hi[1] - lo[1]) * (j + 0.5) / 24))),
                key=lambda q: (dist(q, c), q), default=c)
    todo = [c]
    queue = [pts for pts in drawn] + [ring] + [h + h[:1] for h in holes]
    k = 0
    r0 = across / (2 * math.sin(FAN_STEP / 2))  # where two rays of a fan lie `across` apart; up to there they may run closer than NEAR
    rr = {}  # fan index -> the radius of its roundabout (0: none, it did not fit)
    for i, f in enumerate(fans):  # the roundabouts of all fans first, so that the rays of one fan do not leave no room for the next roundabout
        r = FAN_RING * across
        ring_f = [(f[0] + r * math.cos(t * math.pi / 8), f[1] + r * math.sin(t * math.pi / 8)) for t in range(17)]
        rr[i] = r if all(within(q) for q in ring_f) and not any(streets.close(q, 0.25 * across) for q in ring_f) else 0.0
        if rr[i]:  # two halves, as the organic market squares: no closed street
            place("g:natural:fan:%d" % (2 * i), ring_f[:9], o["template"][1], (0, 0))
            place("g:natural:fan:%d" % (2 * i + 1), ring_f[8:], o["template"][1], (0, 0))
    for i, f in enumerate(fans):  # then the rays of each fan, opening round the flow; then the flow fills the gaps
        b, n = th0 + amp * _noise(seed + 3, f, wave), int(FAN_SPREAD / FAN_STEP)
        for a in [b + side * math.pi + j * FAN_STEP for side in (0, 1) for j in range(-n, n + 1)]:
            d = (math.cos(a), math.sin(a))
            p = (f[0] + rr[i] * d[0], f[1] + rr[i] * d[1])
            if not within((p[0] + STEP * d[0], p[1] + STEP * d[1])):
                continue
            near, e0, _ = _trace(p, d, major, streets, edge, across, MAJOR_TURN, lambda s: False, J.snap, parallel=False, steps=math.ceil(r0 / STEP), join_open=False, land=on_land)
            if e0 is None and len(near) > 1:
                far, e0, _ = _trace(near[-1], unit(near[-2], near[-1]), major, streets, edge, across, MAJOR_TURN, lambda s: False, J.snap, steps=steps, join_open=False, land=on_land)
                near += far[1:]
            if length(near) < (across if e0 == "street" else along):  # a ray to another street (a path to the next roundabout) may be short
                continue
            on = any(nearest(seg[:2], p)[0] < 0.5 for seg in streets.near(p, p, 0.5))
            place("g:natural:flow:%d" % k, near, o["template"][0], (3 if on else 0, end_arms(e0)))
            flows.append(near)
            open_ends.append((False, e0 is None))
            k += 1
            queue.insert(0, near)
    while todo or queue:
        if todo:
            r = todo.pop(0)
            if not within(r) or streets.close(r, SEED_ROOM * across) or min(nearest(h + h[:1], r)[0] for h in [poly] + holes) < 0.5 * across:
                continue
            pts, e0, e1 = through(r)
            if length(pts) < along:
                continue
            place("g:natural:flow:%d" % k, pts, o["template"][0], (end_arms(e0), end_arms(e1)))
            flows.append(pts)
            open_ends.append((e0 is None, e1 is None))
            k += 1
            queue.insert(0, pts)  # the new street seeds its neighbours first: the streets spread from the middle
            continue
        line = queue.pop(0)
        L, s = length(line), 0.5 * across
        while s < L:
            q = point_at(line, s)
            f = field(q)
            todo += [(q[0] - side * across * math.sin(f), q[1] + side * across * math.cos(f)) for side in (1, -1)]
            s += 0.5 * across
    names = ["g:natural:flow:%d" % i for i in range(len(flows))] + ["drawn:%d" % i for i in range(len(drawn))] + ["outline"]
    root = {m: m for m in names}

    def find(m):
        while root[m] != m:
            root[m] = m = root[root[m]]
        return m

    def link(M, name, s, side, n, forced=False, other=False):
        """A cross street from the point s along M (named name) to the side (1: left), traced along the minor direction. True if it is made.
        forced: without the room check and on any junction; other: only if it joins a part of the network that M is not in."""
        L = length(M)
        if not 0.0 <= s <= L:
            return False  # past an end: a ray shorter than 1.5 `across` (N6d) gave a point before its start, and a zero-length tangent (N6d audit M-1)
        q = point_at(M, s)
        t = unit(point_at(M, max(0.0, s - 1)), point_at(M, min(L, s + 1)))
        j = J.near(q)
        if j:
            if j[1] != 3 or not forced and rnd(n, 25) >= o["four_way"]:
                return False
            q = j[0]
        d = minor(q, (-side * t[1], side * t[0]))
        if any(inside(Lw, (q[0] + d[0] * STEP, q[1] + d[1] * STEP)) for Lw in lawns):
            return False  # no cross street that starts into a lawn: from a lawn's edge (the trace skips an edge within 0.5 m of its start) or from a stretch of an outline or drawn street over a lawn
        mid = (q[0] + d[0] * 0.5 * across, q[1] + d[1] * 0.5 * across)
        cell = (math.floor(mid[0] / along), math.floor(mid[1] / along))
        beside = any(abs(_dot((m[0] - mid[0], m[1] - mid[1]), d)) < 0.5 * across and abs(_dot((m[0] - mid[0], m[1] - mid[1]), t)) < LINK_ROOM * along
                     for a in (-1, 0, 1) for b in (-1, 0, 1) for m in links.get((cell[0] + a, cell[1] + b), ()))
        if side * (t[0] * d[1] - t[1] * d[0]) < math.sin(math.radians(50)) or not forced and beside:
            return False  # too steep to leave on this side, or a cross street of the same gap runs close beside it
        cross = lambda seg, c=[0]: (c.__setitem__(0, c[0] + 1) or seg[2] != "outline" and rnd(n, c[0], 26) < o["four_way"])
        lane, end, crossed = _trace(q, d, minor, streets, edge, across, LINK_TURN, cross, J.snap, land=on_land)
        if end is None:  # it stopped in the open: back to its last crossing, which is its end now
            lane, crossed, end = (sub_line(lane, 0, crossed[-1][0]), crossed[:-1], "street") if crossed else ([], [], None)
        if not end or length(lane) <= 0.35 * across:
            return False
        met = {g[2] for x in [lane[-1]] + [x for _, x in crossed] for _, g in streets.close(x, 0.5) if g[2] in root}
        if other and not {find(m) for m in met} - {find(name)}:
            return False  # a link that only joins its own part does not help
        for m in met:
            root[find(m)] = find(name)
        for x in [point_at(lane, length(lane) * (i + 0.5) / max(1, round(length(lane) / across))) for i in range(max(1, round(length(lane) / across)))]:
            links.setdefault((math.floor(x[0] / along), math.floor(x[1] / along)), []).append(x)  # the middle of each gap that it spans
        place("g:natural:link:%d" % n, lane, o["template"][1], (3, end_arms(end)), [x for _, x in crossed])
        return True

    sources = [(M, nm) for M, nm in zip(flows + drawn + [ring], names) if M is not ring or o["outline_street"]]
    n = 0
    for M, name in sources:
        L = length(M)
        s = along * rnd(round(M[0][0] * 8), round(M[0][1] * 8), 21)
        while s < L - 0.25 * across:
            n += 1
            side = 1 if M is ring or rnd(n, 22) < 0.5 else -1  # the outline runs counter-clockwise: its left is inside
            if rnd(n, 24) < o["links"]:
                link(M, name, s, side, n)
            s += along * (1 + o["jitter"] * (rnd(n, 23) - 0.5))
    for M, name, (a, b) in zip(flows, names, open_ends):  # an end in the open gets a cross street near it: the clean-up then cuts only a short tail
        for e, keep in ((0, a), (1, b)):
            for f in ((0.3, 0.6, 1.0, 1.5) if keep else ()):
                n += 2  # two numbers: one name for each side
                x = length(M) - f * across if e else f * across
                if link(M, name, x, 1, n - 1) and (link(M, name, x, -1, n, forced=True) or True) or link(M, name, x, -1, n - 1) and (link(M, name, x, 1, n, forced=True) or True):
                    break  # with the other side too where it can: the end is a T on a cross street, not a corner
    for _ in range(len(flows)):  # a part that no cross street joins to the rest gets one: no island of streets
        parts = {}
        for M, name in sources:
            parts.setdefault(find(name), []).append((M, name))
        if len(parts) < 2:
            break
        main = max(parts.values(), key=lambda p: (sum(length(M) for M, _ in p), p[0][1]))
        done = False
        for p in sorted(parts.values(), key=lambda p: p[0][1]):
            if p is main:
                continue
            for M, name in p:
                for f in sorted((i / 20 for i in range(1, 20)), key=lambda f: abs(f - 0.5)):  # from the middle out
                    for side in ((1,) if M is ring else (1, -1)):
                        n += 1
                        if not done and length(M) * f > 0.25 * across and link(M, name, length(M) * f, side, n, forced=True, other=True):
                            done = True
        if not done:
            break
    return out
