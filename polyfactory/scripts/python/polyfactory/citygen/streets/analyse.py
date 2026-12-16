"""The numbers of the Vienna street study (resources/citygen/vienna_osm/REPORT.md, section 2) for a network or an OSM extract.

The method is Boeing 2019 (https://doi.org/10.1007/s41109-019-0189-1). The street graph is simplified: nodes are junctions and dead ends,
edges are the chains between them. H_o is the entropy (nats) of the edge bearings in 36 bins of 10 degrees, phi = 1 - ((H_o - ln 4) /
(ln 36 - ln 4))^2. The 4-way, 3-way and dead-end shares count graph nodes inside the window. "acute" is the share of junctions (3 or
more arms) whose smallest angle between two arms (each arm aimed at its point 20 m along) is under 60 degrees. Blocks are the faces of
the street lines that lie fully inside the window and are larger than 300 m2. Block size is the mean square root of their area; fill is
the area over the area of the smallest enclosing rectangle, and the fill share counts blocks under 0.8.
The window is a square of side 2 * half around a centre. A network is measured in (x, -z), so north is up, as in the study.
This is a port of the study's lib.py (shapely and numpy) to the standard library; the test compares the two on the 8 extracts.

The flow numbers (N6c, Hannes 2026-12-17: long streets side by side in one direction, elongated cells, few cross links):
elongation is the mean of long side over short side of each block's smallest enclosing rectangle. A street is a stroke: at each junction
the two arms that continue each other best (deflection under STROKE degrees, arms aimed 20 m out) are paired, greedily by deflection, and
the chains that pair up form one street. long_share is the share of street length inside the region that lies in streets with more than
300 m inside it. wiggle is the mean direction change in degrees per 10 m of the chains resampled every 5 m (a curve of 20 degrees per
100 m gives 2). turn is the same per 100 m, from chords of 50 m (the `curvature` of the flow pattern; chains under 100 m add nothing). A region (a polygon in the window's metres, x east, y north) replaces the window square for all numbers.
"""
import json
import math
import statistics

from .geom import inside as _inside_poly

HMAX, HG = math.log(36), math.log(4)
RANK = {"motorway": 0, "trunk": 0, "primary": 1, "secondary": 2, "tertiary": 3, "unclassified": 4, "residential": 4, "living_street": 5, "pedestrian": 6}
WINDOWS = {  # the study's extracts: file stem -> (latitude, longitude, side in m) of the window centre
    "innere_stadt": (48.2085, 16.3735, 1800), "josefstadt": (48.2095, 16.3490, 1200), "praterstern": (48.2185, 16.3925, 1200),
    "favoriten": (48.1765, 16.3780, 1200), "grinzing": (48.2555, 16.3410, 1200), "ottakring": (48.2160, 16.3260, 1200),
    "moedling": (48.0860, 16.2830, 1200), "baden": (48.0070, 16.2310, 1200)}
STROKE = 30  # degrees: the largest deflection at a junction where a street goes on
FLOW_KEYS = ("elongation", "long_share", "wiggle", "turn")
KEYS = ("edges", "nodes", "street_km", "H_o", "phi", "way4", "way3", "dead_end", "acute_junction", "blocks", "block_mean_size", "block_median_area", "fill_lt_08")
FLOW_TOL = {"elongation": ("rel", 0.30), "long_share": ("abs", 0.20), "wiggle": ("rel", 0.5), "turn": ("abs", 12.0)}
# elongation and long_share as in N6c. After the audit of N6 (a plain grid passed the Mauer numbers): wiggle within half the OSM value, so a straight
# grid (wiggle near 0) fails; turn within 12 degrees per 100 m, an absolute band because a relative one is narrower than the noise at the low OSM
# values (Mauer 6). Numbers: the look report of the N6 audit fixes (citygen-v2/look/REPORT.md).


def osm_ways(path, lat0, lon0):
    """The highway ways of an Overpass JSON extract: [{"keys", "pts"}], in metres east and north of (lat0, lon0)."""
    d = json.load(open(path, encoding="utf-8"))
    kx, ky = 111320 * math.cos(math.radians(lat0)), 111320
    return [{"keys": [(g["lat"], g["lon"]) for g in e["geometry"]], "pts": [((g["lon"] - lon0) * kx, (g["lat"] - lat0) * ky) for g in e["geometry"]]}
            for e in d["elements"] if e["type"] == "way" and "geometry" in e]


def net_ways(net, centre=(0.0, 0.0)):
    """The streets of a network as ways, in metres east (x) and north (-z) of the centre (x, z)."""
    out = []
    for s in net["streets"]:
        P = s["points"]
        keys = [s["node_a"]] + ["%s#%d" % (s["id"], i) for i in range(1, len(P) - 1)] + [s["node_b"]]
        out.append({"keys": keys, "pts": [(p[0] - centre[0], -(p[1] - centre[1])) for p in P]})
    return out


def graph(ways):
    """Nodes are junctions and dead ends (a number of distinct neighbours other than 2), edges are the chains between them."""
    pos, nb = {}, {}
    for w in ways:
        for n, p in zip(w["keys"], w["pts"]):
            pos[n] = p
        for a, b in zip(w["keys"], w["keys"][1:]):
            if a != b:
                nb.setdefault(a, []).append(b)
                nb.setdefault(b, []).append(a)
    deg = {n: len(set(v)) for n, v in nb.items()}
    key = {n for n, d in deg.items() if d != 2}
    edges, used = [], set()
    for n in sorted(key):
        for m in nb[n]:
            if (n, m) in used:
                continue
            chain, prev, cur = [n], n, m
            used.add((n, m))
            while True:
                chain.append(cur)
                if cur in key:
                    break
                prev, cur = cur, next((x for x in nb[cur] if x != prev), prev)
            used.add((cur, chain[-2]))
            pts = [pos[c] for c in chain]
            edges.append({"u": n, "v": cur, "pts": pts, "len": sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))})
    return {"pos": pos, "deg": deg, "key": key, "edges": edges}


def bearing(a, b):
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360


def entropy(bearings):
    h = [0] * 36
    for b in bearings:
        for x in (b, b + 180):
            h[int(((x + 5) % 360) // 10)] += 1
    t = sum(h)
    return -sum(c / t * math.log(c / t) for c in h if c)


def phi(H):
    return 1 - ((H - HG) / (HMAX - HG)) ** 2


def _along(pts, d):
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        L = math.dist(a, b)
        if acc + L >= d and L > 0:
            t = (d - acc) / L
            return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        acc += L
    return pts[-1]


# --- faces -----------------------------------------------------------------------------------------------------------------------------
def _signed(p):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1])) / 2


def faces(ways, tol=1e-7):
    """The bounded faces of all way lines, noded where they cross or touch: [(walk points, area)]. A dead end inside a face adds its points
    twice to the walk (inside the face, so the area and the enclosing rectangle stay the same). A part of the network that lies inside a face without touching it is a hole: its area is taken off (as shapely's polygonize)."""
    segs = [(a, b) for w in ways for a, b in zip(w["pts"], w["pts"][1:]) if math.dist(a, b) > tol]
    cell, grid = 50.0, {}
    for i, (a, b) in enumerate(segs):
        for u in range(math.floor(min(a[0], b[0]) / cell), math.floor(max(a[0], b[0]) / cell) + 1):
            for v in range(math.floor(min(a[1], b[1]) / cell), math.floor(max(a[1], b[1]) / cell) + 1):
                grid.setdefault((u, v), []).append(i)
    cuts = [[(0.0, a), (1.0, b)] for a, b in segs]
    seen = set()
    for ids in grid.values():
        for x, i in enumerate(ids):
            for j in ids[x + 1:]:
                if (i, j) in seen:
                    continue
                seen.add((i, j))
                (p, q), (r, s) = segs[i], segs[j]
                for t, u, pt in _touch(p, q, r, s, tol):
                    cuts[i].append((t, pt))
                    cuts[j].append((u, pt))
    key = lambda p: (round(p[0], 6), round(p[1], 6))  # one node for points that the crossing maths puts a micrometre apart
    at, nb = {}, {}
    for c in cuts:
        c.sort()
        for (_, p), (_, q) in zip(c, c[1:]):
            kp, kq = key(p), key(q)
            if kp != kq:
                at.setdefault(kp, p)
                at.setdefault(kq, q)
                nb.setdefault(kp, set()).add(kq)
                nb.setdefault(kq, set()).add(kp)
    order = {k: sorted(v, key=lambda m: math.atan2(at[m][1] - at[k][1], at[m][0] - at[k][0])) for k, v in nb.items()}
    done, walks = set(), []
    for k in order:
        for m in order[k]:
            if (k, m) in done:
                continue
            walk, u, v = [], k, m
            while (u, v) not in done:
                done.add((u, v))
                walk.append(u)
                o = order[v]
                u, v = v, o[o.index(u) - 1]  # the face on the left: turn to the next arm clockwise
            pts = [at[x] for x in walk]
            walks.append([pts, _signed(pts), walk])
    comp = {}
    for k in order:  # connected parts
        if k not in comp:
            stack, comp[k] = [k], k
            while stack:
                for m in order[stack.pop()]:
                    if m not in comp:
                        comp[m] = k
                        stack.append(m)
    bounded = [w for w in walks if w[1] > 0]
    for pts, a, walk in walks:
        if a < 0:

            host = [w for w in bounded if comp[w[2][0]] != comp[walk[0]] and _inside_poly(w[0], pts[0])]
            if host:
                min(host, key=lambda w: w[1])[1] += a  # the smallest face around the part holds it as a hole
    return [(w[0], w[1]) for w in bounded]


def _touch(p, q, r, s, tol):
    """Where segments pq and rs meet: [(t on pq, u on rs, point)]. A crossing, an end on the other segment, or the ends of a shared stretch."""
    d1, d2 = (q[0] - p[0], q[1] - p[1]), (s[0] - r[0], s[1] - r[1])
    den = d1[0] * d2[1] - d1[1] * d2[0]
    l1, l2 = math.hypot(*d1), math.hypot(*d2)
    out = []
    if abs(den) > 1e-12 * l1 * l2:
        w = (r[0] - p[0], r[1] - p[1])
        t, u = (w[0] * d2[1] - w[1] * d2[0]) / den, (w[0] * d1[1] - w[1] * d1[0]) / den
        if -tol / l1 <= t <= 1 + tol / l1 and -tol / l2 <= u <= 1 + tol / l2:
            t, u = min(max(t, 0.0), 1.0), min(max(u, 0.0), 1.0)
            pt = p if t == 0 else q if t == 1 else r if u == 0 else s if u == 1 else (p[0] + t * d1[0], p[1] + t * d1[1])
            out.append((t, u, pt))
        return out
    for e, own, a, d, L, flip in ((r, 0.0, p, d1, l1, False), (s, 1.0, p, d1, l1, False), (p, 0.0, r, d2, l2, True), (q, 1.0, r, d2, l2, True)):
        t = ((e[0] - a[0]) * d[0] + (e[1] - a[1]) * d[1]) / L ** 2
        if 0 <= t <= 1 and math.dist(e, (a[0] + t * d[0], a[1] + t * d[1])) <= tol:  # an end of one segment on the other (also a shared stretch)
            out.append((own, t, e) if flip else (t, own, e))
    return out


def min_rect_area(pts):
    """The area of the smallest rectangle around the points (rotating calipers over the convex hull)."""
    return min_rect(pts)[0]


def min_rect(pts):
    """(area, long side, short side) of the smallest rectangle around the points."""
    P = sorted(set(pts))
    if len(P) < 3:
        return (0.0, 0.0, 0.0)
    cross = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, hi = [], []
    for p in P:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(P):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], p) <= 0:
            hi.pop()
        hi.append(p)
    H = lo[:-1] + hi[:-1]
    best = (math.inf, 0.0, 0.0)
    for a, b in zip(H, H[1:] + H[:1]):
        L = math.dist(a, b)
        u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
        s = [(p[0] - a[0]) * u[0] + (p[1] - a[1]) * u[1] for p in H]
        n = [(p[1] - a[1]) * u[0] - (p[0] - a[0]) * u[1] for p in H]
        w, h = max(s) - min(s), max(n) - min(n)
        best = min(best, (w * h, max(w, h), min(w, h)))
    return best


# --- the numbers -------------------------------------------------------------------------------------------------------------------------
def metrics(ways, half, region=None):
    """The study's numbers and the flow numbers for the ways inside the square window |x|, |y| <= half, or inside the region polygon (unrounded)."""
    G = graph(ways)
    ins = (lambda p: _inside_poly(region, p)) if region else (lambda p: abs(p[0]) <= half and abs(p[1]) <= half)
    E = [e for e in G["edges"] if e["u"] != e["v"] and ins(e["pts"][len(e["pts"]) // 2])]
    H = entropy([bearing(e["pts"][0], e["pts"][-1]) for e in E])
    nodes = [n for n in G["key"] if ins(G["pos"][n])]
    deg = [G["deg"][n] for n in nodes]
    N = max(1, len(nodes))
    inc = {}
    for e in G["edges"]:
        if e["u"] != e["v"] and len(e["pts"]) > 1:
            inc.setdefault(e["u"], []).append(bearing(e["pts"][0], _along(e["pts"], 20)))
            inc.setdefault(e["v"], []).append(bearing(e["pts"][-1], _along(e["pts"][::-1], 20)))
    ang = []
    for n in nodes:
        b = sorted(inc.get(n, []))
        if G["deg"][n] >= 3 and len(b) >= 3:
            ang.append(min([y - x for x, y in zip(b, b[1:])] + [360 - b[-1] + b[0]]))
    F = [(p, a) for p, a in faces(ways) if a > 300 and all(ins(q) for q in p)]
    areas = [a for _, a in F]
    return {"edges": len(E), "nodes": len(nodes), "street_km": sum(e["len"] for e in E) / 1000, "H_o": H, "phi": phi(H),
            "way4": deg.count(4) / N, "way3": deg.count(3) / N, "dead_end": deg.count(1) / N,
            "acute_junction": sum(1 for a in ang if a < 60) / max(1, len(ang)), "blocks": len(F),
            "block_mean_size": statistics.fmean(math.sqrt(a) for a in areas) if areas else 0.0,
            "block_median_area": statistics.median(areas) if areas else 0.0,
            "fill_lt_08": sum(1 for p, a in F if a / min_rect_area(p) < 0.8) / len(F) if F else 0.0, **flow(G, F, ins)}


def flow(G, F, ins):
    """The flow numbers of a graph and its blocks F (see the module text)."""
    rects = [min_rect(p) for p, _ in F]
    E = [e for e in G["edges"] if e["u"] != e["v"] and len(e["pts"]) > 1]
    inner, turns, bends = [], [], []
    for e in E:
        P, L = e["pts"], e["len"]
        n = max(1, round(L / 5))
        q = [_along(P, L * i / n) for i in range(n + 1)]
        mid = [ins(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)) for a, b in zip(q, q[1:])]
        inner.append(L / n * sum(mid))
        for k, w in ((1, turns), (10, bends)):  # 5 m and 50 m steps
            h = [math.atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(q[::k], q[k::k])]
            w += [abs((y - x + math.pi) % (2 * math.pi) - math.pi) for x, y, m0, m1 in zip(h, h[1:], mid[::k], mid[k::k]) if m0 and m1]
    root = list(range(len(E)))

    def find(i):
        while root[i] != i:
            root[i] = i = root[root[i]]
        return i
    arms = {}
    for i, e in enumerate(E):
        arms.setdefault(e["u"], []).append((bearing(e["pts"][0], _along(e["pts"], 20)), i))
        arms.setdefault(e["v"], []).append((bearing(e["pts"][-1], _along(e["pts"][::-1], 20)), i))
    for n, a in arms.items():
        pairs = sorted((180 - min(abs(x[0] - y[0]) % 360, 360 - abs(x[0] - y[0]) % 360), j, k) for j, x in enumerate(a) for k, y in enumerate(a) if j < k)
        used = set()
        for d, j, k in pairs:
            if d < STROKE and not {j, k} & used:
                used |= {j, k}
                root[find(a[j][1])] = find(a[k][1])
    street = {}
    for i, L in enumerate(inner):
        street[find(i)] = street.get(find(i), 0.0) + L
    total = sum(street.values())
    return {"elongation": statistics.fmean(r[1] / r[2] for r in rects if r[2] > 0) if rects else 0.0,
            "long_share": sum(L for L in street.values() if L > 300) / total if total else 0.0,
            "wiggle": math.degrees(statistics.fmean(turns)) * 2 if turns else 0.0, "turn": math.degrees(statistics.fmean(bends)) * 2 if bends else 0.0}


def flow_misses(m, osm):
    """The flow numbers of m that lie outside FLOW_TOL around the OSM numbers: [(key, ours, osm)]."""
    return [(k, m[k], osm[k]) for k, (kind, t) in FLOW_TOL.items() if abs(m[k] - osm[k]) > (t * osm[k] if kind == "rel" else t)]


def window_of(net):
    """A square window around all street points: (centre x, centre z, half)."""
    P = [p for s in net["streets"] for p in s["points"]]
    x0, x1, z0, z1 = min(p[0] for p in P), max(p[0] for p in P), min(p[1] for p in P), max(p[1] for p in P)
    return (x0 + x1) / 2, (z0 + z1) / 2, max(x1 - x0, z1 - z0) / 2 + 1.0


def table(rows):
    """rows: [(label, metrics)]. One line per number, one column per row."""
    fmt = lambda k, v: "%d" % v if k in ("edges", "nodes", "blocks") else "%.0f" % v if k == "block_median_area" else "%.1f" % v if k in ("block_mean_size", "street_km") else "%.3f" % v
    out = ["%-18s" % "" + "".join("%14s" % lab for lab, _ in rows)]
    out += ["%-18s" % k + "".join("%14s" % fmt(k, m[k]) for _, m in rows) for k in KEYS + FLOW_KEYS]
    return "\n".join(out)
