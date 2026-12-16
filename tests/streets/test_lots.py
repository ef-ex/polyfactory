"""Checks for lots (lots.py) and mode G3 (single.py): pytest tests/streets/test_lots.py -q. Each check has been seen red under a mutation (n3/REPORT.md).
Every check says in its comment what it cannot see. The geometry checks use their own code (sampling, distance to the lines), not lots.py.
"""
import itertools
import json
import math
import os
import random
import subprocess
import sys
import time

import pytest

from polyfactory.citygen.streets import area, build, geom, lots, network, render, single, templates
from polyfactory.citygen.streets.geom import dist, inside, length, nearest, unit
from tests.streets import fixtures
from tests.streets.test_streets import ASYM


def bend(r, tail=80):
    """A line of 80 m, a quarter circle of radius r, and a line of `tail` m."""
    return [[0, 0], [80, 0]] + [[80 + r * math.sin(i * math.pi / 36), r - r * math.cos(i * math.pi / 36)] for i in range(1, 19)] + [[80 + r, r + tail]]


def wiggle(seed):
    """A smooth line of 10 m steps whose radius stays at 30 m or more; None if it comes back within 70 m of a point 90 m earlier."""
    r, th, k, pts = random.Random(seed), 0.0, 0.0, [(0.0, 0.0)]
    for i in range(30):
        k = r.choice([-1, 1]) * r.uniform(0, 1) / r.choice([30, 50, 100, 200]) if i % 4 == 0 else k
        th += k * 10
        pts.append((pts[-1][0] + 10 * math.cos(th), pts[-1][1] + 10 * math.sin(th)))
    return [list(p) for p in pts] if all(dist(a, b) > 70 for i, a in enumerate(pts) for b in pts[i + 9:]) else None


S_CURVE = [[10 * i, 40 * math.sin(10 * i / 400 * 2 * math.pi)] for i in range(41)]
CASES = {"straight": [[0, 0], [400, 0]], "s_curve": S_CURVE, "arc30": bend(30), **{"wiggle%d" % i: wiggle(i) for i in range(14) if wiggle(i)}}


def make(pts, tpl="local_residential", left="urban", right="urban", **opt):
    return single.street({"name": "main", "points": pts, "template": tpl, "left": left, "right": right, "options": opt})


def samples(poly, n=12):
    """Points inside a polygon on a grid of its bounding box, with the own point-in-polygon test."""
    xs, zs = [p[0] for p in poly], [p[1] for p in poly]
    pts = [(min(xs) + (max(xs) - min(xs)) * (i + .5) / n, min(zs) + (max(zs) - min(zs)) * (j + .5) / n) for i in range(n) for j in range(n)]
    return [p for p in pts if inside([tuple(q) for q in poly], p)]


def strictly_in(poly, p):
    ring = [tuple(q) for q in poly]
    return inside(ring, p) and nearest(ring + ring[:1], p)[0] > 1e-4


def on_kerb(pts, p, half, sign):
    """p lies on the offset line of one segment at signed distance sign * half (left of a heading (dx, dz) is (dz, -dx))."""
    return any(abs(((p[0] - a[0]) * (b[1] - a[1]) - (p[1] - a[1]) * (b[0] - a[0])) / dist(a, b) - sign * half) < 1e-6 for a, b in zip(pts, pts[1:]))


# --- the front lies on the template edge, on the right side ----------------------------------------------------
# Cannot see: that a front is complete (the whole width touches the kerb), only that its points lie on the kerb line of their side.
@pytest.mark.parametrize("name", ["straight", "s_curve", "arc30", "wiggle3"])
def test_the_front_of_every_lot_lies_on_the_template_edge_of_its_side(name):
    net = make(CASES[name], ASYM, "suburban", "urban")
    (s,) = net["streets"]
    half = dict(zip("LR", templates.half_widths(ASYM)))
    assert {l["side"] for l in net["lots"]} == {"L", "R"}
    for l in net["lots"]:
        assert all(on_kerb(s["points"], q, half[l["side"]], 1 if l["side"] == "L" else -1) for q in l["front"]), l["id"]
        assert l["preset"] == ("suburban" if l["side"] == "L" else "urban")


# --- no overlap -----------------------------------------------------------------------------------------------
# Cannot see: an overlap thinner than the grid of samples (12 by 12 per lot) that holds no corner of a lot; a street surface nearer to the
# lot than the smaller half width of its template (the distance test treats the surface as that tube).
def no_overlap(net, n=12):
    for a in net["lots"]:
        for p in samples(a["polygon"], n):
            assert not any(strictly_in(b["polygon"], p) for b in net["lots"] if b is not a), (a["id"], p)
            assert not any(strictly_in(n["polygon"], p) for n in net["nodes"] if len(n["polygon"]) > 2), (a["id"], p)
            for s in net["streets"]:  # its own street: the half width of its side; the others: the smaller half width
                half = templates.half_widths(s["template"])[a["side"] == "R"] if s["id"] == a["street"] else min(templates.half_widths(s["template"]))
                assert nearest([tuple(q) for q in s["points"]], p)[0] >= half - 1e-6, (a["id"], s["id"], p)


@pytest.mark.parametrize("name", sorted(CASES))
def test_no_lot_overlaps_a_lot_a_street_or_a_junction(name):
    net = make(CASES[name], "local_residential", "suburban", "townhouse")
    assert net["lots"] and network.errors(net) == []
    no_overlap(net)


def test_a_curve_cuts_the_depth_and_a_very_tight_curve_drops_lots_and_says_so():
    net = make(bend(30), left="none", right="townhouse")  # the kerb of the inner side has a radius of 22.8 m: the lots there are wedges, 11 to 15 m deep on average (area over frontage)
    inner = [l for l in net["lots"] if l["side"] == "R" and 80 < l["s0"] < 127]
    assert inner and all(geom.area(l["polygon"]) / l["frontage"] < 16 for l in inner)
    assert any(r["kind"] == "lot_cut" and r["cut"] == ["depth"] for r in net["report"])
    assert not [l for l in make(bend(30), left="none", right="suburban")["lots"] if 80 < l["s0"] < 127]  # a wedge of 40 m depth has a mean depth under 20 m: dropped
    tight = make(bend(12, 60), left="none", right="suburban")  # the kerb of the inner side has a radius of 4.8 m
    drops = [r for r in tight["report"] if r["kind"] == "lot_dropped"]
    assert drops and all(r["lot"] not in {l["id"] for l in tight["lots"]} for r in drops)
    assert all(l["depth"] >= 20 for l in tight["lots"]) and network.errors(tight) == []
    no_overlap(tight)


# --- frontage, hash ids, same lots ---------------------------------------------------------------------------
# Cannot see: that the hash spreads the frontages evenly (only that they differ and stay in range).
@pytest.mark.parametrize("name", ["straight", "s_curve", "arc30"])
def test_frontage_is_in_the_preset_range_except_for_a_lot_cut_at_the_end(name):
    net = make(CASES[name], left="townhouse", right="shops")
    seen = {"L": [], "R": []}
    for l in net["lots"]:
        f = length([tuple(q) for q in l["front"]])  # the front edge, measured here
        lo, hi = lots.load(l["preset"])["frontage"]
        assert abs(f - l["frontage"]) < 1e-9 and (lo - 1e-9 <= f <= hi + 1e-9 or l["cut"] == ["end"] and f < lo), l["id"]
        last = abs(l["s1"] - (length([tuple(p) for p in net["streets"][0]["points"]]) - lots.load(l["preset"])["corner_trim"])) < 1e-9
        assert last == ("end" in l["cut"]) and last == any(r["kind"] == "lot_cut" and r["lot"] == l["id"] for r in net["report"]), l["id"]
        if not last:
            seen[l["side"]].append(f)
    assert all(len({round(f, 3) for f in v}) > 8 for v in seen.values())  # the frontages differ
    assert 6 <= min(seen["L"]) and max(seen["R"]) <= 8 and max(seen["L"]) > 8 > min(seen["R"]) + 1  # townhouse 6 to 9 m on the left, shops 5 to 8 m on the right


def test_same_input_same_lots_and_a_longer_street_keeps_its_earlier_lots():
    a, b = make(S_CURVE[:31], left="townhouse"), make(S_CURVE, left="townhouse")
    assert json.dumps(a, sort_keys=True) == json.dumps(make(S_CURVE[:31], left="townhouse"), sort_keys=True)
    old = [l for l in a["lots"] if l["s1"] <= length([tuple(p) for p in S_CURVE[:30]])]  # not in the last segment: its end vertex has no bend
    assert len(old) > 40
    new = {l["id"]: l for l in b["lots"]}
    assert all(new[l["id"]] == l for l in old) and len(b["lots"]) > len(a["lots"])
    assert len({l["seed"] for l in b["lots"]}) == len(b["lots"]) and all(l["id"].startswith("main:") for l in a["lots"])


def test_a_street_drawn_the_other_way_gets_the_same_lots_on_the_same_sides():
    a, b = make(S_CURVE, left="townhouse", right="shops"), make(S_CURVE[::-1], left="shops", right="townhouse")
    key = lambda n: sorted((l["preset"], [round(c, 6) for p in l["polygon"] for c in p]) for l in n["lots"])
    assert key(a) == key(b) and len(a["lots"]) > 100  # ids follow the stored direction; the polygons are the same
    assert all(l["side"] == "L" for l in a["lots"] if l["preset"] == "townhouse")


# --- sharp polyline corners ---------------------------------------------------------------------------------------
# Cannot see: lots of a street with many corners close together (legs of 100 m only); the look of the lots (the pictures do).
def corner(tpl, preset, deg, side):
    """Two legs of 100 m with one turn (toward +z when deg > 0), the preset on one side only (L is the outer side of a positive turn)."""
    a = math.radians(deg)
    return single.street({"name": "m", "points": [[0, 0], [100, 0], [100 + 100 * math.cos(a), 100 * math.sin(a)]], "template": tpl, "left": "none", "right": "none",
                          "left" if side == "L" else "right": preset})


def test_every_template_and_preset_lays_lots_around_a_sharp_corner_on_both_sides():
    # 240 combinations: 24 of them (for example highway with shops at 60 degrees) looped for ever when the kerb jumped at the corner by more than the maximum frontage.
    for tpl, preset, deg, side in itertools.product(templates.names(), lots.names(), (30, 45, 60, 90, 120), "LR"):
        t = time.perf_counter()
        net = corner(tpl, preset, deg, side)
        assert time.perf_counter() - t < 1 and net["lots"] and network.errors(net) == [], (tpl, preset, deg, side)
        lo, hi = lots.load(preset)["frontage"]
        assert all(lo - 1e-9 <= l["frontage"] <= hi + 1e-9 and abs(length(l["front"]) - l["frontage"]) < 1e-9 for l in net["lots"]), (tpl, preset, deg, side)  # a corner piece is merged or dropped
        if deg in (60, 120):
            no_overlap(net, 5)


def test_a_layout_that_cannot_end_says_so():
    st = {"id": "x", "points": [[0, 0], [100, 0]], "template": "alley", "trim_a": 0, "trim_b": 0}
    net = {"streets": [st], "nodes": [], "report": []}
    with pytest.raises(RuntimeError, match="does not end"):  # a negative gap moves the layout back
        lots.lay(net, "x", "L", {"frontage": [5, 8], "depth": 10, "gap": -8, "corner_trim": 0})


# Cannot see: corners of other angles (the sweep above covers them for overlaps and frontage); how the corner lots look (the pictures do).
def test_no_lot_wraps_a_sharp_corner_and_corner_lots_keep_a_normal_area():
    pts, h = [[0.0, 0.0]], 0.0
    for _ in range(4):  # three turns of 60 degrees, 40 m legs
        pts.append([pts[-1][0] + 40 * math.cos(h), pts[-1][1] + 40 * math.sin(h)])
        h += math.pi / 3
    for tpl in ("boulevard_bus_bike", "highway", "arterial_median"):
        net = single.street({"name": "m", "points": pts, "template": tpl, "left": "townhouse", "right": "shops"})
        assert network.errors(net) == [] and any("corner" in l["cut"] for l in net["lots"])
        for side in "LR":
            mine = [l for l in net["lots"] if l["side"] == side]
            med = sorted(geom.area(l["polygon"]) for l in mine)[len(mine) // 2]
            assert all(0.4 * med < geom.area(l["polygon"]) < 2 * med for l in mine), (tpl, side, sorted(round(geom.area(l["polygon"])) for l in mine))
        for l in net["lots"]:  # the front bends by less than 25 degrees at every vertex inside it
            f = [tuple(q) for q in l["front"]]
            assert all(math.acos(max(-1, min(1, sum(c * d for c, d in zip(geom.unit(a, b), geom.unit(b, c)))))) < math.radians(25) + 1e-9 for a, b, c in zip(f, f[1:], f[2:])), l["id"]


# Cannot see: a piece that is too narrow because of a corner (the corner tests cover those); depth cuts (a straight street has none).
def test_a_piece_under_the_minimum_joins_the_lot_before_it_or_is_dropped_and_nothing_is_lost():
    seen = set()
    for preset in lots.names():
        (lo, hi), ct = lots.load(preset)["frontage"], lots.load(preset)["corner_trim"]
        for n in range(40):
            L = 40 + 2.3 * n
            net = single.street({"name": "m", "points": [[0, 0], [L, 0]], "template": "alley", "left": preset, "right": preset})
            for side in "LR":
                mine = [(l["s0"], l["s1"], l["id"]) for l in net["lots"] if l["side"] == side] + [(r["s0"], r["s1"], r["lot"]) for r in net["report"] if r["kind"] == "lot_dropped" and r["side"] == side]
                mine.sort()
                assert abs(mine[0][0] - ct) < 1e-9 and abs(mine[-1][1] - (L - ct)) < 1e-9 and all(abs(a[1] - b[0]) < 1e-9 for a, b in zip(mine, mine[1:])), (preset, L, side, mine)
            for l in net["lots"]:
                assert lo - 1e-9 <= l["frontage"] <= hi + 1e-9, (preset, L, l["id"])
                seen |= {c for c in l["cut"] if c == "merged"}
                assert ("merged" in l["cut"]) == any(r["kind"] == "lot_cut" and r["lot"] == l["id"] and "merged" in r["cut"] for r in net["report"])
            seen |= {r["why"] for r in net["report"] if r["kind"] == "lot_dropped"}
    assert seen == {"merged", "frontage under the minimum"}


# --- side streets ---------------------------------------------------------------------------------------------
# Cannot see: a stub that the build cuts away from the network in a way that keeps the count (the count and the places are checked).
def test_side_streets_are_off_by_default_and_on_they_come_at_the_spacing_and_no_lot_crosses_them():
    off = make(S_CURVE)
    assert [s["id"] for s in off["streets"]] == ["main"] and len(off["nodes"]) == 2
    net = make(S_CURVE, side_streets=True, side_every=100, side_length=30)
    stubs = [s for s in net["streets"] if s["provenance"].get("role") == "side_street"]
    assert len(stubs) == 8 and all(not s["locked"] and s["template"] == "alley" for s in stubs)
    nodes, centre, at = network.node_map(net), [tuple(p) for p in S_CURVE], []
    for s in stubs:
        joint = min(({"x": s["points"][i][0], "z": s["points"][i][1]} for i in (0, -1)), key=lambda n: nearest(centre, (n["x"], n["z"]))[0])
        _, j, _, p = nearest(centre, (joint["x"], joint["z"]))
        at.append(length(centre[:j + 1]) + dist(centre[j], p))
        assert abs(length([tuple(x) for x in s["points"]]) - 30 - 7.2) < 1e-6  # 30 m beyond the street edge
    assert all(abs(a - 100 * (1 + i // 2)) < 1e-3 for i, a in enumerate(sorted(at))) and (length(centre) - 25) // 100 == 4  # two stubs, one on each side, at 100, 200, 300 and 400 m (the street is 436.9 m long: a stub needs 25 m to the end)
    assert net["lots"] and network.errors(net) == []
    no_overlap(net)


def test_lots_stop_corner_trim_before_a_junction_mouth_and_a_street_end():
    net = make(S_CURVE, side_streets=True, side_every=100, side_length=30)
    ct, first = lots.load("urban")["corner_trim"], []
    for s in [s for s in net["streets"] if s["locked"]]:
        mine = [l for l in net["lots"] if l["street"] == s["id"]]
        assert all(s["trim_a"] + ct - 1e-9 <= l["s0"] and l["s1"] <= length([tuple(p) for p in s["points"]]) - s["trim_b"] - ct + 1e-9 for l in mine)
        P, w = [tuple(p) for p in s["points"]], max(templates.half_widths(s["template"]))
        turn = [abs(math.atan2(*reversed(unit(P[j], P[j + 1]))) - math.atan2(*reversed(unit(P[j - 1], P[j])))) for j in range(1, len(P) - 1)]
        slack = max([w * math.tan(min(t, 2 * math.pi - t) / 2) for t in turn] + [0.0])  # how much shorter the kerb is at a vertex on the inner side
        first += [min(l["s0"] for l in mine if l["side"] == side) - s["trim_a"] - ct - slack for side in "LR"]
    assert max(first) < 1e-6  # the first lot of a side starts at the trim, or at the next kerb vertex where the kerb there is shorter


# --- validator, presets, picture, command line ------------------------------------------------------------------------
# Cannot see: a lot overlap that the validator's own test (lots.overlap) misses; the same test is checked by sampling above.
def test_the_validator_sees_broken_lots_and_presets():
    net = make(CASES["s_curve"])
    assert network.errors(net) == []
    for edit, word in ((lambda n: n["lots"][0].__setitem__("front", [[p[0], p[1] + 0.5] for p in n["lots"][0]["front"]]), "template edge"),
                       (lambda n: n["lots"][1].__setitem__("polygon", n["lots"][0]["polygon"]), "overlap"),
                       (lambda n: n["lots"][0].__setitem__("id", "main:R:99"), "<street id>"),
                       (lambda n: n["lots"][0].__setitem__("polygon", [[0, 0], [10, 10], [10, 0], [0, 10]]), "cross itself"),
                       (lambda n: n["lots"][0].__setitem__("seed", "x"), "seed"),
                       (lambda n: n["lots"][0].__setitem__("street", "nope"), "existing street"),
                       (lambda n: n["lots"][0].__setitem__("polygon", [[0, 0], [30, 0], [30, 30], [0, 30]]), "overlaps a street")):
        bad = json.loads(json.dumps(net))
        edit(bad)
        assert any(word in e for e in network.errors(bad)), word
    j = make(S_CURVE, side_streets=True, side_every=100)  # the junction polygons are obstacles for a lot (the lots never reach them here, so only the list is checked)
    polys = [[tuple(q) for q in n["polygon"]] for n in j["nodes"] if n["polygon"]]
    assert polys and all(p in [o for _, o, _ in lots.obstacles(j)] for p in polys)
    sq = lambda x, z, w: [(x, z), (x + w, z), (x + w, z + w), (x, z + w)]  # touching along an edge or a corner is no overlap; half a metre of overlap is
    assert not geom.overlap(sq(0, 0, 10), sq(10, 0, 10)) and not geom.overlap(sq(0, 0, 10), sq(10, 10, 10)) and geom.overlap(sq(0, 0, 10), sq(9.5, 0, 10)) and geom.overlap(sq(0, 0, 10), sq(2, 2, 3))
    assert sorted(lots.names()) == ["shops", "suburban", "townhouse", "urban"] and not any(lots.preset_errors(n) for n in lots.names())
    assert lots.preset_errors({"frontage": [9, 6], "depth": 20, "corner_trim": 0}) and lots.preset_errors("nope")
    assert [lots.load(n)["frontage"] for n in ("townhouse", "urban", "suburban", "shops")] == [[6, 9], [12, 25], [18, 30], [5, 8]]


def test_the_picture_draws_the_lots_and_the_command_line_makes_them(tmp_path):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"name": "main", "points": S_CURVE, "template": "local_residential", "left": "none", "options": {"side_streets": True}}))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    r = subprocess.run([sys.executable, "-m", "polyfactory.citygen.streets", "street", str(f), "-o", str(tmp_path / "n.json"), "--png", str(tmp_path / "n.png")], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "lots" in r.stdout, r.stderr + r.stdout
    net = json.loads((tmp_path / "n.json").read_text())
    assert {l["side"] for l in net["lots"]} == {"R"}  # the left side is none
    img, px = render.render(net)
    for l in net["lots"]:
        ss = samples(l["polygon"], 5)
        x, z = px(ss[len(ss) // 2])
        assert img.getpixel((round(x), round(z))) == render.LOT, l["id"]


# --- networks: a lot depends on the streets only (plan 0.7) ---------------------------------------------------------
# Cannot see: networks of other kinds than these two (the sweep over four larger networks is in n3/REPORT.md); how a cut corner looks (the pictures do).
def laid(net, order, preset="urban"):
    net = json.loads(json.dumps(net))
    ids = sorted(s["id"] for s in net["streets"])
    random.Random(order).shuffle(ids)
    for i in ids:
        for side in "LR":
            lots.lay(net, i, side, preset)
    lots.settle(net)
    return net


def test_a_lot_depends_on_the_streets_only_and_not_on_the_order_the_lots_are_laid():
    nets = [area.generate({"outline": [[0, 0], [300, 0], [300, 240], [0, 240]], "streets": [], "options": {"pattern": "natural", "cells": True, "block": 100, "seed": 3}}), build.build(fixtures.grid_curved())]
    for net in nets:
        ref = laid(net, 0)
        assert len(ref["lots"]) > 60 and network.errors(ref) == []
        assert all(any(r["kind"] == "lot_cut" and r["lot"] == l["id"] and r.get("by") == "settle" for r in ref["report"]) for l in ref["lots"] if "street" in l["cut"]) and any("street" in l["cut"] for l in ref["lots"])
        again = json.loads(json.dumps(ref))
        lots.settle(again)  # settle is safe to call again
        assert again["lots"] == ref["lots"] and again["report"] == ref["report"]
        no_overlap(ref, 4)
        assert all(json.dumps(laid(net, i)["lots"], sort_keys=True) == json.dumps(ref["lots"], sort_keys=True) for i in (1, 2, 3))
        assert json.dumps(laid(net, 1)["report"]) == json.dumps(ref["report"])
    lots.lay(ref, ref["streets"][0]["id"], "L", "shops")  # laid again: the lots of that side are replaced
    assert {l["preset"] for l in ref["lots"] if l["street"] == ref["streets"][0]["id"] and l["side"] == "L"} <= {"shops"}


def test_lots_that_face_each_other_across_a_block_each_get_half_of_it():
    net = build.build([fixtures.st("a", [(0, 0), (200, 0)], "alley"), fixtures.st("b", [(0, 46), (200, 46)], "alley")])  # 40 m between the template edges
    net = laid(net, 0)
    depth = {s: {l["depth"] for l in net["lots"] if l["street"] == s} for s in ("a", "b")}
    facing = [l for l in net["lots"] if (l["street"], l["side"]) in (("a", "R"), ("b", "L"))]
    outer = [l for l in net["lots"] if (l["street"], l["side"]) in (("a", "L"), ("b", "R"))]
    assert facing and all(abs(l["depth"] - 20) < 1e-6 for l in facing) and all(abs(l["depth"] - 30) < 1e-6 for l in outer) and network.errors(net) == []


# Cannot see: a side that loses its last lot in settle (the code is the same line as in lay but no case reaches it).
def test_a_side_without_any_lot_says_why():
    short = make([[0, 0], [15, 0]], "alley")  # 15 m with 4 m corner_trim at each end: 7 m left, the minimum frontage is 12 m
    assert short["lots"] == [] and sorted((r["side"], r["kind"]) for r in short["report"] if r["kind"] != "lot_dropped") == [("L", "lot_none"), ("R", "lot_none")]
    assert all("no room" in r["why"] for r in short["report"] if r["kind"] == "lot_none")
    net = laid(build.build([fixtures.st("a", [(0, 0), (100, 0)], "alley"), fixtures.st("b", [(0, 10), (100, 10)], "alley")]), 0)  # 4 m between the template edges: no depth of 15 m
    none = [r for r in net["report"] if r["kind"] == "lot_none"]
    assert sorted((r["street"], r["side"]) for r in none) == [("a", "R"), ("b", "L")] and all("dropped" in r["why"] for r in none)
    assert {(l["street"], l["side"]) for l in net["lots"]} == {("a", "L"), ("b", "R")}
