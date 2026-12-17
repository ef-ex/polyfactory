"""Checks for the organic pattern (patterns.organic). Each check has been seen red under a mutation (list in n6b/REPORT.md). Every check says in its comment what it cannot see.
The street network numbers are a copy of the OSM study's lib.py (Boeing 2019 orientation order, junction shares, block faces), without numpy and shapely.
"""
import json
import math
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest
from hypothesis import example, given, settings, strategies as st

from polyfactory.citygen.streets import area, blocks, geom, network, patterns
from tests.streets.test_area import RECT, make_outline, seeds
from tests.streets.test_patterns import check_clean, pattern_of

CASES = Path(__file__).parent / "cases"


def organic_area(seed, k):
    """A random outline (200 to 700 m), every organic option at random, 0 to 2 drawn streets."""
    rnd = random.Random(seed)
    opt = {"pattern": "organic", "outline_street": rnd.random() < 0.5, "block": rnd.uniform(60, 130), "seed": rnd.randrange(100), "regularity": rnd.random(),
           "jitter": rnd.random(), "straightness": rnd.random(), "four_way": rnd.random(), "market": rnd.choice([0, 0, 40]), "min_spacing": 30,
           "squares": rnd.choice([None, None, 1, 3]), "dead_ends": rnd.choice([0, 0, 0.4])}
    from tests.streets.test_area import random_drawn
    outline = make_outline(rnd, rnd.random() < 0.5, 200, 700)
    return {"outline": outline, "streets": random_drawn(rnd, outline, k), "options": opt}


# 50 random areas through the network checks of the other patterns (check_clean: inside, planar, validator clean, no invalid or eaten junction at a generated street, no
# generated dead end except a courtyard lane, no shallow arm, drawn streets win, the same network for another input order). Cannot see: outlines over 700 m (the core fixtures below are larger).
@settings(max_examples=50, deadline=None)
@given(seeds, st.integers(0, 2))
@example(131, 0)  # a market of 40 m that does not fit raised an error (found by Hypothesis)
@example(260, 0)  # a main lane went round the end of another at the centre, 0.3 m past it, and crossed it once simplified (found by Hypothesis)
@example(35730, 0)  # squares 3 in a 100 m outline: two squares at one point, a ZeroDivisionError (M-2 of the streets v2 audit, found by Hypothesis)
def test_organic_is_clean_and_independent_of_order(seed, k):
    check_clean(organic_area(seed, k))


# A lane that crosses a street in its last step and then stops (parallel to another street) was cut back to a crossing past its last point and crashed (found by a
# sweep of 200 random areas). Cannot see: other ways to stop after a crossing.
def test_a_lane_that_stops_right_after_a_crossing_is_cut_inside_it():
    check_clean(json.loads((CASES / "organic_cut50.json").read_text()))


# The same area gives the same network in two Python processes with other string hash seeds; another seed option gives another network.
# Cannot see: a difference that only another machine or Python version makes.
def test_organic_is_deterministic():
    a = json.loads((CASES / "organic_baden.json").read_text())
    code = "import json, sys; from polyfactory.citygen.streets import area; n = area.generate(json.load(sys.stdin)); print(json.dumps([n['nodes'], n['streets']], sort_keys=True))"
    run = lambda a, h: subprocess.run([sys.executable, "-c", code], input=json.dumps(a), capture_output=True, text=True, check=True,
                                      env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path), PYTHONHASHSEED=h)).stdout
    one = run(a, "1")
    assert len(one) > 1000 and one == run(a, "2")
    assert one != run(dict(a, options=dict(a["options"], seed=2)), "1")


# --- the OSM numbers, copied from lib.py ---------------------------------------------------------------------------------------
def entropy(bearings):
    """H_o: 36 bins of 10 degrees shifted by -5, each bearing and its reciprocal counted; Shannon entropy in nats."""
    h = [0] * 36
    for b in bearings:
        for x in (b, b + 180):
            h[int(((x + 5) % 360) // 10)] += 1
    return -sum(c / sum(h) * math.log(c / sum(h)) for c in h if c)


def metrics(net, poly):
    """lib.py's numbers of a network in a core polygon (tool coordinates): nodes of degree other than 2 more than 25 m inside, chains between them with the middle point
    inside (phi), faces over 300 m2 whose corners lie inside or within 15 m (mean size, share with fill under 0.8)."""
    arms, pos = {}, {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}
    for s in net["streets"]:
        arms.setdefault(s["node_a"], []).append((s, s["points"]))
        arms.setdefault(s["node_b"], []).append((s, s["points"][::-1]))
    key = {n for n, a in arms.items() if len(a) != 2}
    ring = poly + poly[:1]
    within = lambda p, d: geom.inside(poly, p) and geom.nearest(ring, p)[0] > d
    chains, used = [], set()
    for n in sorted(key):
        for s, pts in arms[n]:
            if (s["id"], n) in used:
                continue
            line, m = list(pts), s["node_b"] if pts[0] == s["points"][0] else s["node_a"]
            while m not in key:
                s, nxt = next((t, q) for t, q in arms[m] if t is not s)
                line += nxt[1:]
                m = s["node_b"] if nxt[0] == s["points"][0] else s["node_a"]
            used |= {(s["id"], m)}
            chains.append(line)
    E = [c for c in chains if c[0] != c[-1] and within(c[len(c) // 2], 0)]
    H = entropy([math.degrees(math.atan2(c[-1][0] - c[0][0], c[0][1] - c[-1][1])) % 360 for c in E])
    deg = [len(arms[n]) for n in key if within(pos[n], 25)]
    faces = [f for f in faces_of(net) if geom.area(f) > 300 and all(within(p, -15) or geom.nearest(ring, p)[0] < 15 for p in f)]
    rect = lambda f: min(abs((max(_dot(p, u) for p in f) - min(_dot(p, u) for p in f)) * (max(_dot(p, (-u[1], u[0])) for p in f) - min(_dot(p, (-u[1], u[0])) for p in f)))
                         for a, b in zip(geom.hull(f), geom.hull(f)[1:] + geom.hull(f)[:1]) for u in [geom.unit(a, b)])
    return {"phi": 1 - ((H - math.log(4)) / (math.log(36) - math.log(4))) ** 2, "way3": deg.count(3) / len(deg), "way4": deg.count(4) / len(deg),
            "dead_end": deg.count(1) / len(deg), "block_mean": sum(math.sqrt(geom.area(f)) for f in faces) / len(faces),
            "fill08": sum(geom.area(f) / rect(f) < 0.8 for f in faces) / len(faces)}


def _dot(p, u):
    return p[0] * u[0] + p[1] * u[1]


def faces_of(net):
    """The bounded faces of the planar network: walk each side of each street, at a node turn to the next arm clockwise."""
    out, half = {}, {}
    for s in net["streets"]:
        for a, b, pts in ((s["node_a"], s["node_b"], s["points"]), (s["node_b"], s["node_a"], s["points"][::-1])):
            out.setdefault(a, []).append((math.atan2(pts[1][1] - pts[0][1], pts[1][0] - pts[0][0]), s["id"], b, pts))
    for a in out:
        out[a].sort()
    faces, seen = [], set()
    for a in out:
        for e in out[a]:
            if (a, e[1], e[2]) in seen:
                continue
            f, n, cur = [], a, e
            while (n, cur[1], cur[2]) not in seen:
                seen.add((n, cur[1], cur[2]))
                f += cur[3][:-1]
                back = math.atan2(cur[3][-2][1] - cur[3][-1][1], cur[3][-2][0] - cur[3][-1][0])
                arms = out[cur[2]]
                i = next(k for k, x in enumerate(arms) if x[1] == cur[1] and abs(x[0] - back) < 1e-9)
                n, cur = cur[2], arms[i - 1]
            if sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(f, f[1:] + f[:1])) > 0:  # the walk goes round a bounded face counter-clockwise in x, z
                faces.append([tuple(p) for p in f])
    return faces


def core_of(a):
    """The old core of a case: the area itself, or its zone "core" (the Innere Stadt has a none zone for the Hofburg since N6d)."""
    return next((z for z in a["zones"] if z["id"] == "core"), None) if "zones" in a else a


def seeded(a, s):
    a = json.loads(json.dumps(a))
    core_of(a)["options"]["seed"] = s
    return a


TOL = {"phi": 0.1, "way3": 0.12, "way4": 0.12, "fill08": 0.15}


# Three OSM old cores (Baden, Moedling, the Innere Stadt with several squares and courtyard lanes, N6c; outline, entering arterials, options and target numbers from n6b/acc.py
# and run.py, n6c/is_run.py, © OpenStreetMap contributors, ODbL): the mean over seeds 1 to 5 meets the brief's targets (phi 0.1, 3-way and 4-way share 12 points, dead ends at
# most OSM + 5 points, with dead_ends within 5 points, mean block size 25 percent, fill share 15 points),
# and blocks.fill lays lots in every block of seed 1. One seed alone misses a target in 3 (Baden) or 4 (Moedling) of 5 runs: these cores have 5 to 14 blocks, so one block moves the fill share
# by 7 to 20 points. Cannot see: other seeds; whether it looks like a town or a wheel (the pictures do).
# Cost: about 40 s, nearly all in the Innere Stadt (5 areas of about 740 nodes, 7 s each since the junction cache of S-3; 124 s in the streets v2 audit). It must
# cost that: the targets are about the mean of 5 seeds, and one seed misses them.
@pytest.mark.parametrize("name", ["baden", "moedling", "innere_stadt"])
def test_organic_meets_the_old_core_numbers(name):
    a = json.loads((CASES / ("organic_%s.json" % name)).read_text())
    nets = [area.generate(seeded(a, s)) for s in range(1, 6)]
    ms = [metrics(n, area.canonical_outline(core_of(a)["outline"])) for n in nets]
    ours, osm = {k: sum(m[k] for m in ms) / len(ms) for k in ms[0]}, a["osm"]
    miss = {k: (round(ours[k], 3), osm[k]) for k in TOL if abs(ours[k] - osm[k]) > TOL[k]}
    miss.update({k: (round(ours[k], 1), osm[k]) for k in ["block_mean"] if abs(ours[k] - osm[k]) > 0.25 * osm[k]})
    miss.update({k: (round(ours[k], 3), osm[k]) for k in ["dead_end"] if ours[k] > osm[k] + 0.05 or core_of(a)["options"].get("dead_ends") and ours[k] < osm[k] - 0.05})
    assert not miss, miss
    net = nets[0]
    blocks.fill(net, "urban")
    assert net["blocks"] and {l["block"] for l in net["lots"]} == {b["id"] for b in net["blocks"] if not [r for r in net["report"] if r.get("block") == b["id"] and r["kind"] == "block_skipped"]}


# four_way is the chance of a fourth arm: at 0 a 700 m square has almost no 4-way junction (mean of seeds 1 to 3 at most 3 percent, measured 1.1), at 1 at least 35 percent
# (measured 44). Cannot see: the share between the two ends; 4-way junctions of drawn streets (there are none here).
def test_four_way_sets_the_share_of_4_way_junctions():
    sq = [[0, 0], [700, 0], [700, 700], [0, 700]]
    way4 = lambda f: sum(metrics(area.generate({"outline": sq, "options": {"pattern": "organic", "four_way": f, "seed": s}}), sq)["way4"] for s in (1, 2, 3)) / 3
    assert way4(0) <= 0.03 and way4(1) >= 0.35


# The block option is the block size: on a 700 m square, the mean block size (square root of the area) over seeds 1 to 3 with the outline street on and off lies within
# 10 percent of it (measured 79.7 at block 80). A lane that stops in the open ends on a street nearby (join); without that the blocks grow to 90 (seen red).
# Cannot see: the size of single blocks; other outlines.
def test_the_block_option_is_the_block_size():
    sq = [[0, 0], [700, 0], [700, 700], [0, 700]]
    ms = [metrics(area.generate({"outline": sq, "options": {"pattern": "organic", "seed": s, "outline_street": on}}), sq)["block_mean"] for s in (1, 2, 3) for on in (True, False)]
    assert abs(sum(ms) / len(ms) / 80 - 1) <= 0.1, ms


# A square of 1 km2 is built in under 10 s (the brief's limit). Cannot see: a slowdown under the limit.
def test_a_square_km_of_organic_takes_under_10_s():
    t = time.time()
    assert len(area.generate({"outline": [[0, 0], [1000, 0], [1000, 1000], [0, 1000]], "options": {"pattern": "organic"}})["streets"]) > 200
    assert time.time() - t < 10


# Wrong option values are refused with a reason: a share outside 0 to 1, a negative market, a centre or a square outside the outline, no square. Cannot see: the wording.
@pytest.mark.parametrize("bad", [{"four_way": 2}, {"straightness": -1}, {"market": -5}, {"centre": [5000, 0]}, {"dead_ends": 1.5}, {"squares": [[5000, 0]]}, {"squares": 0}])
def test_organic_refuses_wrong_options(bad):
    with pytest.raises(ValueError):
        area.generate({"outline": RECT, "options": dict(bad, pattern="organic")})


# A market square that does not fit is no error: 2000 m in RECT is left out, 100 m in a 100 m wide strip is made 80 m; both say so in a
# "gen_market" entry, and a square that fits says nothing. Cannot see: where the square sits.
def test_a_market_that_does_not_fit_is_made_smaller_or_left_out():
    made = lambda outline, m: [(r["market"], r["made"]) for r in area.generate({"outline": outline, "options": {"pattern": "organic", "market": m}})["report"] if r["kind"] == "gen_market"]
    assert made(RECT, 2000) == [(2000, 0)] and made([[0, 0], [700, 0], [700, 100], [0, 100]], 100) == [(100, 80)] and made(RECT, 40) == []


def main_arms(net):
    """node -> the number of main lane pieces of the network that end there."""
    arms = {}
    for s in net["streets"]:
        for n in (s["node_a"], s["node_b"]) if ":main:" in s["provenance"].get("source", "") else ():
            arms[n] = arms.get(n, 0) + 1
    return arms


def main_lanes(a):
    """The main lanes and the market square halves of the pattern's output for the area a."""
    poly = [tuple(p) for p in area.canonical_outline(a["outline"])]
    c = area.PATTERNS["organic"](poly, dict(area._options(poly, a["options"]), drawn=[], holes=[], notes=[]))
    return [x["points"] for x in c if ":main:" in x["name"]], [x["points"] for x in c if ":market:" in x["name"]]


def hub_and_groups(lanes, block):
    """The most main lanes with an end within one block of one lane end (a wheel has 5 or more), and the number of groups of main lanes and market squares (an end on
    another one joins them)."""
    main, market = lanes
    ends = [e for m in main for e in (m[0], m[-1])]
    hub = max(sum(any(geom.dist(e, p) < block for e in (m[0], m[-1])) for m in main) for p in ends)
    main = main + market
    up = list(range(len(main)))
    find = lambda x: x if up[x] == x else find(up[x])
    for i, m in enumerate(main):
        for j, other in enumerate(main):
            if any(geom.nearest(other, e)[0] < 0.5 for e in (m[0], m[-1])):
                up[find(i)] = find(j)
    return hub, len({find(i) for i in range(len(main))})


# Several squares are no wheel (N6c): in the Innere Stadt case, seeds 1 to 3, at most 4 main lanes end near one point (squares 1, the N6b wheel: 5 or more), and the main lanes form
# one group with the market squares (the squares are linked, so a lane runs from gate to gate through them). In the network of seed 1 without market squares, at least 4 nodes still join 3 or more main lane
# pieces and none more than 4. The given square points are where main lanes meet. Cannot see: whether the squares look like squares (the pictures do); main lane pieces that the build drops at a
# crowded junction (it can split the group in the network).
def test_several_squares_are_no_wheel():
    c = core_of(json.loads((CASES / "organic_innere_stadt.json").read_text()))
    a = {"outline": c["outline"], "options": dict(c["options"], pattern="organic")}  # the core alone: the pattern's output does not see the zones
    for seed in (1, 2, 3):
        hub, groups = hub_and_groups(main_lanes(dict(a, options=dict(a["options"], seed=seed))), 70)
        assert hub <= 4 and groups == 1 and hub_and_groups(main_lanes(dict(a, options=dict(a["options"], seed=seed, squares=1))), 70)[0] >= 5, (seed, hub, groups)
    arms = main_arms(area.generate(dict(a, options=dict(a["options"], market=0))))
    assert sum(k >= 3 for k in arms.values()) >= 4 and max(arms.values()) <= 4, sorted(arms.values())
    sq, pts = [[0, 0], [1200, 0], [1200, 1200], [0, 1200]], [[300, 300], [900, 400], [600, 900]]
    net = area.generate({"outline": sq, "options": {"pattern": "organic", "block": 65, "squares": pts}})
    arms, pos = main_arms(net), {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}
    assert all(any(k >= 2 and geom.dist(pos[n], p) < 1 for n, k in arms.items()) for p in pts)


def made(a):
    """area.generate, or the audit's crash as an entry: a check on it fails, it does not stop."""
    try:
        return area.generate(a)
    except (ValueError, ZeroDivisionError) as e:
        return {"report": [], "streets": [], "crash": repr(e)}


# M-2 of the streets v2 audit: more squares than free places (half a spacing apart) give fewer squares and a gen_squares note, not an error.
# Cannot see: where the squares lie (test_several_squares_are_no_wheel has that).
def test_more_squares_than_places_are_fewer_and_noted():
    net = made({"outline": [[0, 0], [100, 0], [100, 100], [0, 100]], "options": {"pattern": "organic", "block": 60, "squares": 12, "seed": 1}})
    assert [(r["squares"], r["made"]) for r in net["report"] if r["kind"] == "gen_squares"] == [(12, 8)], net.get("crash")  # 9 before the uneven spread of N6d


# M-3 of the streets v2 audit: a U outline whose centroid lies in its notch, with no centre given, takes the inside point of a 24 x 24 raster nearest the centroid
# (as flow does); a given centre outside still raises. Fuzz seeds 168, 222, 326 and 347 of the audit raised. Cannot see: outlines thinner than a 24th of their box.
def test_a_centroid_outside_a_bent_outline_is_no_error():
    u = [[0, 0], [300, 0], [300, 300], [200, 300], [200, 100], [100, 100], [100, 300], [0, 300]]
    net = made({"outline": u, "options": {"pattern": "organic", "block": 60, "seed": 1}})
    assert net["streets"] and network.errors(net) == [], net.get("crash")
    with pytest.raises(ValueError, match="the centre lies outside"):
        area.generate({"outline": u, "options": {"pattern": "organic", "block": 60, "centre": [150, 200]}})


# Courtyard lanes (dead_ends): on a 700 m square, dead_ends 0.5 makes at least 10 percent of the junctions and ends dead ends (measured 12 and 17 since N6d, which grows
# none from the outline street; 25 to 30 before), each the end of a courtyard lane
# of at most 0.8 spacings (plus a step); dead_ends 0 makes none. Seeds 1 and 2. Cannot see: where in a block the lane ends; dead ends next to the outline.
def test_courtyard_lanes_are_short_dead_ends_that_the_clean_up_keeps():
    sq = [[0, 0], [700, 0], [700, 700], [0, 700]]
    for seed in (1, 2):
        for share in (0, 0.5):
            net = area.generate({"outline": sq, "options": {"pattern": "organic", "seed": seed, "dead_ends": share}})
            m, at = metrics(net, sq), {}
            for s in net["streets"]:
                for n in (s["node_a"], s["node_b"]):
                    at.setdefault(n, []).append(s)
            dead = [a[0] for a in at.values() if len(a) == 1]
            assert all(":court:" in s["provenance"]["source"] and geom.length(s["points"]) <= 0.8 * 80 + 8 for s in dead), [s["id"] for s in dead]
            assert (m["dead_end"] >= 0.1) if share else not dead, (seed, share, m["dead_end"])


# Square spread (_spread, farthest point sampling): on a 1200 m square with a first square at the centre, 9 more squares at spacing 70, seeds 1 to 3, no two squares
# lie closer than half the side of the area per square (sqrt(1.44 km2 / 10) / 2 = 190 m; measured 247 to 252). Cannot see: outlines that are not convex.
def test_squares_spread_over_the_core():
    sq = [(0, 0), (1200, 0), (1200, 1200), (0, 1200)]
    for seed in (1, 2, 3):
        P = [(600, 600)] + patterns._spread(sq, sq + sq[:1], [(600, 600)], 9, 70, lambda *k: patterns._hash(seed, *k))
        assert len(P) == 10 and min(geom.dist(a, b) for i, a in enumerate(P) for b in P[i + 1:]) >= 0.5 * math.sqrt(1200 ** 2 / 10), (seed, P)


# The Innere Stadt look (N6d): with the Innere Stadt case (seeds 1 to 3, the pattern's candidates) the market squares differ in size (at least 3 sizes) and at least
# one square has none (a crossing); in the network of seed 1 no dead end hangs on the outline street (the Ring; N6c had 24). Cannot see: the bend of the main lanes
# (MAIN_BEND: the 50 m turn of the main lanes moves less than between seeds, 5.7 to 8.2 against 4.8 to 8.7); how uneven the square spacing is (SPREAD_NOISE);
# both are judged on n6d/is_cmp pictures.
def test_innere_stadt_squares_differ_and_no_courtyard_lane_hangs_on_the_ring():
    a = json.loads((CASES / "organic_innere_stadt.json").read_text())
    c = core_of(a)
    for seed in (1, 2, 3):
        poly, o = pattern_of({"outline": c["outline"], "options": dict(c["options"], pattern="organic", seed=seed)})
        out = patterns.organic(poly, o)
        sizes = {int(c["name"].split(":")[-1]) // 2: round(math.dist(*c["points"][:2])) for c in out if ":market:" in c["name"]}
        assert len(set(sizes.values())) >= 3 and len(sizes) < round(geom.area(poly) / (patterns.SQUARE_GAP * o["block"][0]) ** 2), (seed, sizes)
    net = area.generate(a)
    deg, ring = {}, {k for s in net["streets"] if s["provenance"]["mode"] == "outline" for k in (s["node_a"], s["node_b"])}
    for s in net["streets"]:
        for k in (s["node_a"], s["node_b"]):
            deg[k] = deg.get(k, 0) + 1
    assert not [s["id"] for s in area.gen(net) if {deg[s["node_a"]], deg[s["node_b"]]} & {1} and ({s["node_a"], s["node_b"]} & ring)]
