"""G1 patterns made directly as geometry: "radial" and "natural". A pattern is f(outline, options) -> [{"name", "points", "template", "step"}].

radial: rings around a centre and straight spokes, clipped to the outline. Spokes split outwards, so the arc between two stays near the ring spacing.
natural: the cell edges of a Voronoi diagram of Poisson-disk points, each edge bent a little. The points come from a hash of their lattice cell, so
the same seed gives the same points and a small move of the outline does not change the points far from it.
"""
import math

from .geom import clip_line, dist, length, nearest, point_at, sub_line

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
