"""The structure level (plan 0.3): bays, walls with thickness, floor slabs and roof parameters, made from the mass elements.

Kinds and their IFC words (ISO 16739):
  wall  IfcWall   one per storey and piece of an outer wall (role outer), a wall on a cut between volumes (cross) or a spine wall (spine)
  slab  IfcSlab   one per storey of a volume: the floor at the bottom of the storey, as thick as the system says
  roof  IfcRoof   one per cap group: only parameters (family, pitch, eave, ridge direction, outline), the surfaces come with the shell
  bay   IfcGridAxis-like   one division of a facade piece: the axes the facade puts windows on
Every element has id, kind, parent, level "structure" and its geometry as numbers. Ids: wall <volume>/s<n>/w<k> (k is the piece of the
volume outline, the same at every storey) or <volume>/s<n>/m<j> (spine), slab <volume>/s<n>/slab, bay <volume>/w<k>/b<i>, roof <building>/r<g>.

An outer wall is a piece of a volume edge that no other volume covers at the same height. The wall lies inside the volume, its outer face on
the edge. Corners are mitred when both pieces are walls. Where the next piece is not a wall, the wall ends on that piece's line.
A run of pieces too short or too narrow for its own wall (a short piece of a curved outline, a fin) joins its neighbour wall: one wall whose polygon
runs from the outer points of the run (key `outer`) to the inner corner of its neighbours, with `join` the id of the neighbour (report wall_joined).
"""
import math
from collections import defaultdict

from .geom import EPS, area, clear_span, clip_half, contains, dist, edges, inside, overlap, point_seg, sarea, simple, split_loops, tidy

BEARING = 0.35  # a wall carries the joists when its direction is within about 20 degrees of across them (sine of the angle to the joists' normal)


def thickness(spec, n, count, deep=False):
    """The wall thickness at storey n (1 is the ground storey) of a volume with `count` storeys, counted from the side that the system names.
    deep: the rooms are deeper than deepRoomM, so the ladder starts at deepStartM. A spine with thinBelowStoreys is thinM when the volume has fewer storeys."""
    if count < spec.get("thinBelowStoreys", 0):
        return spec["thinM"]
    k = count - n if spec["countFrom"] == "top" else n - 1
    return (spec["deepStartM"] if deep else spec["startM"]) + spec["stepM"] * (k // spec["everyStoreys"])


def party_thickness(spec, n, count, bearing, outer):
    """The thickness of a party wall (Feuermauer) at storey n of a volume with `count` storeys. `outer` is the thickness of an outer wall at that storey.
    A party wall along the joists is the base thickness, and at least the ground thickness at the ground storey of a house of groundFromStoreys or more.
    A party wall that carries the joists is also a main wall: at least bearingM and at least `outer`."""
    t = spec["thicknessM"]
    if n == 1 and count >= spec["groundFromStoreys"]:
        t = max(t, spec["groundM"])
    return max(t, spec["bearingM"], outer) if bearing else t


def unit(a, b):
    d = dist(a, b)
    return (b[0] - a[0]) / d, (b[1] - a[1]) / d


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def pieces(poly, others):
    """Edges of the polygon cut where another polygon has an edge along them with the opposite direction: [(a, b, covers)], covers are the
    indexes of those polygons over the whole piece. `others` is a list of (index, polygon)."""
    out = []
    for a, b in edges(poly):
        L, u = dist(a, b), unit(a, b)
        along = lambda p: dot(u, (p[0] - a[0], p[1] - a[1]))
        spans = []
        for j, q in others:
            for c, d in edges(q):
                if abs(u[0] * (c[1] - a[1]) - u[1] * (c[0] - a[0])) <= EPS and abs(u[0] * (d[1] - a[1]) - u[1] * (d[0] - a[0])) <= EPS and along(d) < along(c) - EPS:
                    lo, hi = max(along(d), 0.0), min(along(c), L)
                    if hi - lo > EPS:
                        spans.append((j, lo, hi))
        cuts = [0.0]
        for t in sorted({t for _, lo, hi in spans for t in (lo, hi) if EPS < t < L - EPS}) + [L]:
            if t - cuts[-1] > EPS:
                cuts.append(t)
        pt = lambda t: (a[0] + u[0] * t, a[1] + u[1] * t)
        out += [(pt(t0), pt(t1), [j for j, lo, hi in spans if lo <= (t0 + t1) / 2 <= hi]) for t0, t1 in zip(cuts, cuts[1:])]
    return out


def split_thin(pcs, poly, t):
    """Pieces cut at the foot of every corner of the outline that stands inside the wall strip of a piece (nearer than t, on its inner side).
    A fin or a jog narrower than a wall then costs only its own pieces, not the long piece beside it."""
    out = []
    for a, b, covers in pcs:
        L, u = dist(a, b), unit(a, b)
        at = [(dot(u, (q[0] - a[0], q[1] - a[1])), dot((-u[1], u[0]), (q[0] - a[0], q[1] - a[1]))) for q in poly]
        cuts = [0.0]
        for x in sorted(x for x, d in at if EPS < d < t - EPS and EPS < x < L - EPS) + [L]:
            if x - cuts[-1] > EPS:
                cuts.append(x)
        out += [((a[0] + u[0] * x0, a[1] + u[1] * x0), (a[0] + u[0] * x1, a[1] + u[1] * x1), covers) for x0, x1 in zip(cuts, cuts[1:])]
    return out


def inner_corners(pcs, ds, gone=()):
    """For each piece the points (start, end) where its line moved inward by ds[i] meets the moved line of the previous and of the next piece.
    At a corner both are the same point. Where the neighbour runs along the piece, the piece ends square. A piece in `gone` has vanished:
    its neighbours meet instead and it gets (None, None)."""
    live = [i for i in range(len(pcs)) if i not in gone]
    side = {}
    for i in live:
        a, b, _ = pcs[i]
        u = unit(a, b)
        side[i] = (u, (-u[1], u[0]), ds[i])
    S, E = [None] * len(pcs), [None] * len(pcs)
    for x, i in enumerate(live if len(live) > 2 else []):
        j = live[(x + 1) % len(live)]
        (u, m, d), (v, k, e), b = side[i], side[j], pcs[i][1]
        p, q = (b[0] + m[0] * d, b[1] + m[1] * d), (pcs[j][0][0] + k[0] * e, pcs[j][0][1] + k[1] * e)
        den = u[0] * v[1] - u[1] * v[0]
        if abs(den) < 1e-9:
            E[i], S[j] = p, q
        else:
            t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / den
            E[i] = S[j] = (p[0] + t * u[0], p[1] + t * u[1])
    return S, E


def fit(pcs, P, kinds, ts):
    """(kinds, st, en, quads, gone) for walls on the pieces `kinds` names (a list with None, "outer", "party" or "cross" per piece) with the thickness
    ts[k] of piece k.
    A piece whose own strip does not fit inside the volume is part of a fin or a jog narrower than a wall: it goes first. Then a piece whose
    wall folds, leaves the volume or runs over another wall goes, the shortest first, until the walls fit."""
    kinds, gone = list(kinds), set()
    for k, (a, b, _) in enumerate(pcs):
        t = ts[k]
        u, e = unit(a, b), 0.25 * dist(a, b)  # only the middle half is tested: at a sharp corner the strip of a good piece leaves the volume at its ends
        a, b = (a[0] + u[0] * e, a[1] + u[1] * e), (b[0] - u[0] * e, b[1] - u[1] * e)
        if kinds[k] and not contains(P, [a, b, (b[0] - u[1] * t, b[1] + u[0] * t), (a[0] - u[1] * t, a[1] + u[0] * t)]):
            kinds[k] = None
            gone.add(k)
    while True:
        st, en = inner_corners(pcs, [ts[i] if k else 0.0 for i, k in enumerate(kinds)], gone)
        quads = [[a, b, en[k], st[k]] if st[k] and en[k] else None for k, (a, b, _) in enumerate(pcs)]
        bad = [k for k, q in enumerate(quads) if kinds[k] and not (q and simple(q) and sarea(q) > 1e-9 and contains(P, q))]
        bad += [min(k, m, key=lambda x: dist(*pcs[x][:2])) for k in range(len(pcs)) for m in range(k + 1, len(pcs)) if quads[k] and quads[m] and kinds[k] and kinds[m] and k not in bad and m not in bad and overlap(quads[k], quads[m])]
        if not bad:
            return kinds, st, en, quads, gone
        k = min(bad, key=lambda k: dist(*pcs[k][:2]))
        kinds[k] = None
        gone.add(k)


def joins(pcs, P, kinds0, kinds, st, en, gone):
    """[(first piece, pieces, polygon, outer points, neighbour)] for each run of gone wall pieces that lies between two live pieces: the polygon from
    the outer points of the run to the inner corner where the two neighbours meet. It fills the hole the run would leave (a slit through a curved
    wall, a fin narrower than a wall), so the run joins its neighbour wall. neighbour: the live wall before the run, else the one after it.
    A run whose polygon is not simple or not inside the volume is not joined (it stays wall_dropped)."""
    n, out = len(pcs), []
    if not gone or len(gone) >= n - 1:
        return out
    for g0 in sorted(gone):
        if (g0 - 1) % n in gone:
            continue  # not the first piece of its run
        run = [g0]
        while (run[-1] + 1) % n in gone:
            run.append((run[-1] + 1) % n)
        i, j = (g0 - 1) % n, (run[-1] + 1) % n
        outer = [pcs[g0][0]] + [pcs[k][1] for k in run]
        poly = list(outer)
        for p in (st[j], en[i]):  # not tidy(): the polygon must keep every outer point, the check reads them
            if p and dist(p, poly[-1]) > 1e-9 and dist(p, poly[0]) > 1e-9:
                poly.append(p)
        clear = all(point_seg(p, *e) > 1e-6 for p in poly[len(outer):] for e in edges(outer)[:-1])  # an inner corner on the outer face is a degenerate wall
        if kinds0[g0] and (kinds[i] or kinds[j]) and len(poly) >= 3 and clear and simple(poly) and sarea(poly) > 1e-9 and contains(P, poly):
            out.append((g0, run, poly, outer, i if kinds[i] else j))
    return out


def tract(poly):
    """(span_dir, along): span_dir is the unit direction the joists span, across the narrower extent of the polygon, `along` runs
    parallel to the walls that carry them. The longest edge gives the first guess."""
    a, b = max(edges(poly), key=lambda e: dist(*e))
    d = unit(a, b)
    n = (-d[1], d[0])
    ext = lambda u: max(dot(p, u) for p in poly) - min(dot(p, u) for p in poly)
    s = n if ext(n) <= ext(d) else d
    s = s if s > (0, 0) else (-s[0], -s[1])  # one sign for both ways, so that the picture and the data read the same
    return s, (s[1], -s[0])


def facade(poly, part, fronts):
    """The unit direction of the facade of a tract. For a volume of part role "front": the edges that lie on a lot edge of role front (`fronts`, a list of
    segments) and run the same way, the longest first; the sum of those that run within 45 degrees of it, so a front made of several straight pieces (a
    curve) gives its chord and a zigzag front gives its longest piece. For any other part, or when no edge lies on the front: the longest edge (a wing's
    long outer edge). Lengths are rounded to 0.1 mm so that equal edges tie the same way every time (the first one wins)."""
    es = edges(poly)
    longest = lambda xs: max(xs, key=lambda e: round(dist(*e), 4))
    if part == "front":
        on = [e for e in es if any(point_seg(e[0], *f) <= 1e-6 and point_seg(e[1], *f) <= 1e-6 and dot(unit(*e), unit(*f)) > 0 for f in fronts)]
        if on:
            ref = unit(*longest(on))
            near = [e for e in on if dot(unit(*e), ref) >= 0.7]
            v = (sum(b[0] - a[0] for a, b in near), sum(b[1] - a[1] for a, b in near))
            if math.hypot(*v) > 1e-9:
                return (v[0] / math.hypot(*v), v[1] / math.hypot(*v))
    return unit(*longest(es))


def tract_by_facade(poly, part, fronts):
    """(span_dir, along) when the Mittelmauer runs parallel to the facade (system spine.parallelTo): the joists span across the facade edge."""
    d = facade(poly, part, fronts)
    s = (-d[1], d[0])
    s = s if s > (0, 0) else (-s[0], -s[1])
    return s, (s[1], -s[0])


OUT = 0.2  # a bay is only a finding when it is more than this fraction outside the band


def band(style, system):
    """(lo, hi): the band of the bay width. The style's `bays` (bayMinM, bayMaxM) wins over the system's; hi is at most the system's maxSpanM."""
    b = {**system, **style.get("bays", {})}
    return b["bayMinM"], min([x for x in (b["bayMaxM"], system["maxSpanM"]) if x > 0] or [0])


def bay_count(L, lo, hi):
    """Equal bays on a piece of length L. The band lo..hi is the usual range of the axis distance, not a limit: the count whose width is nearest the band,
    and among the widths inside the band the one nearest its middle. Only a maximum hi: the fewest bays that fit under it."""
    if hi <= 0:
        return 1
    if lo <= 0:
        return max(1, math.ceil(L / hi - 1e-9))
    return min(range(1, int(L / lo) + 2), key=lambda n: (round(max(lo - L / n, L / n - hi, 0.0), 9), abs(L / n - (lo + hi) / 2)))


def union(polys):
    """(outer loops counter-clockwise, hole loops clockwise) of polygons that touch along edges: edges shared in opposite directions cancel."""
    key = lambda p: (round(p[0] * 1e6), round(p[1] * 1e6))
    segs = {}
    for i, p in enumerate(polys):
        for a, b, _ in pieces(p, [(j, q) for j, q in enumerate(polys) if j != i]):
            segs[(key(a), key(b))] = (a, b)
    nxt = {}
    for (ka, kb), (a, b) in segs.items():
        if (kb, ka) not in segs:
            nxt.setdefault(ka, []).append((a, kb))
    loops = []
    while nxt:
        ka = next(iter(nxt))
        loop = []
        while ka in nxt:
            a, kb = nxt[ka].pop()
            if not nxt[ka]:
                del nxt[ka]
            loop.append(a)
            ka = kb
        loops.append(tidy(loop))
    loops = [l for l in loops if len(l) >= 3]
    return [l for l in loops if sarea(l) > 0], [l for l in loops if sarea(l) < 0]


def make(bid, els, style, system, party=(), fronts=()):
    """(elements, report) of the structure level for the mass elements `els` of one building. party: [(p, q, owners)], the lot edges that touch a
    neighbour (the segment pq). An outer piece on such an edge is a party wall. owners is a list of (building id, footprint edges, party walls) of the
    neighbours with a smaller lot id, a party wall being (line, z0, z1). If one of them has a footprint edge along the whole piece, it builds the wall
    up to its own height and this building has none at the storeys that wall covers (report party_shared, with those storeys). Above it, and
    where no such wall stands, this building builds the party wall (a bare fire wall above a lower neighbour). fronts: the lot edges of role front as segments, needed when the system says spine.parallelTo front."""
    vols = [e for e in els if e["kind"] == "volume"]
    polys = [[tuple(p) for p in v["polygon"]] for v in vols]
    out, report = [], []
    wt, sp, max_span = system["wallThickness"], system["spine"], system["maxSpanM"]
    lo, hi = band(style, system)
    cross = style["volumeTopology"].get("crossWalls")
    parts = {e["role"]: e.get("partRole") for e in style["volumeTopology"]["volumes"]}
    def volume(i, v, deep):
        out, report = [], []
        P, N = polys[i], v["storeys"]
        sts = sorted((e for e in els if e["kind"] == "storey" and e["parent"] == v["id"]), key=lambda e: e["number"])
        pcs = split_thin(pieces(P, [(j, q) for j, q in enumerate(polys) if j != i]), P, max(thickness(wt, n, N, deep) for n in range(1, N + 1)))
        span, along = tract_by_facade(P, parts.get(v["role"]), fronts) if sp.get("parallelTo") == "front" else tract(P)
        c0, c1 = min(dot(p, span) for p in P), max(dot(p, span) for p in P)
        need = max_span > 0 and sp["max"] > 0 and max(c1 - c0 - 2 * thickness(wt, s["number"], N, deep) for s in sts) > max_span + 1e-9
        pst = []  # per piece: None, or (owner, its party walls): the piece lies on a lot edge that touches a neighbour, owner is None when this building builds the party wall
        for a, b, _ in pcs:
            on = lambda c, d: point_seg(a, c, d) <= 1e-6 and point_seg(b, c, d) <= 1e-6
            hit = next((o for p, q, o in party if on(p, q)), None)
            pst.append(None if hit is None else next(((oid, ws) for oid, ring, ws in hit if any(on(c, d) for c, d in ring)), (None, [])))
        owned = lambda k, s: bool(pst[k]) and pst[k][0] is not None and all(stands(*pcs[k][:2], pst[k][1], z) for z in (s["z0"] + 1e-6, s["z0"] + s["height"] - 1e-6))  # the owner's wall stands over the whole storey
        shares = defaultdict(list)  # piece number -> numbers of the storeys whose party wall the owner builds
        worst, facade, dropped, joined = 0.0, {}, set(), set()  # facade: piece number -> (id of its wall at the lowest storey, length)
        for s in sts:
            t = thickness(wt, s["number"], N, deep)
            kind0 = []  # per piece: None (open to another volume), "outer" or "cross"
            for k, (a, b, covers) in enumerate(pcs):
                shared = [j for j in covers if min(s["z0"] + s["height"], vols[j]["z0"] + vols[j]["height"]) - max(s["z0"], vols[j]["z0"]) > EPS]
                mine = all(N > vols[j]["storeys"] or N == vols[j]["storeys"] and i < j for j in shared)
                kind0.append(("outer" if not pst[k] else None if owned(k, s) else "party") if not shared else "cross" if cross and mine else None)
                if pst[k] and not shared and owned(k, s):
                    shares[k].append(s["number"])
            bears = [abs(dot(unit(a, b), span)) <= BEARING for a, b, _ in pcs]
            tw = [party_thickness(system["partyWall"], s["number"], N, bears[k], t) if kind == "party" and "partyWall" in system else t for k, kind in enumerate(kind0)]
            kinds, st, en, quads, gone = fit(pcs, P, kind0, tw)
            th, thin = t, False
            if not any(kinds) and any(k for k in kind0):  # a volume narrower than two walls is all wall: the thickness falls to what it can hold
                r = 2 * area(P) / sum(dist(*e) for e in edges(P))  # the radius of the largest circle in a convex volume
                for f in (0.99, 0.5, 0.25, 0.1, 0.05, 0.02):
                    if r * f >= t:  # a thin wall is thinner than the table wall (a big volume can still be too narrow at a sharp corner)
                        continue
                    k2, st2, en2, quads2, gone2 = fit(pcs, P, kind0, [r * f] * len(pcs))
                    if any(k2):
                        kinds, st, en, quads, gone, th, thin = k2, st2, en2, quads2, gone2, r * f, True
                        break
            js = joins(pcs, P, kind0, kinds, st, en, gone)
            done = {k for _, run, *_ in js for k in run}
            dropped |= {(v["id"], k + 1, pcs[k][:2]) for k in gone - done}
            joined |= {(v["id"], k + 1, pcs[k][:2]) for k in done}
            if thin:
                report.append({"kind": "wall_thin", "volume": v["id"], "storey": s["number"], "thickness": th, "why": "the volume is narrower than two walls"})
            walls = []  # (id, role, polygon, line, thickness, bearing, thin, party)
            for k, ((a, b, _), kind) in enumerate(zip(pcs, kinds), 1):
                if kind:
                    wid = "%s/w%d" % (s["id"], k)
                    if kind == "outer":  # a party wall has no windows, so no bays
                        facade.setdefault(k, (wid, dist(a, b)))
                    walls.append((wid, "outer" if kind == "party" else kind, tidy(quads[k - 1]), [a, b], th if thin else tw[k - 1], bears[k - 1], thin, kind == "party"))
            for g0, run, poly, outer, nb in js:  # a run of pieces too short for a wall joins its neighbour wall: no slit through the wall
                line, on_party = [outer[0], outer[-1]], any(kind0[k] == "party" for k in run)  # a run with a piece on a party line is a party wall
                brg = abs(dot(unit(*line), span)) <= BEARING
                jt = th if thin else party_thickness(system["partyWall"], s["number"], N, brg, t) if on_party and "partyWall" in system else t
                walls.append(("%s/w%d" % (s["id"], g0 + 1), "outer" if on_party else kind0[g0], poly, line, jt, brg, thin, on_party, {"join": "%s/w%d" % (s["id"], nb + 1), "outer": outer}))
            room = tidy([p for k in range(len(pcs)) for p in (st[k], en[k]) if p])
            if need and len(room) >= 3 and sarea(room) > 0 and simple(room):
                ts, cm = thickness(sp, s["number"], N), (c0 + c1) / 2
                at = lambda c: (span[0] * c, span[1] * c)
                (x0, z0), (x1, z1) = at(cm - ts / 2), at(cm + ts / 2)
                strip = clip_half(clip_half(room, (x0, z0), (x0 + along[0], z0 + along[1]), 1), (x1, z1), (x1 + along[0], z1 + along[1]), -1)
                loops = [l for l in split_loops(strip) if sarea(l) > 0 and contains(P, l, 1e-6) and contains(room, l, 1e-6) and area(l) >= 0.5 * ts * (max(dot(p, along) for p in l) - min(dot(p, along) for p in l))] if len(strip) >= 3 else []  # a sliver is no wall
                for j, loop in enumerate(loops, 1):
                    f = [dot(p, along) for p in loop]
                    walls.append(("%s/m%d" % (s["id"], j), "spine", loop, [(at(cm)[0] + along[0] * x, at(cm)[1] + along[1] * x) for x in (min(f), max(f))], ts, True, False, False))
            for wid, role, poly, line, w_th, bearing, w_thin, w_party, *extra in walls:
                out.append({"id": wid, "kind": "wall", "parent": s["id"], "level": "structure", "role": role, "polygon": poly, "line": line,
                            "z0": s["z0"], "height": s["height"], "thickness": w_th, "bearing": bearing, **({"thin": True} if w_thin else {}), **({"party": True} if w_party else {}),
                            **(extra[0] if extra else {})})
            sp_m = clear_span(P, span, [w[2] for w in walls if w[5]], [w[2] for w in walls if not w[5]])
            worst = max(worst, sp_m)
            out.append({"id": s["id"] + "/slab", "kind": "slab", "parent": s["id"], "level": "structure", "polygon": P, "z0": s["z0"],
                        "thickness": system["slabThicknessM"], "span_dir": span, "span_m": sp_m})
        report += [{"kind": "party_shared", "volume": v["id"], "piece": k + 1, "line": pcs[k][:2], "owner": pst[k][0], "storeys": shares[k],
                    "why": "the neighbour building owns the party wall on this edge at these storeys"} for k in sorted(shares)]
        report += [{"kind": "wall_dropped", "volume": a, "piece": k, "line": line, "why": "the piece is too short or the part too narrow for the wall thickness"} for a, k, line in sorted(dropped)]
        report += [{"kind": "wall_joined", "volume": a, "piece": k, "line": line, "why": "the piece is too short or the part too narrow for its own wall, so it joins its neighbour wall"}
                   for a, k, line in sorted(joined - dropped)]
        if max_span > 0 and worst > max_span + 1e-9:
            report.append({"kind": "span_over_max", "volume": v["id"], "span": worst, "max": max_span})
        for k, (wid, L) in sorted(facade.items()):
            n = bay_count(L, lo, hi)
            out += [{"id": "%s/w%d/b%d" % (v["id"], k, m + 1), "kind": "bay", "parent": v["id"], "level": "structure", "wall": wid, "index": m + 1,
                     "u0": L * m / n, "u1": L * (m + 1) / n} for m in range(n)]
            if lo > 0 and L / n < lo * (1 - OUT) - 1e-9:
                report.append({"kind": "bay_narrow", "wall": wid, "width": L / n, "min": lo})
            if lo > 0 and L / n > hi * (1 + OUT) + 1e-9:
                report.append({"kind": "bay_wide", "wall": wid, "width": L / n, "max": hi})
        return out, report

    for i, v in enumerate(vols):
        els_v, rep_v = volume(i, v, False)
        top = next(e for e in els_v if e["kind"] == "slab" and e["parent"].endswith("/s%d" % v["storeys"]))
        if wt.get("deepRoomM") and top["span_m"] > wt["deepRoomM"] + 1e-9:  # Friedel: the top Hauptmauer is thicker when the room is deeper than 6.50 m
            room = top["span_m"]
            els_v, rep_v = volume(i, v, True)
            next(e for e in els_v if e["kind"] == "slab" and e["parent"].endswith("/s%d" % v["storeys"]))["room_m"] = room
        out += els_v
        report += rep_v
    return out + roofs(bid, vols, polys, style, [(p, q) for p, q, _ in party]), report


def stands(a, b, walls, z):
    """True if the party walls (line, z0, z1) that stand at height z and lie on the line ab together cover all of the segment ab."""
    L, u = dist(a, b), unit(a, b)
    on = lambda p: abs(u[0] * (p[1] - a[1]) - u[1] * (p[0] - a[0])) <= 1e-6
    at, t = 0.0, lambda p: dot(u, (p[0] - a[0], p[1] - a[1]))
    for lo, hi in sorted(tuple(sorted(map(t, l))) for l, z0, z1 in walls if z0 - 1e-6 <= z <= z1 + 1e-6 and all(on(p) for p in l)):
        if lo <= at + 1e-6:
            at = max(at, hi)
    return at >= L - 1e-6


def touches(a, b, polys):
    """True if one of the polygons has an edge on the line of the segment ab that runs the other way and overlaps it by more than EPS."""
    u, L = unit(a, b), dist(a, b)
    on = lambda p: abs(u[0] * (p[1] - a[1]) - u[1] * (p[0] - a[0])) <= EPS
    t = lambda p: dot(u, (p[0] - a[0], p[1] - a[1]))
    return any(on(c) and on(d) and t(d) < t(c) and min(t(c), L) - max(t(d), 0.0) > EPS for q in polys for c, d in edges(q))


def abutting(o, z0, vols, polys, top, party=()):
    """Indexes of the edges of the roof outline o along which a taller volume of the building stands or that lie on a lot edge with a neighbour
    (party, segments). There the roof has no overhang and no hip: it ends in a vertical gable (a fire wall on the party line)."""
    taller = [polys[j] for j, v in enumerate(vols) if top(v) > z0 + EPS] + [list(s) for s in party]  # a segment is a 2-point polygon: both directions
    return [i for i, (a, b) in enumerate(edges(o)) if touches(a, b, taller)]


def roofs(bid, vols, polys, style, party=()):
    """One roof per cap group and top height over the volumes that carry nothing on top, so every roof starts at the top of the walls under it
    (an Einhof with a raised dwelling gets a higher roof over the dwelling). The ridge runs along the longest edge of the outline."""
    group = {e["role"]: e.get("capGroup", 0) for e in reversed(style["volumeTopology"]["volumes"])}
    top = lambda v: v["z0"] + v["height"]
    free = [(i, v) for i, v in enumerate(vols) if not any(abs(w["z0"] - top(v)) < EPS and w is not v for w in vols)]
    out = []
    for g in sorted({group.get(v["role"], 0) for _, v in free}):
        mine = [(i, v) for i, v in free if group.get(v["role"], 0) == g]
        tops = sorted({round(top(v), 6) for _, v in mine})
        loops = []
        for z in tops:
            outers, holes = union([polys[i] for i, v in mine if abs(top(v) - z) < 1e-6])
            loops += [(o, holes, max(top(v) for _, v in mine if abs(top(v) - z) < 1e-6)) for o in outers]
        for k, (o, holes, z0) in enumerate(loops):
            a, b = max(edges(o), key=lambda e: dist(*e))
            r = unit(a, b)
            r = r if (r[0], r[1]) > (0, 0) else (-r[0], -r[1])
            r_id = "%s/r%d" % (bid, g) + ("" if len(loops) == 1 else ".%d" % (k + 1))
            hs = [h for h in holes if all(inside(o, p) for p in h)]
            ab = abutting(o, z0, vols, polys, top, party)
            # Every edge abuts (no street edge): fire walls alone cannot close the roof, so it is a hip roof over all edges (enclosed).
            # ponytail: the style's eave stays (0 in Vienna, the only style with no setback); an eave over a party line would need eaveM 0 here
            enclosed = len(ab) == len(o) and not hs
            out.append({"id": r_id, "kind": "roof", "parent": bid, "level": "structure", "group": g, "family": style["roof"]["family"], "pitchDeg": style["roof"]["pitchDeg"],
                        "eaveM": style["roof"]["eaveM"], "ridge_dir": r, "polygon": o, "holes": hs, "z0": z0, "abut": [] if enclosed else ab,
                        **({"enclosed": True} if enclosed else {})})
    return out
