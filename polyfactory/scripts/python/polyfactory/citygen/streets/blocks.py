"""Blocks and the lots that fill them, for networks (modes G1 and G2). A single street (G3) has no closed block and keeps lots.lay.

A block is a bounded face of the planar network. Its outline is the outer edge of the street surfaces, junction polygons and sidewalk
corners: the kerb lines between the trims and the junction chains between them (the shapes that the Houdini asset builds). The face outside
the outline street is not a block. A block id is "<street>:<side>" of the first street side around it (sorted), so it does not depend on
list order. fill(net, preset) writes net["blocks"], net["lots"] and net["interiors"].

Each block has one mode: the preset's block_mode (default skeleton), or the mode that fill(modes={block id: mode}) gives it.
- skeleton: Vanegas et al. 2012 as CityEngine documents it. The straight skeleton of the block gives each block edge its face. The faces of
  the edges of one street side form its region. A junction corner goes to the wider street, then the longer, then the smaller id. The winner
  takes the corner for the whole depth: their skeleton border goes, and the new border runs from the end of the old one along the winner's
  kerb to the loser's kerb, so the loser's lots end at the winner's rear and no lot has a side on the block diagonal. If the loser has no
  room left for a lot of minimum frontage between its two corners, both winners take it all (one border from the shared end of their
  skeleton borders, along the mean of their kerbs). Two parts of one street side (a turn over lots.SHARP) are a corner too, the longer part
  wins. At an inner (reflex) corner the winner takes the fan of the corner and the border leaves it square to the loser's kerb. A corner
  that turns less than CORNER keeps the skeleton border. Each region is sliced square to its street at the preset frontage (lot k of a side from a hash of its id, the rest goes
  to the last lot). A lot under half the minimum frontage times the depth, or shallower than a quarter of the region's depth, joins its
  smaller neighbour. A region deeper than DEEP preset depths gets a rear line: its kerb offset by the preset depth (parallel to the street,
  run on straight past the kerb ends), and what lies behind the rear lines is a block interior (net["interiors"], a courtyard or garden). A
  piece without a front joins a lot of its region's street side only if no point of it lies farther than REACH depths from that lot's front;
  else it is interior too. A lot that still reaches past REACH depths (a wedge on a tight inner curve, a sliver behind a neighbour) gets a
  rear line at the preset depth from its front chord and side lines square to the street at its front ends. An odd lot (a triangle or a corner under ODD degrees) joins its smaller neighbour on its street side if their
  frontages fit the preset maximum. The one odd lot of a street side shorter than the minimum frontage goes to the lot it shares most border
  with (as a corner claim would), if that lot's front reaches all of it within REACH depths. Odd lots that remain are reported (lot_odd).
  Every lot touches its street, and the lots and interiors cover the block.
- frontage: lots.lay along each street side of the block (preset depth, gaps at the corners), then lots.settle. The rest of the block is
  one entry in net["interiors"] (a courtyard or garden).
- perimeter: the whole block is one lot (for the Vienna perimeter block, which builds its courtyard ring itself).
A skeleton block falls back to frontage, with a report entry block_fallback and the reason, if a step fails: the skeleton does not finish, a
piece of the block touches the fronts of two lots, a lot comes out in two pieces, or the lots do not cover the block (1e-6 of its area). A block with a hole (a street network inside it that does not touch it) gets block_hole and frontage. A block next
to an eaten street or an invalid junction gets block_skipped and no lots.
"""
import hashlib
import heapq
import json
import math

from . import lots, templates
from .geom import area, bbox, clip_line, dist, inside, length, nearest, offset, seg_isect, strip_line, sub_line, unit

MODES = ("skeleton", "frontage", "perimeter")
EPS = 1e-7  # points closer than this are one point in the arrangement
FAST = 1e6  # the speed of a vertex between two opposite fronts (see skeleton)
CORNER = math.radians(45)  # a block corner that turns less than this keeps the skeleton border (no corner lot)
REACH = 1.5  # no lot point lies farther than this many preset depths from the lot's front
ODD = 30  # a lot corner under this many degrees, or a triangle, is odd: it merges into a neighbour or is reported (lot_odd)
DEEP = 1.25  # a region deeper than this many preset depths gets a rear line at the preset depth and a block interior behind it


def _signed(poly):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1])) / 2


def faces(net):
    """The blocks of the network: [{"id", "polygon" (counter-clockwise in x z), "owner": label per edge, "streets", "bad": why it has no lots,
    "hole"}]. An edge label is ("s", street, side) on a kerb, ("c", node, street, street) on a junction chain or a dead end. A block that reaches past
    the area outline (a junction pocket at the outline street) is cut to it."""
    arms = {}
    for s in net["streets"]:
        P = s["points"]
        for end, i, j in (("a", 0, 1), ("b", -1, -2)):
            arms.setdefault(s["node_" + end], []).append((-math.atan2(P[j][1] - P[i][1], P[j][0] - P[i][0]), s["id"], end))  # the junction's order
    arms = {k: sorted(v) for k, v in arms.items()}
    streets, nodes, kerb = {s["id"]: s for s in net["streets"]}, {n["id"]: n for n in net["nodes"]}, {}
    for s in net["streets"]:
        line = strip_line(s)
        if line:
            left, right = templates.half_widths(s["template"])
            kerb[s["id"]] = (offset(line[0], left, line[1]), offset(line[0], -right, line[1]))
    seen, walks = set(), []
    for v0 in sorted(arms):
        for i0 in range(len(arms[v0])):
            pts, own, bad, cur = [], [], [], (v0, i0)
            while cur not in seen:
                seen.add(cur)
                v, i = cur
                A = arms[v]
                _, si, ei = A[i]
                _, sb, eb = A[(i + 1) % len(A)]
                if si not in kerb or sb not in kerb:
                    bad.append("an eaten street")
                    p = q = (nodes[v]["x"], nodes[v]["z"])
                else:
                    p = kerb[si][0][0] if ei == "a" else kerb[si][1][-1]  # the left kerb of arm i at v
                    q = kerb[sb][1][0] if eb == "a" else kerb[sb][0][-1]  # the right kerb of the next arm at v
                poly = [tuple(x) for x in nodes[v].get("polygon", [])]
                chain = [p, q]
                if nodes[v].get("polygon_valid") is False:
                    bad.append("an invalid junction")
                elif len(poly) >= 3 and p != q:
                    a, b = (min(range(len(poly)), key=lambda k: dist(poly[k], x)) for x in (p, q))
                    if max(dist(poly[a], p), dist(poly[b], q)) > 1e-6:
                        bad.append("a junction chain that does not meet its kerbs")
                    chain = [poly[(a + k) % len(poly)] for k in range((b - a) % len(poly) + 1)]
                pts += chain[:-1]
                own += [("c", v, si, sb)] * (len(chain) - 1)
                if sb in kerb:
                    k = kerb[sb][1] if eb == "a" else kerb[sb][0][::-1]
                    pts += k[:-1]
                    own += [("s", sb, "R" if eb == "a" else "L")] * (len(k) - 1)
                w = streets[sb]["node_b" if eb == "a" else "node_a"]
                cur = (w, arms[w].index(next(x for x in arms[w] if x[1:] == (sb, "b" if eb == "a" else "a"))))
            if cur == (v0, i0):
                walks.append((pts, own, bad))
    out, outer, ring = [], [], [tuple(q) for q in net.get("options", {}).get("area", {}).get("outline", [])]
    for pts, own, bad in walks:
        keep = [k for k in range(len(pts)) if dist(pts[k], pts[k - 1]) > 1e-9] if len(pts) > 1 else []
        lab = {k: own[k] for k in range(len(pts))}
        for k in range(len(pts)):  # a dropped point hands the label of its edge to the point before it
            if k not in keep and keep:
                prev = max((j for j in keep if j < k), default=keep[-1])
                lab[prev] = own[k]
        pts, own = [pts[k] for k in keep], [lab[k] for k in keep]
        sides = sorted({"%s:%s" % o[1:] for o in own if o[0] == "s"})
        if len(pts) < 3 or _signed(pts) <= 0:
            outer.append(pts)
            continue
        if len(ring) >= 3 and any(not inside(ring, q) and nearest(ring + ring[:1], q)[0] > 1e-6 for q in pts):
            pts, own = _clip_ring(pts, own, ring)
        out.append({"id": sides[0] if sides else "node:" + own[0][1], "polygon": pts, "owner": own, "bad": sorted(set(bad)),
                    "streets": sorted({o[1] for o in own if o[0] == "s"}), "hole": False})
    big = max(outer, key=lambda p: abs(_signed(p)), default=None)
    for h in outer:  # the outer face of another part of the network lies inside a block: a hole
        if h is not big and len(h) >= 3:
            for b in out:
                if inside(b["polygon"], h[0]):
                    b["hole"] = True
    return sorted(out, key=lambda b: b["id"])


def _clip_ring(pts, own, ring):
    """The part of a block inside the area outline (the outline street centre line), with a label per edge. A junction pocket at an acute
    outline junction can reach past the outline. A new edge along the outline takes the label of the edge before it (a junction chain). The
    largest face of the block cut by the outline stays."""
    n = len(pts)
    P, E = _arrange([(pts[k], pts[(k + 1) % n], k) for k in range(n)] + [(a, c, -1) for a, c in zip(ring, ring[1:] + ring[:1])])
    r = max((r for r in _walk(P, E) if inside(pts, _inner_point([P[i] for i in r]))), key=lambda r: _signed([P[i] for i in r]))  # pockets are small
    lab = [max(E[(min(u, v), max(u, v))]) for u, v in zip(r, r[1:] + r[:1])]
    k0 = next(i for i, x in enumerate(lab) if x >= 0)
    r, lab = r[k0:] + r[:k0], lab[k0:] + lab[:k0]
    for i in range(1, len(lab)):
        lab[i] = lab[i] if lab[i] >= 0 else lab[i - 1]
    return [P[i] for i in r], [own[x] for x in lab]


def skeleton(P):
    """Straight skeleton of a simple polygon P (counter-clockwise), from the wavefront events of Felkel and Obdrzalek (1998). Every split
    candidate of a reflex vertex is queued and checked when it comes due, against the wavefront as it is then. Returns arcs [(p, q, i, j)]:
    the path of a wavefront vertex from p to q between the faces of edges i and j (edge i runs from P[i] to P[i + 1]), or None if the events
    do not finish. Limits: no holes. Where two opposite fronts meet (a ridge), the vertex between them runs along the ridge at FAST m per unit
    of time, the limit of two fronts that are nearly opposite, so it sweeps up the points that lie on the ridge."""
    n = len(P)
    D = [unit(P[i], P[(i + 1) % n]) for i in range(n)]
    N = [(-d[1], d[0]) for d in D]
    xs, zs = [p[0] for p in P], [p[1] for p in P]
    tmax = min(max(xs) - min(xs), max(zs) - min(zs)) / 2 + 1e-6  # no point is farther than this from the outline
    dot = lambda a, b: a[0] * b[0] + a[1] * b[1]

    class V:
        __slots__ = ("p", "t", "a", "b", "v", "prev", "next", "alive")

        def __init__(s, p, t, a, b):
            det = N[a][0] * N[b][1] - N[a][1] * N[b][0]
            s.p, s.t, s.a, s.b, s.alive = p, t, a, b, True
            if dot(N[a], N[b]) > 0 or abs(det) > 2e-8:  # a straight vertex moves along its normal; a faster one is on a ridge
                s.v = ((N[b][1] - N[a][1]) / det, (N[a][0] - N[b][0]) / det) if abs(det) > 1e-12 else N[a]
            else:
                s.v = (D[b][0] * FAST, D[b][1] * FAST)

    pos = lambda x, t: (x.p[0] + (t - x.t) * x.v[0], x.p[1] + (t - x.t) * x.v[1])
    reflex = lambda x: D[x.a][0] * D[x.b][1] - D[x.a][1] * D[x.b][0] < -1e-9
    q, arcs, seq, now = [], [], [0], 0.0

    def push(*ev):
        seq[0] += 1
        heapq.heappush(q, (ev[0], seq[0]) + ev[1:])

    def edge_event(x):
        y, d = x.next, D[x.b]
        rate = dot(d, x.v) - dot(d, y.v)
        if rate > 1e-12:
            t0 = max(x.t, y.t, now)
            gap = dot(d, pos(y, t0)) - dot(d, pos(x, t0))
            push(t0 + max(gap, 0.0) / rate, "e", x, y)

    def split_events(x):
        w = x.next
        while w is not x:
            e = w.b
            nv = dot(N[e], x.v)
            if e not in (x.a, x.b) and nv < 1 - 1e-12:
                t = (dot(N[e], (x.p[0] - P[e][0], x.p[1] - P[e][1])) - x.t * nv) / (1 - nv)
                if max(x.t, now) - 1e-9 < t <= tmax:
                    push(t, "s", x, e)
            w = w.next

    def arc(x, p):
        if dist(x.p, p) > 1e-12:
            arcs.append((x.p, p, x.a, x.b))

    def born(*vs):
        for v in vs:
            edge_event(v.prev)
            edge_event(v)
            if reflex(v):
                split_events(v)

    V0 = [V(P[i], 0.0, (i - 1) % n, i) for i in range(n)]
    for i, v in enumerate(V0):
        v.prev, v.next = V0[i - 1], V0[(i + 1) % n]
    for v in V0:
        edge_event(v)
        if reflex(v):
            split_events(v)
    steps = 0
    while q:
        steps += 1
        if steps > 200 * n + 1000:
            return None
        ev = heapq.heappop(q)
        now = max(now, ev[0])
        t, kind, x = ev[0], ev[2], ev[3]
        if not x.alive:
            continue
        if kind == "e":
            y = ev[4]
            if not (y.alive and x.next is y):
                continue
            a, b = pos(x, t), pos(y, t)
            I = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            arc(x, I)
            arc(y, I)
            x.alive = y.alive = False
            if x.prev is y:
                continue
            if x.prev is y.next:
                arc(x.prev, I)
                x.prev.alive = False
                continue
            m = V(I, t, x.a, y.b)
            m.prev, m.next = x.prev, y.next
            x.prev.next = y.next.prev = m
            born(m)
            continue
        e, I = ev[4], pos(x, t)
        w = x.next
        while w is not x.prev:  # the wavefront piece of edge e that the point lies on, in x's own wavefront
            if w.b == e:
                a, b = pos(w, t), pos(w.next, t)
                s, L = dot(D[e], (I[0] - a[0], I[1] - a[1])), dot(D[e], (b[0] - a[0], b[1] - a[1]))
                if -1e-7 <= s <= L + 1e-7:
                    break
            w = w.next
        else:
            continue
        y = w.next
        v1, v2 = V(I, t, x.a, e), V(I, t, e, x.b)
        v1.prev, v1.next, v2.prev, v2.next = x.prev, y, w, x.next
        x.prev.next = y.prev = v1
        w.next = x.next.prev = v2
        arc(x, I)
        x.alive = False
        for v in (v1, v2):
            if v.alive and v.next.next is v:  # two vertices left: they meet
                o = pos(v.next, t)
                arc(v.next, o)
                arc(v, o)
                v.alive = v.next.alive = False
        born(*[v for v in (v1, v2) if v.alive])
    left = {id(v) for v in V0 if v.alive}
    return None if left else arcs


def _arrange(segs):
    """The faces of the plane that the segments [(p, q, label)] cut. Crossings and touching ends split the segments; points closer than
    EPS are one. Returns (points, faces): each face is a counter-clockwise list of point indices with the labels of its edges, bounded faces only."""
    pts, key = [], {}

    def at(p):
        k = (round(p[0] / EPS / 10), round(p[1] / EPS / 10))
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for i in key.get((k[0] + dx, k[1] + dz), ()):
                    if dist(pts[i], p) <= EPS:
                        return i
        pts.append(p)
        key.setdefault(k, []).append(len(pts) - 1)
        return len(pts) - 1

    segs = [s for s in segs if dist(s[0], s[1]) > EPS]
    cuts = [[0.0, 1.0] for _ in segs]
    cell, grid = 20.0, {}
    for i, (p, q, _) in enumerate(segs):
        for u in range(int(min(p[0], q[0]) // cell), int(max(p[0], q[0]) // cell) + 1):
            for v in range(int(min(p[1], q[1]) // cell), int(max(p[1], q[1]) // cell) + 1):
                grid.setdefault((u, v), []).append(i)
    done = set()
    for c in grid.values():
        for x, i in enumerate(c):
            for j in c[x + 1:]:
                if (i, j) in done:
                    continue
                done.add((i, j))
                (p, q, _), (r, s, _) = segs[i], segs[j]
                h = seg_isect(p, q, r, s)
                if h:
                    cuts[i].append(h[0])
                    cuts[j].append(h[1])
                for a, (e, f), o in ((i, (p, q), (r, s)), (j, (r, s), (p, q))):  # an end on the other segment: a touch, or a collinear overlap
                    for z in o:
                        d, _, t, _ = nearest([e, f], z)
                        if d <= EPS:
                            cuts[a].append(t)
    edges = {}
    for (p, q, lab), cs in zip(segs, cuts):
        ids = []
        for t in sorted(set(cs)):
            k = at((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
            if not ids or ids[-1] != k:
                ids.append(k)
        for a, b in zip(ids, ids[1:]):
            e = edges.setdefault((min(a, b), max(a, b)), set())
            if lab is not None:
                e.add(lab)
    return pts, edges


def _walk(pts, edges):
    """Faces of the planar graph: [(point indices, [labels of edge k])], counter-clockwise, bounded faces only."""
    nb = {}
    for a, b in edges:
        nb.setdefault(a, []).append(b)
        nb.setdefault(b, []).append(a)
    for a in nb:
        nb[a].sort(key=lambda b: math.atan2(pts[b][1] - pts[a][1], pts[b][0] - pts[a][0]))
    pos = {(a, b): k for a in nb for k, b in enumerate(nb[a])}
    seen, out = set(), []
    for a in nb:
        for b in nb[a]:
            if (a, b) in seen:
                continue
            ring, u, v = [], a, b
            while (u, v) not in seen:
                seen.add((u, v))
                ring.append(u)
                k = pos[(v, u)]
                u, v = v, nb[v][k - 1]
            poly = [pts[i] for i in ring]
            if _signed(poly) > 1e-12:
                out.append(ring)
    return out


def _first_hit(p, d, segs, far):
    """The first point where the ray from p along d meets one of the segments (not at p itself)."""
    q, best = (p[0] + d[0] * far, p[1] + d[1] * far), 1.0
    for a, b in segs:
        if max(a[0], b[0]) < min(p[0], q[0]) or min(a[0], b[0]) > max(p[0], q[0]) or max(a[1], b[1]) < min(p[1], q[1]) or min(a[1], b[1]) > max(p[1], q[1]):
            continue
        h = seg_isect(p, q, a, b)
        if h and h[0] * far > 1e-6:
            best = min(best, h[0])
    return (p[0] + d[0] * far * best, p[1] + d[1] * far * best)


def _hash(lid):
    return hashlib.sha256(lid.encode()).digest()


def _winner(a, b, net):
    """The street side that takes a corner: the wider street, then the longer, then the smaller id."""
    st = {s["id"]: s for s in net["streets"]}
    rank = lambda g: (-templates.total(st[g[0]]["template"]), -length(st[g[0]]["points"]), g)
    return min(a, b, key=rank)


def _union(pts, edges, F, name):
    """Join the faces with the same name: drop the edges between them. Returns [(name, polygon)], collinear points left out."""
    half = {(u, v): f for f, r in enumerate(F) for u, v in zip(r, r[1:] + r[:1])}
    keep = {e: l for e, l in edges.items() if (a := half.get(e)) is None or (c := half.get(e[::-1])) is None or name[a] != name[c]}
    out = []
    for r in _walk(pts, keep):
        poly = [pts[i] for i in r]
        poly = [q for k, q in enumerate(poly) if abs((q[0] - poly[k - 1][0]) * (poly[(k + 1) % len(poly)][1] - q[1])
                                                     - (q[1] - poly[k - 1][1]) * (poly[(k + 1) % len(poly)][0] - q[0])) > 1e-12]
        out.append((name[half[(r[0], r[1])]], poly))
    return out


def _lots_skeleton(b, p, net):
    """The lots of one block in skeleton mode: (lots, None), or (None, why it falls back)."""
    P, own = b["polygon"], b["owner"]
    n = len(P)
    grp, part = [None] * n, {}
    k0 = next((k for k in range(n) if own[k][0] == "s" and own[k - 1] != own[k]), 0)
    for k in [(k0 + i) % n for i in range(n)]:  # a street side is split where its kerb turns by more than lots.SHARP (as lots.lay does)
        if own[k][0] == "s":
            a, c, d = P[k - 1], P[k], P[(k + 1) % n]
            turn = own[k - 1] == own[k] and math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(unit(a, c), unit(c, d)))))) > lots.SHARP
            part[own[k]] = part.get(own[k], -1) + (own[k - 1] != own[k] or turn)
            grp[k] = own[k][1:] + (part[own[k]],)
    for k in range(n):  # a junction chain goes to the winner of the two kerbs around it
        if grp[k] is None:
            a = next(grp[(k - j) % n] for j in range(1, n + 1) if own[(k - j) % n][0] == "s")
            c = next(grp[(k + j) % n] for j in range(1, n + 1) if own[(k + j) % n][0] == "s")
            grp[k] = _winner(a, c, net)
    arcs = skeleton(P)
    if arcs is None:
        return None, "the straight skeleton did not finish"
    sep = {(a, c): frozenset((grp[i], grp[j])) for a, c, i, j in arcs if grp[i] != grp[j]}
    edges = [[P[k], P[(k + 1) % n], k, grp[k]] for k in range(n)]  # block edges: from, to, edge index, group
    klen = {}
    for k in range(n):
        if own[k][0] == "s":
            klen[grp[k]] = klen.get(grp[k], 0.0) + dist(P[k], P[(k + 1) % n])
    deep = {}  # the depth of the region of each street side part: its farthest skeleton point from its kerb and junction chain edges
    for a, c, i, j in arcs:
        for e in (i, j):
            deep[grp[e]] = max([deep.get(grp[e], 0.0)] + [_left(q, P[e], unit(P[e], P[(e + 1) % n])) for q in (a, c)])
    rear = {g: p["depth"] for g, h in deep.items() if h > DEEP * p["depth"] and g in klen}  # these get a rear line and an interior behind it
    claims, bends, stops = {}, [], {}  # loser group -> its claims from both ends of its kerb; the claims at inner (reflex) corners; rear ends
    for k in range(n):  # a corner goes to the winner for the whole depth: the border to the loser runs on along the winner's kerb
        j = (k + 1) % n
        if own[k][0] == "c" and own[j][0] == "s":
            W, Lo, step = grp[k], grp[j], 1
        elif own[k][0] == "s" and own[j][0] == "c":
            W, Lo, step = grp[j], grp[k], -1
        elif own[k][0] == "s" and own[k] == own[j] and grp[k] != grp[j]:  # a sharp turn of one street side: the longer part wins
            W = min(grp[k], grp[j], key=lambda g: (-klen[g], g))
            Lo, step = grp[j] if W == grp[k] else grp[k], 1 if W == grp[k] else -1
        else:
            continue
        if W[0] == Lo[0] and own[k][0] != own[j][0]:  # a dead end
            continue
        i = k if step == 1 else j  # the winner's kerb edge next to the chain
        while own[i][0] == "c":
            i = (i - step) % n
        dw, dl = unit(P[i], P[(i + 1) % n]), unit(P[j], P[(j + 1) % n]) if step == 1 else unit(P[k], P[j])
        u, v = (dw, dl) if step == 1 else (dl, dw)
        turn = math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])
        if abs(turn) < CORNER:  # a flat corner keeps the skeleton border
            continue
        path, cur = [], P[j]
        while (nxt := next((s for s, g in sep.items() if g == {W, Lo} and s not in path and min(dist(cur, s[0]), dist(cur, s[1])) < 1e-6), None)):
            path.append(nxt)  # arcs that meet at one skeleton node can differ in their last bits there
            cur = nxt[1] if dist(nxt[0], cur) < dist(nxt[1], cur) else nxt[0]
        if not path:
            continue
        if turn < 0:  # an inner corner: the winner takes the fan of the corner, the border leaves it square to the loser's kerb
            bends.append({"W": W, "Lo": Lo, "path": path, "T": P[j], "dir": (-dl[1], dl[0])})
            continue
        c = {"W": W, "step": step, "corner": P[j], "full": path, "Tfull": cur, "path": path, "T": cur, "rest": None, "dir": dw if step == 1 else (-dw[0], -dw[1])}
        A, at = P[(i + 1) % n] if step == 1 else P[i], P[j]  # the winner's kerb end at the corner; the border from the corner on
        for m, s in enumerate(path):  # with a rear line the claim ends at the winner's rear: the border stays from there on
            a, e = (s[0], s[1]) if dist(s[0], at) < dist(s[1], at) else (s[1], s[0])
            ha, he = _left(a, A, dw), _left(e, A, dw)
            if he > (lim := rear.get(W, DEEP * p["depth"])):
                t = min(max((lim - ha) / (he - ha), 0.0), 1.0) if he > ha else 0.0
                c["T"] = (a[0] + t * (e[0] - a[0]), a[1] + t * (e[1] - a[1]))
                c["path"], c["rest"] = path[:m + 1], (c["T"], e)
                break
            at = e
        c["deep"] = _left(cur, A, dw)
        claims.setdefault(Lo, []).append(c)
    far = 2 * math.hypot(*(lambda bb: (bb[2] - bb[0], bb[3] - bb[1]))(bbox(P))) + 1
    st = {s["id"]: s for s in net["streets"]}
    rank = lambda c: (-templates.total(st[c["W"][0]]["template"]), -length(st[c["W"][0]]["points"]), c["W"])  # as _winner
    for Lo, cs in sorted(claims.items()):
        for c in cs:  # where the line from T along the winner's kerb meets the loser's kerb, and how far that is from the corner
            c["F"], c["s"], c["L"] = _claim_hit(c, Lo, edges, own, sep, far)
        cs = sorted([c for c in cs if c["F"] is not None], key=rank)
        if len(cs) == 2 and cs[0]["s"] + cs[1]["s"] > cs[0]["L"] - p["frontage"][0]:  # no room for a lot of the loser between the two
            if dist(cs[0]["Tfull"], cs[1]["Tfull"]) < 1e-6 and max(c["deep"] for c in cs) <= 1.5 * p["depth"]:  # both take it all, to the shared end, along the mean of the two kerb directions
                m = (cs[0]["dir"][0] + cs[1]["dir"][0], cs[0]["dir"][1] + cs[1]["dir"][1])
                for c in cs:
                    c.update(path=c["full"], T=c["Tfull"], rest=None, dir=(m[0] / math.hypot(*m), m[1] / math.hypot(*m)))
                    c["F"], c["s"], c["L"] = _claim_hit(c, Lo, edges, own, sep, far)
                cs = [c for c in cs if c["F"] is not None]
            elif cs[0]["s"] + cs[1]["s"] > cs[0]["L"]:
                cs = cs[:1]
        for c in cs:
            W, step, F = c["W"], c["step"], c["F"]
            e = next(i for i, x in enumerate(edges) if x[3] == Lo and (x[0] if step == 1 else x[1]) == c["corner"])
            while True:  # the loser's kerb from the corner to F goes to the winner, without a front
                a, d = edges[e][0], edges[e][1]
                if nearest([a, d], F)[0] < 1e-7:
                    break
                edges[e][3] = W
                e = (e + step) % len(edges)
            near_, far_ = (a, d) if step == 1 else (d, a)
            if dist(F, far_) < 1e-9:
                edges[e][3] = W
            elif dist(F, near_) > 1e-9:
                edges[e:e + 1] = [[a, F, edges[e][2], W if step == 1 else Lo], [F, d, edges[e][2], Lo if step == 1 else W]]
            for x in c["path"]:
                sep.pop(x, None)
            stops.setdefault((W, 1 if step == 1 else 0), None)  # the winner's rear line leaves out the chain of a claimed corner
            if c["rest"] and W in rear:  # the claim line is the winner's rear line here: its rear line ends at T
                stops[(W, 1 if step == 1 else 0)] = c["T"]
            if c["rest"] and dist(*c["rest"]) > 1e-9:
                sep[c["rest"]] = frozenset((W, Lo))
            if dist(c["T"], F) > 1e-9:
                sep[(c["T"], F)] = frozenset((W, Lo))
    for c in bends:  # after the claims, so a ray ends on a border that stays
        h = _ray_hit(c["T"], c["dir"], [(x[0], x[1]) for x in edges] + [s for s in sep if s not in c["path"]], far)
        if h:
            for x in c["path"]:
                sep.pop(x, None)
            sep[(c["T"], h[2])] = frozenset((c["W"], c["Lo"]))
    return _slice(b, p, net, edges, list(sep), grp, rear, stops)


def _foot(P, q):
    """The direction of the polyline P at the point nearest to q: its segment's, or at a vertex the mean of its two segments (the tangent)."""
    _, j, t, _ = nearest(P, q)
    if 0 < t < 1 or not (0 < j + (t == 1) < len(P) - 1):
        return unit(P[j], P[j + 1])
    v = j + (t == 1)
    m = [x + y for x, y in zip(unit(P[v - 1], P[v]), unit(P[v], P[v + 1]))]
    return (m[0] / math.hypot(*m), m[1] / math.hypot(*m))


def _left(q, a, d):
    """Signed distance of q from the line through a along the unit d, positive on its left (into a counter-clockwise block)."""
    return d[0] * (q[1] - a[1]) - d[1] * (q[0] - a[0])


def _ray_hit(T, d, segs, far):
    """(t, index, point) of the first of the segments that the ray from T along d meets (not at T itself), or None."""
    q, best = (T[0] + d[0] * far, T[1] + d[1] * far), None
    for i, (a, b) in enumerate(segs):
        h = seg_isect(T, q, a, b)
        if h and h[0] * far > 1e-6 and (best is None or h[0] < best[0]):
            best = (h[0], i, h[2])
    return best


def _claim_hit(c, Lo, edges, own, sep, far):
    """(F, its distance from the corner along the loser's kerb, the length of that kerb) for a corner claim: F is the first point where the
    line from c["T"] along c["dir"] meets the block outline or a border, if it lies on the loser's kerb; else (None, 0, 0)."""
    best = _ray_hit(c["T"], c["dir"], [(x[0], x[1]) for x in edges] + [s for s in sep if s not in c["path"]], far)
    if best is None or best[1] >= len(edges) or edges[best[1]][3] != Lo or own[edges[best[1]][2]][0] != "s":
        return None, 0.0, 0.0
    e = next(i for i, x in enumerate(edges) if x[3] == Lo and (x[0] if c["step"] == 1 else x[1]) == c["corner"])
    run = []
    while edges[e][3] == Lo and own[edges[e][2]][0] == "s" and len(run) < len(edges):
        run.append(e)
        e = (e + c["step"]) % len(edges)
    if best[1] not in run:
        return None, 0.0, 0.0
    s = sum(dist(edges[m][0], edges[m][1]) for m in run[:run.index(best[1])])
    s += dist(edges[best[1]][0 if c["step"] == 1 else 1], best[2])
    return best[2], s, sum(dist(edges[m][0], edges[m][1]) for m in run)


def _stations(g, k, L, p, merged):
    """[[k, u0, u1]] along a street side (or the part of it after k lots) of length L: lot k gets a frontage from the hash of its id, the
    rest under the minimum goes to the last lot; a lot in `merged` joins the one before it. Returns the list and the next k."""
    fmin, fmax = p["frontage"]
    u, st = 0.0, []
    while L - u > 1e-9:
        f = fmin + (fmax - fmin) * int.from_bytes(_hash("%s:%s:%d" % (g[0], g[1], k))[:6], "big") / 2 ** 48
        u1 = L if L - (u + f) < fmin else u + f
        if st and g + (k,) in merged:
            st[-1][2] = u1
        else:
            st.append([k, u, u1])
        u, k = u1, k + 1
    return st, k


def _run(edges, g, b, grp):
    """The edges of group g in outline order, and of those its own kerb edges (not a junction chain, not a kerb that a corner gave it)."""
    idx = [i for i, e in enumerate(edges) if e[3] == g]
    if not idx:
        return [], []
    start = next((i for i in idx if edges[i - 1][3] != g), idx[0])  # the group's edges run from here in outline order
    order = [(start + k) % len(edges) for k in range(len(idx))]
    return order, [i for i in order if b["owner"][edges[i][2]][0] == "s" and grp[edges[i][2]] == g]


def _rears(b, edges, sep, grp, rear, stops, far):
    """The rear lines [(a, c, ("rear", direction))]: the kerb of each deep group offset by its rear depth into the block, run on straight at
    both ends (or to the end of the corner claim that is its rear line there), and cut to the group's region. Or a str: why it fails."""
    pts, E = _arrange([(x[0], x[1], x[3]) for x in edges] + [(a, c, None) for a, c in sep])
    F, name = _walk(pts, E), []
    for r in F:
        got = {x for u, v in zip(r, r[1:] + r[:1]) for x in E[(min(u, v), max(u, v))]}
        if len(got) != 1:
            return "a piece of the block touches the fronts of two lots" if got else "a piece of the block has no front"
        name.append(got.pop())
    regions, out = {}, []
    for g, poly in _union(pts, E, F, name):
        regions.setdefault(g, []).append(poly)
    for g in sorted(rear):
        order, ownk = _run(edges, g, b, grp)
        if not ownk:
            continue
        run = order[order.index(ownk[0]) if (g, 0) in stops else 0:order.index(ownk[-1]) + 1 if (g, 1) in stops else len(order)]  # kerb and chains
        line = [edges[run[0]][0]]
        for i in run:  # a bit of an edge (a corner split, a chain end) has no direction to offset by
            if dist(line[-1], edges[i][1]) > 1e-2:
                line.append(edges[i][1])
        if len(line) < 2:
            continue
        ln, d0, d1 = offset(line, -rear[g]), unit(line[0], line[1]), unit(line[-2], line[-1])
        ln = [stops.get((g, 0)) or (ln[0][0] - d0[0] * far, ln[0][1] - d0[1] * far)] + ln + [stops.get((g, 1)) or (ln[-1][0] + d1[0] * far, ln[-1][1] + d1[1] * far)]
        for poly in regions.get(g, []):
            for _, piece in clip_line(poly, ln):
                out += [(a, c, ("rear",) + unit(a, c)) for a, c in zip(piece, piece[1:]) if dist(a, c) > EPS]
    return out, regions


def _slice(b, p, net, edges, sep, grp, rear, stops):
    """Slice the region of each street side square to its street at the frontages, up to its rear line; the lots and the interiors (behind the
    rear lines) are the faces of the arrangement. Returns ((lots, interior polygons), None) or (None, why it falls back)."""
    far = 2 * math.hypot(*(lambda bb: (bb[2] - bb[0], bb[3] - bb[1]))(bbox(b["polygon"]))) + 1
    back = _rears(b, edges, sep, grp, rear, stops, far)
    if isinstance(back, str):
        return None, back
    back, regions = back
    boxes = [(g, bbox(q), q) for g, qs in regions.items() for q in qs]
    by_side, merged, extra = {}, set(), []
    centre = {s["id"]: [tuple(x) for x in s["points"]] for s in net["streets"]}
    for g in sorted({e[3] for e in edges}):
        by_side.setdefault(g[:2], []).append(g)
    for _ in range(500):
        segs, rays, info = [], [], {}
        for side, parts in sorted(by_side.items()):
            rev, k0 = side[1] == "L", 0  # the left kerb runs against its street in the outline: k counts along the street
            for g in sorted(parts, reverse=rev):
                order, ownk = _run(edges, g, b, grp)
                if not ownk:  # a corner took all of its kerb: its junction chain stays in the outline, without a front
                    segs += [(edges[i][0], edges[i][1], None) for i in order]
                    continue
                line = [edges[ownk[0]][0]] + [edges[i][1] for i in ownk]
                L = length(line)
                st, k0 = _stations(side, k0, L, p, merged)
                info[g] = (line[::-1] if rev else line, st)
                cut = sorted((L - x[1] if rev else x[1]) for x in st[1:])  # outline distances along `line`
                for c in [0.0] + cut + [L]:  # and at both ends of the kerb: what lies beyond (a junction chain, a corner) joins a lot only if near
                    q, _, _, d = _point(line, c)
                    e = (q[0] - d[1] * 1e-4, q[1] + d[0] * 1e-4)  # into the block: the left of the outline, and in the region of the group
                    if any(inside(poly, e) for poly in regions.get(g, [])):
                        f = _foot(centre[g[0]], q)  # square to the street at the foot of the side, not to the kerb (they differ at a bend)
                        f = f if f[0] * d[0] + f[1] * d[1] > 0 else (-f[0], -f[1])
                        rays.append((q, (-f[1], f[0])))
                k_at = lambda m: next(x[0] for x in st if (L - m if rev else m) <= x[2] + 1e-12)
                acc = 0.0
                for i in order:
                    a, c = edges[i][0], edges[i][1]
                    if i not in ownk:  # a junction chain or a corner taken from another street: no front, its pieces join a neighbour
                        segs.append((a, c, None))
                        continue
                    l = dist(a, c)
                    ps = [a] + [_point([a, c], x - acc)[0] for x in cut if acc + 1e-9 < x < acc + l - 1e-9] + [c]
                    for x, y in zip(ps, ps[1:]):
                        segs.append((x, y, (side, k_at(acc + dist(a, x) + dist(x, y) / 2))))
                    acc += l
        rseg, stop = [], [(x, y) for x, y, _ in segs + back] + sep  # the extra rear lines do not stop a side line: they lie inside one lot
        for q, d in rays:
            rseg.append((q, _first_hit(q, d, stop + rseg, far)))
        pts, E = _arrange(segs + back + extra + [(x, y, None) for x, y in sep + rseg])
        F = _walk(pts, E)
        name = []
        for r in F:
            labs = [(u, v, x) for u, v in zip(r, r[1:] + r[:1]) for x in E[(min(u, v), max(u, v))]]
            got = {x for _, _, x in labs if x[0] != "rear"}
            if len(got) > 1:
                return None, "a piece of the block touches the fronts of two lots"
            behind = any(x[0] == "rear" and (pts[v][0] - pts[u][0]) * x[1] + (pts[v][1] - pts[u][1]) * x[2] > 0 for u, v, x in labs)  # left of it
            name.append(got.pop() if got else "interior" if behind else None)
        half = {(u, v): f for f, r in enumerate(F) for u, v in zip(r, r[1:] + r[:1])}
        fronts = {g[:2] + (k,): sub_line(sl, u0, u1) for g, (sl, xs) in info.items() for k, u0, u1 in xs}
        while None in name:  # a piece without a front joins the lot of its region's street side that it shares most length with, if near enough, else the interior
            moved = False
            for f in [f for f in range(len(F)) if name[f] is None]:
                share, inner = {}, False
                for u, v in zip(F[f], F[f][1:] + F[f][:1]):
                    o = half.get((v, u))
                    if o is not None and name[o] is not None:
                        share[name[o]] = share.get(name[o], 0.0) + dist(pts[u], pts[v])
                near_ = [x for x in share if x != "interior" and max(nearest(fronts[x[0] + (x[1],)], pts[u])[0] for u in F[f]) <= REACH * p["depth"]]
                if share:
                    q = _inner_point([pts[u] for u in F[f]])  # a lot of the street side whose region the piece lies in comes first
                    mine = next((g for g, bb, poly in boxes if bb[0] <= q[0] <= bb[2] and bb[1] <= q[1] <= bb[3] and inside(poly, q)), None)
                    near_ = [x for x in near_ if mine is None or x[0] == mine[:2]]  # a region goes to its own street side's lots or the interior
                    name[f], moved = max(near_, key=lambda x: (share[x], x)) if near_ else "interior", True
            if not moved:
                return None, "a piece of the block has no front"
        out = _union(pts, E, F, name)
        lots_ = [x for x in out if x[0] != "interior"]
        if len({x for x, _ in lots_}) != len(lots_):
            return None, "a lot came out in two pieces"
        far_ = []  # a lot that reaches past REACH depths from its front (wedges on a tight inner curve): a rear line at the depth from its chord
        for x, poly in lots_:
            fr = fronts[x[0] + (x[1],)]
            if max(nearest(fr, q)[0] for q in poly) > REACH * p["depth"] + 1e-6:
                u, q = unit(fr[0], fr[-1]), _inner_point(poly)
                nv = (-u[1], u[0]) if _left(q, fr[0], u) > 0 else (u[1], -u[0])  # from the chord towards the lot
                o = (fr[0][0] + nv[0] * p["depth"], fr[0][1] + nv[1] * p["depth"])
                for _, piece in clip_line(poly, [(o[0] - u[0] * far, o[1] - u[1] * far), (o[0] + u[0] * far, o[1] + u[1] * far)]):
                    far_ += [(a, c, ("rear", nv[1], -nv[0])) for a, c in zip(piece, piece[1:]) if dist(a, c) > EPS]
                for e in (fr[0], fr[-1]):  # and side lines square to the street at their foot: a sliver behind a neighbour's front is cut off too
                    f = _foot(centre[x[0][0]], e)
                    m = (-f[1], f[0]) if -f[1] * nv[0] + f[0] * nv[1] > 0 else (f[1], -f[0])  # into the lot
                    for _, piece in clip_line(poly, [(e[0] - m[0] * EPS, e[1] - m[1] * EPS), (e[0] + m[0] * far, e[1] + m[1] * far)]):
                        far_ += [(a, c, None) for a, c in zip(piece, piece[1:]) if dist(a, c) > EPS]
        if far_:
            extra += far_
            continue
        small = _small(lots_, info, p) or _odd_merge(lots_, info, p)
        if small is None:
            lone = {g[:2] + (xs[0][0],) for g, (_, xs) in info.items() if len(xs) == 1 and xs[0][2] - xs[0][1] < p["frontage"][0]}
            give = {}  # a short street side whose one lot is odd goes to the lot it shares most border with (as a corner claim would)
            for x, poly in lots_:
                if x[0] + (x[1],) in lone and odd(poly):
                    share = {}
                    for f in (f for f in range(len(F)) if name[f] == x):
                        for u, v in zip(F[f], F[f][1:] + F[f][:1]):
                            o = half.get((v, u))
                            if o is not None and name[o] not in (None, "interior", x) and name[o][0] + (name[o][1],) not in lone:
                                share[name[o]] = share.get(name[o], 0.0) + dist(pts[u], pts[v])
                    share = {y: v for y, v in share.items() if max(nearest(fronts[y[0] + (y[1],)], q)[0] for q in poly) <= REACH * p["depth"] + 1e-6}
                    if share:
                        give[x] = max(share, key=lambda y: (share[y], y))
            if give:
                out = _union(pts, E, F, [give.get(x, x) for x in name])
                lots_ = [x for x in out if x[0] != "interior"]
                small = _odd_merge(lots_, info, p)  # the lot that takes the odd one can turn odd itself: it merges on like any odd lot (seed 3834)
                if small is not None:
                    merged.add(small)
                    continue
            return (_records(lots_, info, b, p, net), sorted(poly for x, poly in out if x == "interior")), None
        merged.add(small)
    return None, "the lot merges did not settle"


def odd(poly):
    """An odd lot shape: a triangle, or a corner under ODD degrees (collinear and repeated points do not count)."""
    poly = [tuple(q) for i, q in enumerate(poly) if dist(q, poly[i - 1]) > 1e-9]  # a repeated point has no direction (seen in an organic core, N6c)
    poly = [tuple(q) for i, q in enumerate(poly) if abs(_turn(poly[i - 1], q, poly[(i + 1) % len(poly)])) > 1e-6]
    if len(poly) < 3:
        return False
    s = 1 if area(poly) > 0 else -1
    return len(poly) == 3 or any(180 - s * math.degrees(_turn(poly[i - 1], q, poly[(i + 1) % len(poly)])) < ODD for i, q in enumerate(poly))


def _turn(a, b, c):
    """The signed turn at b from a->b to b->c, in radians."""
    u, v = unit(a, b), unit(b, c)
    return math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])


def _odd_merge(out, info, p):
    """The next merge of an odd lot into its smaller neighbour on the same street side, if their frontages together stay within the preset
    maximum: (street, side, k of the lot that joins the one before it), or None."""
    shape = {g + (k,): poly for (g, k), poly in out}
    for g, (sl, st) in sorted(info.items()):
        for i, (k, u0, u1) in enumerate(st):
            if odd(shape.get(g[:2] + (k,), [])):
                nb = [st[j] for j in (i - 1, i + 1) if 0 <= j < len(st) and st[j][2] - st[j][1] + u1 - u0 <= p["frontage"][1] + 1e-9]
                if nb:
                    o = min(nb, key=lambda x: (x[2] - x[1], x[0]))
                    return g[:2] + (max(k, o[0]),)
    return None


def _small(out, info, p):
    """The next merge, (street, side, k of the lot that joins the one before it), or None. A lot is too small under half the minimum frontage
    times the depth, too shallow under a quarter of the depth (area over frontage); the depth is the preset's or the region's, the smaller."""
    a = {(g + (k,)): area(poly) for (g, k), poly in out}
    worst = None
    for g, (sl, st) in info.items():
        if len(st) < 2:
            continue
        d = min(p["depth"], sum(a.get(g[:2] + (x[0],), 0.0) for x in st) / length(sl))
        for i, (k, u0, u1) in enumerate(st):
            ar = a.get(g[:2] + (k,), 0.0)
            score = min(ar / (0.5 * p["frontage"][0] * d), ar / (u1 - u0) / (0.25 * d))
            if score < 1 and (worst is None or (score, g, k) < worst[0]):
                o = min((st[j] for j in (i - 1, i + 1) if 0 <= j < len(st)), key=lambda x: (a.get(g[:2] + (x[0],), 0.0), x[0]))
                worst = ((score, g, k), g[:2] + (max(k, o[0]),))
    return worst and worst[1]


def _sides(front, s, side):
    """s0 and s1 of a front: the distances along the street centre line of its two ends. A kerb point is the offset of the centre segment whose
    line lies the half width away (1e-6 m) and that it lies along; at the inner side of a corner both segments are that far, the end is
    measured along the segment of the front's own end."""
    P, w = [tuple(x) for x in s["points"]], templates.half_widths(s["template"])[side == "R"]
    S = [0.0]
    for a, c in zip(P, P[1:]):
        S.append(S[-1] + dist(a, c))

    def at(q, d):
        best = None
        for j, (a, c) in enumerate(zip(P, P[1:])):
            u, L = unit(a, c), dist(a, c)
            t, h = (q[0] - a[0]) * u[0] + (q[1] - a[1]) * u[1], abs(u[0] * (q[1] - a[1]) - u[1] * (q[0] - a[0]))
            key = (abs(h - w) > 1e-6, max(-t, t - L, 0.0), -abs(u[0] * d[0] + u[1] * d[1]))
            if best is None or key < best[0]:
                best = (key, S[j] + min(max(t, 0.0), L))
        return best[1]
    a, c = at(front[0], unit(front[0], front[1])), at(front[-1], unit(front[-2], front[-1]))
    return min(a, c), max(a, c)


def _records(out, info, b, p, net):
    """The lot entries. A corner lot is the first or the last lot of a street side part: one of its sides is the border to another region."""
    st, res = {s["id"]: s for s in net["streets"]}, []
    run = {g[:2] + (x[0],): (sl, x[1], x[2], x is xs[0] or x is xs[-1]) for g, (sl, xs) in info.items() for x in xs}
    for (g, k), poly in sorted(out):
        sl, u0, u1, end = run[g + (k,)]
        front, lid = sub_line(sl, u0, u1), "%s:%s:%d" % (g[0], g[1], k)
        s0, s1 = _sides(front, st[g[0]], g[1])
        res.append({"id": lid, "street": g[0], "side": g[1], "s0": s0, "s1": s1, "frontage": u1 - u0, "depth": area(poly) / (u1 - u0), "preset": p["name"],
                    "seed": int.from_bytes(_hash(lid)[6:10], "big"), "block": b["id"], "cut": ["corner"] if end else [],
                    "front": [list(q) for q in front], "polygon": [list(q) for q in poly]})
    return res


def _point(line, u):
    """(point at distance u along the polyline, segment, t, unit direction there; at a vertex the mean of the two directions)."""
    acc = 0.0
    for j, (a, c) in enumerate(zip(line, line[1:])):
        d = dist(a, c)
        if acc + d >= u - 1e-12 or j == len(line) - 2:
            t = min(max((u - acc) / d, 0.0), 1.0)
            q, dr = (a[0] + t * (c[0] - a[0]), a[1] + t * (c[1] - a[1])), unit(a, c)
            if t > 1 - 1e-9 and j < len(line) - 2:
                dn = unit(c, line[j + 2])
                m = (dr[0] + dn[0], dr[1] + dn[1])
                dr = (m[0] / math.hypot(*m), m[1] / math.hypot(*m))
            return q, j, t, dr
        acc += d


def _inner_point(poly):
    """A point just inside a counter-clockwise polygon, beside the middle of its longest edge."""
    for a, c in sorted(zip(poly, poly[1:] + poly[:1]), key=lambda e: -dist(*e)):
        d, m = unit(a, c), ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
        q = (m[0] - d[1] * 1e-5, m[1] + d[0] * 1e-5)
        if inside(poly, q):
            return q
    return poly[0]


def _lots_frontage(b, p, net, surf):
    """lots.lay on each street side of the block, then lots.settle; the rest of the block is its interior (a list of polygons)."""
    tmp = dict(net, lots=[], report=[])
    for o in sorted({o[1:] for o in b["owner"] if o[0] == "s"}):
        lots.lay(tmp, o[0], o[1], p, surf)
    lots.settle(tmp)
    L, P = tmp["lots"], b["polygon"]
    for l in L:
        l["block"] = b["id"]
    ring = lambda q: list(zip(q, q[1:] + q[:1]))
    pts, E = _arrange([(a, c, "b") for a, c in ring(P)] + [(a, c, None) for l in L for a, c in ring([tuple(x) for x in l["polygon"]])])
    F = _walk(pts, E)
    polys = [[tuple(x) for x in l["polygon"]] for l in L]
    boxes = [bbox(q) for q in polys]
    name = []
    for r in F:
        q = _inner_point([pts[i] for i in r])
        name.append(next((l["id"] for l, bb, poly in zip(L, boxes, polys) if bb[0] <= q[0] <= bb[2] and bb[1] <= q[1] <= bb[3] and inside(poly, q)),
                         None if inside(P, q) else "outside"))
    return L, tmp["report"], [poly for x, poly in _union(pts, E, F, name) if x is None]


def fill(net, preset="urban", modes=None):
    """Blocks, lots and interiors of a network: net["blocks"], net["lots"], net["interiors"], and their report entries. preset is a lot preset
    name or dict (its block_mode is the default mode); modes maps a block id to a mode. Replaces the lots, blocks and interiors there were."""
    p = lots.load(preset)
    modes = modes or {}
    bad = [m for m in list(modes.values()) + [p.get("block_mode", "skeleton")] if m not in MODES]
    if bad:
        raise ValueError("unknown block mode %r, have: %s" % (bad[0], ", ".join(MODES)))
    net["report"] = [r for r in net["report"] if not (r["kind"].startswith("lot_") or r["kind"].startswith("block_"))]
    net["blocks"], net["lots"], net["interiors"], surf = [], [], [], None
    for b in faces(net):
        mode = modes.get(b["id"], p.get("block_mode", "skeleton"))
        entry, at = {"id": b["id"], "polygon": [list(q) for q in b["polygon"]], "streets": b["streets"], "mode": mode}, list(b["polygon"][0])
        net["blocks"].append(entry)
        if b["bad"]:
            net["report"].append({"kind": "block_skipped", "block": b["id"], "at": at, "why": "next to " + " and ".join(b["bad"])})
            entry["mode"] = "none"
            continue
        if b["hole"] and mode != "frontage":
            net["report"].append({"kind": "block_hole", "block": b["id"], "at": at, "why": "a part of the network lies inside the block: frontage mode"})
            mode = entry["mode"] = "frontage"
        if mode == "skeleton":
            try:
                got, why = _lots_skeleton(b, p, net)
            except StopIteration:  # a corner claim names a kerb edge that is not on the block (a moved junction gives such a block): frontage mode, not a crash
                got, why = None, "a corner claim names no edge of the block"
            if got is not None and abs(sum(area([tuple(q) for q in l["polygon"]]) for l in got[0]) + sum(map(area, got[1])) - area(b["polygon"])) > 1e-6 * area(b["polygon"]):
                got, why = None, "the lots do not cover the block"
            if got is None:
                net["report"].append({"kind": "block_fallback", "block": b["id"], "at": at, "why": why + ": frontage mode"})
                mode = entry["mode"] = "frontage"
            else:
                got, rest = got
                net["lots"] += got
                net["interiors"] += [{"id": "%s:interior:%d" % (b["id"], k), "block": b["id"], "polygon": [list(q) for q in poly]} for k, poly in enumerate(rest)]
                net["report"] += [{"kind": "lot_short", "lot": l["id"], "block": b["id"], "frontage": l["frontage"], "why": "the street side is shorter than the minimum frontage"}
                                  for l in got if l["frontage"] < p["frontage"][0] - 1e-9]
                net["report"] += [{"kind": "lot_odd", "lot": l["id"], "block": b["id"], "why": "a triangle or a corner under %d degrees, and no neighbour on its street side to join within the maximum frontage" % ODD}
                                  for l in got if odd(l["polygon"])]
        if mode == "perimeter":
            sid, side = b["id"].rsplit(":", 1)
            line = []
            for (x, y), o in zip(zip(b["polygon"], b["polygon"][1:] + b["polygon"][:1]), b["owner"]):
                if o == ("s", sid, side):
                    line += [y] if line else [x, y]
            line, lid = line[::-1] if side == "L" else line, "%s:0" % b["id"]
            s0, s1 = _sides(line, next(s for s in net["streets"] if s["id"] == sid), side)
            net["lots"].append({"id": lid, "street": sid, "side": side, "s0": s0, "s1": s1, "frontage": length(line), "depth": area(b["polygon"]) / length(line),
                                "preset": p["name"], "seed": int.from_bytes(_hash(lid)[6:10], "big"), "block": b["id"], "cut": ["corner"], "front": [list(q) for q in line], "polygon": [list(q) for q in b["polygon"]]})
        if mode == "frontage":
            surf = surf or lots.obstacles(net)
            L, rep, rest = _lots_frontage(b, p, net, surf)
            net["lots"] += L
            net["report"] += rep
            net["interiors"] += [{"id": "%s:interior:%d" % (b["id"], k), "block": b["id"], "polygon": [list(q) for q in poly]} for k, poly in enumerate(rest)]
    net["lots"].sort(key=lambda l: l["id"])
    net["report"] = sorted(net["report"], key=json.dumps)
    net["options"]["lots"] = {"preset": preset, "modes": modes}
    return net
