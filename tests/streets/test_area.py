"""Checks for mode G1 (area.py): pytest tests/streets -q. Each check has been seen red under a mutation (list in n2/REPORT.md).
Every check says in its comment what it cannot see.
"""
import copy
import json
import math
import os
import random
import subprocess
import sys

import pytest
from hypothesis import assume, example, given, settings, strategies as st

from polyfactory.citygen.streets import area, build, network, templates
from polyfactory.citygen.streets.geom import nearest
from tests.streets.test_streets import D, crossings_without_node, dist_to_line, flip, straight_on
from tests.streets.fixtures import FIXTURES, st as street

seeds = st.integers(0, 10 ** 6)


def make_outline(rnd, convex, lo=200, hi=1200):
    """4 to 12 corners, 200 to 1200 m across, rotated at random. Convex: corners on an ellipse. Else star-shaped: radius 0.5 to 1 of the full size."""
    while True:
        n, size = rnd.randint(4, 12), rnd.uniform(lo, hi)
        a = sorted(rnd.uniform(0, 2 * math.pi) for _ in range(n))
        gaps = [y - x for x, y in zip(a, a[1:] + [a[0] + 2 * math.pi])]
        if min(gaps) > 0.3 and max(gaps) < 3.0:
            break
    sx, sz, rot, c = size / 2, size / 2 * rnd.uniform(0.5, 1), rnd.uniform(0, math.pi), (rnd.uniform(-500, 500), rnd.uniform(-500, 500))
    pts = []
    for t in a:
        r = 1.0 if convex else rnd.uniform(0.5, 1.0)
        x, z = r * sx * math.cos(t), r * sz * math.sin(t)
        pts.append([c[0] + x * math.cos(rot) - z * math.sin(rot), c[1] + x * math.sin(rot) + z * math.cos(rot)])
    return pts


def make_area(seed, drawn=0, lo=200):
    rnd = random.Random(seed)
    outline = make_outline(rnd, rnd.random() < 0.5, lo)
    opt = {"block": [rnd.uniform(60, 150), rnd.uniform(60, 150)], "outline_street": rnd.random() < 0.5}
    if rnd.random() < 0.5:
        opt["angle"] = rnd.uniform(0, 180)
    return {"outline": outline, "streets": random_drawn(rnd, outline, drawn), "options": opt}


def random_drawn(rnd, outline, k):
    xs, zs = [p[0] for p in outline], [p[1] for p in outline]
    streets = []
    for i in range(k):
        pts = [[rnd.uniform(min(xs), max(xs)), rnd.uniform(min(zs), max(zs))] for _ in range(rnd.randint(2, 4))]
        assume(straight_on(pts))
        streets.append(street("d%d" % i, pts, rnd.choice(["alley", "local_residential", "collector"])))
    return streets


def inside(poly, p, tol):
    ring = poly + poly[:1]
    odd = False
    for a, b in zip(ring, ring[1:]):
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < a[0] + (p[1] - a[1]) / (b[1] - a[1]) * (b[0] - a[0]):
            odd = not odd
    return odd or dist_to_line(p, ring) <= tol


def gen(net):
    return [s for s in net["streets"] if s["provenance"]["mode"] == "gen"]


# --- generated cases: inside, planar, clean ----------------------------------------------------
# Cannot see: a street that is inside and clean but in the wrong place (the block check sees position); shapes with corners under 17 degrees.
@settings(max_examples=60, deadline=None)
@given(seeds)
def test_generated_streets_are_inside_and_the_network_is_clean(seed):
    a = make_area(seed)
    net = area.generate(a)
    poly = net["options"]["area"]["outline"]
    tol = templates.half_widths(a["options"].get("outline_template", "collector"))[0] if a["options"]["outline_street"] else 1e-6
    assume(gen(net))  # a thin outline can lose every generated street to the cleaning
    assert all(inside(poly, p, tol) for s in gen(net) for p in s["points"])
    assert network.errors(net) == [] and crossings_without_node(net) == []
    assert not [r for r in net["report"] if r["kind"] in ("infeasible", "junction_invalid", "merge_refused")], seed
    assert all(n["polygon_valid"] is not False for n in net["nodes"])
    if not a["options"]["outline_street"]:
        assert all(s["provenance"]["mode"] == "gen" for s in net["streets"])  # nothing else was made, and the ends are dead ends or joins


# --- the grid must not make a locked street infeasible -----------------------------------------------
def shape(kind, rnd):
    """The outlines of the audit: a coast with 20 corners, a thin strip (also turned), a notch, a triangle with a 20 degree corner."""
    rot = lambda pts, th: [[x * math.cos(th) - z * math.sin(th), x * math.sin(th) + z * math.cos(th)] for x, z in pts]
    if kind == "coast":
        return [[600 * rnd.uniform(0.6, 1) * math.cos(math.pi * i / 10), 450 * rnd.uniform(0.6, 1) * math.sin(math.pi * i / 10)] for i in range(20)]
    if kind == "thin":
        return rot([[0, 0], [2000, 0], [2000, 200], [0, 200]], rnd.choice([0, math.radians(23)]))
    if kind == "notch":
        return NOTCH
    return rot([[0, 0], [800, 0], [800 * math.cos(math.radians(20)), 800 * math.sin(math.radians(20))]], rnd.uniform(0, 3))


def eaten_locked(net):
    locked = {s["id"] for s in net["streets"] if s["locked"]}
    return sum(r["kind"] == "infeasible" and r["street"] in locked for r in net["report"])


# Shapes of the audit, 2 and 4 drawn streets, block 100 and 200: the number of eaten locked streets with the grid is not higher than without it ("none" pattern).
# The cases are fixed seeds that had more eaten locked streets with the grid (72 of 288 cases without the fix; none with it).
# Cannot see: other shapes and seeds; a locked street that is eaten the same number of times but a different one.
CROWD_CASES = [("coast", 2, 100, 4), ("coast", 4, 100, 3), ("coast", 4, 100, 1), ("coast", 2, 200, 4), ("thin", 2, 100, 1), ("thin", 4, 100, 7), ("thin", 4, 200, 5), ("thin", 2, 200, 7),
               ("notch", 2, 100, 0), ("notch", 4, 100, 0), ("notch", 4, 100, 4), ("notch", 4, 200, 1), ("triangle", 2, 100, 1), ("triangle", 4, 100, 2), ("triangle", 4, 200, 5)]


def crowd_area(kind, k, block, seed):
    rnd = random.Random(seed)
    outline = shape(kind, rnd)
    xs, zs = [p[0] for p in outline], [p[1] for p in outline]
    drawn = []
    while len(drawn) < k:
        pts = [[rnd.uniform(min(xs), max(xs)), rnd.uniform(min(zs), max(zs))] for _ in range(rnd.randint(2, 4))]
        if straight_on(pts):
            drawn.append(street("d%d" % len(drawn), pts, rnd.choice(["alley", "local_residential", "collector"])))
    return {"outline": outline, "streets": drawn, "options": {"block": [block, block]}}


EXTRA_CASES = [("thin", 2, 100, 0), ("coast", 2, 100, 0), ("coast", 4, 100, 0), ("notch", 2, 100, 4), ("triangle", 2, 100, 4)]


# The cases of CROWD_CASES also run with the outline street off (the open edge): the end node of a generated street lies inside the outline (1e-6). A node that it shares with a
# drawn street is the drawn street's place, which the generator may not move: there it can lie outside by the snap and merge distances (the end snapped to a drawn street that
# crosses the open edge). EXTRA_CASES run the open edge only. Cannot see: a generated end that is wrong and inside; the nodes of other shapes.
@pytest.mark.parametrize("kind, k, block, seed", CROWD_CASES + EXTRA_CASES)
def test_crowded_areas_do_not_eat_locked_streets_and_keep_open_ends_inside(kind, k, block, seed, monkeypatch):
    a = crowd_area(kind, k, block, seed)
    if (kind, k, block, seed) in CROWD_CASES:
        monkeypatch.setitem(area.PATTERNS, "none", lambda poly, o: [])
        net, base = area.generate(a), area.generate(dict(a, options=dict(a["options"], pattern="none")))
        assert eaten_locked(net) <= eaten_locked(base), (eaten_locked(net), eaten_locked(base))
        assert not [r for r in net["report"] if r["kind"] == "infeasible" and next(s for s in net["streets"] if s["id"] == r["street"])["provenance"]["mode"] == "gen"]
    a["options"]["outline_street"] = False
    net = area.generate(a)
    poly, node = net["options"]["area"]["outline"], {n["id"]: n for n in net["nodes"]}
    for s in gen(net):
        for n in map(node.get, (s["node_a"], s["node_b"])):
            assert inside(poly, (n["x"], n["z"]), net["options"]["snap"] + net["options"]["merge"] if n["locked"] else 1e-6), (s["id"], n["id"], n["locked"])


CLEAN_SEEDS = [(57, 0), (77, 0), (12, 2), (50, 2), (13, 2)]  # (seed, number of drawn streets)


# --- no generated dead end, no shallow crossing -------------------------------------------------------
def contract_errors(net):
    """The validator's errors, without those about a drawn street that crosses itself (the build does not split it and reports "self_crossing")."""
    own = [r["street"] for r in net["report"] if r["kind"] == "self_crossing"]
    return [e for e in network.errors(net) if not any(n in e for n in own)]


def bad_arms(net, o, outline_street, min_angle):
    """Own brute force from the street lines and the node ids: a generated piece that ends in a dead end (except on the outline when that street is off)
    and the generated arms that meet a locked arm at less than min_angle degrees. A courtyard lane (provenance dead_end, organic) and a reported seam dead end (report kind seam_dead_end, N8) may end in a dead end. Returns (dead ends, shallow arms) as lists of (street id, position)."""
    at, pos = {}, {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}
    for s in net["streets"]:
        for n, i, j in ((s["node_a"], 0, 1), (s["node_b"], -1, -2)):
            p, q = s["points"][i], s["points"][j]
            at.setdefault(n, []).append((s, math.atan2(q[1] - p[1], q[0] - p[0])))
    ring = o["outline"] + o["outline"][:1]
    said = {r["street"] for r in net["report"] if r["kind"] == "seam_dead_end"}
    dead = [(s["id"], pos[n]) for n, arms in at.items() for s, _ in arms[:1] if len(arms) == 1 and s["provenance"]["mode"] == "gen" and not s["provenance"].get("dead_end") and s["id"] not in said
            and (outline_street or dist_to_line(pos[n], ring) > net["options"]["merge"])]
    shallow = [(s["id"], pos[n]) for n, arms in at.items() for s, h in arms if s["provenance"]["mode"] == "gen" for t, g in arms
               if t["locked"] and abs((h - g + math.pi) % (2 * math.pi) - math.pi) < math.radians(min_angle)]
    return dead, shallow


# Random areas with 0 to 3 drawn streets, outline street on and off, min_cross_angle 20, 30 or 45: no generated dead end and no generated arm under the angle at a
# locked street. Cannot see: a dead end that is a locked street's; an angle between two generated streets (the grid has none under 90 degrees).
@settings(max_examples=50, deadline=None)
@given(seeds, st.integers(0, 3), st.sampled_from([20, 30, 45]))
def test_no_generated_dead_end_and_no_shallow_crossing(seed, k, angle):
    a = make_area(seed, k)
    a["options"]["min_cross_angle"] = angle
    net = area.generate(a)
    o = net["options"]["area"]
    assert bad_arms(net, o, a["options"]["outline_street"], angle) == ([], [])
    assert contract_errors(net) == []


# Fixed cases, so that the check above cannot be green by luck. 25 degree crossing: a drawn street at 25 degrees to the grid in a rectangle. With the rule off the
# shallow arms are there (so the fixture is not empty); with it on they are gone and each cut is reported. Cannot see: other angles (the random check does).
def test_shallow_crossing_is_cut_and_reported():
    a = {"outline": RECT, "streets": [street("d", [(50, 60), (550, 60 + 500 * math.tan(math.radians(25)))])], "options": {"angle": 0, "block": [100, 100], "min_cross_angle": 30}}
    off = area.generate(dict(a, options=dict(a["options"], min_cross_angle=0)))
    assert len(bad_arms(off, off["options"]["area"], True, 30)[1]) == 3
    net = area.generate(a)
    assert bad_arms(net, net["options"]["area"], True, 30) == ([], [])
    cut = [r for r in net["report"] if r["kind"] == "acute_join"]
    assert len(cut) == 3 and all(r["length"] > 0 for r in cut) and not {r["street"] for r in cut} & {s["id"] for s in net["streets"]}
    drawn_length = lambda n: {k: sum(math.dist(*s["points"][:2]) for s in n["streets"] if s["provenance"]["source"] == k) for k in ("d", "outline")}
    assert all(abs(a - b) < 1e-6 for a, b in zip(drawn_length(net).values(), drawn_length(off).values()))  # no locked street was cut


# Seeds that had generated dead ends before the cut (found by a scan), some of them in a chain: a cut leaves a new dead end. Each is cleaned, each cut is reported,
# and the reported lengths of each line add up to the length it lost. Cannot see: which piece went (the pieces are named again when the lines are built again).
@pytest.mark.parametrize("seed, k", CLEAN_SEEDS)
def test_dead_ends_are_cut_back_and_reported(seed, k, monkeypatch):
    a = make_area(seed, k)
    kept = area._clean
    monkeypatch.setattr(build, "_overlaps", lambda net: [])  # the prune drops overlaps too, differently in the two runs: this test is about the clean
    monkeypatch.setattr(area, "_clean", lambda *x: None)
    before = area.generate(a)
    monkeypatch.setattr(area, "_clean", kept)
    net = area.generate(a)
    o, outline = net["options"]["area"], a["options"]["outline_street"]
    assert bad_arms(before, o, outline, 20) != ([], [])  # the fixture needs the cut
    assert bad_arms(net, o, outline, 20) == ([], [])
    line = lambda i: i.split("@")[0].split("~")[0]  # a line, whatever its pieces are called after the lines are built again
    length_of = lambda ss: {k: sum(math.dist(p, q) for s in ss if line(s["id"]) == k for p, q in zip(s["points"], s["points"][1:])) for k in {line(s["id"]) for s in ss}}
    cut = {}
    for r in net["report"]:
        if r["kind"] in ("gen_deadend", "acute_join"):
            cut[line(r["street"])] = cut.get(line(r["street"]), 0) + r["length"]
    b, n = length_of(gen(before)), length_of(gen(net))
    assert cut and all(abs(b[k] - n.get(k, 0) - cut.get(k, 0)) < 2.5 for k in b), (b, n, cut)  # the reported length of each line is the length it lost (nodes move by up to 1 m)
    assert set(cut) <= set(b) and all(v > 0 for v in cut.values())
    again = build.solve_network(copy.deepcopy(net))  # the junctions were solved again after the cuts: another solve changes nothing
    assert json.dumps([again["nodes"], again["streets"]], sort_keys=True) == json.dumps([net["nodes"], net["streets"]], sort_keys=True)


# One generated street from (100, 200) to (300, 200) ends at the end of a drawn street that goes on to (300, 350): its other end is a dead end, so it is cut back; the
# drawn street stays whole, also its own dead end. With the outline street off, a generated street from edge to edge keeps its two ends on the outline (the open edge).
# Cannot see: a chain of several generated pieces (the seeds above have those).
def test_a_dead_end_cut_stops_at_a_drawn_street_and_the_open_edge_stays(monkeypatch):
    line = lambda a, b: lambda poly, o: [{"name": "g:one:0", "points": [a, b], "template": "alley", "step": 100}]
    monkeypatch.setitem(area.PATTERNS, "one", line([100, 200], [300, 200]))
    net = area.generate({"outline": RECT, "streets": [street("d", [(300, 200), (300, 350)])], "options": {"pattern": "one"}})
    assert [(r["kind"], r["street"], round(r["length"], 6)) for r in net["report"] if r["kind"] == "gen_deadend"] == [("gen_deadend", "g:one:0", 200.0)]
    assert [s["id"] for s in net["streets"] if s["provenance"]["mode"] != "outline"] == ["d"]
    monkeypatch.setitem(area.PATTERNS, "one", line([0, 200], [600, 200]))
    net = area.generate({"outline": RECT, "options": {"pattern": "one", "outline_street": False}})
    assert [s["id"] for s in net["streets"]] == ["g:one:0"] and not [r for r in net["report"] if r["kind"] == "gen_deadend"]


# --- drawn streets win ---------------------------------------------------------------------------
# Cannot see: a drawn street that the generator bends by less than the N1 tolerance; spacing to the outline street (only drawn ones are checked); a graze (closer than the gap by less than a quarter).
@settings(max_examples=40, deadline=None)
@given(seeds, st.integers(1, 3))
@example(1203, 1)  # two drawn segments almost as near: the parallel one is nearest on 2 m only, which samples every 10 m missed
def test_drawn_streets_stay_and_generated_ones_keep_their_distance(seed, k):
    a = make_area(seed, k)
    drawn_win(a, area.generate(a))


def drawn_win(a, net):
    o = net["options"]["area"]["options"]
    snap, merge, cl = net["options"]["snap"], net["options"]["merge"], net["options"]["cluster"]
    merge += sum(r["move"] for r in net["report"] if r["kind"] == "cluster")  # moves can follow each other, so they add up
    for d in a["streets"]:
        mine = [s for s in net["streets"] if s["provenance"]["source"] == d["name"]]
        assert all(s["locked"] for s in mine)
        pts = d["points"]
        for sg, (p, q) in enumerate(zip(pts, pts[1:])):
            for i in range(max(1, int(math.dist(p, q) / 2))):
                f = i / max(1, int(math.dist(p, q) / 2))
                x = (p[0] + f * (q[0] - p[0]), p[1] + f * (q[1] - p[1]))
                assert min(dist_to_line(x, s["points"]) for s in mine) <= (snap + merge if sg in (0, len(pts) - 2) else merge + 1e-6), (d["name"], x)
    for s in gen(net):  # brute force, own code: sample the generated street and the drawn lines
        L = sum(math.dist(p, q) for p, q in zip(s["points"], s["points"][1:]))
        step = max(2.0, L / 400)
        for p, q in zip(s["points"], s["points"][1:]):
            u = (q[0] - p[0], q[1] - p[1])
            for i in range(int(math.hypot(*u) / step) + 1):
                x = (p[0] + u[0] * i * step / math.hypot(*u), p[1] + u[1] * i * step / math.hypot(*u))
                if min(math.dist(x, p), math.dist(x, q)) < 4 + snap and x not in (p, q):
                    continue  # a snapped end may sit nearer
                for d in a["streets"]:
                    seg = [(dist_to_line(x, [m, n]), (n[0] - m[0], n[1] - m[1])) for m, n in zip(d["points"], d["points"][1:])]
                    gap = o["min_spacing"] or 0.6 * (o["block"][0] if "a:" in s["provenance"]["source"] else o["block"][1])
                    for dj, v in seg:  # the nearest segment, or any that ties with it at a vertex, must not be parallel
                        cross = abs(u[0] * v[1] - u[1] * v[0]) / (math.hypot(*u) * math.hypot(*v))
                        assert not (dj <= min(seg)[0] + 1e-6 and dj < 0.75 * gap and cross < math.sin(math.radians(15))), (s["id"], x, d["name"])


# --- order and ids ---------------------------------------------------------------------------------
# Cannot see: two inputs that give the same wrong network; it compares runs with each other.
@settings(max_examples=40, deadline=None)
@given(seeds, st.randoms(use_true_random=False))
def test_order_of_outline_and_streets_does_not_matter(seed, rnd):
    a = make_area(seed, 2)
    k = rnd.randrange(len(a["outline"]))
    out = a["outline"][k:] + a["outline"][:k]
    if rnd.random() < 0.5:
        out = out[::-1]
    b = dict(a, outline=out + [out[0]] * rnd.randint(0, 1), streets=[flip(d) if rnd.random() < 0.5 else d for d in rnd.sample(a["streets"], len(a["streets"]))])
    assert D(area.generate(b)) == D(area.generate(a))


# Fixed seeds, every drawn street drawn the other way: the same network, exactly (rounding noise in the spacing cut showed up on these seeds).
# Cannot see: other seeds; the generated check above draws new ones each run.
def test_drawn_streets_flipped_give_the_same_network():
    for seed in (1, 14, 45, 66, 78):
        a = make_area(seed, 2)
        assert D(area.generate(dict(a, streets=[flip(d) for d in a["streets"]]))) == D(area.generate(a)), seed


# A drawn street with a vertex V = (300, 160): one segment runs up (not parallel to the line z = 100), the next runs along it. At the vertex both
# are nearest, so the stretch with V closer than 100 m is left out (x = 220 to 580), whichever way the street is drawn.
def test_a_tie_at_a_vertex_counts_the_parallel_segment():
    ref = [(300, 300), (300, 160), (500, 160)]
    for r in (ref, ref[::-1]):
        pieces = area._cut([(0, 100), (600, 100)], [r], 100)
        assert len(pieces) == 2 and abs(pieces[0][-1][0] - 220) < 1e-3 and abs(pieces[1][0][0] - 580) < 1e-3, pieces


# Moving the whole outline by about 1 m: every id stays (the grid moves with the centroid). With the origin fixed and the outline moved by hundreds of metres,
# a line id that exists in both is the same line. Cannot see: which lines appear or vanish at the outline, and the ids of pieces of non-convex shapes (the piece index counts along the line).
@example(385, 0.0, -0.9771405282692509)  # the line g:grid:b:-3:0 (107 m, in a sliver at a sharp outline corner) is dropped at 0 m and kept after a move of 1 m
@settings(max_examples=40, deadline=None)
@given(seeds, st.floats(-1, 1), st.floats(-1, 1))
def test_ids_survive_a_move_of_the_outline(seed, dx, dz):
    rnd = random.Random(seed)
    a = dict(make_area(seed), outline=make_outline(rnd, True))
    moved = dict(a, outline=[[p[0] + dx, p[1] + dz] for p in a["outline"]])
    n1, n2 = area.generate(a), area.generate(moved)
    merged = {(s["provenance"]["source"], s["provenance"]["part"]) for n in (n1, n2) for r in n["report"] if r["kind"] in ("cluster", "merge_junctions") for s in n["streets"] if r["into"] in (s["node_a"], s["node_b"])}
    ids = lambda n: {s["id"] for s in n["streets"] if (s["provenance"]["source"], s["provenance"]["part"]) not in merged}  # a merge names its pieces after the node that survives, and a move can change which one that is
    cut = cut_outline_ids(n1, n2)  # S-1 again (seed 385): a grid line that only one outline has cuts an outline piece in two, so the ids of that piece change
    assert ids(n1) - cut == ids(n2) - cut
    o = dict(n1["options"]["area"]["options"], origin=[0.0, 0.0])
    names = lambda poly: {c["name"]: c["points"] for c in area.grid(poly, o)}
    p1, p2 = names(n1["options"]["area"]["outline"]), names(area.canonical_outline([[p[0] + 250 * dx, p[1] + 250 * dz] for p in a["outline"]]))
    for n in set(p1) & set(p2):  # a shift of hundreds of metres moves lines in and out, but a name stays on its own line
        (x, y), (u, v), (m, k) = p1[n][0], [q - r for q, r in zip(*p1[n][::-1])], p2[n][0]
        assert abs((m - x) * v - (k - y) * u) <= 1e-6 * math.hypot(u, v) * max(1.0, abs(m - x), abs(k - y)), n


# Outline piece ids come from the end junctions only. Moving the outline by 0.5 to 1 m in a random direction (convex and star-shaped outlines, and a notch fixture with a drawn street named "road", which sorts after "outline"):
# every outline piece whose two end junctions still exist keeps its id, unless a junction that only the moved outline has (a grid line that the clean-up dropped before) cuts it in two. Cannot see: the ids of grid pieces that a move creates or removes (the junction ids hold the piece index).
def cut_outline_ids(n1, n2):
    """Ids of dropped grid lines and of outline pieces that a junction of only one of the two networks ends or cuts. An id comes from the end junctions, so a new junction on a piece must change it."""
    j1, j2 = {n["id"] for n in n1["nodes"]}, {n["id"] for n in n2["nodes"]}
    odd = [(n["x"], n["z"]) for net in (n1, n2) for n in net["nodes"] if n["id"] in (j1 ^ j2)]
    dropped = {r["street"] for net in (n1, n2) for r in net["report"] if r["kind"] == "gen_dropped"}  # a line that the clean-up dropped in one network and kept in the other
    return dropped | {s["id"] for net in (n1, n2) for s in net["streets"] if s["provenance"]["source"] == "outline" and any(nearest(s["points"], q)[0] < 1.5 for q in odd)}


def outline_ids_after_a_move(a, dx, dz):
    n1, n2 = area.generate(a), area.generate(dict(a, outline=[[p[0] + dx, p[1] + dz] for p in a["outline"]]))
    nodes, ids = {n["id"] for n in n2["nodes"]}, {s["id"] for s in n2["streets"]}
    new = [(n["x"], n["z"]) for n in n2["nodes"] if n["id"] not in {m["id"] for m in n1["nodes"]}]  # junctions that only the moved outline has
    # S-1 (seed 990426): a move of 0.5 m can keep a grid line that the clean-up dropped before (gen_dropped at the outline corner). Its junctions then cut an old piece in two: that is no lost id.
    lost = [s["id"] for s in n1["streets"] if s["provenance"]["source"] == "outline" and {s["node_a"], s["node_b"]} <= nodes and s["id"] not in ids
            and not any(nearest(s["points"], q)[0] < 1.5 for q in new)]
    part = lambda net: {s["id"]: s["provenance"]["part"] for s in net["streets"] if s["provenance"]["source"] == "outline"}
    if part(n1).keys() == part(n2).keys():
        lost += [i for i in part(n1) if part(n1)[i] != part(n2)[i]]  # the same pieces keep the same part numbers
    return lost, len(part(n1))


NOTCH = [[0, 0], [250, 0], [250, 300], [280, 300], [280, 0], [600, 0], [600, 500], [0, 500]]


@example(850866, 0.5, 0.0)
@example(850866, -0.5, 0.0)
@example(990426, 0.5, 0.75)
@settings(max_examples=60, deadline=None)
@given(seeds, st.floats(0.5, 1), st.floats(0, 2 * math.pi))
def test_outline_ids_survive_a_small_move(seed, d, th):
    lost, n = outline_ids_after_a_move(make_area(seed), d * math.cos(th), d * math.sin(th))
    assert not lost, lost


@pytest.mark.parametrize("dx, dz", [(0.7, 0.4), (-0.5, 0.9), (1.0, 0.0), (0.0, -0.6)])
def test_outline_ids_survive_a_small_move_of_a_notch(dx, dz):
    lost, n = outline_ids_after_a_move({"outline": NOTCH, "streets": [street("road", [(-50, 250), (650, 250)])], "options": {"block": 70}}, dx, dz)
    assert n > 10 and not lost, lost


# Two wide drawn streets B and C cross a wide drawn street A 45 m apart: their junctions eat the piece of A between them (locked on both sides, nothing to change). Four generated
# streets leave the crossing of A and B. One pass of the cleaning drops two per node at most (so that it does not eat every street near a locked problem), the
# next build looks again: no generated street is left at the eaten piece, each drop is a "gen_crowded_locked". Cannot see: other junction shapes (the random check above sees many).
def fan(monkeypatch):
    ends = [(0, 0), (150, 0), (150, 400), (0, 400)]
    monkeypatch.setitem(area.PATTERNS, "fan", lambda poly, o: [{"name": "g:fan:%d" % i, "points": [[300, 200], list(p)], "template": "alley", "step": 100} for i, p in enumerate(ends)])
    big = lambda n, pts: street(n, pts, "boulevard_bus_bike")
    return {"outline": RECT, "streets": [big("A", [(-50, 200), (650, 200)]), big("B", [(300, -50), (300, 450)]), big("C", [(345, -50), (345, 450)])],
            "options": {"pattern": "fan", "outline_street": False, "min_spacing": 1}}


def test_generated_arms_at_an_eaten_locked_street_are_all_cut(monkeypatch):
    net = area.generate(fan(monkeypatch))
    eaten = [r for r in net["report"] if r["kind"] == "infeasible"]
    assert len(eaten) == 1 and not gen(net)  # the piece stays eaten (locked), and nothing generated is left
    assert sorted(r["kind"] for r in net["report"] if r["kind"].startswith("gen_")) == ["gen_crowded_locked"] * 4 + ["gen_none"]  # all four cut, and nothing is left


# The limit of tries per node in the pruning: one pass drops two of the four arms and stops. Cannot see: the effect of the limit on whole areas (the rounds in generate() repeat the pass).
def test_one_prune_pass_drops_two_arms_per_node(monkeypatch):
    a = fan(monkeypatch)
    lines = [dict(street("g%d" % i, [(300, 200), p], "alley"), locked=False) for i, p in enumerate([(0, 0), (150, 0), (150, 400), (0, 400)])]
    net = build.build(a["streets"] + lines)
    assert len([s for s in net["streets"] if not s["locked"]]) == 4
    area._prune(net)
    assert len([s for s in net["streets"] if not s["locked"]]) == 2 and [r["kind"] for r in net["report"] if r["kind"].startswith("gen_")] == ["gen_crowded_locked"] * 2


# --- block sizes -----------------------------------------------------------------------------------
# Cannot see: lines that are missing altogether (the median ignores a gap of one line); the position of the grid as a whole; shapes where nodes were moved on purpose.
@settings(max_examples=40, deadline=None)
@given(seeds)
def test_neighbour_grid_streets_are_one_block_apart(seed):
    a = make_area(seed, lo=800)  # big shapes, so that each family has several lines
    a["options"]["block"] = [min(b, 100) for b in a["options"]["block"]]
    net = area.generate(a)
    o = net["options"]["area"]["options"]
    assume(not any(r["kind"] in ("cluster", "merge_junctions") for r in net["report"]))  # these move nodes on purpose
    th = math.radians(o["angle"])
    across = {"a": (-math.sin(th), math.cos(th)), "b": (math.cos(th), math.sin(th))}
    where = {}
    for s in gen(net):
        fam, k = s["provenance"]["source"].split(":")[2:4]
        mid = [(s["points"][0][i] + s["points"][-1][i]) / 2 for i in (0, 1)]
        where.setdefault((fam, int(k)), []).append((math.dist(*s["points"][::len(s["points"]) - 1]), mid[0] * across[fam][0] + mid[1] * across[fam][1]))
    for i, fam in enumerate("ab"):
        pos = sorted((k, max(v)[1]) for (f, k), v in where.items() if f == fam)  # the longest piece of a line: a moved end shifts it least
        gaps = sorted((y - x) / (k2 - k1) for (k1, x), (k2, y) in zip(pos, pos[1:]))
        assume(len(gaps) >= 3)
        assert abs(gaps[len(gaps) // 2] - o["block"][i]) <= 0.01 * o["block"][i], (fam, gaps)


# --- fixtures: exact numbers ---------------------------------------------------------------------
RECT = [[0, 0], [600, 0], [600, 400], [0, 400]]


# Hand count (outline street on): 3 inner lines of family a (z = 100, 200, 300; the lines on the outline edges are not made), 7 of family b (x = 90 ... 510; the two
# 20 m from the outline are left out as parallel and close). 21 crossings, 20 outline joins: 41 nodes (the ring start is no node). Pieces: 3*8 + 7*4 + 20 = 72.
# Cannot see: anything beyond these counts, such as the junction shapes.
def test_rectangle_counts():
    net = area.generate({"outline": RECT})
    assert (len(net["nodes"]), len(net["streets"])) == (41, 72) and network.errors(net) == []
    assert sorted({s["provenance"]["source"] for s in gen(net)}) == sorted(["g:grid:a:%d:0" % k for k in (-1, 0, 1)] + ["g:grid:b:%d:0" % k for k in range(-3, 4)])
    assert {r["kind"] for r in net["report"]} == {"gen_short", "gen_spacing"} and [r["count"] for r in net["report"] if r["kind"] == "gen_short"] == [4]
    assert all(not s["locked"] for s in gen(net)) and all(s["locked"] for s in net["streets"] if s["provenance"]["mode"] == "outline")
    centre = {s["provenance"]["source"]: s["points"][0] for s in gen(net)}  # the grid passes through the centroid (300, 200)
    assert abs(centre["g:grid:a:0:0"][1] - 200) < 1e-9 and abs(centre["g:grid:b:0:0"][0] - 300) < 1e-9
    assert not [n for n in net["nodes"] if n["id"].startswith("e:")] and all("@" in s["id"] for s in net["streets"] if s["provenance"]["source"] == "outline")  # no ring start: pieces are named by end junctions
    # Outline street off: the two b lines at x = 20 and 580 stay (nothing to be close to): 3*9 crossings, 24 dead ends on the outline.
    off = area.generate({"outline": RECT, "options": {"outline_street": False}})
    assert not [s for s in off["streets"] if s["provenance"]["mode"] != "gen"] and len(off["nodes"]) == 27 + 24 and network.errors(off) == []
    ends = [n for n in off["nodes"] if n["id"].startswith("e:")]
    assert len(ends) == 24 and all(min(abs(n["x"]), abs(n["x"] - 600), abs(n["z"]), abs(n["z"] - 400)) < 1e-6 for n in ends)


# A diamond with its top corner clipped by the line z = 20: its piece is 40 m long, under min_piece 50. It is left out and counted.
def test_short_piece_at_a_corner_is_left_out_and_counted():
    net = area.generate({"outline": [[150, 0], [300, 150], [150, 300], [0, 150]], "options": {"block": 100, "angle": 0, "origin": [150, 20], "outline_street": False}})
    r = [r for r in net["report"] if r["kind"] == "gen_short"][0]
    assert r["streets"] == ["g:grid:a:0:0"] and not [s for s in net["streets"] if s["provenance"]["source"] == "g:grid:a:0:0"]


# A drawn street 30 m from the line z = 100 and parallel: that line is left out (min_spacing 60). One 70 m away does not matter. A crossing street is not a reason.
# Cannot see: the angle limit (the random check does).
def test_parallel_and_close_to_a_drawn_street_is_left_out():
    src = lambda net: {s["provenance"]["source"] for s in net["streets"]}
    base = {"outline": RECT, "options": {"block": [100, 100], "angle": 0, "origin": [300, 200]}}
    assert "g:grid:a:-1:0" in src(area.generate(base))
    near = area.generate(dict(base, streets=[street("d", [(-50, 130), (650, 130)])]))
    assert "g:grid:a:-1:0" not in src(near) and "d" in src(near) and {"g:grid:a:0:0", "g:grid:b:0:0"} <= src(near)
    far = area.generate(dict(base, streets=[street("d", [(-50, 170), (650, 170)])]))
    assert "g:grid:a:-1:0" in src(far)
    loose = area.generate(dict(base, streets=[street("d", [(-50, 130), (650, 130)])], options=dict(base["options"], min_spacing=20)))
    assert "g:grid:a:-1:0" in src(loose)  # the option replaces the default 60 m
    cross = area.generate(dict(base, streets=[street("d", [(130, -50), (130, 450)])]))
    assert {"g:grid:a:-1:0", "g:grid:a:0:0"} <= src(cross)


# Outline street off, origin (3, 3): the lines z = 3 and x = 3 end 4.2 m apart at the corner (0, 0). The shorter one (x = 3, 400 m) is left out.
def test_two_ends_next_to_each_other_on_the_outline_leave_one_street():
    net = area.generate({"outline": RECT, "options": {"block": 100, "angle": 0, "origin": [3, 3], "outline_street": False}})
    assert [r["street"] for r in net["report"] if r["kind"] == "gen_crowded"] == ["g:grid:b:0:0"]
    assert "g:grid:b:0:0" not in {s["provenance"]["source"] for s in net["streets"]} and "g:grid:a:0:0" in {s["provenance"]["source"] for s in net["streets"]}


def test_input_errors_and_pluggable_pattern(monkeypatch):
    for bad in ({"outline": [[0, 0], [10, 0]]}, {"outline": [[0, 0], [10, 10], [10, 0], [0, 10]]}, {"outline": RECT, "options": {"pattern": "nope"}},
                {"outline": RECT, "streets": [street("outline", [(0, 0), (1, 1)])]}):
        try:
            area.generate(bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    monkeypatch.setitem(area.PATTERNS, "one", lambda poly, o: [{"name": "g:one:0", "points": [[0, 200], [600, 200]], "template": "alley", "step": 100}])  # edge to edge, so it is no dead end
    net = area.generate({"outline": RECT, "options": {"pattern": "one"}})
    assert {s["provenance"]["source"] for s in gen(net)} == {"g:one:0"} and network.errors(net) == []


def test_command_line_area(tmp_path):
    f = tmp_path / "a.json"
    f.write_text(json.dumps({"outline": RECT, "streets": [street("d", [(-50, 130), (650, 130)])]}))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    r = subprocess.run([sys.executable, "-m", "polyfactory.citygen.streets", "area", str(f), "-o", str(tmp_path / "n.json"), "--png", str(tmp_path / "n.png")], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and (tmp_path / "n.png").stat().st_size > 1000, r.stderr
    assert network.errors(network.load(tmp_path / "n.json")) == []


# S-3 of the streets v2 audit: area.generate solved each junction about 17 times (build, prune, clean and the rounds after a cut). build._solve keeps the
# result of each exact input. Differential: the network of case natural_10 is the same with the plain junction.solve, and the cache makes at most 0.6 times
# its solves (measured 79 against 181; 1466 against 10646 on the Innere Stadt), and a star built with miter limits 4 and 1.5 is the same too.
# Cannot see: a stale result after a module constant changes (geom.MITER is not in the key; nothing changes it at run time); a result changed in place
# after the solve (nothing does that now, the cache hands out copies); a key without the arm ids (they reach the result only in the no-length warning).
def test_unchanged_junctions_are_solved_once(monkeypatch):
    from pathlib import Path
    from polyfactory.citygen.streets import junction
    case, calls = Path(__file__).parent / "cases" / "natural_10.json", []
    monkeypatch.setattr(build, "solve", lambda *x: calls.append(1) or junction.solve(*x))
    monkeypatch.setattr(build, "_SOLVED", {})
    net, cached = area.generate(json.loads(case.read_text())), len(calls)  # generate changes its input: a fresh copy each time
    stars = [build.build(FIXTURES["star5"](), miter_limit=m) for m in (4.0, 1.5)]  # the same arms with another miter limit
    monkeypatch.setattr(build, "_solve", lambda arms, miter: build.solve(arms, miter))
    calls.clear()
    assert area.generate(json.loads(case.read_text())) == net and cached <= 0.6 * len(calls), (cached, len(calls))
    assert stars == [build.build(FIXTURES["star5"](), miter_limit=m) for m in (4.0, 1.5)]
