"""The district command (N7): an outline and the drawn arterials in; an area file with zones (area.py) and the network out.

district.json = {"outline": [[x, z], ...], "streets": [drawn arterials, as in area.json; "ring": true marks a ring road],
                 "style": a preset name of library/citygen/district_styles or an inline preset, "options": {preset keys to change},
                 "parks": [polygons], "squares": [polygons], "rivers": [{"points": [...], "width": m}], "core": polygon (an old core)}.
Only the outline and the streets are needed. The style is a data preset (STYLE has every key with its default); the code only applies its rules.
The style keys grid, organic, natural and ring are the area options of the zones of that kind (block, drop, seed, ...); build goes to the
area's options. A river is a `none` zone of its width; its bends turn a flow zone beside it (its line is the flow's "guides").

The zone choice, all on a raster of `cell` m over the outline:
1. The arterials split the raster into faces (4-connected parts that no arterial crosses). A cell knows its nearest arterial inside its face.
2. The grid axis of a cell is the tensor field of the arterials (patterns._field, fold 4, decay `field_decay`): the length-weighted mean
   direction of the arterials near it, so a grid takes its axis from the arterials next to it (Vienna study: within 8 degrees) and turns
   between two of them. Measured on six OSM windows (n7/REPORT.md): the field predicts the local OSM grid axis better (10.2 degrees mean
   error) than the nearest arterial (12.4) or one axis per face (12.9).
3. Each cell gets a pattern, the first rule that holds: `none` in a park, square or river; `organic` in the core polygon; a ring band
   within `ring_band` m of a ring road (a closed drawn street, or one with "ring": true; a grid that follows the ring); `natural` (flow)
   within `flow_reach` m of a stretch where a river or the outline bends by `flow_bend` degrees or more over `flow_span` m without a corner
   (a vertex turn over 45 degrees); `organic` where no arterial lies within `organic_reach` m (null: never); else `grid`.
4. Grid cells grow into regions inside their face while the axis stays within `axis_tol` degrees of the region's seed; regions on both
   sides of an arterial merge when their axes differ by at most half of it. Each other pattern is one region per connected part. A region
   under `min_zone` m2 joins the neighbour it shares the longest border with (parks, squares and rivers stay as given, but take in a small
   region that touches nothing else).
5. The region borders become zone outlines (after strips one cell wide join a neighbour): shared borders are simplified once (so two zones meet without a gap), a stretch that runs
   within 1.5 cells of an arterial lies on the arterial, and the outer border is the outline. A zone inside another (a park in a grid) has
   a higher priority.
6. A grid zone takes its axis and phase from the arterial that borders or crosses it most whose direction there lies within `snap_tol` of
   the zone axis ("angle": "road:<name>", "origin": "road"); else it takes the zone axis and its phase from its neighbours (area._phase).
7. The area file stores the phase ("origin") of every grid zone that the build found, so a zone does not take a new phase from the streets of the zones before it.
Every zone carries "why" and, for a grid, "axis_from" in the area file; the network report has one "district_zone" entry per zone.

Editing one zone of the area file (audit M-2). The streets of the other zones stay where they are, except within about one block of the edited zone's border and the
streets that touch it: the spacing cut, the seam joins and the clean-up run again there. A few streets farther away can move too: a long straight street whose end at
the border moves swings as a whole, and a cut can remove the street that it leaves open. Measured on 24 edits (grid zones of the Ottakring and Josefstadt windows set to organic or
with a block of 1.3 times): 0 to 6 streets farther than one block from the edited zone move by more than 0.5 m, nearly all by less than 6 m (one edit: 3 streets by up to 81 m),
the farthest 249 m. Before the phases were stored: up to 109 streets farther than one block, the farthest 914 m. It is not true that nothing else changes.
"""
import heapq
import json
import math
import os
from pathlib import Path

from . import area as AREA
from .geom import dist, inside, length, nearest, offset, point_at, seg_isect, simple, sub_line
from .patterns import _field

DIR = Path(os.environ.get("PF_DISTRICT_STYLES") or Path(__file__).parents[5] / "library/citygen/district_styles")
STYLE = {"cell": 10.0, "field_decay": 200.0, "axis_tol": 8.0, "snap_tol": 6.0, "min_zone": 20000.0, "organic_reach": None,
         "ring_band": 90.0, "flow_bend": 30.0, "flow_span": 100.0, "flow_reach": 150.0, "outline_street": False, "park_street": True, "seam_dead_ends": True,
         "grid": {}, "organic": {}, "natural": {}, "ring": {}, "build": {}}
N4 = lambda k: ((k[0] + 1, k[1]), (k[0] - 1, k[1]), (k[0], k[1] + 1), (k[0], k[1] - 1))


def style(s, change=None):
    """The preset (a name or an inline dict) with its defaults, then `change` on top."""
    if isinstance(s, str):
        p = DIR / (s + ".json")
        if not p.is_file():
            raise KeyError("unknown district style %r, have: %s" % (s, ", ".join(sorted(q.stem for q in DIR.glob("*.json")))))
        s = json.loads(p.read_text(encoding="utf-8"))
    out = {**STYLE, **(s or {}), **(change or {})}
    bad = sorted(set(out) - set(STYLE) - {"name", "source"})
    if bad:
        raise ValueError("unknown district style keys: %s; the keys are: %s" % (", ".join(bad), ", ".join(sorted(STYLE))))
    return out


def raster(poly, roads, cell):
    """The outline as square cells (those whose centre lies inside). roads: [points]. Returns {"cell", "lo", "cells": {(i, j): centre},
    "wall": {(i, j): (road, segment)} (the cells an arterial passes through), "near": {(i, j): (distance, road, segment)} (the nearest
    arterial, reached without crossing another one), "face": {(i, j): face} (the 4-connected parts that no arterial splits; walls have none)}."""
    xs, zs = [p[0] for p in poly], [p[1] for p in poly]
    lo = (min(xs), min(zs))
    cells = {(i, j): c for i in range(math.ceil((max(xs) - lo[0]) / cell)) for j in range(math.ceil((max(zs) - lo[1]) / cell))
             if inside(poly, c := (lo[0] + (i + 0.5) * cell, lo[1] + (j + 0.5) * cell))}
    seg_d = lambda c, r, s: nearest(roads[r][s:s + 2], c)[0]
    wall = {}
    for r, pts in enumerate(roads):
        for s, (a, b) in enumerate(zip(pts, pts[1:])):
            n = max(1, math.ceil(4 * dist(a, b) / cell))  # every quarter cell: the wall of a line is 8-connected, so no 4-connected face crosses it
            for k in range(n + 1):
                key = (math.floor((a[0] + (b[0] - a[0]) * k / n - lo[0]) / cell), math.floor((a[1] + (b[1] - a[1]) * k / n - lo[1]) / cell))
                if key in cells and (key not in wall or seg_d(cells[key], r, s) < seg_d(cells[key], *wall[key])):
                    wall[key] = (r, s)
    near, heap = {}, []
    for key, (r, s) in sorted(wall.items()):
        near[key] = (seg_d(cells[key], r, s), r, s)
        heap.append((near[key][0], key))
    heapq.heapify(heap)
    while heap:  # each cell takes the nearest segment of its neighbours: a distance transform that does not pass through a wall
        d, key = heapq.heappop(heap)
        if d > near[key][0]:
            continue
        for n in N4(key):
            if n in cells and n not in wall and (n not in near or (e := seg_d(cells[n], *near[key][1:])) < near[n][0]):
                near[n] = (seg_d(cells[n], *near[key][1:]), *near[key][1:])
                heapq.heappush(heap, (near[n][0], n))
    face = {}
    for key in sorted(cells):
        if key in wall or key in face:
            continue
        stack, face[key], k = [key], len(set(face.values())), len(set(face.values()))
        while stack:
            for n in N4(stack.pop()):
                if n in cells and n not in wall and n not in face:
                    face[n] = k
                    stack.append(n)
    return {"cell": cell, "lo": lo, "cells": cells, "wall": wall, "near": near, "face": face, "roads": roads}


def _ad(a, b, period=90.0):
    return abs((a - b + period / 2) % period - period / 2)


def _mean90(angles):
    """The mean of axes modulo 90 degrees (the mean of the vectors at 4 times the angle)."""
    c, s = sum(math.cos(math.radians(4 * a)) for a in angles), sum(math.sin(math.radians(4 * a)) for a in angles)
    return math.degrees(math.atan2(s, c)) / 4 % 90


def _bends(line, span, bend, closed=False):
    """The points of a line (every 10 m) where it turns by at least `bend` degrees over `span` m on both sides, with no vertex there that
    turns by more than 45 degrees (a corner, not a bend)."""
    P = [tuple(p) for p in line] + ([tuple(line[0])] if closed and tuple(line[0]) != tuple(line[-1]) else [])
    L = length(P)
    if L < 2 * span:
        return []
    corners = [P[i] for i in range(1, len(P) - 1) if _turn(P[i - 1], P[i], P[i + 1]) > 45] + ([P[0]] if closed and _turn(P[-2], P[0], P[1]) > 45 else [])
    out = []
    for k in range(int(L // 10) + 1):
        s = 10.0 * k
        if not closed and not span <= s <= L - span:
            continue
        at = lambda x: point_at(P, x % L if closed else x)
        if _turn(at(s - span), at(s), at(s + span)) >= bend and not any(dist(c, at(s)) < span for c in corners):
            out.append(at(s))
    return out


def _turn(a, b, c):
    u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
    return abs(math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])))


def _river_poly(r):
    P, w = [tuple(p) for p in r["points"]], float(r.get("width", 30.0)) / 2
    return offset(P, w) + offset(P, -w)[::-1]


def cells_of(d):
    """Rules 1 to 3: the raster, the axis and the label of each cell."""
    st = style(d.get("style") or {}, d.get("options"))
    poly = AREA.canonical_outline(d["outline"])
    drawn = sorted((dict(s) for s in d.get("streets", [])), key=lambda s: s["name"])  # sorted: the input order does not matter
    if len({s["name"] for s in drawn}) < len(drawn):
        raise ValueError("the drawn streets need different names")
    roads = [[tuple(p) for p in s["points"]] for s in drawn]
    c = float(st["cell"])
    R = raster(poly, roads, c)
    cells, near = R["cells"], R["near"]
    lo, hi = (min(p[0] for p in poly) - c, min(p[1] for p in poly) - c), (max(p[0] for p in poly) + c, max(p[1] for p in poly) + c)
    fld = _field([(pts, 1.0) for pts in roads], lo, hi, st["field_decay"] / 4, st["field_decay"], fold=4) if roads else None
    axis = {k: (math.degrees(fld(p)) if fld else AREA._options(poly, {})["angle"]) % 90 for k, p in cells.items()}
    rivers = sorted(d.get("rivers") or [], key=lambda r: (r["points"], r.get("width", 30.0)))  # sorted: the input order does not matter
    opens = [("park", i, AREA.canonical_outline(p)) for i, p in enumerate(sorted(d.get("parks") or []))] + \
            [("square", i, AREA.canonical_outline(p)) for i, p in enumerate(sorted(d.get("squares") or []))] + \
            [("river", i, AREA.canonical_outline(_river_poly(r))) for i, r in enumerate(rivers)]
    core = AREA.canonical_outline(d["core"]) if d.get("core") else None
    rings = [(s["name"], roads[i]) for i, s in enumerate(drawn) if s.get("ring") or (len(roads[i]) > 3 and dist(roads[i][0], roads[i][-1]) < 1.0)]
    bends = [(("river", r.get("name", "river %d" % i)), p, r["points"]) for i, r in enumerate(rivers) for p in _bends(r["points"], st["flow_span"], st["flow_bend"])] + \
            [(("outline", "outline"), p, poly + poly[:1]) for p in _bends(poly, st["flow_span"], st["flow_bend"], closed=True)]
    lab = {}
    for k, p in sorted(cells.items()):
        o = next((x for x in opens if inside(x[2], p)), None)
        rg = next((r for r in rings if nearest(r[1], p)[0] <= st["ring_band"]), None)
        b = next((b for b in bends if dist(b[1], p) <= st["flow_reach"]), None)
        lab[k] = (("none",) + o[:2] if o else ("organic", "core") if core and inside(core, p) else ("ring", rg[0]) if rg else ("natural",) + b[0] if b
                  else ("organic", "reach") if st["organic_reach"] is not None and (k not in near or near[k][0] > st["organic_reach"]) else ("grid",))
    return st, poly, drawn, roads, R, axis, lab, bends


def plan(d):
    """The zone choice: returns the area dict (zones, streets, options, and "district" with the choices)."""
    st, poly, drawn, roads, R, axis, lab, bends = cells_of(d)
    reg = _regions(R, lab, axis, st)
    zones, chains = _outlines(R, reg, poly, roads)
    return _zones_of(zones, reg, lab, axis, R, drawn, roads, bends, st, poly, chains, d)


def _regions(R, lab, axis, st):
    """Cell -> region id. Grid cells grow inside their face within axis_tol of the seed; the rest are the connected parts of each label.
    Then grid regions across an arterial merge within axis_tol / 2, and regions under min_zone join their longest neighbour."""
    cells, face = R["cells"], dict(R["face"])
    for k in sorted(R["wall"]):  # a wall cell joins the face on its side of the arterial within 2 cells (the most common, then the smallest)
        a, b = R["roads"][R["wall"][k][0]][R["wall"][k][1]:][:2]
        side = lambda p: (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) > 0
        nb = [R["face"][n] for n in ((k[0] + i, k[1] + j) for i in range(-2, 3) for j in range(-2, 3)) if n in R["face"]]
        same = [R["face"][n] for n in ((k[0] + i, k[1] + j) for i in range(-2, 3) for j in range(-2, 3)) if n in R["face"] and side(cells[n]) == side(cells[k])]
        face[k] = min(same or nb, key=lambda f, v=same or nb: (-v.count(f), f)) if same or nb else -1
    reg, rax = {}, {}
    order = sorted(cells, key=lambda k: (face[k], lab[k], k))
    for k in order:
        if k in reg:
            continue
        r = len(rax)
        reg[k], todo, mem = r, [k], [k]
        while todo:
            for n in N4(todo.pop()):
                if n in cells and n not in reg and lab[n] == lab[k] and (lab[k] != ("grid",) or (face[n] == face[k] and _ad(axis[n], axis[k]) <= st["axis_tol"])):
                    reg[n] = r
                    todo.append(n)
                    mem.append(n)
        rax[r] = _mean90([axis[m] for m in mem])
    area1 = R["cell"] ** 2
    while True:
        mem, border = {}, {}
        for k, r in reg.items():
            mem.setdefault(r, []).append(k)
            for n in N4(k):
                if n in reg and reg[n] != r:
                    border[r, reg[n]] = border.get((r, reg[n]), 0) + 1
        kind = lambda r: lab[mem[r][0]]
        step = None
        for (r, q), b in sorted(border.items(), key=lambda t: (-t[1], t[0])):
            if kind(r)[0] == "none" or kind(q)[0] == "none":
                continue
            if len(mem[r]) * area1 < st["min_zone"] or (kind(r) == kind(q) == ("grid",) and _ad(rax[r], rax[q]) <= st["axis_tol"] / 2):
                step = (q, r) if len(mem[r]) * area1 < st["min_zone"] or len(mem[q]) > len(mem[r]) or (len(mem[q]) == len(mem[r]) and q < r) else (r, q)
                break
        if step is None:  # a small region with none zones as its only neighbours joins the one it shares the longest border with
            step = next(((q, r) for (r, q), b in sorted(border.items(), key=lambda t: (-t[1], t[0]))
                         if kind(r)[0] != "none" and len(mem[r]) * area1 < st["min_zone"] and all(kind(x)[0] == "none" for (y, x) in border if y == r)), None)
        if step is None:
            return {k: (r, lab[mem[r][0]], rax[r]) for k, r in reg.items()}
        keep, gone = step
        for k in mem[gone]:
            reg[k] = keep
            lab[k] = lab[mem[keep][0]]
        rax[keep] = _mean90([axis[m] for m in mem[keep] + mem[gone]])


def _outlines(R, reg, poly, roads):
    """The outline of each region (its outer ring, counter-clockwise), from the cell borders: shared borders are made once, a stretch
    within 1.5 cells of one arterial lies on it, a border with the outside is the outline. Returns ({region: polygon}, kept chains)."""
    c, lo, cells = R["cell"], R["lo"], R["cells"]
    rid = {k: v[0] for k, v in reg.items()}
    for _ in range(10):  # a strip one cell wide (a finger of wall cells along an arterial) joins the neighbour most of its sides touch
        moved = False
        for (i, j) in sorted(rid):
            r = rid[(i, j)]
            nb = [rid.get(x, -1) for x in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1))]
            if reg[(i, j)][1][0] != "none" and any(-1 != nb[m] != r and -1 != nb[m + 1] != r for m in (0, 2)):
                rid[(i, j)] = min((x for x in nb if x not in (-1, r)), key=lambda x: (-nb.count(x), x))
                moved = True
        if not moved:
            break
    seen, parts = set(), {}
    for k in sorted(rid):  # a region that a strip held together keeps its largest part; the others join the neighbour they touch most
        if k not in seen:
            todo, part = [k], [k]
            seen.add(k)
            while todo:
                for n in N4(todo.pop()):
                    if rid.get(n) == rid[k] and n not in seen:
                        seen.add(n)
                        todo.append(n)
                        part.append(n)
            parts.setdefault(rid[k], []).append(part)
    for r, ps in sorted(parts.items()):
        for part in sorted(ps, key=lambda p: (-len(p), p[0]))[1:]:
            touch = [rid.get(n, -1) for k in part for n in N4(k) if rid.get(n, -1) not in (-1, r)]
            if touch:
                to = min(set(touch), key=lambda x: (-touch.count(x), x))
                for k in part:
                    rid[k] = to
    while True:  # no two cells of one region that touch only at a corner (a pinch makes a ring that touches itself)
        fix = None
        for (i, j) in sorted(rid):
            q = [(i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)]
            v = [rid.get(x, -1) for x in q]
            for L, (x, y), (m, n) in ((v[0], (0, 3), (1, 2)), (v[1], (1, 2), (0, 3))):
                if L != -1 and v[y] == L and L not in (v[m], v[n]):
                    fix = (q[x], v[m] if v[m] != -1 else v[n])
                    break
            if fix and fix[1] != -1:
                break
            fix = None
        if fix is None:
            break
        rid[fix[0]] = fix[1]
    at = lambda i, j: (lo[0] + i * c, lo[1] + j * c)
    lab4 = lambda i, j: {rid.get(x, -1) for x in ((i - 1, j - 1), (i, j - 1), (i - 1, j), (i, j))}
    edges = {}
    for (i, j), r in rid.items():  # the cell's sides with the cell on the left, where the neighbour differs
        for a, b, n in (((i, j), (i + 1, j), (i, j - 1)), ((i + 1, j), (i + 1, j + 1), (i + 1, j)), ((i + 1, j + 1), (i, j + 1), (i, j + 1)), ((i, j + 1), (i, j), (i - 1, j))):
            if rid.get(n, -1) != r:
                edges.setdefault(r, {})[a] = (b, rid.get(n, -1))
    rings = {}
    for r, nxt in sorted(edges.items()):
        left, best = dict(nxt), None
        while left:
            s = min(left)
            ring, p = [], s
            while p in left:
                q, other = left.pop(p)
                ring.append((p, other))
                p = q
            a = sum(at(*u)[0] * at(*v)[1] - at(*v)[0] * at(*u)[1] for (u, _), (v, _) in zip(ring, ring[1:] + ring[:1]))
            if best is None or a > best[0]:
                best = (a, ring)
        rings[r] = best[1]
    near_road = {}

    def road_of(p):
        if p not in near_road:
            x = at(*p)
            near_road[p] = min(((nearest(R_, x)[0], k) for k, R_ in enumerate(roads)), default=(math.inf, -1))
        return near_road[p][1] if near_road[p][0] <= 1.5 * c else -1
    ring_o = poly + poly[:1]
    Lo = length(ring_o)
    s_o = lambda x: (lambda n: length(ring_o[:n[1] + 1]) + n[2] * dist(ring_o[n[1]], ring_o[n[1] + 1]))(nearest(ring_o, x))
    final = {}

    def fpos(p):
        if p not in final:
            x = at(*p)
            final[p] = nearest(ring_o, x)[3] if -1 in lab4(*p) else (nearest(roads[road_of(p)], x)[3] if road_of(p) >= 0 else x)
        return final[p]
    raw = set()  # chains kept as cell borders, after a ring came out crossing itself

    def side(x, k):
        d, sg, _, f = nearest(roads[k], x)
        A, B = roads[k][sg], roads[k][sg + 1]
        return d if (B[0] - A[0]) * (x[1] - f[1]) - (B[1] - A[1]) * (x[0] - f[0]) > 0 else -d

    def strip(p, q, k):
        """True if the two cells beside the lattice edge p-q lie on one side of arterial k, both over half a cell from it: the border between
        them runs beside the arterial, not on it (snapping it would squash the strip of cells between it and the arterial to nothing)."""
        m, u = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), (q[0] - p[0], q[1] - p[1])
        a, b = side(at(m[0] - u[1] / 2, m[1] + u[0] / 2), k), side(at(m[0] + u[1] / 2, m[1] - u[0] / 2), k)
        return a * b > 0 and min(abs(a), abs(b)) > 0.5 * c

    def chain_pts(ch, other, own):
        """The points of a chain of lattice points from breakpoint to breakpoint (the first and last), seen from the region on its left."""
        line = [at(*p) for p in ch]

        def ok(a, b):  # a simplified piece stays in the two regions of the chain: no sliver over a third region
            n = max(1, math.ceil(4 * dist(a, b) / c))
            for t in range(1, n):
                x = (a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n)
                if rid.get((math.floor((x[0] - lo[0]) / c), math.floor((x[1] - lo[1]) / c)), -1) not in (own, other) and nearest(line, x)[0] > 1e-6:
                    return False
            return True
        if other == -1:  # the outline, from the first breakpoint to the last, counter-clockwise
            a, b = s_o(fpos(ch[0])), s_o(fpos(ch[-1]))
            b = b + Lo if b < a - 2 * c or ch[0] == ch[-1] else max(a, b)  # a short chain whose ends project in reverse order has no outline corner between them
            return [fpos(ch[0])] + [ring_o[i % len(poly)] for i in range(2 * len(poly)) if a < (length(ring_o[:i % len(poly) + 1]) + (Lo if i >= len(poly) else 0)) < b]
        if tuple(ch) in raw or tuple(ch[::-1]) in raw:  # the cell borders, with the ends where the other chains put them
            return [fpos(ch[0])] + [at(*p) for p in ch[1:-1]]
        flip = tuple(ch) > tuple(ch[::-1])  # simplified in one direction, so the two regions of a border get the same points
        P = ch[::-1] if flip else ch
        n, edge = len(P), lambda p: -1 in lab4(*p)  # a chain end on the outline stays there; an end on an arterial may start a run
        out, free, last, ended = [fpos(P[0])], 0, None, False  # out[free:] are cell corners, simplified before each run along an arterial (the run stays exact)
        i = 0 if not edge(P[0]) else 1
        while i < n - (1 if edge(P[-1]) else 0):
            k = road_of(P[i])
            j = i
            while j + 1 < n - (1 if edge(P[-1]) else 0) and k >= 0 and road_of(P[j + 1]) == k and not strip(P[j], P[j + 1], k):
                j += 1
            if k >= 0 and j - i >= 2:  # a run along one arterial: the arterial between the feet of its ends
                A = roads[k]
                fa, fb = nearest(A, at(*P[i])), nearest(A, at(*P[j]))
                sa, sb = length(A[:fa[1] + 1]) + fa[2] * dist(A[fa[1]], A[fa[1] + 1]), length(A[:fb[1] + 1]) + fb[2] * dist(A[fb[1]], A[fb[1] + 1])
                run = sub_line(A, min(sa, sb), max(sa, sb))
                run = run if sa <= sb else run[::-1]
                x = _cross(roads[last[0]], A, last[1], run[0], 3 * c) if last and last[0] != k else None
                if i == 0:  # the chain starts on this arterial (fpos put its end there)
                    run[0] = out.pop()
                if x:  # two runs on two arterials that cross: the border turns at the crossing and does not cut the corner
                    del out[free + 1:]
                    run = [x] + run
                else:
                    out[free:] = _dp(out[free:] + run[:1], c, ok)[:-1]
                out += run
                free, i, last, ended = len(out) - 1, j + 1, (k, run[-1]), j == n - 1
            else:
                out += [at(*P[i])] if 0 < i < n - 1 else []
                i, ended = i + 1, False
        if ended:  # the chain ends on the arterial of its last run
            out[-1] = fpos(P[-1])
        else:
            out.append(fpos(P[-1]))
        out[free:] = _dp(out[free:], c, ok)
        return (out[::-1] if flip else out)[:-1]
    while True:
        polys, bad = {}, None
        for r, ring in rings.items():
            n = len(ring)
            brk = [i for i, (p, _) in enumerate(ring) if len(lab4(*p)) >= 3 or ring[i - 1][1] != ring[i][1]] or [min(range(n), key=lambda i: ring[i][0])]
            pts, chs = [], []
            for x, i in enumerate(brk):
                j = brk[(x + 1) % len(brk)]
                seg = [ring[(i + m) % n][0] for m in range(((j - i) % n) or n)] + [ring[j % n][0]]
                chs.append(tuple(seg))
                pts += chain_pts(seg, ring[i][1], r)
            try:
                polys[r] = AREA.canonical_outline(_untouch(pts))
                if not simple(polys[r]):
                    raise ValueError
            except ValueError:
                bad = (r, chs)
                break
        if bad is None:
            return polys, raw
        if all(ch in raw for ch in bad[1]):
            raise ValueError("district: the outline of zone region %d crosses itself even along the cell borders" % bad[0])
        raw.update(bad[1])


def _untouch(P, cut=0.5):
    """A ring without spikes; where it passes a point twice or touches an edge (a region on two opposite corners of an arterial crossing), it cuts its corner by
    `cut` m along both edges, so it does not touch itself. ponytail: leaves a gap triangle of `cut` m at the crossing; a proper fix splits the region."""
    P = [p for i, p in enumerate(P) if dist(p, P[i - 1]) >= 1e-6]
    k, quiet = 0, 0  # quiet: vertices checked since the last deletion; a full round without one ends it (the ring wraps)
    while quiet < len(P) and len(P) > 3:  # a spike (the ring runs out along an arterial and back, past a sliver that collapsed onto it) goes
        a, p, b = P[k - 1], P[k], P[(k + 1) % len(P)]
        u, v = (a[0] - p[0], a[1] - p[1]), (b[0] - p[0], b[1] - p[1])
        if abs(u[0] * v[1] - u[1] * v[0]) < 0.05 * dist(a, p) * dist(b, p) and u[0] * v[0] + u[1] * v[1] > 0:  # under 3 degrees: the arterial may bend at the tip
            del P[k]
            P = [q for i, q in enumerate(P) if dist(q, P[i - 1]) >= 1e-6]
            k, quiet = (k - 2) % len(P), 0
        else:
            k, quiet = (k + 1) % len(P), quiet + 1
    for _ in range(len(P)):
        n = len(P)
        i = next((i for i in range(n) for j in range(n) if j not in (i, (i - 1) % n) and nearest([P[j], P[(j + 1) % n]], P[i])[0] < 1e-6), None)
        if i is None or n < 4:
            return P
        p = P[i]
        P = P[:i] + [(p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f) for q in (P[i - 1], P[(i + 1) % n]) for f in [min(cut / dist(q, p), 0.4)]] + P[i + 1:]
    return P


def _cross(A, B, p, q, reach):
    """The crossing of the arterials A and B nearest to p, if it lies within reach of both p and q."""
    xs = [h[2] for a, b in zip(A, A[1:]) for c, d in zip(B, B[1:]) if (h := seg_isect(a, b, c, d))]
    x = min(xs, key=lambda x: dist(x, p), default=None)
    return x if x and dist(x, p) <= reach and dist(x, q) <= reach else None


def _dp(P, tol, ok=lambda a, b: True):
    """Douglas-Peucker on a polyline, ends kept; a straight piece must also pass ok(a, b)."""
    if len(P) < 3:
        return P
    a, b = P[0], P[-1]
    d, k = max((nearest([a, b], P[i])[0], i) for i in range(1, len(P) - 1))
    return _dp(P[:k + 1], tol, ok)[:-1] + _dp(P[k:], tol, ok) if d > tol or not ok(a, b) else [a, b]


def _zones_of(polys, reg, lab, axis, R, drawn, roads, bends, st, poly, raw, d):
    """The area dict from the region outlines: one zone per region with its pattern, options, priority (how many zones it lies in), why."""
    mem = {}
    for k, (r, _, _) in reg.items():
        mem.setdefault(r, []).append(k)
    names = [(s["name"], s.get("label"), (s.get("provenance") or {}).get("osm_name")) for s in drawn]
    count = {}
    zones, why_all = [], []
    rs = sorted(polys, key=lambda r: min(mem[r]))
    for r in rs:
        kind, ax = reg[mem[r][0]][1], reg[mem[r][0]][2]
        P = polys[r]
        pattern = {"grid": "grid", "ring": "grid", "organic": "organic", "natural": "natural", "none": "none"}[kind[0]]
        count[pattern] = count.get(pattern, -1) + 1
        z = {"id": "%s%d" % (pattern, count[pattern]), "outline": [[round(p[0], 3), round(p[1], 3)] for p in P], "pattern": pattern,
             "options": dict(st.get(kind[0] if kind[0] == "ring" else pattern) or {}, outline_street=st["outline_street"], seam_dead_ends=st["seam_dead_ends"])}
        if kind[0] == "grid":
            use = {}
            for k in mem[r]:  # the arterials that border or cross the zone, by the cells they pass
                for n in (k,) + N4(k):
                    if n in R["wall"]:
                        use[R["wall"][n][0]] = use.get(R["wall"][n][0], 0) + 1
            tot, fit, ref = sum(use.values()) or 1, None, None
            for k in sorted(use, key=lambda k: (-use[k], drawn[k]["name"])):
                try:
                    _, _, ang = AREA.road([(names[k], roads[k])], P, "road:" + drawn[k]["name"], min(AREA._options(P, z["options"])["block"]) / 2)
                except ValueError:
                    continue
                ref = ang if ref is None else ref
                if _ad(ang, ax) <= st["snap_tol"]:
                    fit = (k, ang)
                    break
            share = ", ".join("%s %.0f %%" % (drawn[k]["name"], 100 * use[k] / tot) for k in sorted(use, key=lambda k: (-use[k], drawn[k]["name"]))[:3])
            if fit:
                z["options"].update(angle="road:" + drawn[fit[0]]["name"], origin="road")
                z["axis_from"] = drawn[fit[0]]["name"]
                z["why"] = "grid: the arterials next to it turn the axis to %.1f degrees (%s); %s runs at %.1f degrees there, within %g, and gives the axis and phase" % (
                    ax, share, drawn[fit[0]]["name"], fit[1] % 90, st["snap_tol"])
            else:  # family a is the one of the two axes nearer the main arterial
                z["options"]["angle"] = round(ax if ref is None else min((ax, ax + 90), key=lambda x: _ad(x, ref, 180)), 3)
                z["axis_from"] = None
                z["why"] = "grid: %s; none runs within %g degrees of it there, so the phase comes from the neighbour zones" % (
                    "the arterials next to it (%s) turn the axis to %.1f degrees" % (share, ax) if share else
                    "no arterial borders it, so the field of the arterials of the district (decay %g m) turns the axis to %.1f degrees" % (st["field_decay"], ax) if drawn else
                    "no arterial is drawn, so the axis is the longest edge of the outline, %.1f degrees" % ax, st["snap_tol"])
        elif kind[0] == "ring":
            z["options"].update(angle="road:" + kind[1], follow=True)
            z["axis_from"] = kind[1]
            z["why"] = "ring band: within %g m of the ring road %s; a grid that follows it" % (st["ring_band"], kind[1])
        elif kind[0] == "natural":
            src = [b for b in bends if b[0] == kind[1:]]
            z["options"]["guides"] = [list(map(list, src[0][2]))] if src else None
            z["why"] = "flow: the %s %s bends by %g degrees or more over %g m within %g m" % (kind[1], kind[2], st["flow_bend"], st["flow_span"], st["flow_reach"])
        elif kind[0] == "organic":
            z["why"] = "organic: inside the old core given as 'core'" if kind[1] == "core" else "organic: no arterial lies within %g m" % st["organic_reach"]
        else:
            z["options"]["seam_street"] = bool(st["park_street"] and kind[1] != "river")
            z["why"] = "none: %s %d of the input" % (kind[1], kind[2])
        zones.append(z)
    for r, z in zip(rs, zones):  # a zone inside another (in its hole) gets a higher priority, so the outer zone keeps out of it
        own = [R["cells"][k] for k in sorted(mem[r]) if all(reg.get(n, (None,))[0] == r for n in N4(k))] or [R["cells"][k] for k in sorted(mem[r])]
        own = own[::max(1, len(own) // 9)]
        z["priority"] = sum(1 for w in zones if w is not z and 2 * sum(inside([tuple(q) for q in w["outline"]], p) for p in own) > len(own))
    out = {"zones": zones, "streets": drawn, "options": dict(st["build"]),
           "district": {"style": st.get("name", "inline"), "zones": [{k: z.get(k) for k in ("id", "pattern", "why", "axis_from")} for z in zones],
                        "raw_borders": len(raw)}}
    return out


def run(d):
    """district.json -> (area dict, network). The network report gets one district_zone entry per zone."""
    a = plan(d)
    net = AREA.generate(a)
    made = {r["id"]: r["options"]["origin"] for r in net["options"]["area"]["zones"]}
    for z in a["zones"]:  # M-2: a grid zone keeps the phase that the build found, so an edit of another zone does not move its lines
        if z["pattern"] == "grid" and "origin" not in z["options"]:
            z["options"]["origin"] = made[z["id"]]
    net["report"] += [{"kind": "district_zone", **z} for z in a["district"]["zones"]]
    net["report"].sort(key=lambda r: str(sorted(r.items())))
    return a, net
