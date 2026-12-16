"""Checks for the radial and natural patterns (patterns.py) and for the helpers they brought (clip_line, repeated points). Each check has been seen red
under a mutation (list in n2b/REPORT.md). Every check says in its comment what it cannot see.
"""
import json
import math
import os
import random
import re
import statistics
from pathlib import Path
import subprocess
import sys
import time

import pytest
from hypothesis import assume, given, settings, strategies as st

from polyfactory.citygen.streets import area, build, geom, network, patterns, templates
from tests.streets.test_area import RECT, bad_arms, contract_errors, crowd_area, crossings_without_node, drawn_win, eaten_locked, gen, inside, make_outline, random_drawn, seeds
from tests.streets.test_streets import D, dist_to_line
from tests.streets.fixtures import st as street


def pattern_area(seed, pattern, drawn=0, lo=200, hi=600):
    """A random outline (`lo` to `hi` m across), outline street on or off, the options of the pattern at random, 0 to 2 drawn streets."""
    rnd = random.Random(seed)
    outline = make_outline(rnd, rnd.random() < 0.5, lo, hi)
    opt = {"pattern": pattern, "outline_street": rnd.random() < 0.5, "min_spacing": 30}
    if pattern == "radial":
        opt.update(ring_spacing=rnd.uniform(60, 150), plaza=rnd.choice([None, 0, 120]), spoke_split=rnd.random() < 0.8, angle=rnd.uniform(0, 90))
    else:
        opt.update(block=rnd.uniform(70, 130), seed=rnd.randrange(100), regularity=rnd.random(), bend=rnd.choice([0, 0.15, 0.3]), cells=True)
    return {"outline": outline, "streets": random_drawn(rnd, outline, drawn), "options": opt}


def pattern_of(a):
    poly = area.canonical_outline(a["outline"])
    return poly, area._options(poly, a["options"])


# --- radial -------------------------------------------------------------------------------------------
def ring_k(source):
    return int(source.split(":")[3])


# Every vertex of a ring street of the network that is no node lies at k * ring_spacing (the plaza ring at `plaza`) from the centre, 1e-6; the build and the cleaning cannot move them.
# Every spoke of the pattern points at the centre within 0.1 degree (the build may move the ends of a spoke by up to a metre, so the pattern is checked). Cannot see: nodes (they may move);
# the angle of a spoke (its index is checked in the split check).
@settings(max_examples=12, deadline=None)
@given(seeds, st.integers(0, 2))
def test_rings_are_round_and_spokes_point_at_the_centre(seed, k):
    a = pattern_area(seed, "radial", k)
    net = area.generate(a)
    o = net["options"]["area"]["options"]
    c = o["centre"]
    ring = [p for s in gen(net) if ":ring:" in s["provenance"]["source"] for p in s["points"][1:-1] if not [n for n in net["nodes"] if (n["x"], n["z"]) == tuple(p)]]
    assume(ring)
    for s in gen(net):
        src = s["provenance"]["source"]
        if ":ring:" in src:
            r = o["plaza"] if ring_k(src) == 0 else ring_k(src) * o["ring_spacing"]
            assert all(abs(math.dist(p, c) - r) < 1e-6 for p in s["points"][1:-1]), src
    poly, o2 = pattern_of(a)
    for cand in area.PATTERNS["radial"](poly, o2):
        if ":spoke:" in cand["name"]:
            for p, q in zip(cand["points"], cand["points"][1:]):
                m, u = (p[0] - c[0], p[1] - c[1]), (q[0] - p[0], q[1] - p[1])
                assert abs(m[0] * u[1] - m[1] * u[0]) / (math.hypot(*m) * math.hypot(*u)) < math.sin(math.radians(0.1)), cand["name"]


# The spokes of a big round area (no cleaning): a spoke starts at ring k exactly when the arc between the spokes just inside, 2 pi r_k / count, passes 1.6 ring spacings; then the count doubles
# (again and again if one doubling is not enough) and the new spokes lie between the old ones. Own count from the start radius of each spoke. Cannot see: spokes that the outline clips away (the area is round and large, so none are).
@pytest.mark.parametrize("sp, plaza, split", [(100.0, None, True), (70.0, 200.0, True), (100.0, 0, True), (100.0, None, False)])
def test_spokes_split_where_the_arc_passes_the_limit(sp, plaza, split):
    circle = [[1500 * math.cos(2 * math.pi * i / 90), 1500 * math.sin(2 * math.pi * i / 90)] for i in range(90)]
    poly, o = pattern_of({"outline": circle, "options": {"pattern": "radial", "ring_spacing": sp, "plaza": plaza, "spoke_split": split, "centre": [0, 0]}})
    start = {}
    for c in area.PATTERNS["radial"](poly, o):
        if ":spoke:" in c["name"]:
            start[int(c["name"].split(":")[3])] = round(min(math.hypot(*p) for p in c["points"]), 6)
    radii = sorted(set(start.values()))
    first = radii[0]
    assert first == (o["plaza"] if o["plaza"] else sp) and (len(start) >= 3)
    inner = sum(v == first for v in start.values())
    fine = max(start) + 1
    count = inner
    for k in range(1, int(1500 / sp) + 1):
        r = k * sp
        if r <= first + 1e-9:
            continue
        new, doubled = sum(abs(v - r) < 1e-6 for v in start.values()), count
        while split and 2 * math.pi * r / doubled > 1.6 * sp:  # a big plaza can need more than one doubling at a ring
            doubled *= 2
        assert new == doubled - count, (r, new, count)
        count = doubled
    assert count == fine and (split or count == inner)
    ids = sorted(start)
    assert len(ids) == len(set(ids)) == fine  # every angle of the finest division carries one spoke


# A ring is a polygon: the middle of each of its segments is at most 0.25 m inside the radius (the literal, not the constant under test), on a round area of 1500 m with the default
# options, so rings of every size from the plaza to 1500 m are there. Cannot see: the rings after the outline cut them (the vertices stay).
def test_ring_chords_stay_within_the_sagitta():
    circle = [[1500 * math.cos(2 * math.pi * i / 90), 1500 * math.sin(2 * math.pi * i / 90)] for i in range(90)]
    poly, o = pattern_of({"outline": circle, "options": {"pattern": "radial", "centre": [0, 0]}})
    rings = [c for c in area.PATTERNS["radial"](poly, o) if ":ring:" in c["name"]]
    assert len(rings) >= 15
    for c in rings:
        r = o["plaza"] if ring_k(c["name"]) == 0 else ring_k(c["name"]) * o["ring_spacing"]
        for p, q in zip(c["points"], c["points"][1:]):
            assert r - 0.25 - 1e-9 <= math.hypot((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) <= r + 1e-9, c["name"]


# The default number of spokes: the arc between two spokes at the middle ring is within a quarter of the ring spacing, and it is the smallest count that does so (so the centre is not crowded).
# Cannot see: the choice at ring counts where no number fits.
@pytest.mark.parametrize("R", [250, 400, 700, 1000])
def test_default_spoke_count_gives_the_arc_at_the_middle_ring(R):
    circle = [[R * math.cos(2 * math.pi * i / 60), R * math.sin(2 * math.pi * i / 60)] for i in range(60)]
    poly, o = pattern_of({"outline": circle, "options": {"pattern": "radial", "centre": [0, 0]}})
    radii = patterns.rings(o, max(math.hypot(*p) for p in poly))
    mid = min(range(len(radii)), key=lambda i: abs(radii[i][1] - max(math.hypot(*p) for p in poly) / 2))
    arc = lambda n: 2 * math.pi * radii[mid][1] / patterns.spokes_at(radii, n, o)[mid]
    n = len({c["name"].split(":")[3] for c in area.PATTERNS["radial"](poly, o) if ":spoke:" in c["name"] and c["points"][0][0] ** 2 + c["points"][0][1] ** 2 < (o["plaza"] + 1) ** 2})
    assert abs(arc(n) / 100 - 1) <= 0.25 and all(abs(arc(m) / 100 - 1) > 0.25 for m in range(3, n))  # the literal 0.25, not the constant under test


# --- natural --------------------------------------------------------------------------------------------
def snapshot(a):
    poly, o = pattern_of(a)
    return [(c["name"], c["points"]) for c in area.PATTERNS["natural"](poly, o)]


# No vertex of a natural street turns more than 15 degrees at bend 0.3 (a zigzag is two sharp turns close together; the bow had 4 segments and turned 62 degrees at its middle).
# Measured on the pattern output, without the pieces under min_piece (the generator drops them; a piece of 6 m has no room for a smooth end): the build moves a node by up to the merge distance and bends the first segment of its streets, as it does for every pattern.
@settings(max_examples=12, deadline=None)
@given(seeds)
def test_bent_streets_have_no_sharp_vertex(seed):
    a = pattern_area(seed, "natural")
    a["options"]["bend"] = 0.3
    poly, o = pattern_of(a)
    for c in area.PATTERNS["natural"](poly, o):
        for p, q, r in zip(c["points"], c["points"][1:], c["points"][2:]) if geom.length(c["points"]) >= o["min_piece"] else []:  # shorter ones are left out by the generator
            turn = abs((math.atan2(r[1] - q[1], r[0] - q[0]) - math.atan2(q[1] - p[1], q[0] - p[0]) + math.pi) % (2 * math.pi) - math.pi)
            assert turn < math.radians(15), (c["name"], math.degrees(turn))


# At regularity 0 no junction has 5 or more arms (corners closer than SHORT joined in groups of up to 6 and made fans of 13 times the squared width) and no junction polygon is bigger
# than 9 times the square of its widest arm (13.5 before; 7.8 now, an acute 4-way). Five areas that had fans. Cannot see: other areas; a bound of 6, which the acute 4-ways stay over (8 of 373 nodes in 30 areas).
@pytest.mark.parametrize("seed", [4, 9, 13, 14, 16])
def test_no_fan_junctions_at_regularity_0(seed):
    rnd = random.Random(seed)
    outline = make_outline(rnd, rnd.random() < 0.5, 300, 800)
    net = area.generate({"outline": outline, "options": {"pattern": "natural", "cells": True, "block": rnd.uniform(70, 130), "seed": seed, "regularity": 0, "bend": 0.15, "outline_street": rnd.random() < 0.5}})
    arms = {}
    for s in net["streets"]:
        for k in ("node_a", "node_b"):
            arms.setdefault(s[k], []).append(templates.total(s["template"]))
    for n in net["nodes"]:
        if len(arms[n["id"]]) >= 3:
            poly = n["polygon"]
            assert len(arms[n["id"]]) < 5 and abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2 < 9 * max(arms[n["id"]]) ** 2, n["id"]


# The same seed gives the same streets, point for point; another seed gives other ids and other places, also after the build. Cannot see: seeds that give the same network by chance.
def test_natural_is_decided_by_the_seed():
    a = {"outline": RECT, "options": {"pattern": "natural", "cells": True}}
    other = {"outline": RECT, "options": {"pattern": "natural", "cells": True, "seed": 2}}
    assert snapshot(a) == snapshot(dict(a, options={"pattern": "natural", "cells": True, "seed": 1}))
    assert {n for n, _ in snapshot(a)} != {n for n, _ in snapshot(other)} and D(area.generate(a)) != D(area.generate(other))


# A natural street is named by the two lattice cells of its seed points, the smaller first (so the id does not depend on which side of the edge is looked at first). Cannot see: the cells being the right ones.
def test_natural_ids_name_the_two_cells_in_sorted_order():
    names = [n for n, _ in snapshot({"outline": RECT, "options": {"pattern": "natural", "cells": True}})]
    cells = [tuple(map(int, re.match(r"g:natural:(-?\d+)_(-?\d+)\|(-?\d+)_(-?\d+)", n).groups())) for n in names]
    assert len(cells) > 40 and all(c[:2] < c[2:] for c in cells)


# Regularity r gives round(10 r) Lloyd steps (0 for 0, 5 for 0.5, 10 for 1): the points equal the raw points relaxed that many times, exactly. Cannot see: whether a step is a good Lloyd step.
def test_regularity_sets_the_number_of_relaxation_steps():
    box = (0, 0, 500, 500)
    raw = patterns.points(box, 90, 1, 0)[1]
    for r, steps in ((0.5, 5), (1.0, 10)):
        want = raw
        for _ in range(steps):
            want = patterns.relax(want)
        assert patterns.points(box, 90, 1, r)[1] == want, r


# The triangles of the Delaunay step cover the convex hull of the points exactly (area sum), on 3000 random points, and there are 2n - 2 - h of them. A frame that is too small
# removes thin triangles on the hull. Cannot see: whether each triangle is Delaunay (the circumcircle test in the pattern checks that on its own).
def test_delaunay_covers_the_hull():
    rnd = random.Random(3)
    pts = [(rnd.uniform(0, 1000), rnd.uniform(0, 1000)) for _ in range(3000)]
    T = patterns.delaunay(pts)[0]
    area2 = lambda poly: abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2
    tri = sum(area2([pts[k] for k in t]) for t in T.values())
    hull = geom.hull(pts)
    assert abs(tri - area2(hull)) < 1e-6 * area2(hull) and len(T) == 2 * len(pts) - 2 - len(hull)


def cell_sizes(pts, box):
    """sqrt(area) of the Voronoi cell of each point, by sampling the box every 4 m and giving each sample to the nearest point (own brute force over the points near it).
    Only cells that touch no border sample count."""
    step = 4.0
    n = int((box[2] - box[0]) / step)
    hit, edge = {}, set()
    near = lambda x, z: min(range(len(pts)), key=lambda k: (pts[k][0] - x) ** 2 + (pts[k][1] - z) ** 2)
    grid = {}
    for k, p in enumerate(pts):
        grid.setdefault((int(p[0] // 100), int(p[1] // 100)), []).append(k)
    for i in range(n):
        for j in range(n):
            x, z = box[0] + (i + 0.5) * step, box[1] + (j + 0.5) * step
            cand = [k for u in (-1, 0, 1) for v in (-1, 0, 1) for k in grid.get((int(x // 100) + u, int(z // 100) + v), [])]
            k = min(cand, key=lambda k: (pts[k][0] - x) ** 2 + (pts[k][1] - z) ** 2)
            hit[k] = hit.get(k, 0) + 1
            if i in (0, n - 1) or j in (0, n - 1):
                edge.add(k)
    return [math.sqrt(v * step * step) for k, v in hit.items() if k not in edge]


# The median cell size is within 20 percent of `block` for several blocks and seeds at regularity 0, 0.5 and 1, and a relaxed set has more even cells than a raw one (variation of cell size).
# Cannot see: the cells at the outline (they are clipped); the sizes after the corners are joined and the cleaning.
@pytest.mark.parametrize("block, seed", [(60, 1), (90, 2), (90, 3), (130, 4)])
def test_natural_median_cell_size_is_the_block(block, seed):
    cv = {}
    for reg in (0, 0.5, 1):
        _, pts = patterns.points((0, 0, 1200, 1200), block, seed, reg)
        sizes = cell_sizes([p for p in pts], (200, 200, 1000, 1000))
        assert len(sizes) >= 8 and abs(statistics.median(sizes) / block - 1) < 0.2, (reg, statistics.median(sizes) / block)
        cv[reg] = statistics.pstdev(sizes) / statistics.mean(sizes)
    assert cv[1] < cv[0], cv


# A move of the outline by 1 m (some direction) keeps every street whose two seed points are more than 2 blocks inside the outline, and none appears that was not there.
# Cannot see: the streets near the outline (they change on purpose). The area is convex, 1200 to 1500 m across, with blocks of at most 80 m: 94 of 100 seeds have 5 deep streets
# (with the old random outline and blocks of up to 130 m only 35 did, so assume() dropped most examples and Hypothesis stopped with filter_too_much under load).
@settings(max_examples=15, deadline=None)
@given(seeds, st.floats(0, 2 * math.pi))
def test_natural_ids_survive_a_move_of_the_outline(seed, th):
    a = pattern_area(seed, "natural", lo=1200, hi=1500)
    a["outline"] = make_outline(random.Random(seed), True, 1200, 1500)
    a["options"].update(outline_street=True, block=min(a["options"]["block"], 80))
    moved = dict(a, outline=[[x + math.cos(th), z + math.sin(th)] for x, z in a["outline"]])
    block = a["options"]["block"]
    poly, o = pattern_of(a)
    ring = [tuple(p) for p in poly + poly[:1]]
    ids, pts = patterns.points((min(p[0] for p in poly), min(p[1] for p in poly), max(p[0] for p in poly), max(p[1] for p in poly)), block, a["options"]["seed"], a["options"]["regularity"])
    far = {"%d_%d" % i for i, p in zip(ids, pts) if inside(poly, p, 0) and dist_to_line(p, ring) > 2 * block}
    deep = lambda name: all(p in far for p in name.split(":")[2].split("|"))
    mine, theirs = {n for n, _ in snapshot(a)}, {n for n, _ in snapshot(moved)}
    assume(len([n for n in mine if deep(n)]) >= 5)
    assert {n for n in mine if deep(n)} == {n for n in theirs if deep(n)}


# bend 0 gives straight edges; bend b gives a bow of at most b times the length (sin squared, so the ends stay straight). Streets that touch the outline are skipped.
# Cannot see: the shape of the bow (only its size).
@pytest.mark.parametrize("bend", [0, 0.15, 0.3])
def test_natural_bend_is_a_fraction_of_the_edge_length(bend):
    poly, o = pattern_of({"outline": RECT, "options": {"pattern": "natural", "cells": True, "block": 60, "bend": bend, "regularity": 0.5}})
    out = [c["points"] for c in area.PATTERNS["natural"](poly, o) if all(dist_to_line(p, [tuple(q) for q in poly + poly[:1]]) > 1 for p in c["points"])]
    dev = [max(dist_to_line(p, [pts[0], pts[-1]]) / math.dist(pts[0], pts[-1]) for p in pts) for pts in out if len(pts) > 2]
    assert len(out) > 10 and max(dev, default=0) <= bend + 1e-9
    assert (max(dev) > 0.8 * bend) if bend else (len(dev) == 0 or max(dev) < 1e-9)


# Pattern output on a rectangle and an L, 5 seeds, own measuring: (1) no street between two inner corners is shorter than 0.05 block (corners closer than 0.3 block are joined in pairs: 4 of 1129 are under 0.1 block, 84 of 1341 without joining);
# (2) no street end that is off the outline lies closer to it than 0.3 block (a corner that close moves onto the outline, so no stub of a few metres is left); (3) at most 5 percent
# of the street ends that are alone on the outline meet it under 60 degrees (the last stretch is bent square), where without the bending 45 percent do.
# Cannot see: the shape of the bend; ends where two streets meet.
def test_natural_corners_ends_and_angles_at_the_outline():
    L = [[0, 0], [600, 0], [600, 200], [300, 200], [300, 500], [0, 500]]
    short, near, angles = [], [], []
    for outline in (RECT, L):
        for seed in range(1, 6):
            poly, o = pattern_of({"outline": outline, "options": {"pattern": "natural", "cells": True, "block": 60, "regularity": 0, "seed": seed}})
            ring = [tuple(p) for p in poly + poly[:1]]
            for c in area.PATTERNS["natural"](poly, o):
                ends = [dist_to_line(c["points"][i], ring) for i in (0, -1)]
                short += [geom.length(c["points"]) / 60] * (min(ends) > 1e-6)
            poly, o = pattern_of({"outline": outline, "options": {"pattern": "natural", "cells": True, "block": 90, "seed": seed}})
            out = area.PATTERNS["natural"](poly, o)
            count = {}
            for c in out:
                for i in (0, -1):
                    count[tuple(round(x, 3) for x in c["points"][i])] = count.get(tuple(round(x, 3) for x in c["points"][i]), 0) + 1
            for c in out:
                for a, b in ((c["points"][0], c["points"][1]), (c["points"][-1], c["points"][-2])):
                    d, j, _, _ = geom.nearest(ring, a)
                    near += [d / 90] * (d > 1e-6)
                    if d < 1e-6 and count[tuple(round(x, 3) for x in a)] == 1:
                        t, u = (ring[j + 1][0] - ring[j][0], ring[j + 1][1] - ring[j][1]), (b[0] - a[0], b[1] - a[1])
                        angles.append(math.degrees(math.asin(min(1, abs(t[0] * u[1] - t[1] * u[0]) / math.hypot(*t) / math.hypot(*u)))))
    assert len(short) > 500 and min(short) > 0.05, min(short)
    assert len(near) > 100 and min(near) >= 0.3 - 1e-9, min(near)
    assert len(angles) > 100 and sum(x < 60 for x in angles) <= 0.05 * len(angles), sum(x < 60 for x in angles) / len(angles)


# Pattern output for star-shaped outlines with 300 to 900 m across, strong bend: every point of every street lies inside the outline (1e-6), also where a street is bent square at a reflex
# corner. Cannot see: the network after the build (the checks below do).
@settings(max_examples=40, deadline=None)
@given(seeds)
def test_natural_pattern_points_are_inside_the_outline(seed):
    rnd = random.Random(seed)
    poly, o = pattern_of({"outline": make_outline(rnd, False, 300, 900), "options": {"pattern": "natural", "cells": True, "block": rnd.uniform(60, 120), "seed": seed, "regularity": rnd.random(), "bend": 0.3}})
    out = area.PATTERNS["natural"](poly, o)
    assert out and all(inside([list(p) for p in poly], p, 1e-6) for c in out for p in c["points"])


# --- both patterns through the N2a path ---------------------------------------------------------------------------
# Random areas, outline street on and off, 0 to 2 drawn streets: every generated point inside the outline (the template half width when the outline street is on), planar, the validator
# clean, no invalid junction or eaten street between generated streets, no generated dead end, no generated arm under min_cross_angle at a locked street, drawn streets stay and keep their
# distance, the same network when the input is shuffled. Cannot see: shapes thinner than 17 degrees, outlines over 600 m; the cells (the cell checks do).
@pytest.mark.parametrize("pattern", ["radial", "natural"])
@settings(max_examples=12, deadline=None)
@given(seeds, st.integers(0, 2))
def test_patterns_are_clean_and_independent_of_order(pattern, seed, k):
    check_clean(pattern_area(seed, pattern, k))


def check_clean(a):
    net = area.generate(a)
    poly = net["options"]["area"]["outline"]
    tol = templates.half_widths("collector")[0] if a["options"]["outline_street"] else 1e-6
    assume(gen(net))
    node = {n["id"]: n for n in net["nodes"]}
    snap = net["options"]["snap"] + net["options"]["merge"]
    for s in gen(net):  # an end that is a drawn street's node may sit outside by snap + merge: the generator may not move a drawn node
        assert all(inside(poly, p, snap if i in (0, len(s["points"]) - 1) and node[s["node_a" if i == 0 else "node_b"]]["locked"] else tol) for i, p in enumerate(s["points"])), s["id"]
    isgen = {s["id"] for s in gen(net)}
    assert [c for c in crossings_without_node(net) if c[0] in isgen or c[1] in isgen] == []  # a drawn street may cross itself
    assert contract_errors(net) == []
    by = {s["id"]: s for s in net["streets"]}
    bad = {r["node"] for r in net["report"] if r["kind"] == "junction_invalid"}
    assert not [s for s in gen(net) if s["node_a"] in bad or s["node_b"] in bad] and not [r for r in net["report"] if r["kind"] == "infeasible" and by[r["street"]] in gen(net)]
    o = net["options"]["area"]["options"]
    assert bad_arms(net, net["options"]["area"], a["options"]["outline_street"], o["min_cross_angle"]) == ([], [])
    drawn_win(a, net)
    b = dict(a, outline=a["outline"][1:] + a["outline"][:1], streets=a["streets"][::-1])
    assert D(area.generate(b)) == D(net)
    return net


# The patterns do not make locked streets infeasible: with 2 or 4 drawn streets the number of eaten locked streets is not higher than without the pattern. Fixed cases of the audit shapes.
# Cannot see: other shapes and seeds.
@pytest.mark.parametrize("pattern, kind, k, block, seed", [("radial", "coast", 2, 100, 4), ("radial", "coast", 4, 100, 3), ("radial", "thin", 2, 100, 1), ("radial", "notch", 4, 100, 4), ("natural", "thin", 2, 100, 1),
                                                           ("natural", "notch", 4, 100, 4), ("natural", "triangle", 2, 100, 1), ("natural", "notch", 2, 100, 0)])
def test_patterns_do_not_eat_locked_streets(pattern, kind, k, block, seed, monkeypatch):
    a = crowd_area(kind, k, block, seed)
    a["options"] = {"pattern": pattern, "min_spacing": 30, "cells": True}
    monkeypatch.setitem(area.PATTERNS, "none", lambda poly, o: [])
    net, base = area.generate(a), area.generate(dict(a, options=dict(a["options"], pattern="none")))
    assert eaten_locked(net) <= eaten_locked(base), (eaten_locked(net), eaten_locked(base))
    assert not [r for r in net["report"] if r["kind"] == "infeasible" and next(s for s in net["streets"] if s["id"] == r["street"])["provenance"]["mode"] == "gen"]


# A cut can leave a piece that is one point (two cuts at the same place). It is dropped: it was built as a street and the build refused it. Inputs: 3 areas of the audit sweeps that crashed
# (bend 0.4, small blocks, 2 drawn streets; the id of the piece ends in ~0 or ~0~0), one of them moved by 1 m; natural_10 has a street that leaves a node and comes back to it within the merge distance (the build must keep that hook as a street of two points at least). Cannot see: other ways that a cut piece goes bad.
@pytest.mark.parametrize("name, move", [("natural_13", 0), ("natural_13", 1), ("natural_548", 0), ("natural_538", 0), ("natural_10", 0)])
def test_a_cut_piece_of_one_point_is_dropped(name, move):
    a = json.loads((Path(__file__).parent / "cases" / (name + ".json")).read_text())
    a["outline"] = [[x + move, z] for x, z in a["outline"]]
    net = area.generate(a)  # natural_538 keeps no generated street: its junctions do not fit (crossings at 20 degrees on 16 m arms), it says gen_none
    assert (gen(net) or [r for r in net["report"] if r["kind"] == "gen_none" and r["candidates"]]) and all(len({tuple(p) for p in s["points"]}) > 1 for s in net["streets"])


# A natural area of 1300 m by 1300 m (570 streets) is built in seconds (1.3 s; 50 to 80 s when the build compared every street with every other). The limit is 15 times the time.
# Cannot see: a slowdown under 15 times, or other shapes.
def test_a_large_natural_area_is_built_fast():
    t = time.time()
    assert len(area.generate({"outline": [[0, 0], [1300, 0], [1300, 1300], [0, 1300]], "options": {"pattern": "natural", "cells": True}})["streets"]) > 500
    assert time.time() - t < 20


# A pattern that leaves no generated street says so: one "gen_none" entry with the reason (a ring spacing of 100 m in an area of 150 m by 276 m: every candidate is cleaned away; 400 m in
# a 160 m square: no candidate). An area with streets has none. Cannot see: the wording of the reason.
@pytest.mark.parametrize("size, spacing, candidates", [([150, 276], 100, True), ([160, 160], 400, False)])
def test_a_pattern_without_streets_reports_gen_none(size, spacing, candidates):
    outline = [[0, 0], [size[0], 0], [size[0], size[1]], [0, size[1]]]
    net = area.generate({"outline": outline, "options": {"pattern": "radial", "ring_spacing": spacing}})
    none = [r for r in net["report"] if r["kind"] == "gen_none"]
    assert not gen(net) and len(none) == 1 and (none[0]["candidates"] > 0) == candidates and none[0]["pattern"] == "radial" and none[0]["why"]
    assert not [r for r in area.generate({"outline": RECT, "options": {"pattern": "radial"}})["report"] if r["kind"] == "gen_none"]


# The area command takes the pattern and its options from the json; wrong option values are refused.
@pytest.mark.parametrize("pattern", ["radial", "natural"])
def test_command_line_and_input_errors(pattern, tmp_path):
    f = tmp_path / "a.json"
    f.write_text(json.dumps({"outline": RECT, "options": {"pattern": pattern}}))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    r = subprocess.run([sys.executable, "-m", "polyfactory.citygen.streets", "area", str(f), "-o", str(tmp_path / "n.json")], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and network.errors(network.load(tmp_path / "n.json")) == [] and any(":%s:" % pattern in s["id"] for s in network.load(tmp_path / "n.json")["streets"]), r.stderr
    for bad in ({"links": 2} if pattern == "natural" else {"plaza": "x"}, {"ring_spacing": -5}):
        with pytest.raises(ValueError):
            area.generate({"outline": RECT, "options": dict(bad, pattern=pattern)})
