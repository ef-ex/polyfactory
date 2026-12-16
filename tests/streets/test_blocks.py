"""Checks for blocks and the lots that fill them (blocks.py): pytest tests/streets/test_blocks.py -q. Each check has been seen red under a mutation
(n3b/REPORT.md). Every check says in its comment what it cannot see. The geometry checks use their own measures (distances to the edge lines,
areas, the street centre lines), not the slicing code.
"""
import functools
import json
import math
import random

import pytest
from hypothesis import example, given, settings

from polyfactory.citygen.streets import area, blocks, build, lots, network, templates
from polyfactory.citygen.streets.geom import area as poly_area, dist, hull, inside, length, nearest, overlap, simple, unit
from tests.streets import fixtures
from tests.streets.test_area import make_outline, seeds
from tests.streets.test_streets import short_street

L_SHAPE = [[0, 0], [600, 0], [600, 200], [300, 200], [300, 500], [0, 500]]
CIRCLE = [[300 + 300 * math.cos(2 * math.pi * i / 14), 300 + 300 * math.sin(2 * math.pi * i / 14)] for i in range(14)]
AREAS = {"natural_L": {"outline": L_SHAPE, "options": {"pattern": "natural", "cells": True, "regularity": 0.5}}, "lshape": {"outline": L_SHAPE},
         "radial": {"outline": CIRCLE, "options": {"pattern": "radial"}}}


@functools.lru_cache(None)
def filled(name, preset="urban"):
    net = area.generate(AREAS[name]) if name in AREAS else build.build(fixtures.FIXTURES[name]())
    return json.dumps(blocks.fill(net, preset))


def line_dist(p, a, b):
    """Signed distance of p from the line through a and b, positive on its left."""
    d = unit(a, b)
    return d[0] * (p[1] - a[1]) - d[1] * (p[0] - a[0])


# The skeleton of random polygons: every arc point is as far from the line of its two edges (within 1e-4 m, the ridge rule), and on a convex polygon
# no other edge line is nearer (the skeleton of a convex polygon is the medial axis of its edge lines). The faces of the arcs and the outline
# are one per edge, each touches only its edge, and their areas sum to the polygon. Cannot see: other edge lines nearer on a polygon that is not
# convex (no simple oracle there); polygons with collinear edges or holes.
@settings(max_examples=150, deadline=None)
@given(seeds)
def test_skeleton(seed):
    rnd = random.Random(seed)
    convex = rnd.random() < 0.5
    P = [tuple(p) for p in make_outline(rnd, convex, 20, 200)]
    P = hull(P) if convex else P
    if not simple(P) or poly_area(P) <= 0:
        return
    n, arcs = len(P), blocks.skeleton(P)
    assert arcs is not None
    E = [(P[k], P[(k + 1) % n]) for k in range(n)]
    for a, c, i, j in arcs:
        for q in (a, c):
            di, dj = line_dist(q, *E[i]), line_dist(q, *E[j])
            assert abs(di - dj) < 1e-4 and di > -1e-6, (q, i, j, di, dj)
            assert not convex or all(line_dist(q, *e) >= di - 1e-6 for e in E), (q, i)
    pts, edges = blocks._arrange([(a, c, k) for k, (a, c) in enumerate(E)] + [(a, c, None) for a, c, _, _ in arcs])
    faces = blocks._walk(pts, edges)
    labels = [{x for u, v in zip(r, r[1:] + r[:1]) for x in edges[(min(u, v), max(u, v))]} for r in faces]
    assert sorted(len(x) for x in labels) == [1] * n and set().union(*labels) == set(range(n))
    assert abs(sum(poly_area([pts[i] for i in r]) for r in faces) - poly_area(P)) < 1e-9 * poly_area(P)


def tangent(s, side, q):
    """The street direction at the foot of the kerb point q: the centre line point nearest to q lies on a segment (its direction) or is a
    vertex (the mean of its two segments, the tangent of the polyline there)."""
    P = [tuple(x) for x in s["points"]]
    _, j, t, _ = nearest(P, q)
    if 0 < t < 1 or not (0 < j + (t == 1) < len(P) - 1):
        return unit(P[j], P[j + 1])
    v = j + (t == 1)
    m = [x + y for x, y in zip(unit(P[v - 1], P[v]), unit(P[v], P[v + 1]))]
    return (m[0] / math.hypot(*m), m[1] / math.hypot(*m))


# Skeleton mode on three generated areas and a drawn grid with a curve and a diagonal:
# coverage: the lots and interiors of each block sum to its area (1e-6 relative) and no two overlap (geom.overlap at 1e-6 m), so there is no gap;
# depth (S1 of the N3b audit): no lot point (corners and 8 points on each side) lies farther than 1.5 preset depths from the lot's front, and
# the grid fixture has interiors (its blocks are deeper than two lot depths);
# access: the front of each lot lies on the lot outline and on its kerb (network.errors), at least the minimum frontage long or reported lot_short,
# and a reported lot is the only lot of its street side; merges: a lot with neighbours is at least half the minimum frontage times the depth in
# area and a quarter of the depth deep (the depth is the preset's or the side's mean, the smaller);
# square: each side of a lot that is not a corner lot leaves the front square to the street direction at its foot (the centre line point
# nearest to the side's front end) within 5 degrees (S3);
# corners: the lot 1 mm inside the middle of each junction chain edge belongs to the wider street (then the longer, then the smaller id), or the
# point lies in one interior (a pocket at a long chain that no lot of that street reaches within 1.5 depths), or that street has no lot in the
# block (a short side whose one odd lot went to a long street, S2);
# inside: every lot point lies inside the area outline, and network.errors sees no overlap with a street surface or junction polygon.
# odd: the share of odd lots (a triangle or a corner under 30 degrees) stays at its measured value (S2: 7.6 percent on natural_L before);
# ids: k grows along the street. Cannot see: overlaps thinner than 1e-6 m; a side split at a sharp turn (the merge rule works per part); how a lot looks.
@pytest.mark.parametrize("name", ["natural_L", "lshape", "radial", "grid_curved_diag"])
def test_skeleton_lots_fill_their_blocks(name):
    net = json.loads(filled(name))
    p, st = lots.load("urban"), {s["id"]: s for s in net["streets"]}
    assert network.errors(net) == [] and net["lots"] and (name != "lshape" or net["interiors"])
    odd = sum(blocks.odd(l["polygon"]) for l in net["lots"]) / len(net["lots"])  # S2: measured 0.028, 0, 0, 0.055
    assert odd <= {"natural_L": 0.04, "lshape": 0, "radial": 0, "grid_curved_diag": 0.06}[name], odd
    assert not [r for r in net["report"] if r["kind"] in ("block_fallback", "block_skipped", "block_hole")]
    short = {r["lot"] for r in net["report"] if r["kind"] == "lot_short"}
    by = {}
    for l in net["lots"]:
        by.setdefault(l["block"], []).append([tuple(q) for q in l["polygon"]])
        poly, front = by[l["block"]][-1], [tuple(q) for q in l["front"]]
        assert all(nearest(poly + poly[:1], q)[0] < 1e-6 for q in front), l["id"]
        assert length(front) >= p["frontage"][0] - 1e-9 or l["id"] in short, l["id"]
        far = [(a[0] + (c[0] - a[0]) * t / 8, a[1] + (c[1] - a[1]) * t / 8) for a, c in zip(poly, poly[1:] + poly[:1]) for t in range(8)]
        assert max(nearest(front, q)[0] for q in far) <= 1.5 * p["depth"] + 1e-6, l["id"]
        if "outline" in net["options"].get("area", {}):
            ring = [tuple(q) for q in net["options"]["area"]["outline"]]
            assert all(inside(ring, q) or nearest(ring + ring[:1], q)[0] < 1e-6 for q in poly), l["id"]
        if "corner" in l["cut"]:
            continue
        for end in (front[0], front[-1]):
            k = min(range(len(poly)), key=lambda i: dist(poly[i], end))
            side = [poly[k + s] if 0 <= k + s < len(poly) else poly[(k + s) % len(poly)] for s in (-1, 1)]
            side = max(side, key=lambda q: nearest(front, q)[0])  # the neighbour that is not on the front
            t, d = tangent(st[l["street"]], l["side"], end), unit(end, side)
            assert abs(t[0] * d[0] + t[1] * d[1]) < math.sin(math.radians(5)), (l["id"], end)
    side = {}
    for l in net["lots"]:
        side.setdefault((l["street"], l["side"], l["block"]), []).append(l)
    for ls in side.values():  # a lot with neighbours on its street side is not short, small or shallow (the merge rule, on the side's mean depth)
        a = [poly_area([tuple(q) for q in l["polygon"]]) for l in ls]
        d = min(p["depth"], sum(a) / sum(l["frontage"] for l in ls))
        assert len(ls) == 1 or not short & {l["id"] for l in ls}, ls[0]["id"]
        k = sorted(ls, key=lambda l: int(l["id"].rsplit(":", 1)[1]))
        assert all(x["s1"] <= y["s0"] + 1e-6 for x, y in zip(k, k[1:])), ls[0]["id"]  # k counts along the street
        assert len(ls) == 1 or all(x >= 0.5 * p["frontage"][0] * d - 1e-6 and x / l["frontage"] >= 0.25 * d - 1e-6 for x, l in zip(a, ls)), ls[0]["id"]
    for x in net["interiors"]:
        by.setdefault(x["block"], []).append([tuple(q) for q in x["polygon"]])
    for b in net["blocks"]:
        got = by.get(b["id"], [])
        assert abs(sum(map(poly_area, got)) - poly_area([tuple(q) for q in b["polygon"]])) < 1e-6 * poly_area([tuple(q) for q in b["polygon"]]), b["id"]
        assert not any(overlap(x, y) for i, x in enumerate(got) for y in got[i + 1:]), b["id"]
    rank = lambda sid: (-templates.total(st[sid]["template"]), -length(st[sid]["points"]), sid)
    for b in blocks.faces(net):
        P = b["polygon"]
        for k, o in enumerate(b["owner"]):
            if o[0] == "c" and o[2] != o[3]:
                a, c = P[k], P[(k + 1) % len(P)]
                d = unit(a, c)
                m = ((a[0] + c[0]) / 2 - 1e-3 * d[1], (a[1] + c[1]) / 2 + 1e-3 * d[0])  # 1 mm inside the block from the chain edge
                owner = [l["street"] for l in net["lots"] if l["block"] == b["id"] and inside([tuple(q) for q in l["polygon"]], m)]
                green = [x for x in net["interiors"] if x["block"] == b["id"] and inside([tuple(q) for q in x["polygon"]], m)]
                win, gone = min(o[2:], key=rank), not [l for l in net["lots"] if l["block"] == b["id"] and l["street"] == min(o[2:], key=rank)]
                assert owner == [win] or (not owner and len(green) == 1) or (gone and len(owner) == 1), (b["id"], o)


def hips(net):
    """The share of lots with a side (5 m or longer, not on the front) at 45 degrees (within 3) to the front segment nearest to it: the hip pattern."""
    n = 0
    for l in net["lots"]:
        poly, front = [tuple(q) for q in l["polygon"]], [tuple(q) for q in l["front"]]
        for a, c in zip(poly, poly[1:] + poly[:1]):
            if dist(a, c) < 5 or max(nearest(front, a)[0], nearest(front, c)[0]) < 1e-3:
                continue
            j = nearest(front, min((a, c), key=lambda q: nearest(front, q)[0]))[1]
            f, e = unit(front[j], front[j + 1]), unit(a, c)
            if abs(math.degrees(math.acos(min(1.0, abs(f[0] * e[0] + f[1] * e[1])))) - 45) <= 3:
                n += 1
                break
    return n / len(net["lots"])


# Corners (M1 of the N3b audit): in grid blocks from 40 x 60 to 150 x 130 m and in the L-shape grid a corner belongs to one street for the whole
# depth, so under 5 percent of the lots have a side on a block diagonal (79 percent before). Cannot see: corners of natural blocks (their angles
# vary; test_lots_in_random_areas checks coverage there). Depth (S1): in the grid areas no lot corner lies farther than 1.25 preset depths from
# its front, so a region deeper than that has a rear line at the preset depth (1.5 in the L shape: the lot at its inner corner is odd).
@pytest.mark.parametrize("block", [None, (40, 60), (80, 80), (100, 70), (150, 130)])
def test_grid_corners_belong_to_one_street(block):
    net = json.loads(filled("lshape")) if block is None else blocks.fill(area.generate(
        {"outline": [[0, 0], [600, 0], [600, 450], [0, 450]], "options": {"block": [block[0] + 12, block[1] + 12], "angle": 0, "origin": [5, 5]}}))
    assert hips(net) < 0.05, (block, hips(net))
    reach = max(max(nearest([tuple(q) for q in l["front"]], tuple(q))[0] for q in l["polygon"]) for l in net["lots"])
    assert reach <= (1.5 if block is None else 1.25) * 30 + 1e-6, (block, reach)  # a region deeper than 1.25 depths gets a rear line (S1)


def random_area(seed):
    """A grid, radial or natural area in a random outline 400 to 800 m across, with a random lot preset."""
    rnd = random.Random(seed)
    pattern = rnd.choice(["grid", "radial", "natural"])
    opt = {"pattern": pattern, "outline_street": rnd.random() < 0.7, "regularity": rnd.random(), "seed": rnd.randint(1, 50)}
    if pattern == "grid":
        opt["block"] = [rnd.uniform(52, 162), rnd.uniform(52, 162)]
    a = {"outline": make_outline(rnd, rnd.random() < 0.5, 400, 800), "options": opt}
    return a, rnd.choice(["urban", "townhouse", "shops"])


# Random areas (grid, radial, natural, three skeleton presets): the lots and interiors of every block that has lots sum to its area (1e-6
# relative), no skeleton block falls back because its lots miss a part of it, no lot corner of a skeleton block lies farther than 1.5
# preset depths from its front, and a lot is odd (a triangle or a corner under 30 degrees) exactly when it is reported lot_odd, which it is
# only if no neighbour on its street side (s ranges that meet) can take it within the maximum frontage (S2). Every lot and interior point
# lies inside the area outline or within 1e-6 m of it (M2). Cannot see: an overlap that a gap of the same size cancels
# (test_skeleton_lots_fill_their_blocks checks overlaps on its fixtures).
@settings(max_examples=15, deadline=None)
@given(seeds)
@example(1057)  # S1: a sliver lot ran on behind its neighbours, 34.7 m from a 7 m front but under 20 m from its chord
@example(258086)  # M2 of the N3b audit: a junction pocket at the outline street reached past the outline
@example(94981)  # S1 of the N3b audit: wedge lots on a tight inner curve reached 50 m behind a 20 m depth
@example(205894)  # B1 of the N3b audit: a street side that lost its whole kerb to a corner lost its junction chain too
@example(3834)  # M-4 of the streets v2 audit: a lot that took a short side's odd lot turned odd and did not merge with its neighbour (12.4 + 12.5 m <= 25 m)
def test_lots_in_random_areas(seed):
    a, preset = random_area(seed)
    net = blocks.fill(area.generate(a), preset)
    assert not [r for r in net["report"] if r["kind"] == "block_fallback" and "cover" in r["why"]], (seed, preset)
    p, fb = lots.load(preset), {r["block"] for r in net["report"] if r["kind"] == "block_fallback"}
    ring = [tuple(q) for q in a["outline"]]
    for x in net["lots"] + net["interiors"]:
        assert all(inside(ring, tuple(q)) or nearest(ring + ring[:1], tuple(q))[0] < 1e-6 for q in x["polygon"]), (seed, x["id"])
    odd = {r["lot"] for r in net["report"] if r["kind"] == "lot_odd"}
    side = {}
    for l in net["lots"]:
        side.setdefault((l["street"], l["side"], l["block"]), []).append(l)
    for l in net["lots"]:
        if l["block"] not in fb:
            assert max(nearest([tuple(q) for q in l["front"]], tuple(q))[0] for q in l["polygon"]) <= 1.5 * p["depth"] + 1e-6, (seed, l["id"])
            assert blocks.odd(l["polygon"]) == (l["id"] in odd), (seed, l["id"])
            nb = [x for x in side[(l["street"], l["side"], l["block"])] if min(abs(x["s0"] - l["s1"]), abs(x["s1"] - l["s0"])) < 1e-6]
            assert l["id"] not in odd or all(x["frontage"] + l["frontage"] > p["frontage"][1] + 1e-9 for x in nb), (seed, l["id"])
    parts = {}
    for x in net["lots"] + net["interiors"]:
        parts[x["block"]] = parts.get(x["block"], 0.0) + poly_area([tuple(q) for q in x["polygon"]])
    for b in net["blocks"]:
        whole = poly_area([tuple(q) for q in b["polygon"]])
        assert b["mode"] == "none" or abs(parts.get(b["id"], 0.0) - whole) < 1e-6 * whole, (seed, preset, b["id"])


# A lot polygon with a repeated point is judged without it (blocks.fill crashed with ZeroDivisionError in odd() on an organic Innere Stadt network, N6c).
# Cannot see: other degenerate lot shapes.
def test_odd_skips_a_repeated_point():
    assert blocks.odd([(0, 0), (0, 0), (10, 0), (10, 10), (0, 10)]) is False and blocks.odd([(0, 0), (10, 0), (10, 0), (0, 10)]) is True


# Frontage mode: the lots of lots.lay and the interiors cover each block exactly (areas sum within 1e-6, no overlap); perimeter mode: one lot is
# the block. A block mode for one block id wins over the preset. Cannot see: the shape of an interior beyond its area.
# S2: an odd lot (here a triangle of 5 m frontage with no corner under 30 degrees) joins its smaller neighbour on the street side if their frontages fit the maximum (25 m),
# else it stays (and fill reports it lot_odd). Cannot see: the merge inside fill (the random areas never had such a pair; they check the report).
def test_odd_lot_joins_a_neighbour_within_the_maximum_frontage():
    out = [((("s", "R"), 0), [(0, 0), (5, 0), (2.5, 4)]), ((("s", "R"), 1), [(5, 0), (15, 0), (15, 20), (5, 20)])]
    assert blocks._odd_merge(out, {("s", "R", 0): (None, [[0, 0, 5], [1, 5, 15]])}, {"frontage": [12, 25]}) == ("s", "R", 1)
    assert blocks._odd_merge(out, {("s", "R", 0): (None, [[0, 0, 5], [1, 5, 26]])}, {"frontage": [12, 25]}) is None


def test_frontage_and_perimeter_blocks():
    net = json.loads(filled("natural_L", "suburban"))
    assert network.errors(net) == [] and net["interiors"] and {b["mode"] for b in net["blocks"]} == {"frontage"}
    for b in net["blocks"]:
        parts = [[tuple(q) for q in x["polygon"]] for x in net["lots"] + net["interiors"] if x["block"] == b["id"]]
        whole = poly_area([tuple(q) for q in b["polygon"]])
        assert abs(sum(map(poly_area, parts)) - whole) < 1e-6 * whole, b["id"]
        assert not any(overlap(x, y) for i, x in enumerate(parts) for y in parts[i + 1:]), b["id"]
    one = net["blocks"][0]["id"]
    net = blocks.fill(net, "urban", {one: "perimeter"})
    mine = [l for l in net["lots"] if l["block"] == one]
    assert network.errors(net) == [] and len(mine) == 1 and mine[0]["polygon"] == net["blocks"][0]["polygon"]
    with pytest.raises(ValueError):
        blocks.fill(net, "urban", {one: "nope"})


# Order and direction of the drawn streets do not change the lots, and a 1 m move of one street keeps the ids and shapes of the lots in every
# block that touches neither the street nor a junction at its ends (a junction there changes its arms' trims). Cannot see: moves that change
# the network's topology.
def test_lots_are_stable():
    drawn = fixtures.grid(4, 100.0)
    one = json.loads(json.dumps(blocks.fill(build.build(drawn))))
    rnd = random.Random(3)
    shuffled = [dict(d, points=d["points"][::-1] if rnd.random() < 0.5 else d["points"]) for d in rnd.sample(drawn, len(drawn))]
    assert json.loads(json.dumps(blocks.fill(build.build(shuffled))))["lots"] == one["lots"]
    moved = blocks.fill(build.build([dict(d, points=[[x + 1, z] for x, z in d["points"]]) if d["name"] == "v1" else d for d in drawn]))
    near = {n for s in moved["streets"] if s["id"].startswith("v1") for n in (s["node_a"], s["node_b"])}
    far = {s["id"] for s in moved["streets"] if not {s["node_a"], s["node_b"]} & near}
    kept = lambda net: {l["id"]: l["polygon"] for l in net["lots"] if set(next(b["streets"] for b in net["blocks"] if b["id"] == l["block"])) <= far}
    assert kept(moved) == kept(one) and len(kept(one)) > 20
    assert {l["id"]: l["polygon"] for l in moved["lots"]} != {l["id"]: l["polygon"] for l in one["lots"]}


# A street network inside a block that does not touch it makes a hole: the block is reported (block_hole) and filled in frontage mode.
# A block next to an eaten street gets no lots (block_skipped). Cannot see: holes in a skeleton block (they never reach it).
def test_holes_and_eaten_streets_are_reported():
    net = blocks.fill(build.build(fixtures.grid(3, 120.0) + [fixtures.st("inner", [(40, 60), (80, 60)], "local_residential")]))
    assert [r["kind"] for r in net["report"] if r["kind"].startswith("block_")] == ["block_hole"] and network.errors(net) == []
    net = blocks.fill(build.build(short_street(20) + [fixtures.st(n, [(x, -60), (x, 80)]) for n, x in (("l", -90), ("r", 90))]))
    assert any(r["kind"] == "infeasible" for r in net["report"]) and network.errors(net) == []
    skipped = {r["block"] for r in net["report"] if r["kind"] == "block_skipped"}
    assert len(skipped) == 2 and not [l for l in net["lots"] if l["block"] in skipped] and len(net["blocks"]) == 2
