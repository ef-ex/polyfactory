"""Checks for the flow pattern (patterns.flow, pattern "natural") and the flow numbers of analyse. Each check has been seen red under a mutation (list in
n6c/REPORT.md). Every check says in its comment what it cannot see.
"""
import math
import random

from hypothesis import given, settings, strategies as st

from polyfactory.citygen.streets import analyse, area, patterns
from polyfactory.citygen.streets.geom import inside, length, nearest, point_at, seg_isect
from tests.streets.test_area import make_outline, random_drawn, seeds
from tests.streets.test_patterns import check_clean, pattern_of

SQUARE = lambda s: [[0, 0], [s, 0], [s, s], [0, s]]


def flow_area(seed, k):
    """A random outline (200 to 700 m), every flow option at random, 0 to 2 drawn streets."""
    rnd = random.Random(seed)
    outline = make_outline(rnd, rnd.random() < 0.5, 200, 700)
    opt = {"pattern": "natural", "outline_street": rnd.random() < 0.5, "block": [rnd.uniform(35, 80), rnd.uniform(90, 220)], "seed": rnd.randrange(100),
           "angle": rnd.choice([None, rnd.uniform(0, 180)]), "curvature": rnd.uniform(0, 40), "links": rnd.random(), "four_way": rnd.random(), "jitter": rnd.random(),
           "min_spacing": 30}
    return {"outline": outline, "streets": random_drawn(rnd, outline, k), "options": opt}


# 40 random areas through the network checks of the other patterns (check_clean: inside, planar, validator clean, no invalid or eaten junction at a generated street, no
# generated dead end or shallow arm, drawn streets win, the same network for another input order). Cannot see: outlines over 700 m, zones (test_zones does).
@settings(max_examples=40, deadline=None)
@given(seeds, st.integers(0, 2))
def test_flow_is_clean_and_independent_of_order(seed, k):
    check_clean(flow_area(seed, k))


# A 1 km square with the defaults reads as flow, by the numbers of the OSM areas (n6c/REPORT.md): blocks at least 2 times as long as wide (Grinzing 2.8, Hannes' circle 2.9),
# at least half the street length in strokes over 300 m, wiggle under 4 degrees per 10 m, at most a quarter 4-way junctions. The pattern's streets touch each other as one
# network (no island). The old cells fail the first three. Cannot see: the look of a single street; other outlines; an island that the build's clean-up makes when it
# drops a cross street (n6c/REPORT.md, open problems).
def test_the_defaults_read_as_flow_and_the_cells_do_not():
    for seed in (1, 2, 3):
        a = {"outline": SQUARE(1000), "options": {"pattern": "natural", "outline_street": False, "seed": seed}}
        m = analyse.metrics(analyse.net_ways(area.generate(a)), 1e9)
        assert m["elongation"] >= 2 and m["long_share"] >= 0.5 and m["wiggle"] <= 4 and m["way4"] <= 0.25, m
        assert islands(patterns.flow(*pattern_of(a))) == 1
    c = analyse.metrics(analyse.net_ways(area.generate({"outline": SQUARE(1000), "options": {"pattern": "natural", "cells": True, "outline_street": False}})), 1e9)
    assert c["elongation"] < 2 and c["long_share"] < 0.5 and c["wiggle"] > 4, c


def islands(cands):
    """The number of groups of candidates that touch: an end of one within 0.5 m of another, or a crossing."""
    root = list(range(len(cands)))
    find = lambda i: i if root[i] == i else find(root[i])
    P = [[tuple(p) for p in c["points"]] for c in cands]
    for i, c in enumerate(P):
        for j, d in enumerate(P):
            if i != j and (min(nearest(d, e)[0] for e in (c[0], c[-1])) < 0.5 or any(seg_isect(a, b, x, y) for a, b in zip(c, c[1:]) for x, y in zip(d, d[1:]))):
                root[find(i)] = find(j)
    return len({find(i) for i in root})


# The curvature option is the turn of the flow streets per 100 m (chords of 50 m, 300 m from the edge of a 1.4 km square, mean of 2 seeds), within 25 percent;
# 0 gives straight streets. Cannot see: how the turn spreads (one sharp bend and a straight run give the same mean); curvature over 20 (30 gives about 21).
def test_the_curvature_option_is_the_turn_per_100_m():
    for c in (0, 10, 20):
        t = []
        for seed in (1, 2):
            poly, o = pattern_of({"outline": SQUARE(1400), "options": {"pattern": "natural", "outline_street": False, "curvature": c, "seed": seed}})
            for s in patterns.flow(poly, o):
                q = [point_at(s["points"], x) for x in range(0, int(length(s["points"])) + 1, 50)] if ":flow:" in s["name"] else []
                h = [math.atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(q, q[1:]) if all(300 < v < 1100 for v in a + b)]
                t += [abs((y - x + math.pi) % (2 * math.pi) - math.pi) for x, y in zip(h, h[1:])]
        turn = math.degrees(sum(t) / len(t)) * 2
        assert (turn < 0.5) if c == 0 else abs(turn - c) <= 0.25 * c, (c, turn)


# In a zone, the borders of the higher zones stop the flow streets: no candidate point lies more than 1 m inside a higher zone (without it the streets run through and the
# cut leaves stubs). Cannot see: how the ends at the border join the other zone (the seam join does that).
def test_higher_zones_stop_the_flow_streets():
    hole = [(300.0, 300.0), (700.0, 300.0), (700.0, 650.0), (300.0, 650.0)]
    poly, o = pattern_of({"outline": SQUARE(1000), "options": {"pattern": "natural", "outline_street": False}})
    out = patterns.flow(poly, dict(o, holes=[hole]))
    inner = [(x, z) for x, z in [(310, 310), (690, 310), (690, 640), (310, 640)]]
    assert len(out) > 30 and not [p for c in out for p in c["points"] if inside(inner, p)]


# The flow numbers on networks whose answer is known: 4 straight streets of 600 m, 60 m apart, linked at x = 60, 240, 420 (blocks 60 x 180: elongation 3, all length but the
# 60 m links in strokes over 300 m, no wiggle, no turn); a quarter circle of radius 300 m turns 19.1 degrees per 100 m. Cannot see: OSM data (test_zones keeps the
# OSM numbers of the windows), a region polygon.
def test_the_flow_numbers_of_known_networks():
    ways = [{"pts": [(0.0, 60.0 * i), (600.0, 60.0 * i)]} for i in range(4)] + [{"pts": [(x, 60.0 * i), (x, 60.0 * i + 60)]} for i in range(3) for x in (60.0, 240.0, 420.0)]
    ways = [dict(w, keys=["%s" % (p,) for p in w["pts"]]) for w in ways]
    m = analyse.metrics(ways, 1e9)
    assert abs(m["elongation"] - 3) < 1e-6 and abs(m["long_share"] - 2400 / (2400 + 540)) < 1e-6 and m["wiggle"] < 1e-6 and m["turn"] < 1e-6, m
    arc = [(300 * math.cos(a / 200 * math.pi / 2), 300 * math.sin(a / 200 * math.pi / 2)) for a in range(201)]
    m = analyse.metrics([{"pts": arc, "keys": ["%s" % (p,) for p in arc]}], 1e9)
    assert abs(m["turn"] - 100 / 300 * 180 / math.pi) < 0.5 and abs(m["wiggle"] - 10 / 300 * 180 / math.pi) < 0.1, m


# Fans (Chen 2008, a radial basis field): on a 1 km square with a fan at (500, 500), the two halves of a roundabout of radius FAN_RING `across` lie round the point,
# at least 4 flow streets start on it, and each leaves it pointing away from the point (within 15 degrees, 1 `across` out). A fan point outside the outline is
# refused. Cannot see: how far the fan reaches; a fan point on a drawn street (the roundabout is then left out and the streets start at the point).
def test_fans_open_from_a_roundabout():
    a = {"outline": SQUARE(1000), "options": {"pattern": "natural", "outline_street": False, "fans": [[500, 500]]}}
    poly, o = pattern_of(a)
    across, c = o["block"][0], (500, 500)
    cands = patterns.flow(poly, o)
    ring = [p for x in cands if ":fan:" in x["name"] for p in x["points"]]
    assert len({x["name"] for x in cands if ":fan:" in x["name"]}) == 2 and all(abs(math.dist(p, c) - patterns.FAN_RING * across) < 1e-6 for p in ring)
    rays = [x["points"] for x in cands if ":flow:" in x["name"] and abs(math.dist(x["points"][0], c) - patterns.FAN_RING * across) < 1.0]
    assert len(rays) >= 4, len(rays)
    for P in rays:
        q = point_at([tuple(p) for p in P], across)
        out, r = math.atan2(q[1] - P[0][1], q[0] - P[0][0]), math.atan2(P[0][1] - c[1], P[0][0] - c[0])
        assert abs((out - r + math.pi) % (2 * math.pi) - math.pi) < math.radians(15), P[:3]
    try:
        area.generate(dict(a, options=dict(a["options"], fans=[[1500, 500]])))
        assert False, "a fan outside the outline was taken"
    except ValueError:
        pass


# The flow tolerances (analyse.FLOW_TOL) on the OSM numbers of Mauer, Grinzing and Hannes' circle and our numbers there (look/REPORT.md, measured by look/acc.py:
# flow the mean of seeds 1 to 3, a plain grid and a grid with block_jitter 0.5): flow meets every tolerance, both grids miss at least one. Cannot see: other
# areas; the numbers themselves (acc.py measures them, they are copied here).
def test_the_flow_tolerances_fail_a_grid():
    osm = {"circle": (2.86, 0.40, 4.23, 27.04), "grinzing": (2.77, 0.69, 1.86, 11.83), "mauer": (1.49, 0.88, 1.14, 6.08)}
    ours = {"circle": [(2.62, 0.55, 4.19, 23.44), (2.81, 0.82, 0.80, 55.60), (2.73, 0.80, 0.88, 27.88)],
            "grinzing": [(2.57, 0.76, 1.45, 13.21), (2.77, 0.98, 0.0, 0.0), (3.19, 0.98, 0.0, 0.0)],
            "mauer": [(1.62, 0.77, 1.31, 17.64), (1.63, 0.95, 0.40, 4.86), (1.74, 0.93, 0.41, 4.80)]}
    num = lambda t: dict(zip(analyse.FLOW_KEYS, t))
    for k, (flow, grid, jitter) in ours.items():
        assert not analyse.flow_misses(num(flow), num(osm[k])) and analyse.flow_misses(num(grid), num(osm[k])) and analyse.flow_misses(num(jitter), num(osm[k])), k


# Spacing and length of the flow streets (Jobard and Lefer: d_sep), on a 1 km square with the defaults, seeds 1 to 3, the pattern's candidates: every flow street
# is at least `along` long, and the median distance from a point of a flow street (every 10 m) to the nearest other flow street is at least 0.7 `across`
# (measured 0.76 to 0.90; with SEED_ROOM 0.3 it is 0.53 to 0.55). Cannot see: the spacing after the build's clean-up; a single pair of streets too close.
def test_flow_streets_keep_their_spacing_and_length():
    for seed in (1, 2, 3):
        poly, o = pattern_of({"outline": SQUARE(1000), "options": {"pattern": "natural", "outline_street": False, "seed": seed}})
        across, along = o["block"]
        C = [[tuple(p) for p in c["points"]] for c in patterns.flow(poly, o) if ":flow:" in c["name"]]
        assert min(length(P) for P in C) >= along - 1e-6, seed
        d = sorted(min(nearest(Q, point_at(P, 10 * k))[0] for j, Q in enumerate(C) if j != i) for i, P in enumerate(C) for k in range(1, int(length(P) / 10)))
        assert d[len(d) // 2] >= 0.7 * across, (seed, d[len(d) // 2] / across)


# Flow street length in random areas (flow_area without drawn streets, seeds 0 to 39, the pattern's candidates): every flow street is at least `along` long
# (keeping traces down to 0.3 `along` gives 28 short ones). Cannot see: drawn streets (their random lines need Hypothesis); the length after the build.
def test_flow_streets_are_at_least_along_long_in_random_areas():
    for seed in range(40):
        poly, o = pattern_of(flow_area(seed, 0))
        short = [c["name"] for c in patterns.flow(poly, o) if ":flow:" in c["name"] and length(c["points"]) < o["block"][1] - 1e-6]
        assert not short, (seed, short)
