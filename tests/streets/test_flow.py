"""Checks for the flow pattern (patterns.flow, pattern "natural") and the flow numbers of analyse. Each check has been seen red under a mutation (list in
n6c/REPORT.md). Every check says in its comment what it cannot see.
"""
import json
import math
import random
import re
from pathlib import Path

import pytest
from hypothesis import example, given, settings, strategies as st

from polyfactory.citygen.streets import analyse, area, network, patterns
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
# at least 4 flow streets start on it, and each leaves it pointing away from the point (within 18 degrees, 1 `across` out; measured up to 15.2 with FAN_RING 0.35). A fan point outside the outline is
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
        assert abs((out - r + math.pi) % (2 * math.pi) - math.pi) < math.radians(18), P[:3]
    try:
        area.generate(dict(a, options=dict(a["options"], fans=[[1500, 500]])))
        assert False, "a fan outside the outline was taken"
    except ValueError:
        pass


# The flow tolerances (analyse.FLOW_TOL) on the OSM numbers of Mauer, Grinzing and Hannes' circle and our numbers there (look/REPORT.md, the circle flow row again in n6d/REPORT.md after the N6d fan changes; measured by look/acc.py:
# flow the mean of seeds 1 to 3, a plain grid and a grid with block_jitter 0.5): flow meets every tolerance, both grids miss at least one. Cannot see: other
# areas; the numbers themselves (acc.py measures them, they are copied here).
def test_the_flow_tolerances_fail_a_grid():
    osm = {"circle": (2.86, 0.40, 4.23, 27.04), "grinzing": (2.77, 0.69, 1.86, 11.83), "mauer": (1.49, 0.88, 1.14, 6.08)}
    ours = {"circle": [(2.47, 0.49, 4.15, 33.30), (2.81, 0.82, 0.80, 55.60), (2.73, 0.80, 0.88, 27.88)],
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


def lawn_area(seed):
    """flow_area(seed, 0) with one to three lawns: hexagons of 40 to 110 m radius round random inside points (N6d, the Prater lawns)."""
    a, rnd = flow_area(seed, 0), random.Random(seed + 1)
    poly = area.canonical_outline(a["outline"])
    lo, hi = [min(p[i] for p in poly) for i in (0, 1)], [max(p[i] for p in poly) for i in (0, 1)]
    lawns = []
    for _ in range(rnd.randint(1, 3)):
        c, r, t = (rnd.uniform(lo[0], hi[0]), rnd.uniform(lo[1], hi[1])), rnd.uniform(40, 110), rnd.uniform(0, 1)
        lawns.append([[c[0] + r * (0.7 + 0.3 * rnd.random()) * math.cos(t + k * math.pi / 3), c[1] + r * (0.7 + 0.3 * rnd.random()) * math.sin(t + k * math.pi / 3)] for k in range(6)])
    a["options"]["lawns"] = lawns
    return a


# Lawns (N6d): in 25 random flow areas (Hypothesis) with one to three lawns no generated street runs into a lawn (points every 2 m, 0.5 m tolerance: a street that
# stops on the lawn edge is cut back by the clean-up), and the network passes check_clean (no generated dead end that sticks into a lawn, planar, the same for another
# input order). Cannot see: lawns that overlap a drawn street or the outline street (those streets are locked and stay).
@settings(max_examples=25, deadline=None)
@given(seeds)
@example(32)  # a cross street started from the outline street where it crosses a lawn (found by a sweep of 150 seeds)
@example(1219)  # a cross street started on a lawn's edge and ran into the lawn (found by Hypothesis)
@example(34)  # the build merged an eaten dead-end stub into its T at their midpoint, 5.4 m into the lawn's edge (now the T stays; 400 seeds clean)
@example(7024)  # a flow seed 0.3 m beside a lawn: the trace skips an edge within 0.5 m of its start and ran 48 m into the lawn to the outline (N6d audit B-2)
@example(9157)  # a cross street from a flow street crossed it and the lawn's edge in one step, then ran 52 m inside the lawn to the outline street (N6d fix 2)
def test_no_street_runs_into_a_lawn(seed):
    a = lawn_area(seed)
    net = check_clean(a)
    for L in a["options"]["lawns"]:
        L = [tuple(p) for p in L]
        for s in area.gen(net):
            P = [tuple(p) for p in s["points"]]
            assert not [p for p in (point_at(P, x) for x in range(0, int(length(P)) + 1, 2)) if inside(L, p) and nearest(L + L[:1], p)[0] > 0.5], s["id"]


# The streets that pass a lawn bound it, so a lawn reads as a lawn and not as a hole in the flow: on a 1 km square with three hexagon lawns (seeds 1 to 3), every lawn has a
# street within one `across` of 80 percent or more of its border (measured 0.82 to 1.0). Cannot see: how soft the outline looks (n6d pictures); thin or concave lawns.
def test_the_streets_that_pass_a_lawn_bound_it():
    hexagon = lambda c, r: [[c[0] + r * math.cos(k * math.pi / 3 + 0.3), c[1] + r * math.sin(k * math.pi / 3 + 0.3)] for k in range(6)]
    lawns = [hexagon((300, 300), 90), hexagon((650, 400), 70), hexagon((450, 720), 110)]
    for seed in (1, 2, 3):
        net = area.generate({"outline": SQUARE(1000), "options": {"pattern": "natural", "outline_street": False, "seed": seed, "lawns": lawns}})
        across = net["options"]["area"]["options"]["block"][0]
        for L in lawns:
            ring = [tuple(p) for p in L + L[:1]]
            near = [min(nearest(s["points"], point_at(ring, x))[0] for s in net["streets"]) < across for x in range(0, int(length(ring)), 5)]
            assert sum(near) >= 0.8 * len(near), (seed, L[0], sum(near) / len(near))


# Several fans (N6d, the three roundabouts of the Prater): two fans 160 m apart on the flow axis of a 1 km square both get their roundabout (4 halves), and a ray runs from
# one roundabout to the other although it is shorter than `along` (a path between two roundabouts). Cannot see: fans whose roundabouts overlap; more than two fans.
def test_several_fans_get_their_roundabouts_and_a_path_between_them():
    poly, o = pattern_of({"outline": SQUARE(1000), "options": {"pattern": "natural", "outline_street": False, "angle": 0, "curvature": 0, "fans": [[420, 500], [580, 500]]}})
    out = patterns.flow(poly, o)
    r = patterns.FAN_RING * o["block"][0]
    assert len([c for c in out if ":fan:" in c["name"]]) == 4
    on = lambda p, f: abs(math.dist(p, f) - r) < 1.0
    assert [c for c in out if ":flow:" in c["name"] and {on(c["points"][0], f) or on(c["points"][-1], f) for f in o["fans"]} == {True}], [c["points"][::5] for c in out if ":flow:" in c["name"]][:3]


# A short open ray (104 m, under 1.5 `across`) asked for a cross street 115 m from its start, past its end, and the zero-length tangent there divided by 0
# (N6d audit M-1: fz_a seed 218 shrunk to 3 lawns, 4 fans and one drawn street; cases/flow_lawns_fans.json, which the sorted fans no longer bring to it;
# cases/flow_lawns_fans2.json: lawn_area(25) with 4 fans, found by a search with the guard off). The area builds and is valid. Cannot see: other inputs
# that reach link() with a point off its street.
@pytest.mark.parametrize("case", ["flow_lawns_fans", "flow_lawns_fans2"])
def test_lawns_with_fans_build(case):
    a = json.loads((Path(__file__).parent / ("cases/%s.json" % case)).read_text())
    try:
        net = area.generate(a)
    except ZeroDivisionError as e:
        assert False, "the area crashed: %r" % e
    assert network.errors(net) == []


def fan_area(seed):
    """flow_area(seed, 0) with one to four fan points inside and the alley template (the Prater paths), N6d audit M-2."""
    a, rnd = flow_area(seed, 0), random.Random(seed + 7)
    poly = area.canonical_outline(a["outline"])
    lo, hi = [min(p[i] for p in poly) for i in (0, 1)], [max(p[i] for p in poly) for i in (0, 1)]
    fans = []
    while len(fans) < rnd.randint(1, 4):
        q = (rnd.uniform(lo[0], hi[0]), rnd.uniform(lo[1], hi[1]))
        if inside(poly, q):
            fans.append(list(q))
    a["options"].update(fans=fans, template=["alley", "alley"])
    return a


def fan_halves(a, net):
    """The halves (2 i, 2 i + 1 for fan i) that the pattern placed, and those that the network keeps."""
    half = lambda n: int(re.match(r"[0-9]+", n.split(":fan:")[1]).group())
    made = {half(c["name"]) for c in patterns.flow(*pattern_of(a)) if ":fan:" in c["name"]}
    return made, {half(s["provenance"]["source"]) for s in area.gen(net) if ":fan:" in s["provenance"]["source"]}


# Fans keep their roundabout or the report says why (N6d audit M-2): in random flow areas with 1 to 4 fans (Hypothesis), the fans with a "gen_fan" entry are
# exactly the fans that lost a half of their roundabout or never got one. Cannot see: whether the why is right (on a lawn, no room, the clean-up).
@settings(max_examples=15, deadline=None)
@given(seeds)
def test_a_lost_fan_roundabout_is_reported(seed):
    a = fan_area(seed)
    net = area.generate(a)
    made, kept = fan_halves(a, net)
    lost = {i for i in range(len(a["options"]["fans"])) if not {2 * i, 2 * i + 1} <= kept}
    assert {r["fan"] for r in net["report"] if r["kind"] == "gen_fan"} == lost, (made, kept)


# A placed roundabout stays (N6d audit M-2, from 150 fan areas: 24 lost a placed half before the fix, 15 after, all of them reported). Seed 14: a junction of two
# flow streets lay on the ring, and the overlap drop took the ring (fan halves now go last). Seed 65: the build merged a short ring piece into a node, and the
# next round cut it from the ring, which then was open and cut as a dead end (area._shrink keeps a merged piece; with the fans sorted (S-2) seed 65
# no longer meets it, test_the_prater_park_keeps_its_fan_roundabouts does). Cannot see: rings that a wide template or
# min_spacing crowds (reported as gen_fan).
@pytest.mark.parametrize("seed", [14, 65])
def test_a_placed_fan_roundabout_stays(seed):
    a = fan_area(seed)
    made, kept = fan_halves(a, area.generate(a))
    assert made <= kept, (made, kept)


# A fan point on a lawn gets no roundabout and no rays, and the report says so (N6d audit M-2: the fuzz found it silent); a fan point on a drawn street gets no
# roundabout either (it would lie over the street; audit S-1), and the report says no room. Cannot see: a fan beside a lawn.
def test_a_fan_on_a_lawn_or_a_street_is_reported():
    lawn = [[500 + 90 * math.cos(k * math.pi / 3), 500 + 90 * math.sin(k * math.pi / 3)] for k in range(6)]
    net = area.generate({"outline": SQUARE(1000), "streets": [{"name": "d", "points": [[100, 800], [900, 800]], "template": "alley"}],
                         "options": {"pattern": "natural", "outline_street": False, "lawns": [lawn], "fans": [[500, 500], [250, 250], [600, 800]]}})
    assert [(r["fan"], r["at"], r["why"][:7]) for r in net["report"] if r["kind"] == "gen_fan"] == [(1, [500.0, 500.0], "the fan"), (2, [600.0, 800.0], "no room")]  # fans count sorted


# The order of the fan list does not change the network (N6d audit S-2: the reversed list gave another one where roundabouts crowd, because the first fan
# took the room). Cannot see: the order of lawns or zones (other checks have those).
@settings(max_examples=8, deadline=None)
@given(seeds)
@example(1)
def test_fan_order_does_not_change_the_network(seed):
    a = fan_area(seed)
    poly = area.canonical_outline(a["outline"])
    a["options"]["fans"] += [[x + 40.0, z + 10.0] for x, z in a["options"]["fans"] if inside(poly, (x + 40.0, z + 10.0))]  # pairs 41 m apart: their roundabouts crowd
    b = json.loads(json.dumps(a))
    b["options"]["fans"].reverse()
    assert json.dumps(area.generate(a), sort_keys=True) == json.dumps(area.generate(b), sort_keys=True)


# A fan point on an outline corner (N6d audit S-3): a ray from it ran along the outline edge, crossed no edge, and went on outside at the next corner
# (seed 4: 925 m). Now no generated street lies more than 3 m (the build's snap) outside the outline. Cannot see: the shallow arm of the audit's seed 145
# (its input is not kept); a fan on an edge, not a corner.
@settings(max_examples=10, deadline=None)
@given(seeds)
@example(4)
def test_a_fan_on_an_outline_corner_stays_inside(seed):
    a = flow_area(seed, 0)
    poly = area.canonical_outline(a["outline"])
    a["options"]["fans"] = [list(poly[random.Random(seed).randrange(len(poly))])]
    for s in area.gen(area.generate(a)):
        P = [tuple(p) for p in s["points"]]
        for q in (point_at(P, x) for x in range(0, int(length(P)) + 1, 2)):
            assert inside(poly, q) or nearest(poly + poly[:1], q)[0] < 3.0, (s["id"], q)


# The Prater park (the main zone of the N6d Prater input, cases/flow_prater_park.json) keeps both halves of all three fan roundabouts (N6d audit M-2: the
# middle one was lost in seeds 2, 7 and 12, half of it in 16 and 19). Seed 16: the build merged a short ring piece into a node, and the next round cut it
# from the ring (area._shrink now keeps a merged piece). Measured seeds 1 to 20 of the whole input: all kept. Cannot see: other seeds and fan places.
def test_the_prater_park_keeps_its_fan_roundabouts():
    a = json.loads((Path(__file__).parent / "cases/flow_prater_park.json").read_text(encoding="utf-8"))
    a["options"]["seed"] = 16
    made, kept = fan_halves(a, area.generate(a))
    assert made == kept == set(range(6)), (made, kept)
