"""Checks for the street network core (N1). Plain python, pytest + hypothesis: pytest tests/streets -q

Each check has been seen to go red under a mutation of the code it guards (list in n1/REPORT.md).
Every check says in its comment what it cannot see.
"""
import contextlib
import json
import math
import os
import re
import random
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import assume, example, given, settings, strategies as st

from polyfactory.citygen.streets import build, geom, junction, network, render, templates
from polyfactory.citygen.streets.geom import length
from tests.streets.fixtures import FIXTURES, st as street

PICS = Path(os.environ.get("N1_PICS", "F:/cache/citygen-v2/n1"))
ASYM = {"name": "asym", "corner_radius": 5.0, "centre_offset": 4.0,
        "elements": [{"type": "sidewalk", "width": 2.0}, {"type": "lane", "width": 3.0}, {"type": "lane", "width": 3.0}, {"type": "parking", "width": 2.5}, {"type": "sidewalk", "width": 3.0}]}
TPLS = templates.names() + [ASYM]
SYM = templates.names()


def D(net):
    return json.dumps({k: v for k, v in net.items() if k != "inputs"}, sort_keys=True)  # inputs keep the drawn direction on purpose


def flip(d):
    """The same physical street drawn the other way: reversed line, mirrored template."""
    t = d["template"]
    if isinstance(t, dict):
        t = dict(t, name=t["name"][:-1] if t["name"].endswith("~") else t["name"] + "~", elements=t["elements"][::-1], centre_offset=sum(e["width"] for e in t["elements"]) - t["centre_offset"])
    return dict(d, points=d["points"][::-1], template=t)


coord = st.floats(0, 300, allow_nan=False)


def straight_on(pts):
    """No hairpin: a street that doubles back on itself overlaps itself, which the build does not split."""
    v = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])]
    # segments under 15 m are left out: features of a few snap distances can snap into each other
    return all(math.hypot(*x) > 15 for x in v) and all((x[0] * y[0] + x[1] * y[1]) > -0.9 * math.hypot(*x) * math.hypot(*y) for x, y in zip(v, v[1:]))


lines = st.lists(st.tuples(coord, coord), min_size=2, max_size=4).filter(straight_on)
drawn_sets = st.lists(st.tuples(lines, st.sampled_from(TPLS)), min_size=1, max_size=5).map(
    lambda L: [{"name": "s%d" % i, "points": [list(p) for p in pts], "template": t} for i, (pts, t) in enumerate(L)])


def built(drawn):
    """A network of a generated input, without the slivers (two contacts closer than `merge`) that the build moves nodes for."""
    try:
        net = build.build(drawn)
    except ValueError:
        assume(False)
    assume(not any(r["kind"] in ("self_crossing", "street_dropped", "merge", "duplicate") for r in net["report"]))
    return net


# --- order, direction ---------------------------------------------------------------------------
# Cannot see: two different inputs that give the same wrong network (it compares runs with each other, not with the truth).
@settings(max_examples=150, deadline=None)
@given(drawn_sets, st.randoms(use_true_random=False), st.lists(st.booleans(), min_size=5, max_size=5))
def test_order_and_direction_do_not_matter(drawn, rnd, flips):
    try:
        a = build.build(drawn)
    except ValueError:
        assume(False)
    other = [flip(d) if f else d for d, f in zip(drawn, flips)]
    rnd.shuffle(other)
    assert D(build.build(other)) == D(a)  # exact: all steps run on canonical data


# Three streets cross each other within 0.7 m: one node (union-find over the candidates), whatever the order or direction.
# Cannot see: clusters of other shapes; the random check above reaches those.
def test_close_crossings_merge_into_one_node():
    import itertools
    import math
    b, c = math.radians(70), math.radians(110)
    mk = lambda n, p, ang: street(n, [(p[0] - 50 * math.cos(ang), p[1] - 50 * math.sin(ang)), (p[0] + 50 * math.cos(ang), p[1] + 50 * math.sin(ang))])
    drawn = [mk("a", (0, 0), 0.0), mk("b", (0, 0), b), mk("c", (0.5, 0), c)]
    nets = [build.build([flip(d) if f else d for d, f in zip(p, fl)]) for p in itertools.permutations(drawn) for fl in ((0, 0, 0), (1, 0, 1))]
    assert len({D(n) for n in nets}) == 1
    net = nets[0]
    assert len(net["nodes"]) == 7 and [len(r["members"]) for r in net["report"] if r["kind"] == "merge"] == [3]
    assert [r["at"] for r in net["report"] if r["kind"] == "merge"] == [[0.0, 0.0]]  # the cluster sits where its first-named crossing is
    assert crossings_without_node(net) == []


# --- planarity, nothing lost, locked points ----------------------------------------------------
def crossings_without_node(net):
    """Own brute force, not the validator's code: a touch of two streets must sit on a node both end in."""
    nodes = {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}
    bad = []
    for i, s in enumerate(net["streets"]):
        for t in net["streets"][i + 1:]:
            shared = [nodes[k] for k in {s["node_a"], s["node_b"]} & {t["node_a"], t["node_b"]}]
            for p, q in zip(s["points"], s["points"][1:]):
                for r, u in zip(t["points"], t["points"][1:]):
                    d1, d2 = (q[0] - p[0], q[1] - p[1]), (u[0] - r[0], u[1] - r[1])
                    den = d1[0] * d2[1] - d1[1] * d2[0]
                    if abs(den) < 1e-9 * math.hypot(*d1) * math.hypot(*d2):  # parallel, or collinear with rounding noise
                        continue
                    a = ((r[0] - p[0]) * d2[1] - (r[1] - p[1]) * d2[0]) / den
                    b = ((r[0] - p[0]) * d1[1] - (r[1] - p[1]) * d1[0]) / den
                    if -1e-9 <= a <= 1 + 1e-9 and -1e-9 <= b <= 1 + 1e-9:
                        x = (p[0] + a * d1[0], p[1] + a * d1[1])
                        if not any(math.dist(x, k) < 1e-6 for k in shared):
                            bad.append((s["id"], t["id"], x))
    return bad


# Cannot see: collinear overlaps (parallel segments have no crossing point) and a street that crosses itself.
@settings(max_examples=150, deadline=None)
@given(drawn_sets)
@example([{"name": "s0", "points": [[0, 0], [16, 0]], "template": "arterial_median"}, {"name": "s1", "points": [[0, 18], [17, 0]], "template": "alley"},
          {"name": "s2", "points": [[0, 0], [15, 2], [0, 12]], "template": "alley"}])  # a bend inside a trim folded the kerb: a footprint 123 m wide
@example([{"name": "s0", "points": [[0, 203.5], [154, 260]], "template": "alley"},  # an arm that turns back inside its trim: a footprint 256 m from its node
          {"name": "s1", "points": [[29, 2], [38, 222], [0, 241], [135, 297.5]], "template": "boulevard_bus_bike"}])
def test_planar(drawn):
    net = built(drawn)
    assert crossings_without_node(net) == []
    assert network.errors(net) == []
    wide = max(templates.total(s["template"]) for s in net["streets"])
    for n in net["nodes"]:  # a footprint point is never farther from its node than the longest arm plus the widest street
        arms = [sum(math.dist(p, q) for p, q in zip(s["points"], s["points"][1:])) for s in net["streets"] if n["id"] in (s["node_a"], s["node_b"])]
        assert all(math.dist(p, (n["x"], n["z"])) <= max(arms) + wide for p in n["polygon"])


def dist_to_line(p, pts):
    return min(math.dist(p, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
               for a, b in zip(pts, pts[1:]) for t in [max(0, min(1, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / (math.dist(a, b) ** 2)))])


# Cannot see: a piece that lies twice over the same drawn part; it only measures what is missing, not what is extra.
@settings(max_examples=100, deadline=None)
@given(drawn_sets)
def test_nothing_drawn_is_lost_and_locked_points_stay(drawn):
    net = built(drawn)
    snap, merge, cl = net["options"]["snap"], net["options"]["merge"], net["options"]["cluster"]
    moves = [r["move"] for r in net["report"] if r["kind"] == "cluster"]
    assert all(m <= cl for m in moves)  # a cluster merge is the only move of a locked node, and it is bounded
    merge += max(moves, default=0.0)
    for d in drawn:
        mine = [s for s in net["streets"] if s["provenance"]["source"] == d["name"]]
        pts = d["points"]
        for sg, (a, b) in enumerate(zip(pts, pts[1:])):
            n = max(1, int(math.dist(a, b) / 0.5))
            for i in range(n):
                f = i / n
                p = (a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]))
                tol = snap + merge if sg in (0, len(pts) - 2) else merge + 1e-6  # moving an end bends only the end segment
                assert min(dist_to_line(p, s["points"]) for s in mine) <= tol, (d["name"], p)
        kept = {tuple(p) for s in mine for p in s["points"]}
        for p in pts[1:-1]:  # drawn interior points never move (1e-6: a vertex that lies on another street becomes a node there; at most `cluster` if its node merged)
            assert any(math.dist(p, k) < 1e-6 for k in kept) or any(math.dist(p, r["at"]) <= cl for r in net["report"] if r["kind"] == "cluster"), p


# --- close crossings are one junction ----------------------------------------------------------
@st.composite
def diagonal_grids(draw):
    """A drawn grid (5 to 8 lines a side, 70 to 120 m apart, templates up to collector width, ends 60 m past the last line) with 1 to 3
    diagonals corner to corner at 45 degrees, each drawn 0 to 5 m beside the corners."""
    n, step = draw(st.integers(5, 8)), draw(st.floats(70, 120))
    e, tpl = (n - 1) * step, st.sampled_from(["alley", "local_residential", "collector"])
    g = [street("h%d" % i, [(-60, i * step), (e + 60, i * step)], draw(tpl)) for i in range(n)] + [street("v%d" % i, [(i * step, -60), (i * step, e + 60)], draw(tpl)) for i in range(n)]
    seen = set()
    for k in range(draw(st.integers(1, 3))):
        sgn, i, m = draw(st.sampled_from([-1, 1])), draw(st.integers(0, n - 2)), draw(st.integers(1, n - 1))
        j = draw(st.integers(0, n - 1))
        if i + m > n - 1 or not 0 <= j + sgn * m <= n - 1 or (sgn, j - sgn * i) in seen:
            continue
        seen.add((sgn, j - sgn * i))
        off = draw(st.floats(0, 5))
        g.append(street("d%d" % k, [(i * step, j * step + off), ((i + m) * step, (j + sgn * m) * step + off)], draw(tpl)))
    return g


# A diagonal that passes within 5 m of a grid crossing makes two or three nodes a few metres apart: they are one junction, so no
# junction is invalid and no node pair is closer than `merge`. Cannot see: diagonals that are not at 45 degrees (two arms closer than
# the miter angle are refused on purpose), or grids with wide streets (those are infeasible without any diagonal), or grids under 70 m:
# a 60 m collector piece between two 45 degree collector corners needs 60.1 m of trims and is reported infeasible, which is right (found
# with a fresh Hypothesis database in N7).
@settings(max_examples=30, deadline=None)
@given(diagonal_grids(), st.randoms(use_true_random=False))
def test_diagonals_near_grid_crossings_make_one_junction(drawn, rnd):
    net = build.build(drawn)
    assert network.errors(net) == [] and crossings_without_node(net) == []
    bad = [r for r in net["report"] if r["kind"] in ("junction_invalid", "infeasible", "merge_refused")]
    assert bad == []
    assert all(r["move"] <= net["options"]["cluster"] for r in net["report"] if r["kind"] == "cluster")
    deg = {}
    for s in net["streets"]:
        deg[s["node_a"]], deg[s["node_b"]] = deg.get(s["node_a"], 0) + 1, deg.get(s["node_b"], 0) + 1
    assert all(len(n["polygon"]) >= 3 for n in net["nodes"] if deg[n["id"]] >= 3)  # no hole
    pts = sorted((n["x"], n["z"]) for n in net["nodes"])
    assert all(math.dist(p, q) >= net["options"]["merge"] for i, p in enumerate(pts) for q in pts[i + 1:i + 40] if q[0] - p[0] < 1)
    other = [flip(d) if rnd.random() < 0.5 else d for d in drawn]
    rnd.shuffle(other)
    assert D(build.build(other)) == D(net)


# A grid whose lines end at the corners (each end 0 to 2.5 m past its last crossing) with one diagonal corner to corner, 0 to 5 m beside
# the corners. The overshoots are cut back, the corner (two arms) and the diagonal crossing are one junction. Cannot see: other angles,
# overshoots of 2.5 m or more (those are a drawn stub), or wide streets.
@st.composite
def corner_grids(draw):
    n, step, off = draw(st.integers(5, 9)), draw(st.floats(60, 130)), draw(st.floats(0, 5))
    e, tpl, over = (n - 1) * step, st.sampled_from(["alley", "local_residential", "collector"]), st.floats(0, 2.5)
    g = []
    for i in range(n):
        g += [street("h%d" % i, [(-draw(over), i * step), (e + draw(over), i * step)], draw(tpl)), street("v%d" % i, [(i * step, -draw(over)), (i * step, e + draw(over))], draw(tpl))]
    a, b = draw(over) / math.sqrt(2), draw(over) / math.sqrt(2)  # the diagonal runs from h0 to the last vertical, each end past its crossing
    return g + [street("d", [(off - a, -a), (e + b, e - off + b)], draw(tpl))]


def alley_grid_diagonal():
    """5 by 5 grid, 60 m apart, a diagonal that ends 4.375 m beside two crossings. A wide first and last street make a short piece that
    one junction eats only after the clusters elsewhere have moved the diagonal a little: the cluster rule has to look again."""
    t = {"h0": "collector", "v4": "collector", "d": "local_residential"}
    g = [street(n + str(i), [(0, i * 60), (240, i * 60)] if n == "h" else [(i * 60, 0), (i * 60, 240)], t.get(n + str(i), "alley")) for i in range(5) for n in "hv"]
    return g + [street("d", [(4.375, 0), (240, 235.625)], t["d"])]


@example(alley_grid_diagonal(), random.Random(0))
@settings(max_examples=40, deadline=None)
@given(corner_grids(), st.randoms(use_true_random=False))
def test_diagonal_and_overshoots_at_grid_corners(drawn, rnd):
    net = build.build(drawn)
    snap = net["options"]["snap"]
    assert network.errors(net) == [] and crossings_without_node(net) == []
    assert [r for r in net["report"] if r["kind"] in ("junction_invalid", "infeasible", "merge_refused")] == []
    deg = {}
    for s in net["streets"]:
        deg[s["node_a"]], deg[s["node_b"]] = deg.get(s["node_a"], 0) + 1, deg.get(s["node_b"], 0) + 1
    assert [s["id"] for s in net["streets"] if 1 in (deg[s["node_a"]], deg[s["node_b"]]) and length(s["points"]) < snap] == []  # no short stub
    other = [flip(d) if rnd.random() < 0.5 else d for d in drawn]
    rnd.shuffle(other)
    assert D(build.build(other)) == D(net)


def test_overshoot_is_cut_back_to_the_crossing_and_reported():
    # a street crosses another at 10 degrees and ends 2.5 m past it: the end goes to the crossing, not to the nearest point of the other street
    c, s = math.cos(math.radians(10)), math.sin(math.radians(10))
    net = build.build([street("b", [(-50, 0), (50, 0)]), street("a", [(-50 * c, -50 * s), (2.5 * c, 2.5 * s)])])
    assert [(r["street"], r["end"], round(r["cut"], 6)) for r in net["report"] if r["kind"] == "snap"] == [("a", 1, 2.5)]
    assert max(abs(n["x"]) + abs(n["z"]) for n in net["nodes"] if n["id"] == "x:a|b|0") < 1e-9
    assert sorted(n["id"] for n in net["nodes"]) == ["e:a:0", "e:b:0", "e:b:1", "x:a|b|0"]


# The grid of the lead's finding: 8 by 8, 100 m apart, two diagonals corner to corner, 3 m beside the corners. Before the cluster rule
# 46 of 127 junctions were invalid; now the 16 grid crossings that a diagonal passes are 16 clusters: 14 of 3 nodes, 2.24 m from their
# mean, and 2 of 2 nodes (a diagonal ends on a street), 1.5 m from their mean.
def test_lead_grid_has_no_invalid_junction():
    net = build.build(FIXTURES["grid8_diag"]())
    assert len(net["nodes"]) == 97 and all(n["polygon_valid"] for n in net["nodes"]) and network.errors(net) == []
    cl = [r for r in net["report"] if r["kind"] == "cluster"]
    assert sorted((len(r["nodes"]), round(r["move"], 9)) for r in cl) == [(2, 1.5)] * 2 + [(3, round(math.hypot(2, 1), 9))] * 14
    assert {r["kind"] for r in net["report"]} == {"cluster"}


# Locked, and a cluster that cannot be merged: two parallel streets 8 m apart (arms on one heading), four crossings 14 m apart
# whose mean is 21 m from the first, and a piece with a drawn vertex between two crossings. Each stays as it is, is reported, and
# still gets a polygon. Cannot see: other angles or distances of these cases.
@pytest.mark.parametrize("name, drawn, why", [
    ("parallel", [street("h", [(-100, 0), (100, 0)])] + [street("v%d" % i, [(8 * i, -60), (8 * i, 60)]) for i in range(2)], "miter"),
    ("short eaten piece", [street("h", [(-100, 0), (100, 0)]), street("w", [(8, -60), (9, 4), (8, 70)]),
                           street("g", [(9 - 50 * math.cos(math.radians(50)), 8 - 50 * math.sin(math.radians(50))), (9 + 50 * math.cos(math.radians(50)), 8 + 50 * math.sin(math.radians(50)))])], "short eaten piece"),
    ("chain", [street("h", [(-100, 0), (100, 0)])] + [street("c%d" % i, [(14 * i - 25 / math.tan(math.radians(36 * (i + 1))), -25), (14 * i + 25 / math.tan(math.radians(36 * (i + 1))), 25)]) for i in range(4)], "move"),
])
def test_cluster_refusals(name, drawn, why):
    net = build.build(drawn)
    refused = [r for r in net["report"] if r["kind"] == "merge_refused"]
    assert len(refused) == 1 and why in refused[0]["msg"] and not any(r["kind"] == "cluster" for r in net["report"]), refused
    bad = {r["node"] for r in net["report"] if r["kind"] == "junction_invalid"}
    assert bad and all(len(n["polygon"]) >= 3 for n in net["nodes"] if n["id"] in bad) and network.errors(net) == []


# --- junction footprints on generated stars ----------------------------------------------------
@st.composite
def stars(draw):
    n = draw(st.integers(2, 7))  # 2 arms: a bend that turns the street by more than 15 degrees (the angle between the arms is under 165)
    curved = draw(st.booleans())
    gap = 30 if curved else 12  # straight arms down to 12 degrees apart; curved arms may bend into each other, so 30
    f, start = sorted(draw(st.lists(st.floats(0, 1), min_size=n, max_size=n))), draw(st.floats(0, 360))
    cuts = [start + i * gap + (360 - n * gap) * f[i] for i in range(n)] if n > 2 else [start, start + draw(st.floats(gap, 164))]
    # curvature 1/m; the radius is at least 500 m
    return [arm(a, draw(st.sampled_from(TPLS)), draw(st.floats(-0.002, 0.002)) if curved else 0.0, curved) for a in cuts]


def arm(a, tpl, bend, curved):
    """An arm of 80 points 5 m apart that leaves the node at a degrees and turns by bend (1/m)."""
    t, h, pts = templates.resolve(tpl), math.radians(a), [(0.0, 0.0)]
    for _ in range(80):
        h += bend * 5
        pts.append((pts[-1][0] + 5 * math.cos(h - bend * 2.5), pts[-1][1] + 5 * math.sin(h - bend * 2.5)))
    wl, wr = templates.half_widths(t)
    return {"pts": pts, "wl": wl, "wr": wr, "r": t["corner_radius"], "curved": curved, "desc": (round(a, 2), t["name"], bend)}


def seg_cross(p, q, r, s):
    d = (q[0] - p[0]) * (s[1] - r[1]) - (q[1] - p[1]) * (s[0] - r[0])
    if d == 0:
        return False
    a = ((r[0] - p[0]) * (s[1] - r[1]) - (r[1] - p[1]) * (s[0] - r[0])) / d
    b = ((r[0] - p[0]) * (q[1] - p[1]) - (r[1] - p[1]) * (q[0] - p[0])) / d
    return 1e-9 < a < 1 - 1e-9 and 1e-9 < b < 1 - 1e-9


def side(p, pts):
    """Signed distance of p to a centre line (straight on past both ends), left positive."""
    ext = lambda a, b: (b[0] + 300 * (b[0] - a[0]) / math.dist(a, b), b[1] + 300 * (b[1] - a[1]) / math.dist(a, b))
    pts = [ext(pts[1], pts[0])] + list(pts) + [ext(pts[-2], pts[-1])]
    best = None
    for a, b in zip(pts, pts[1:]):
        L = math.dist(a, b)
        t = max(0, min(1, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / L ** 2))
        q = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        d = math.dist(p, q)
        if best is None or d < best[0]:
            best = (d, math.copysign(1, (b[0] - a[0]) * -(p[1] - a[1]) - (b[1] - a[1]) * -(p[0] - a[0])) * d)
    return best[1]


def along(p, pts):
    """Distance along a centre line (0 at its first point, straight on before it) of the point nearest to p."""
    d0 = ((pts[0][0] - pts[1][0]) / math.dist(pts[0], pts[1]), (pts[0][1] - pts[1][1]) / math.dist(pts[0], pts[1]))
    pts, acc, best = [(pts[0][0] + 300 * d0[0], pts[0][1] + 300 * d0[1])] + list(pts), -300.0, None
    for a, b in zip(pts, pts[1:]):
        L = math.dist(a, b)
        t = max(0, min(1, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / L ** 2))
        d = math.dist(p, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
        if best is None or d < best[0] - 1e-12:
            best = (d, acc + t * L)
        acc += L
    return best[1]


# Trims on curved arms: the along-distance of a kerb point is not that of its nearest centre-line point (up to half width times the bend), so 0.15.
# Cannot see: junctions whose arms are shorter than their trims (that is feasibility, tested apart), straight arms closer than
# 12 degrees, curved arms closer than 30, bends tighter than 500 m radius.
@settings(max_examples=250, deadline=None)
@given(stars())
@example([arm(0.0, "collector", 0.0, True), arm(199.8, "collector", -0.00117, True), arm(229.8, "collector", 0.00135, True)])  # N3b audit:
# arm 2 tightened past a vertex turns its corner with arm 0, so the joint step never fit and arm 0 kept a trim 0.3 m past its reach
@example([arm(0.0, "alley", 0.0, True), arm(30.0, "alley", 0.0, True), arm(60.0, "alley", 0.0, True), arm(90.0, "alley", 0.0, True), arm(120.0, "alley", 0.0, True),
          arm(150.0, "highway", 0.0011270737962812056, True), arm(180.0, "highway", 0.001850300759765063, True)])  # junction fix: two highways 30 degrees apart,
# a corner at the miter limit is a 25 m fillet (reach 144 m) for a short trim and a gore nose (reach 70 m) for a long one: no tight trim exists, the solver
# kept 144 m and said nothing. It must warn (test_junction_loose_trim_warns), so the assume below skips it here.
def test_junction_footprint(arms):
    res = junction.solve(arms)
    if arms[0]["curved"]:  # curved arms can bend into each other so that kerbs never meet, or apart so that a footprint does not close; the tool says so
        assume(not res["warnings"] and res["valid"])
    else:
        assert res["warnings"] == [] and res["valid"]
    assert all(t >= 0 for t in res["trims"])
    poly = res["polygon"]
    assert len(poly) >= 3
    n = len(poly)
    for i in range(n):  # simple: no two edges cross
        for j in range(i + 2, n):
            if not (i == 0 and j == n - 1):
                assert not seg_cross(poly[i], poly[(i + 1) % n], poly[j], poly[(j + 1) % n]), (i, j, [a["desc"] for a in arms])
    for c in res["corners"]:
        a, b = (arms[k] for k in c["arms"])
        tol = 0.05 if a["curved"] or b["curved"] else 1e-6
        # kerb test: the signed distance to the centre line is the half width (left kerb of a, right kerb of b). The kerb crossing lies inside the trims,
        # where an arm is the straight line along its direction at the trim point (junction._straight): a line inside its trim shapes nothing.
        # Cannot see: a stand-in that leaves the real arm at the trim point (the mouth check below sees the mouth width there).
        sa, sb = (junction._straight(arms[k], res["trims"][k])["pts"] for k in c["arms"])
        assert abs(side(c["k"], sa) - a["wl"]) < tol and abs(side(c["k"], sb) + b["wr"]) < tol
        if c["tangents"]:
            ta, tb = c["tangents"]
            assert abs(side(ta, sa) - a["wl"]) < tol and abs(side(tb, sb) + b["wr"]) < tol  # at the trim point (or behind the node) the stand-in is the arm
            assert abs(math.dist(c["centre"], ta) - c["radius"]) < tol and abs(math.dist(c["centre"], tb) - c["radius"]) < tol
            # the radius is the smaller of the two, or the gore nose radius where the miter spike is too long
            hm = max(a["wl"], b["wr"])
            ang = lambda q: math.atan2(q[1][1] - q[0][1], q[1][0] - q[0][0])  # the stand-in's direction: the arm's direction at its trim
            wedge = (ang(sa) - ang(sb)) % (2 * math.pi)
            far = math.hypot(*c["k"]) / hm > 4.0
            want = max(1.0, max(a["wl"], a["wr"], b["wl"], b["wr"]) * math.tan(wedge / 2) ** 2) if far and wedge < math.pi else min(a["r"], b["r"])
            assert abs(c["radius"] - want) < 1e-6, (c["radius"], want)
    # the trim of an arm is the largest corner reach: the distance along its centre line to each corner's tangent point (or corner)
    for i, arm in enumerate(arms):
        reach = [along(c["tangents"][k] if c["tangents"] else c["k"], arm["pts"]) for c in res["corners"] for k in (0, 1) if c["arms"][k] == i]
        r = max([0.0] + reach)
        if arm["curved"]:  # or on to the next vertex, where the piece from the reach to it would fold on the inner side (junction._clean)
            u = [sum(math.dist(p, q) for p, q in zip(arm["pts"][:k], arm["pts"][1:k + 1])) for k in range(len(arm["pts"]))]
            assert r - 0.15 < res["trims"][i] < min([x for x in u if x > r] + [u[-1]]) + 0.15, (res["trims"][i], reach)
        else:
            assert abs(res["trims"][i] - r) < 1e-6, (res["trims"][i], reach)
    for arm, (l, r) in zip(arms, res["mouths"]):
        assert abs(math.dist(l, r) - (arm["wl"] + arm["wr"])) <= 1e-6  # the mouth is square to the arm at the trim point, also on a curved arm

def test_junction_loose_trim_warns():
    """A trim past the corner reach that no tighter trim can fix is reported, and a tight junction says nothing.
    Cannot see: that the warning names the right numbers (the text is checked for the arm and both lengths only)."""
    arms = [arm(0.0, "alley", 0.0, True), arm(30.0, "alley", 0.0, True), arm(60.0, "alley", 0.0, True), arm(90.0, "alley", 0.0, True), arm(120.0, "alley", 0.0, True),
            arm(150.0, "highway", 0.0011270737962812056, True), arm(180.0, "highway", 0.001850300759765063, True)]
    res = junction.solve(arms)
    assert res["valid"] and res["trims"][5] > 140 and any("arm 5" in w and "144.0 m" in w and "70.7 m" in w for w in res["warnings"]), res["warnings"]
    ok = junction.solve([arm(0.0, "collector", 0.0, True), arm(120.0, "collector", -0.001, True), arm(240.0, "collector", 0.001, True)])
    assert ok["valid"] and ok["warnings"] == []


# M-1 of the streets v2 audit: no street keeps two points closer than build.EPS (the test_planar example above), a merge that would leave a street of
# no length is refused (the three streets of audit case 135 at that merge) and the solver turns an arm without length into an invalid junction with a square fallback, not
# a ZeroDivisionError. Cannot see: other moves that make a street of no length (_cluster); the solver guard and the validator report those.
def test_a_street_without_length_is_refused_or_reported():
    net = build.build([{"name": "s0", "points": [[0.0, 1e-05], [164.0, 0.0]], "template": "alley"}, {"name": "s1", "points": [[0.0, 42.0], [160.0, 0.0], [0.0, 137.0]], "template": "alley"}])
    assert network.errors(net) == [] and crossings_without_node(net) == [] and len(net["nodes"]) == 5
    assert min(math.dist(p, q) for s in net["streets"] for p, q in zip(s["points"], s["points"][1:])) > build.EPS
    for drawn in ([street("a", [(0, 0), (50, 0), (50 + 5e-7, 0), (100, 20)])], [street("a", [(0, 0), (50, 0), (100, 0)]), street("b", [(50 + 5e-7, -30), (50 + 5e-7, 0)])]):
        net = build.build(drawn)  # a drawn point repeated 5e-7 m on, and a node 5e-7 m from the vertex next to it: one point each
        assert min(math.dist(p, q) for s in net["streets"] for p, q in zip(s["points"], s["points"][1:])) > build.EPS, drawn
    net = build.build(json.loads((Path(__file__).parent / "cases" / "audit_m1_135.json").read_text())["d"])  # the three streets of case 135 at the merge
    assert network.errors(net) == [] and not [r for r in net["report"] if "has no length" in r.get("msg", "")]
    assert [r["msg"] for r in net["report"] if r["kind"] == "merge_refused"] == ["a street of the two nodes would have no length"]
    res = None
    with contextlib.suppress(ZeroDivisionError):  # the audit's crash: the check fails, it does not stop
        res = junction.solve([arm(0.0, "alley", 0.0, True), {"id": "z", "pts": [(0.0, 0.0), (5e-7, 0.0), (0.0, 0.0)], "wl": 3.0, "wr": 3.0, "r": 5.0}, arm(90.0, "collector", 0.0, True)])
    assert res and not res["valid"] and len(res["polygon"]) == 4 and res["warnings"] == ["arm z has no length"] and all(abs(math.hypot(*e) - 1) < 1e-12 for e in res["ends"])


# S-2 of the streets v2 audit: an eaten free street is not merged when a second street joins the same two nodes (it would become a loop of no length), and
# the report says why with a merge_refused entry of its own, beside its infeasible entry. Cannot see: whether the eaten street is still eaten after
# later rounds (the infeasible entry says that).
def test_a_merge_skipped_for_a_second_street_is_reported():
    free = lambda n, pts: {"name": n, "points": pts, "template": "local_residential", "locked": False}
    net = build.build([free("s", [[0, 0], [10, 0]]), free("t", [[0, 0], [5, 30], [10, 0]]), free("w", [[-60, 0], [0, 0]]), free("e", [[10, 0], [70, 0]]),
                       free("n", [[0, 0], [0, -60]]), free("m", [[10, 0], [10, -60]])])
    assert [(r["street"], r["msg"]) for r in net["report"] if r["kind"] == "merge_refused"] == [("s", "a second street joins the two nodes"), ("t", "a second street joins the two nodes")]
    assert sorted(r["street"] for r in net["report"] if r["kind"] == "infeasible") == ["s", "t"] and network.errors(net) == []


# A node of two streets whose template differs is a bend when the street turns by more than 15 degrees: it gets a corner footprint and trims on both arms. At 14 degrees it
# stays a straight piece (no polygon, no trim). Cannot see: bends of curved streets (the star check above has them) and the shape of the footprint (that check owns it).
@pytest.mark.parametrize("turn, bent", [(14, False), (16, True), (60, True), (90, True), (150, True)])
def test_bend_gets_a_corner_footprint(turn, bent):
    t = math.radians(turn)
    net = build.build([street("a", [(-100, 0), (0, 0)], "local_residential"), street("b", [(0, 0), (100 * math.cos(t), 100 * math.sin(t))], "collector")])
    node = next(n for n in net["nodes"] if len(n["polygon"]) or n["id"].startswith("x:"))
    assert network.errors(net) == [] and node["polygon_valid"] is True
    assert bool(node["polygon"]) == bent and (all(s["trim_a"] + s["trim_b"] > 0 for s in net["streets"]) == bent), (node["polygon"], [(s["trim_a"], s["trim_b"]) for s in net["streets"]])


# --- feasibility --------------------------------------------------------------------------------
def short_street(gap):
    """Two long collectors across one short local street of length `gap`; every junction is a 90 degree cross."""
    return [street("h0", [(-100, 0), (100, 0)]), street("h1", [(-100, gap), (100, gap)]), street("v", [(0, -60), (0, gap + 60)])]


# trims here are exactly half width + radius = 7.55 + 6 = 13.55 on each end, so the street is eaten below 27.1 m.
# Cannot see: junctions of other angles (the star check owns those) and chains of short streets.
@settings(max_examples=60, deadline=None)
@given(st.floats(8, 80).filter(lambda g: abs(g - 27.1) > 0.3))
def test_feasibility(gap):
    net = build.build(short_street(gap))
    warned = {r["street"] for r in net["report"] if r["kind"] == "infeasible"}
    assert warned == ({pid(net, "v", 1)} if gap < 27.1 else set())
    assert any(s["id"] == pid(net, "v", 1) for s in net["streets"])  # a drawn street is never deleted
    assert network.errors(net) == []
    assert network.errors(net) == []


def pid(net, src, part):
    """The id of piece `part` along drawn street `src`."""
    return next(s["id"] for s in net["streets"] + net.get("gone", []) if s["provenance"]["source"] == src and s["provenance"]["part"] == part)


def unlock(net):
    for x in net["streets"] + net["nodes"]:
        x["locked"] = False


# Two streets cross one short street, both at 90 degrees, so a merge would lay two arms on top of each other: it is refused and
# reported, and no street is deleted.
# Cannot see: refusals at other angles (the next check merges at angles that are allowed).
@settings(max_examples=20, deadline=None)
@given(st.floats(8, 26))
def test_merge_that_would_stack_two_arms_is_refused(gap):
    net = build.build(short_street(gap))
    unlock(net)
    n_streets, v1 = len(net["streets"]), pid(net, "v", 1)
    build.solve_network(net)
    assert [r["street"] for r in net["report"] if r["kind"] == "merge_refused"] == [v1] and len(net["streets"]) == n_streets


# The audit case: three streets 16 m and 12 m apart across one long street, nothing locked. The merge must not run on and eat them.
def test_unlocked_streets_close_together_are_not_eaten():
    net = build.build([street("h", [(-100, 0), (150, 0)])] + [street("v%d" % i, [(x, -80), (x, 80)]) for i, x in enumerate((0, 16, 28))])
    unlock(net)
    n_streets, n_nodes, h12 = len(net["streets"]), len(net["nodes"]), {pid(net, "h", 1), pid(net, "h", 2)}
    build.solve_network(net)
    assert (len(net["streets"]), len(net["nodes"])) == (n_streets, n_nodes) and {r["street"] for r in net["report"] if r["kind"] == "merge_refused"} == h12


# Two T junctions on opposite sides of a 10 m street: the merge is allowed and happens once, at the midpoint of the two nodes.
# Locked (the default) the cluster rule does it; with cluster 0 and nothing locked the free-street rule does it.
# Cannot see: merges of three or more nodes in one pass (the generated grids do that).
def test_merge_goes_to_the_midpoint():
    drawn = [street("h0", [(-100, 0), (0, 0)]), street("h1", [(0, 10), (100, 10)]), street("v", [(0, -60), (0, 70)])]
    one = build.build(drawn)
    assert [(r["at"], r["move"], len(r["nodes"])) for r in one["report"] if r["kind"] == "cluster"] == [([0.0, 5.0], 5.0, 2)]
    assert not any(r["kind"] in ("infeasible", "junction_invalid") for r in one["report"]) and network.errors(one) == []
    net = build.build(drawn, cluster=0)
    v1 = pid(net, "v", 1)
    assert any(r["kind"] == "infeasible" and r["street"] == v1 for r in net["report"])
    unlock(net)
    build.solve_network(net)
    assert [(r["street"], r["at"]) for r in net["report"] if r["kind"] == "merge_junctions"] == [(v1, [0.0, 5.0])]
    assert not any(s["id"] == v1 for s in net["streets"]) and network.errors(net) == []
    build.solve_network(net)  # a second solve keeps the record of the merge (the nodes stay where it put them)
    assert [r["street"] for r in net["report"] if r["kind"] == "merge_junctions"] == [v1]


# Two highways 3 degrees apart need 658.75 m of trim: the arm search must grow past its first cut (345 m). Closed form: the kerbs
# meet at (wr + wl cos a) / sin a along the arm, and the gore nose radius 1 adds 1 / tan(a / 2).
# Cannot see: curved arms that need the growth.
def test_trim_longer_than_the_first_search_length():
    a, t = math.radians(3), templates.resolve("highway")
    wl, wr = templates.half_widths(t)
    arm = lambda deg: {"pts": [(0, 0), (800 * math.cos(math.radians(deg)), 800 * math.sin(math.radians(deg)))], "wl": wl, "wr": wr, "r": t["corner_radius"]}
    res = junction.solve([arm(0), arm(3), arm(180)])
    want = (wr + wl * math.cos(a)) / math.sin(a) + 1 / math.tan(a / 2)
    assert abs(res["trims"][0] - want) < 1e-6 and abs(res["trims"][1] - want) < 1e-6 and res["valid"]


def inside(poly, p):
    """p lies inside or on a convex counter-clockwise polygon."""
    return all((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= -1e-9 for a, b in zip(poly, poly[1:] + poly[:1]))


# A 6 m stub at 20 degrees to a long street: its junction cannot fit in the stub. The polygon must not reach past the arms.
# Cannot see: why a junction is invalid; only that the data and the report say so.
@settings(max_examples=40, deadline=None)
@given(st.floats(6, 14), st.floats(15, 40))
def test_junction_never_reaches_past_its_arms(stub, deg):
    a = math.radians(deg)
    net = build.build([street("main", [(-100, 0), (100, 0)]), street("stub", [(0, 0), (stub * math.cos(a), stub * math.sin(a))], "local_residential")], snap=0.5)
    node = next(n for n in net["nodes"] if n["id"] == "x:main|stub|0")
    poly = node["polygon"]  # the fallback: a convex polygon that holds the node and reaches no farther than the longest arm plus the widest street
    assert node["polygon_valid"] is False and len(poly) >= 3 and inside(poly, (0.0, 0.0))
    assert all(math.dist(p, (0, 0)) <= 100 + 15.1 for p in poly)
    assert [r["at"] for r in net["report"] if r["kind"] == "junction_invalid"] == [[0.0, 0.0]]
    assert network.errors(net) == []
    net["report"] = [r for r in net["report"] if r["kind"] != "junction_invalid"]
    assert any("junction_invalid" in e for e in network.errors(net))


# Three short arms in a fan, all on one side of the node: the fallback polygon must still hold the node, or the node is a hole.
# Cannot see: fans of other widths.
def test_fallback_polygon_holds_the_node_of_a_fan():
    t = templates.resolve("local_residential")
    wl, wr = templates.half_widths(t)
    res = junction.solve([{"pts": [(0, 0), (8 * math.cos(math.radians(d)), 8 * math.sin(math.radians(d)))], "wl": wl, "wr": wr, "r": t["corner_radius"]} for d in (0, 15, 30)])
    assert not res["valid"] and len(res["polygon"]) >= 3 and inside(res["polygon"], (0.0, 0.0))


# Adding a street that crosses others must not rename a piece it does not split.
# Cannot see: a piece that the new street splits (it gets new ids by design).
@settings(max_examples=60, deadline=None)
@given(st.floats(5, 195).filter(lambda x: min(abs(x - 40), abs(x - 160)) > 15), st.floats(-20, 20))
def test_ids_of_unsplit_pieces_stay(cx, shift):  # cx: where v2 meets h
    x = cx - shift / 2
    base = [street("h", [(0, 0), (200, 0)]), street("v1", [(40, -50), (40, 50)]), street("v3", [(160, -50), (160, 50)])]
    before = {s["id"]: s["points"] for s in build.build(base)["streets"]}
    after = {s["id"] for s in build.build(base + [street("v2", [(x, -50), (x + shift, 50)])])["streets"]}
    split = {i for i, pts in before.items() if min(p[0] for p in pts) < cx < max(p[0] for p in pts) and i.startswith("h@")}  # h between its neighbours
    assert len(split) == 1 and set(before) - split <= after

# --- fixtures, the picture ---------------------------------------------------------------------
def near(c, palette):
    return min(palette, key=lambda p: sum((a - b) ** 2 for a, b in zip(c, p)))


# Cannot see: that the picture looks right to a person; it looks at one point per street and the background.
@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_fixture_and_picture(name):
    drawn = FIXTURES[name]()
    net = build.build(drawn)
    assert network.errors(net) == []
    assert crossings_without_node(net) == []
    PICS.mkdir(parents=True, exist_ok=True)
    img, px = render.render(net, PICS / (name + ".png"))
    assert img.size[0] <= 1000 and img.size[1] <= 1000 and max(img.size) >= 900
    for s in net["streets"]:
        pts = s["points"]
        L = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
        if s["trim_a"] + s["trim_b"] >= L:
            continue
        u, acc = (s["trim_a"] + L - s["trim_b"]) / 2, 0.0
        for a, b in zip(pts, pts[1:]):
            d = math.dist(a, b)
            if acc + d >= u:
                p = (a[0] + (u - acc) / d * (b[0] - a[0]), a[1] + (u - acc) / d * (b[1] - a[1]))
                break
            acc += d
        x, y = px(p)
        want = render.element_colour(s["template"], 0)
        palette = [render.BACKGROUND, render.JUNCTION] + [render.COLOURS.get(e["type"], render.UNKNOWN) for e in templates.resolve(s["template"])["elements"]]
        assert near(img.getpixel((round(x), round(y))), palette) == want, (s["id"], p)
    for n in net["nodes"]:
        if n["polygon"]:
            assert img.getpixel(tuple(round(v) for v in px((n["x"], n["z"])))) == render.JUNCTION, n["id"]
    assert img.getpixel((2, 2)) == render.BACKGROUND


# A street its junctions eat gets an orange outline (checked on its left edge, mid way); a junction that does not fit gets an orange
# ring 2 m wider than its widest arm. Cannot see: the look of either.
def test_picture_marks_infeasible_streets_and_invalid_junctions():
    def warn(img, px, p):  # the line is smoothed: look 1 px around
        x, y = (round(c) for c in px(p))
        return any(sum(abs(a - b) for a, b in zip(img.getpixel((x + i, y + j)), render.WARN)) < 30 for i in (-1, 0, 1) for j in (-1, 0, 1))

    net = build.build(short_street(10))
    img, px = render.render(net)
    v = pid(net, "v", 1)
    assert any(r["kind"] == "infeasible" and r["street"] == v for r in net["report"])
    assert warn(img, px, (templates.half_widths("collector")[0], 5))
    stub = build.build([street("main", [(-100, 0), (100, 0)]), street("stub", [(0, 0), (5.6, 2.0)], "local_residential")], snap=0.5)
    img, px = render.render(stub)
    ring = 2 + templates.total("collector") / 2
    assert any(r["kind"] == "junction_invalid" for r in stub["report"])
    assert warn(img, px, (ring, 0))
    assert render.WARN not in [c for _, c in render.render(build.build(FIXTURES["t"]()))[0].getcolors(1 << 20)]  # a clean network has none


EXPECT = {"grid4x4": (32, 40), "t": (4, 3), "star5": (6, 5), "parallel12": (4, 2), "lone": (2, 1), "short2": (4, 3)}


# Cannot see: anything beyond the counts; the other checks look at the content.
@pytest.mark.parametrize("name", sorted(EXPECT))
def test_fixture_counts(name):
    net = build.build(FIXTURES[name]())
    assert (len(net["nodes"]), len(net["streets"])) == EXPECT[name]


# The street 2 m short of another street must join it; the picture shows the join, here the data.
def test_short_street_snaps():
    net = build.build(FIXTURES["short2"]())
    snap = [r for r in net["report"] if r["kind"] == "snap"]
    assert len(snap) == 1 and snap[0]["street"] == "side" and abs(snap[0]["distance"] - 2.0) < 1e-9
    node = next(n for n in net["nodes"] if abs(n["x"]) < 1e-9 and abs(n["z"]) < 1e-9)
    assert sum(node["id"] in (s["node_a"], s["node_b"]) for s in net["streets"]) == 3


# Node ids come from the pair of names and the index along the first street. Here b touches a exactly (found twice, as a snap and
# as a crossing, which is one contact) and crosses it again at x = 60.
# Cannot see: ids of nodes that other streets add to the same pair.
def test_node_ids_index_the_crossings_along_the_first_street():
    net = build.build([street("a", [(0, 0), (100, 0)]), street("b", [(30, 0), (30, 40), (60, 40), (60, -40)])])
    assert {n["id"]: (n["x"], n["z"]) for n in net["nodes"]} == {"e:a:0": (0, 0), "e:a:1": (100, 0), "e:b:1": (60, -40), "x:a|b|0": (30, 0), "x:a|b|1": (60, 0)}


# A street shorter than `merge` that crosses another collapses: it is dropped and said so, and the street it crossed
# keeps one piece, with no degree-2 node in the middle.
# Cannot see: the same for a collapsed street at a node of degree 3 or more (nothing to dissolve there).
def test_collapsed_street_leaves_no_degree_2_node():
    net = build.build([street("long", [(0, 0), (100, 0)]), street("tiny", [(50, -0.2), (50, 0.2)])])
    assert [s["id"] for s in net["streets"]] == ["long"] and len(net["nodes"]) == 2
    assert [r["street"] for r in net["report"] if r["kind"] == "street_dropped"] == ["tiny"]


# Parallel streets 12 m apart must stay two streets: no node, no snap. Their surfaces (15.1 m wide) lie over each other: one "overlap" entry.
def test_parallel_streets_stay_apart():
    net = build.build(FIXTURES["parallel12"]())
    assert [s["id"] for s in net["streets"]] == ["a", "b"] and [(r["kind"], r["owners"]) for r in net["report"]] == [("overlap", ["a", "b"])]


# A bend 2 m after a 90 degree turn is tighter than the 7.2 m half width: the inner edge folds, and the report says so. Cannot see: the faces (the HDA check has them).
def test_a_bend_tighter_than_the_half_width_is_reported():
    net = build.build([street("u", [(0, 0), (30, 0), (32, 2), (32, 30)], "local_residential")])
    assert [(r["kind"], r["street"]) for r in net["report"]] == [("tight_curve", "u")]


# A street drawn twice, or 0.5 m beside another over most of its length, gets one "duplicate" entry that names both. A 12 m gap or
# a plain crossing gets none (parallel12 and the grid above).
# Cannot see: the geometry is not changed by it (N1 only reports).
@pytest.mark.parametrize("off", [0.0, 0.5, -0.9])
def test_duplicate_streets_are_reported(off):
    net = build.build([street("a", [(0, 0), (100, 0)]), street("b", [(5, off), (95, off)])])
    assert [r["streets"] for r in net["report"] if r["kind"] == "duplicate"] == [["a", "b"]]
    assert not any(r["kind"] == "duplicate" for r in build.build(FIXTURES["grid4x4"]())["report"])


def brute_duplicates(M, merge):
    """The duplicate test without a grid: every sample point against every other street."""
    out = []
    for x, a in enumerate(M):
        for b in list(M)[x + 1:]:
            run = []
            for p, q in zip(M[a], M[a][1:]):
                n = max(1, math.ceil(math.dist(p, q) / (merge / 2)))
                for i in range(n + 1):
                    pt = (p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n)
                    run = run + [pt] if geom.nearest(M[b], pt)[0] <= merge else []
                    if run and math.dist(run[0], run[-1]) > 10 * merge:
                        out.append({"kind": "duplicate", "streets": [a, b], "at": list(run[0])})
                        run = None
                        break
                if run is None:
                    break
    return out


# The duplicate test looks at the streets near a sample point only (a grid). It gives the same entries as the test against all streets, on random lines of which some are
# copies of another line 0 to 1.5 m aside (the first under 0.9 m, so there is always an entry). Cannot see: grid cells much larger than the lines.
@settings(max_examples=40, deadline=None)
@given(st.integers(0, 10 ** 6))
@example(742550)  # the N3b audit: no copy under 1 m, and the old assertion "seed % 50 or got" failed on a correct result
def test_duplicate_test_with_a_grid_gives_the_entries_of_the_test_against_all(seed):
    rnd = random.Random(seed)
    M = {"s%02d" % i: [(rnd.uniform(0, 80), rnd.uniform(0, 80)) for _ in range(rnd.randint(2, 4))] for i in range(6)}
    for i in range(rnd.randint(1, 3)):
        side = rnd.uniform(-0.9, 0.9) if i == 0 else rnd.uniform(-1.5, 1.5)  # the first copy is a duplicate (under 1 m aside)
        src = M["s%02d" % rnd.randrange(6)] if i else max(M.values(), key=lambda P: sum(map(math.dist, P, P[1:])))  # longer than 10 m
        M["c%d" % i] = [(x, z + side) for x, z in src]
    got = []
    build._duplicates(M, 1.0, got)
    assert sorted(got, key=json.dumps) == sorted(brute_duplicates(M, 1.0), key=json.dumps)  # build() sorts its report
    assert got  # every seed has a copy under 1 m aside, so a grid that misses it fails here even when the brute force misses it too


# A closed ring (first point equals last) does not cross itself; a figure of eight does.
def test_closed_ring_is_not_a_self_crossing():
    ring = [(0, 0), (60, 0), (60, 60), (0, 60), (0, 0)]
    assert not [r for r in build.build([street("r", ring)])["report"] if r["kind"] == "self_crossing"]
    assert [r["street"] for r in build.build([street("r", [(0, 0), (60, 60), (60, 0), (0, 60), (0, 0)])])["report"] if r["kind"] == "self_crossing"] == ["r"]


# Three inputs of the audit sweeps whose network crossed a street without a node (two moved a node, a vertex stayed beside it, a snap moved an end after another street had joined there).
# The network must be valid. Cannot see: other inputs of this family (the random area checks run with drawn streets).
@pytest.mark.parametrize("name", ["build_nat11", "build_radial52", "build_radial321"])
def test_no_crossing_without_a_node_after_snaps_and_merges(name):
    j = json.loads((Path(__file__).parent / "cases" / (name + ".json")).read_text())
    assert network.errors(build.build(j["d"], **j["o"])) == []

# A piece id is <source>@<node a>..<node b>. After the junction merges (cluster, merge_junctions) every id must name nodes that exist, and no two pieces share an id.
# Cannot see: that the new name is the best one, only that it is valid and unique.
@pytest.mark.parametrize("name", ["grid8_diag", "grid_curved_diag", "area50"])
def test_piece_ids_name_existing_nodes_after_merges(name):
    from tests.streets.test_area import make_area
    from polyfactory.citygen.streets import area
    net = area.generate(make_area(50, 2)) if name == "area50" else build.build(FIXTURES[name]())
    nodes, ids = {n["id"] for n in net["nodes"]}, [s["id"] for s in net["streets"]]
    assert any(r["kind"] in ("cluster", "merge_junctions") for r in net["report"]), "the fixture needs a merge"
    assert len(ids) == len(set(ids))
    for s in [s for s in net["streets"] if "@" in s["id"]]:
        rest = re.sub(r"(#\d+)?'*$", "", s["id"].split("@", 1)[1])
        assert any(rest[:m.start()] in nodes and rest[m.start() + 2:] in nodes for m in re.finditer(r"\.\.", rest)), s["id"]


# --- the validator, templates, the command line, the budget ----------------------------------------
def test_validator_sees_broken_data():
    net = build.build(FIXTURES["t"]())
    assert network.errors(net) == []
    for edit, word in ((lambda n: n["streets"][0]["points"].__setitem__(0, [9.0, 9.0]), "not on its node"),
                       (lambda n: n["streets"][0].__setitem__("node_b", "nope"), "does not exist"),
                       (lambda n: n["streets"][0].__setitem__("template", "nope"), "unknown street template"),
                       (lambda n: n["streets"][0].__setitem__("trim_a", 1e6), "eaten"),
                       (lambda n: next(x for x in n["nodes"] if x["polygon"]).__setitem__("polygon", []), "polygon"),
                       (lambda n: n["edits"].append({"op": "lock"}), "needs an id and an op")):
        bad = json.loads(json.dumps(net))
        edit(bad)
        assert any(word in e for e in network.errors(bad)), word
    bad = json.loads(json.dumps(net))  # two streets that cross with no node between them
    bad["streets"].append({**bad["streets"][0], "id": "x", "points": [[-40, -40], [-40, 40]], "node_a": bad["streets"][0]["node_a"], "node_b": bad["streets"][0]["node_b"]})
    assert any("cross" in e for e in network.errors(bad))
    # Two streets on top of each other (N6d audit B-1): a copy 0.2 m beside street 0 is an error, one 1 m beside it is not. Drawn twice with the build's "duplicate" entry
    # it is allowed; a generated copy never. Cannot see: a stretch of 5 m or less; two lines a little over STACK_TOL apart (the build's overlap report covers surfaces).
    on_top = lambda n: [e for e in network.errors(n) if "on top of each other" in e]
    for off, n in ((0.2, 1), (1.0, 0)):
        two = json.loads(json.dumps(net))
        s0 = two["streets"][0]
        two["streets"].append({**s0, "id": "x2", "points": [[x + off, z + off] for x, z in s0["points"]], "provenance": {**s0["provenance"], "source": "x2"}})
        assert len(on_top(two)) == n, (off, on_top(two))
    two["streets"][-1]["points"] = s0["points"]
    two["report"].append({"kind": "duplicate", "streets": sorted([s0["provenance"]["source"], "x2"]), "at": s0["points"][0]})
    assert on_top(two) == []
    two["streets"][-1]["provenance"]["mode"] = "gen"
    assert len(on_top(two)) == 1


def test_templates():
    assert templates.names() == sorted(["alley", "local_residential", "collector", "arterial_median", "boulevard_bus_bike", "highway"])
    assert [round(templates.total(n), 2) for n in templates.names()] == [6.0, 26.8, 40.0, 15.1, 32.5, 14.4]
    assert templates.half_widths(ASYM) == (4.0, 9.5)
    assert templates.errors({"elements": [{"type": "lane", "width": 3}]})  # no corner_radius


def test_command_line(tmp_path):
    f = tmp_path / "d.json"
    f.write_text(json.dumps(FIXTURES["t"]()))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    run = lambda *a: subprocess.run([sys.executable, "-m", "polyfactory.citygen.streets", *a], capture_output=True, text=True, env=env)
    r = run("build", str(f), "-o", str(tmp_path / "n.json"), "--png", str(tmp_path / "n.png"))
    assert r.returncode == 0 and (tmp_path / "n.png").stat().st_size > 1000, r.stderr
    assert run("check", str(tmp_path / "n.json")).stdout.strip() == "ok"
    net = json.loads((tmp_path / "n.json").read_text())
    net["streets"][0]["node_b"] = "nope"
    (tmp_path / "bad.json").write_text(json.dumps(net))
    assert run("check", str(tmp_path / "bad.json")).returncode == 1


def test_test_code_is_not_larger_than_tool_code():
    root = Path(__file__).parents[2]
    n = lambda d: sum(len(p.read_text().splitlines()) for p in d.rglob("*.py"))
    assert n(root / "tests/streets") <= n(root / "polyfactory/scripts/python/polyfactory/citygen/streets")
