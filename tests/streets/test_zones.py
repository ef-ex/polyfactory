"""Checks for N6 (zones, seam join, grid axis from a road, irregular grids, analyse): pytest tests/streets/test_zones.py -q.
Each check has been seen red under a mutation (list in n6/REPORT.md). Every check says in its comment what it cannot see.
"""
import json
import math
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import example, given, settings, strategies as st

from polyfactory.citygen.streets import analyse, area, build, network
from polyfactory.citygen.streets.geom import inside, nearest
from tests.streets.fixtures import FIXTURES, st as street
from tests.streets.test_area import contract_errors

OSM = Path("F:/projects/polyfactory/polyfactory/resources/citygen/vienna_osm/osm")  # the study's extracts (git-ignored library)
seeds = st.integers(0, 10 ** 6)


def rot(p, c, a):
    return [c[0] + p[0] * math.cos(a) - p[1] * math.sin(a), c[1] + p[0] * math.sin(a) + p[1] * math.cos(a)]


def make_zones(seed):
    """A rotated rectangle split in two zones of equal priority (they share the split line), and sometimes a third zone of higher
    priority across the split line. Random grid angles, skews, jitters and blocks; outline and seam streets on or off."""
    rnd = random.Random(seed)
    w, h, f = rnd.uniform(400, 900), rnd.uniform(300, 700), rnd.uniform(0.35, 0.65)
    c, a = (rnd.uniform(-500, 500), rnd.uniform(-500, 500)), rnd.uniform(0, math.pi)
    R = lambda pts: [rot(p, c, a) for p in pts]
    opt = lambda: {"angle": rnd.uniform(0, 180), "skew": rnd.choice([0, rnd.uniform(-20, 20)]), "block_jitter": rnd.choice([0, 0.3]),
                   "block": [rnd.uniform(60, 130), rnd.uniform(60, 130)], "outline_street": rnd.random() < 0.5, "seam_street": rnd.random() < 0.5}
    zones = [{"id": "west", "outline": R([(0, 0), (f * w, 0), (f * w, h), (0, h)]), "pattern": "grid", "options": opt()},
             {"id": "east", "outline": R([(f * w, 0), (w, 0), (w, h), (f * w, h)]), "pattern": "grid", "options": opt()}]
    if rnd.random() < 0.5:
        x0, z0 = f * w - rnd.uniform(80, 200), rnd.uniform(0, h / 2)
        zones.append({"id": "mid", "priority": 1, "pattern": "grid", "options": opt(),
                      "outline": R([(x0, z0), (x0 + rnd.uniform(160, 400), z0), (x0 + rnd.uniform(160, 400), z0 + rnd.uniform(120, 300)), (x0, z0 + 150)])})
    return {"zones": zones, "streets": []}


def samples(pts, step=5.0):
    """Points along a polyline, every step m and at every vertex."""
    out = []
    for p, q in zip(pts, pts[1:]):
        n = max(1, math.ceil(math.dist(p, q) / step))
        out += [(p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n) for i in range(n)]
    return out + [tuple(pts[-1])]


# Zones, against the documented semantics (area.py module text), on random split rectangles with an optional higher middle zone:
# (0) before the seam join (a spy), every candidate piece lies in its own zone and outside every zone of higher priority (to 1e-6 m);
# (1) in the network, a generated street of a zone stays within its polygon, and out of a zone of higher priority, except for the seam join
# (up to seam_join) and the build's snap (3 m); (2) no two outline streets lie within 0.05 m of each other for 10 m or more (a shared seam is made once); (3) the same area with the zone list reversed gives the same network, and a second call too.
# Cannot see: how a seam looks; zones that do not touch; radial and natural zones (their patterns have their own checks).
@settings(max_examples=12, deadline=None)
@example(34839)  # two parallel pieces between two nodes: the node merge made one of them a zero-length loop, and the junction solver divided by 0
@example(105)  # two L candidates joined the same two nodes: two streets on top of each other, which the validator now sees (N6d audit B-1)
@example(19)  # a seam continue ran back over a piece of its own street (the same class as the older stacked pair in Josefstadt)
@example(3356)  # two zone borders cross at 2.6 degrees: their outline streets lie within 0.5 m for 12 m, but they are two borders, not a seam made twice
@given(seeds)
def test_zones_follow_their_semantics(seed):
    a, seen = make_zones(seed), []
    real = area._seam_join
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(area, "_seam_join", lambda streets, Z, *x: (seen.append(([[tuple(p) for p in s["points"]] for s in streets], [s["provenance"]["zone"] for s in streets], Z)), real(streets, Z, *x)))
        net = area.generate(a)
    finally:
        mp.undo()
    (lines, zs, Z0), = seen
    rank = [z["id"] for z in Z0]  # highest priority first
    for pts, zid in zip(lines, zs):  # before the seam join, the cut is exact: inside its own zone, outside every higher one
        own = Z0[rank.index(zid)]["poly"]
        for p in samples(pts, 2.0):
            assert inside(own, p) or nearest(own + own[:1], p)[0] < 1e-6, (zid, p)
            for w in Z0[:rank.index(zid)]:
                assert not inside(w["poly"], p) or nearest(w["ring"], p)[0] < 1e-6, (zid, w["id"], p)
    assert network.errors(net) == []
    Z = {z["id"]: z for z in net["options"]["area"]["zones"]}
    pr = {z["id"]: z.get("priority", 0) for z in a["zones"]}
    for s in net["streets"]:
        zid = s["provenance"].get("zone")
        if s["provenance"]["mode"] != "gen":
            continue
        tol = Z[zid]["options"]["seam_join"] + 3.0
        for p in samples(s["points"]):
            poly = Z[zid]["outline"]
            assert inside(poly, p) or nearest(poly + poly[:1], p)[0] <= tol, (s["id"], p)
            for k, z in Z.items():
                if pr[k] > pr[zid] and inside(z["outline"], p):
                    assert nearest(z["outline"] + z["outline"][:1], p)[0] <= tol, (s["id"], p, k)
    rings = [s for s in net["streets"] if s["provenance"]["mode"] == "outline"]
    for s in rings:
        for t in rings:
            if s is not t:
                pts = samples(s["points"], 2.0)
                assert sum(nearest(t["points"], p)[0] < 0.05 for p in pts) * 2.0 < 10, (s["id"], t["id"])  # 0.05 m: a seam made twice lies at 0 m; 0.5 m also caught borders that cross at 2.6 degrees (seed 3356)
    again = area.generate(dict(a, zones=a["zones"][::-1]))
    assert json.dumps(again, sort_keys=True) == json.dumps(net, sort_keys=True)


# The same with seam streets on in both zones of equal priority: the shared split line is one street along its whole length, of the zone
# with the smaller id ("east"). Cannot see: other borders (the random check above covers the overlap rule).
def test_a_shared_seam_is_one_street():
    a = make_zones(7)
    a["zones"] = a["zones"][:2]
    for z in a["zones"]:
        z["options"].update(seam_street=True, outline_street=False)
    net = area.generate(a)
    rings = [s for s in net["streets"] if s["provenance"]["mode"] == "outline"]
    assert {s["provenance"]["zone"] for s in rings} == {"east"}
    west, east = (a["zones"][i]["outline"] for i in (0, 1))
    split = [west[1], west[2]]
    assert all(min(nearest(s["points"], p)[0] for s in rings) < 1.0 for p in samples(split, 10.0)[1:-1])


# Seam join: after the join step (a spy on area._seam_join, run on random zones), every generated end on a seam either touches a street of
# another zone, is reported as seam_open or is a kept seam dead end (N8); each join moved its end at most seam_join. Cannot see: whether the build keeps the join (the
# build may snap the end again), and joins that look poor (a jog that makes a thin block).
@settings(max_examples=12, deadline=None)
@given(seeds)
@example(50215)  # an offset point 1e6 m away filled memory in build._overlaps (B-1 of the streets v2 audit, a stored Hypothesis example)
def test_seam_ends_join_or_are_reported(seed):
    seen = []
    real = area._seam_join

    def spy(streets, Z, fixed, seams, report, keeps=None):
        before = {s["name"]: [list(p) for p in s["points"]] for s in streets}
        real(streets, Z, fixed, seams, report, keeps)
        seen.append((streets, Z, fixed, seams, report, before, keeps))

    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(area, "_seam_join", spy)
        area.generate(make_zones(seed))
    finally:
        mp.undo()
    for streets, Z, fixed, seams, report, before, keeps in seen:
        zone = lambda s: s["provenance"].get("zone", "")
        D = {z["id"]: z["o"]["seam_join"] for z in Z}
        open_ = {(r["street"], r["end"]) for r in report if r["kind"] == "seam_open"}
        for s in streets:
            for e in (0, -1):
                p0 = tuple(before[s["name"]][e])
                if not any(nearest(q, p0)[0] <= 1.0 for q in seams):
                    continue
                p = tuple(s["points"][e])
                others = [t["points"] for t in streets if zone(t) != zone(s)] + [pts for _, pts in fixed]
                touch = min((nearest(q, p)[0] for q in others), default=math.inf) <= 1e-6
                assert touch or (s["name"], e) in open_ or any(math.dist(p, k[0]) < 1e-6 for k in keeps), (s["name"], e, p)  # N8: or a kept seam dead end
                assert math.dist(p, p0) <= D[zone(s)] + 1e-6


# Axis from a road: a straight drawn road at a random bearing through a zone; angle "road:r" and origin "road". The grid axis is within 1
# degree of the road bearing, one candidate line of family a lies on the road (all its points within 1e-6 m of the road line), and family b
# turns by 90 + skew. Cannot see: a curved road (the follow check covers it), the nearest-road choice when no name is given.
@settings(max_examples=25, deadline=None)
@given(seeds)
def test_grid_axis_and_phase_from_a_road(seed):
    rnd = random.Random(seed)
    poly = [[0, 0], [rnd.uniform(300, 700), 0], [rnd.uniform(300, 700), rnd.uniform(300, 600)], [0, rnd.uniform(300, 600)]]
    b, c = rnd.uniform(0, math.pi), (rnd.uniform(100, 250), rnd.uniform(100, 250))
    road = [[c[0] - 900 * math.cos(b), c[1] - 900 * math.sin(b)], [c[0] + 900 * math.cos(b), c[1] + 900 * math.sin(b)]]
    sk = rnd.uniform(-20, 20)
    o = area._options(area.canonical_outline(poly), {"angle": "road:r", "origin": "road", "skew": sk, "block": [rnd.uniform(60, 120), 80]},
                      [(("r", None, None), [tuple(p) for p in road])])
    diff = abs((o["angle"] - math.degrees(b) + 90) % 180 - 90)
    assert diff < 1.0
    line = lambda p: abs((p[0] - c[0]) * math.sin(b) - (p[1] - c[1]) * math.cos(b))
    cands = area.grid(area.canonical_outline(poly), o)
    assert any(all(line(p) < 1e-6 for p in x["points"]) for x in cands if x["name"].startswith("g:grid:a:"))
    for x in cands:
        p, q = x["points"][0], x["points"][-1]
        d = math.degrees(math.atan2(q[1] - p[1], q[0] - p[0]))
        want = o["angle"] + (90 + sk if x["name"].startswith("g:grid:b:") else 0)
        assert abs((d - want + 90) % 180 - 90) < 1e-6


# block_jitter: line k of a family lies within plus or minus half of block_jitter times its spacing of k times the spacing, the lines are not
# all on the plain grid, and the same seed gives the same lines. Cannot see: the spread of the jitter (only its bound).
def test_block_jitter_is_bounded_and_seeded():
    poly = area.canonical_outline([[0, 0], [800, 0], [800, 600], [0, 600]])
    o = area._options(poly, {"angle": 0, "origin": [0, 0], "block": [100, 80], "block_jitter": 0.4})
    off = [(x["name"], x["points"][0][1]) for x in area.grid(poly, o) if x["name"].startswith("g:grid:a:")]
    assert off and all(abs(z - int(n.split(":")[3]) * 100) <= 20 + 1e-9 for n, z in off)
    assert any(abs(z - int(n.split(":")[3]) * 100) > 1 for n, z in off)
    assert area.grid(poly, o) == area.grid(poly, dict(o))


# follow: a grid along a circular road (radius 300 m, a polyline). Family a line k lies |k| blocks from the road, on its left (outside) for
# k > 0 (checked at segment middles near the middle of the road), and each family b line turns at most follow_turn degrees from its neighbour (the road turns 15 degrees per block, so
# the clamp acts). Cannot see: roads that fold within an offset (offset() removes the fold).
def test_follow_grid_turns_slowly_along_a_curved_road():
    road = [(300 * math.cos(t), 300 * math.sin(t)) for t in (math.radians(d) for d in range(200, 341, 10))]
    poly = area.canonical_outline([[-250, -420], [250, -420], [250, -150], [-250, -150]])
    o = area._options(poly, {"follow": True, "block": [70, 80], "follow_turn": 10}, [(("r", None, None), road)])
    cands, checked = area.grid(poly, o), 0
    for x in cands:
        if x["name"].startswith("g:grid:a:"):
            k = int(x["name"].split(":")[3])
            half = [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for p, q in zip(x["points"], x["points"][1:])]  # a segment middle lies square to its road segment
            mid = [nearest(road, p)[0] for p in half if -0.3 < math.atan2(p[1], p[0]) + math.pi / 2 < 0.3]
            checked += len(mid)
            assert all(abs(v - 70 * abs(k)) < 1e-6 for v in mid), (x["name"], mid)
            assert all((math.hypot(*p) > 300) == (k > 0) for p in x["points"]) or k == 0
    assert checked >= 6
    b = sorted((int(x["name"].split(":")[3]), x["points"]) for x in cands if x["name"].startswith("g:grid:b:"))
    ang = {j: math.degrees(math.atan2(p[-1][1] - p[0][1], p[-1][0] - p[0][0])) % 180 for j, p in b}
    turns = [abs((ang[j + 1] - ang[j] + 90) % 180 - 90) for j in ang if j + 1 in ang]
    assert turns and max(turns) <= 10 + 1e-6 and max(turns) > 5


# The slanted seam rule: a side street meets a main road at 20 to 35 degrees; the junction solve gives a valid junction polygon for every
# pair of templates tried, and with min_cross_angle 20 (the default) a generated grid line that meets a drawn road at 25 degrees ends on it
# as a junction (no acute_join). Cannot see: angles under 20 degrees (those are cut and reported) and other template pairs.
def test_slanted_junctions_stay_valid():
    for main, side in (("collector", "local_residential"), ("arterial_median", "collector"), ("local_residential", "local_residential")):
        for deg in (20, 22, 25, 28, 30, 35):
            t = math.radians(deg)
            net = build.build([street("main", [(-150, 0), (150, 0)], main), dict(street("side", [(0, 0), (120 * math.cos(t), 120 * math.sin(t))], side), locked=False)])
            x = [n for n in net["nodes"] if n["id"].startswith("x")]
            assert x and all(n.get("polygon_valid") for n in x), (main, side, deg)
    rect = [[0, 0], [600, 0], [600, 400], [0, 400]]
    a = {"outline": rect, "streets": [street("d", [(50, 60), (550, 60 + 500 * math.tan(math.radians(25)))])], "options": {"angle": 0, "block": [100, 100]}}
    net = area.generate(a)
    assert not [r for r in net["report"] if r["kind"] in ("acute_join", "junction_invalid")]
    on_d = {n for s in net["streets"] if s["provenance"].get("source") == "d" for n in (s["node_a"], s["node_b"])}
    assert sum(s["provenance"]["mode"] == "gen" and bool({s["node_a"], s["node_b"]} & on_d) for s in net["streets"]) >= 3


# analyse against the study: the numbers of the 8 OSM extracts equal those of the study's lib.py (shapely), kept unrounded in
# cases/osm_metrics.json (made by n6/oracle.py), to 1e-9 relative; a hand case of a ring street inside a block (a hole, as shapely's
# polygonize: 40000 - 2500 m2), which the extracts do not test. The command line prints the same phi. Cannot see: net_ways (the network to
# ways step; it only renames points and flips z) and windows other than the 8. Skipped when the study's extracts are missing.
@pytest.mark.skipif(not OSM.exists(), reason="the study's OSM extracts are missing")
def test_analyse_equals_the_study(tmp_path):
    want = json.loads((Path(__file__).parent / "cases/osm_metrics.json").read_text())
    for name, o in want.items():
        lat, lon, size = o["window"]
        m = analyse.metrics(analyse.osm_ways(OSM / (name + ".json"), lat, lon), size / 2)
        assert {k: m[k] for k in analyse.KEYS} == pytest.approx({k: o[k] for k in analyse.KEYS}, rel=1e-9, abs=1e-12), name
    sq = lambda r, k: {"keys": [k + str(i % 4) for i in range(5)], "pts": [(r * x, r * y) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))]}
    m = analyse.metrics([sq(100, "o"), sq(25, "i")], 150)  # a block with a ring street inside it: the inner square is a hole of the outer block
    assert m["blocks"] == 2 and m["block_median_area"] == pytest.approx(20000) and m["block_mean_size"] == pytest.approx((37500 ** 0.5 + 50) / 2)
    net = tmp_path / "n.json"
    network.save(build.build(FIXTURES["grid4x4"]()), net)
    out = subprocess.run([sys.executable, "-m", "polyfactory.citygen.streets", "analyse", str(net), "--osm", str(OSM / "ottakring.json")],
                         capture_output=True, text=True, check=True, env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))).stdout
    assert [r for r in out.splitlines() if r.startswith("phi ")][0].split()[2] == "%.3f" % want["ottakring"]["phi"]


# Continue join: two grid zones side by side, the west grid at 0 degrees with blocks of 80 m, the east grid turned by 5 to 20 degrees with blocks
# of 70 or 80 m, seam street off. At least half of the seam joins continue into an end of the other zone, and every street that continues turns by at most CONTINUE
# (plus 2 degrees for the curve's sampling) from one segment to the next around its new bend. The network is valid. Cannot see: seams
# with a seam street; a smooth curve from a straight link that also turns under CONTINUE (seen green: the Ottakring crop in n6c/REPORT.md shows the curve); a half-block offset (turn 12, block 80 gives none).
@pytest.mark.parametrize("turn, block", [(5, 70), (12, 70), (20, 80)])
def test_seam_ends_continue_through_a_bend(turn, block):
    seen = []
    real = area._seam_join
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(area, "_seam_join", lambda streets, Z, fixed, seams, report, keeps=None: (real(streets, Z, fixed, seams, report, keeps), seen.append((streets, report))))
        net = area.generate({"zones": [
            {"id": "w", "outline": [[0, 0], [400, 0], [400, 500], [0, 500]], "pattern": "grid", "options": {"angle": 0, "block": [80, 80], "outline_street": False}},
            {"id": "e", "outline": [[400, 0], [800, 0], [800, 500], [400, 500]], "pattern": "grid", "options": {"angle": turn, "block": [block, block], "outline_street": False}}]})
    finally:
        mp.undo()
    streets, report = seen[0]
    joins = [r for r in report if r["kind"] == "seam_join"]
    cont = [r for r in joins if r["how"] == "continue"]
    assert len(cont) >= max(2, len(joins) / 2), [r["how"] for r in joins]
    by = {s["name"]: s["points"] for s in streets}
    for r in cont:
        P = by[r["street"]]
        h = [math.atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(P, P[1:]) if math.dist(a, b) > 1e-6]
        assert max(abs((y - x + math.pi) % (2 * math.pi) - math.pi) for x, y in zip(h, h[1:])) <= area.CONTINUE + math.radians(2), r
        end = P[0] if r["end"] == 0 else P[-1]  # the other street lost its cut stretch: one of its ends is where the bend ends
        assert min(math.dist(end, q) for q in (by[r["to"]][0], by[r["to"]][-1])) < 1e-6, r
    assert network.errors(net) == []


# Grid phase: zone "a" (a grid at 0 degrees, blocks of 80 m, origin 37 m off the seam's grid) wins the seam; zone "b" beside it has the same grid but no origin.
# b takes the origin that puts its lines onto the ends of a's streets at the seam (to 1e-6 m), so the streets go straight on and no seam join or open end is
# left, for both seam sides.
# Cannot see: zones turned against each other (the continue check above has them); a higher zone that is not next to the free one.
@pytest.mark.parametrize("east", [False, True])
def test_a_free_grid_lines_up_with_the_streets_of_the_zone_before_it(east):
    A, B = [[0, 0], [400, 0], [400, 500], [0, 500]], [[400, 0], [800, 0], [800, 500], [400, 500]]
    a, b = (B, A) if east else (A, B)
    net = area.generate({"zones": [
        {"id": "a", "outline": a, "pattern": "grid", "options": {"angle": 0, "block": [80, 80], "outline_street": False, "origin": [37, 37]}},
        {"id": "b", "outline": b, "pattern": "grid", "options": {"angle": 0, "block": [80, 80], "outline_street": False}}]})
    z = next(z for z in net["options"]["area"]["zones"] if z["id"] == "b")["options"]["origin"][1]
    assert abs((z - 37 + 40) % 80 - 40) < 1e-6, z  # the lines of b go on from the lines of a: their ends meet, so no seam join is needed
    assert not [r for r in net["report"] if r["kind"] in ("seam_join", "seam_open")], net["report"]



def l_corners(net, zo):
    """The nodes where only two generated grid streets meet and turn by more than area.L_TURN (arms 20 m out)."""
    at = {}
    for s in net["streets"]:
        at.setdefault(s["node_a"], []).append((s, s["points"]))
        at.setdefault(s["node_b"], []).append((s, s["points"][::-1]))
    out = []
    for k, arms in sorted(at.items()):
        if len(arms) == 2 and all(s["provenance"]["mode"] == "gen" and zo[s["provenance"]["zone"]]["pattern"] == "grid" for s, _ in arms):
            b = [analyse.bearing(P[0], analyse._along(P, 20)) for _, P in arms]
            if 180 - min(abs(b[0] - b[1]) % 360, 360 - abs(b[0] - b[1]) % 360) > math.degrees(area.L_TURN):
                out.append(k)
    return out


def dead_ends(net):
    """Own brute force: the ids of the generated streets that end in a dead end away from the open edge of the outline (a courtyard lane may)."""
    deg, pos = {}, {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}
    for s in net["streets"]:
        for n in (s["node_a"], s["node_b"]):
            deg.setdefault(n, []).append(s)
    return sorted(s["id"] for n, arms in deg.items() for s in arms[:1] if len(arms) == 1 and s["provenance"]["mode"] == "gen" and not s["provenance"].get("dead_end")
                  and not any(nearest(q, pos[n])[0] <= net["options"]["merge"] for q in net["options"]["area"]["open"]))


# Seam dead ends (N8, Hannes 2026-12-18): with seam_dead_ends (default true) a seam end that would bend by more than CONTINUE, and an L corner that has no
# straight street to the next street or one longer than half a block, keep a short dead end. On the Ottakring acceptance input (cases/zones_ottakring.json):
# (a) every generated dead end is a seam_dead_end entry of the report (an unreported one fails), and every entry is a dead end of that street, with a why;
# (b) with the option off there is no entry and no dead end; (c) on, there are at least 4 entries (measured 4 after B-1, 6 before), no more L corners than off and a lower 50 m turn (18.96 against 19.14 after B-1, 18.3 before), the
# network has no validator error (no stacked streets), and the L-fix streets still meet at 60 degrees or more. Cannot see: other inputs (the random zones
# above run with the option on and keep the zone contract); whether the dead end is the better look (the report of N8 shows it).
def test_seam_dead_ends_are_kept_and_reported():
    a = json.loads((Path(__file__).parent / "cases/zones_ottakring.json").read_text(encoding="utf-8"))
    nets = {}
    for on in (False, True):
        b = json.loads(json.dumps(a))
        for z in b["zones"]:
            z.setdefault("options", {})["seam_dead_ends"] = on
        nets[on] = area.generate(b)
    off, on = nets[False], nets[True]
    rep = [r for r in on["report"] if r["kind"] == "seam_dead_end"]
    assert not [r for r in off["report"] if r["kind"] == "seam_dead_end"] and dead_ends(off) == []
    assert len(rep) >= 4 and dead_ends(on) == sorted(r["street"] for r in rep) and all(r["why"] and r["length"] > 0 for r in rep), (len(rep), dead_ends(on))
    zo = {z["id"]: z["options"] for z in on["options"]["area"]["zones"]}
    assert len(l_corners(on, zo)) <= len(l_corners(off, zo))
    turn = lambda n: analyse.metrics(analyse.net_ways(n), 600)["turn"]
    assert turn(on) < turn(off) - 0.1, (turn(on), turn(off))  # B-1: a dead end only at a seam gave 18.96 against 19.14 (before B-1: 18.3)
    assert contract_errors(on) == [] and l_far_angles(on) == []


def dead_end_places(net):
    """Own brute force: for each generated dead end that is no courtyard lane and not on an open outline edge: (street id, distance to the nearest seam piece of the zones,
    the length from the dead end to the next junction through nodes of two streets, the larger block of its zone, the smaller block)."""
    a = net["options"]["area"]
    Z = [{"poly": area.canonical_outline(z["outline"])} for z in a["zones"]]
    for z in Z:
        z["ring"] = z["poly"] + z["poly"][:1]
    seams = [q for _, k, q in area._edges(Z) if k == "seam"]
    zo = {z["id"]: z["options"] for z in a["zones"]}
    at, pos = {}, {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}
    for s in net["streets"]:
        for n in (s["node_a"], s["node_b"]):
            at.setdefault(n, []).append(s)
    out = []
    for n, arms in sorted(at.items()):
        s = arms[0]
        if len(arms) != 1 or s["provenance"]["mode"] != "gen" or s["provenance"].get("dead_end") or any(nearest(q, pos[n])[0] <= net["options"]["merge"] for q in a["open"]):
            continue
        run, cur, k, seen = 0.0, s, n, set()
        while cur["id"] not in seen:
            seen.add(cur["id"])
            run += sum(math.dist(p, q) for p, q in zip(cur["points"], cur["points"][1:]))
            k = cur["node_b"] if cur["node_a"] == k else cur["node_a"]
            if len(at[k]) != 2:
                break
            cur = next(t for t in at[k] if t is not cur)
        b = zo[s["provenance"]["zone"]]["block"]
        out.append((s["id"], min((nearest(q, pos[n])[0] for q in seams), default=math.inf), run, max(b), min(b)))
    return out


# Where a generated dead end may be (audit B-1): a dead end comes only from a seam. It lies within 0.25 of the smaller block from a seam piece, and its street runs at most the larger block to the next junction.
# Measured before the fix on the seed 1 to 3 networks of Ottakring, Josefstadt and Graz (district) and Ottakring and Josefstadt (hand): 64 of the 145 dead ends were farther than 20 m from a seam or longer than a block
# (bad per input: 9, 18, 20, 6, 11); after the fix: 0 (the report of N8 has the table). This check runs the Ottakring acceptance input. Cannot see: other inputs (a script measured the three windows).
def test_seam_dead_ends_lie_at_a_seam_and_run_one_block_at_most():
    a = json.loads((Path(__file__).parent / "cases/zones_ottakring.json").read_text(encoding="utf-8"))
    net = area.generate(a)
    places = dead_end_places(net)
    assert len(places) >= 3, places  # the check sees dead ends
    assert [p for p in places if p[1] > 0.25 * p[4] + 1e-6 or p[2] > p[3] + 1e-6] == [], places


def mini_l(la, lb, tail=0.0):
    """A node n at the origin where a street of la m (east) and one of lb m (north) of zone a meet (an L corner); with tail > 0 the north street goes on through a node of two streets."""
    P = lambda i, a, b, pts: {"id": i, "node_a": a, "node_b": b, "points": pts, "template": "local_residential", "locked": False,
                              "provenance": {"mode": "gen", "pattern": "grid", "zone": "a"}}
    nodes = [{"id": "n", "x": 0.0, "z": 0.0}, {"id": "e", "x": la, "z": 0.0}, {"id": "u", "x": 0.0, "z": lb}]
    streets = [P("A", "n", "e", [[0.0, 0.0], [la, 0.0]]), P("B", "n", "u", [[0.0, 0.0], [0.0, lb]])]
    if tail:
        nodes.append({"id": "v", "x": 0.0, "z": lb + tail})
        streets.append(P("C", "u", "v", [[0.0, lb], [0.0, lb + tail]]))
    return {"nodes": nodes, "streets": streets}


# The rules of the L corner dead end (_l_corners, audit M-1), on two streets that make an L in zone a, block [100, 70] (a quarter of the smaller block is 17.5 m):
# (a) an L within 17.5 m of a seam keeps the longer arm as a dead end and the shorter one goes; (b) an L inside one zone (no seam, or one 60 m away) gives no dead end;
# (c) an L whose longer arm is 120 m (more than a block) gives none; (d) one whose arm goes on through a node of two streets to 140 m in all gives none (the run to the next junction counts, not the piece);
# (e) an L whose corner lies 8 m across the seam, outside zone a, gives none (audit S-3: the dead end stays on its own side).
# Cannot see: an L that has a straight street to the next street (the real inputs above run that).
@pytest.mark.parametrize("la, lb, tail, seam_x, goes, edge", [
    (50, 80, 0, 10.0, "A", 500.0),      # (a) at a seam: the shorter arm goes
    (80, 50, 0, 10.0, "B", 500.0),      # (a) the other way round
    (50, 80, 0, None, None, 500.0),     # (b) no seam
    (50, 80, 0, 60.0, None, 500.0),     # (b) a seam 60 m away
    (50, 120, 0, 10.0, None, 500.0),    # (c) the longer arm is over a block
    (50, 80, 60, 10.0, None, 500.0),    # (d) 80 m and on to 140 m
    (50, 80, 0, 8.0, "A", 8.0),         # (e) the corner lies 8 m inside zone a (its west border is the seam): it stays
    (50, 80, 0, -8.0, None, -8.0),      # (e) the corner lies 8 m outside zone a, across the seam: no dead end (audit S-3)
])
def test_l_corner_dead_end_rules(la, lb, tail, seam_x, goes, edge):
    zo = {"a": dict(area.DEFAULTS, block=[100.0, 70.0], seam_join=100.0, seam_dead_ends=True)}
    poly = [(-edge, -500.0), (500.0, -500.0), (500.0, 500.0), (-edge, 500.0)]  # zone a reaches edge m west of the corner (edge < 0: it starts east of it)
    seams = [] if seam_x is None else [[(-seam_x, -300.0), (-seam_x, 300.0)]]
    fix, dead = area._l_corners(mini_l(la, lb, tail), zo, {"a": (poly, [])}, seams)
    assert fix == []
    assert [d[2] for d in dead] == ([goes] if goes else []), dead


# The last guard of a kept dead end (_kept, used by the clean-up; audit B-1): a keep point stays only if the dead end lies near a seam and its street runs at most a block.
# Streets A (east, la m) and B (north, lb m) make an L; the dead end is at the north end u, 100 m block, the seam 10 m from u. 90 m in all stays; 130 m, a seam 60 m away and a keep point 30 m away are cut.
# Cannot see: that the pre-checks of _l_corners and _seam_join already keep most of these out (the other checks).
@pytest.mark.parametrize("la, lb, seam_d, keep_d, stays", [(20, 70, 10.0, 0.0, True), (60, 70, 10.0, 0.0, False), (20, 70, 60.0, 0.0, False), (20, 70, 10.0, 30.0, False)])
def test_kept_dead_end_guard(la, lb, seam_d, keep_d, stays):
    net = mini_l(la, lb)
    at = {}
    for s in net["streets"]:
        at.setdefault(s["node_a"], []).append((s, 0))
        at.setdefault(s["node_b"], []).append((s, -1))
    zo = {"a": dict(area.DEFAULTS, block=[100.0, 70.0])}
    seams = [[(-300.0, lb + seam_d), (300.0, lb + seam_d)]]
    keeps = [((0.0, lb - keep_d), "why")]
    assert area._kept(net, zo, seams, keeps, at, "u", net["streets"][1], (0.0, float(lb))) is stays


# The seam_dead_end entry (audit S-4): a kept point gives an entry only if the generated street ends there in a dead end that is not on an open outline edge (where every end is open).
# Two streets A (a dead end at the origin) and B; a keep point at the origin; the open edge passes the origin or 50 m from it. Cannot see: the keep points that the real inputs make.
@pytest.mark.parametrize("edge_x, entries", [(0.0, 0), (50.0, 1)])
def test_seam_dead_end_entry_is_not_made_on_an_open_edge(edge_x, entries):
    net = mini_l(50, 80)
    net["options"] = {"merge": 1.0}
    net["streets"] = net["streets"][:1]  # A only: its end n at the origin is a dead end
    rep = area._seam_dead_ends(net, [((0.0, 0.0), "why")], [[(edge_x, -100.0), (edge_x, 100.0)]])
    assert len(rep) == entries, rep


def mini_seam(P, bend, gap, others=(), dead_ends=True, block=(100.0, 70.0)):
    """_seam_join on street a1 (zone a) that ends at the seam x = 100, and a street b1 of zone b that passes a point gap m from that end, bend degrees off the street's line. Returns the keeps."""
    th = math.radians(bend)
    q, d = (100 + gap * math.cos(th), gap * math.sin(th)), (-math.sin(th), math.cos(th))
    S = lambda n, z, pts: {"name": n, "points": [list(p) for p in pts], "provenance": {"zone": z}}
    streets = [S("a1", "a", P), S("b1", "b", [(q[0] - 40 * d[0], q[1] - 40 * d[1]), (q[0] + 40 * d[0], q[1] + 40 * d[1])])] + [S("a%d" % i, "a", o) for i, o in enumerate(others, 2)]
    o = lambda: dict(area.DEFAULTS, block=list(block), seam_join=max(block), seam_dead_ends=dead_ends)
    keeps = []
    area._seam_join(streets, [{"id": "a", "o": o()}, {"id": "b", "o": o()}], [], [[(100.0, -50.0), (100.0, 50.0)]], [], keeps)
    return keeps


# The rules of the dead end at a seam join (_seam_join, audit M-1): a street a1 of zone a ends at the seam, and a street of zone b passes 12 m from its end.
# (a) the street would bend by 60 degrees to meet it: the end stays as a dead end (a keep); (b) it would bend by 20 degrees (limit 30): it joins, no keep;
# (c) the street is 4 m from the end (under DEAD_GAP 6 m): it joins, no keep; (d) seam_dead_ends off: it joins, no keep;
# (e) the street runs 100 m to its end without a junction (more than the larger block 60): it joins; with a crossing street 40 m back it is kept (B-1).
# Cannot see: the jog and the continue joins (the real inputs above run them).
@pytest.mark.parametrize("bend, gap, dead, others, block, keeps", [
    (60, 12.0, True, (), (100.0, 70.0), 1),      # (a)
    (20, 12.0, True, (), (100.0, 70.0), 0),      # (b)
    (60, 4.0, True, (), (100.0, 70.0), 0),       # (c)
    (60, 12.0, False, (), (100.0, 70.0), 0),     # (d)
    (60, 12.0, True, (), (60.0, 50.0), 0),       # (e) 100 m run, block 60
    (60, 12.0, True, ([(60.0, -50.0), (60.0, 50.0)],), (60.0, 50.0), 1),  # (e) 40 m run
])
def test_seam_join_dead_end_rules(bend, gap, dead, others, block, keeps):
    assert len(mini_seam([(0.0, 0.0), (90.0, 0.0), (100.0, 0.0)], bend, gap, others, dead, block)) == keeps


# L corners (N6d): the Ottakring acceptance input (n6c, 7 grid zones whose streets crowd at the seams; cases/zones_ottakring.json). Without the L fix
# (area._l_corners off) the clean-up leaves 15 L corners (20 before the N6d audit fixes) and the 50 m turn is 31.9 degrees per 100 m at the N6d head (OSM 5.85);
# with it at most 8 L corners are
# left (measured 7) and the turn is at most 20 (measured 19.1), and every L street meets the arms at its far end at 60 degrees or more (N6d audit M-4;
# the M-4 rules cost 2.8 of turn here: no L that would meet an arm under 60 degrees or that its junction trims would eat). Cannot see: the end on a node
# nearby (without it 18.5 here, but 23.8 against 21.4 in Josefstadt); other inputs (the random zones above keep the zone contract with the fix on).
def test_l_corners_at_crowded_seams_go_on_to_the_next_street(monkeypatch):
    a = json.loads((Path(__file__).parent / "cases/zones_ottakring.json").read_text(encoding="utf-8"))
    for z in a["zones"]:
        z.setdefault("options", {})["seam_dead_ends"] = False  # the L fix itself; the dead end choice has its own test
    net = area.generate(a)
    zo = {z["id"]: z["options"] for z in net["options"]["area"]["zones"]}
    turn = analyse.metrics(analyse.net_ways(net), 600)["turn"]
    assert len(l_corners(net, zo)) <= 8 and turn <= 20, (len(l_corners(net, zo)), turn)
    assert l_far_angles(net) == [], l_far_angles(net)
    monkeypatch.setattr(area, "_l_corners", lambda *x: ([], []))
    off = area.generate(a)
    assert len(l_corners(off, zo)) >= 12, len(l_corners(off, zo))


def l_far_angles(net):
    """The arms that an L street (source g:<zone>:grid:l:<x>:<z>) meets at less than 60 degrees at a node other than its L corner (arms 20 m out), in the network."""
    at, out = {}, []
    for s in net["streets"]:
        P = [tuple(p) for p in s["points"]]
        at.setdefault(s["node_a"], []).append((s, P))
        at.setdefault(s["node_b"], []).append((s, P[::-1]))
    for arms in at.values():
        for s, P in arms:
            src = s["provenance"].get("source", "")
            if ":grid:l:" not in src or math.dist(P[0], [int(v) for v in src.split(":grid:l:")[1].split("~")[0].split(":")[:2]]) < 1.0:
                continue
            for t, Q in arms:
                b = [analyse.bearing(X[0], analyse._along(X, 20)) for X in (P, Q)]
                a = min(abs(b[0] - b[1]) % 360, 360 - abs(b[0] - b[1]) % 360)
                if t is not s and a < 60:
                    out.append((round(a, 1), s["id"], t["id"]))
    return out


# The L fix meets the street it reaches at 60 degrees or more on every path (N6d audit M-4), in the network after the build: random split zones that met at
# 27 to 45 degrees before the fix (make_zones; 7 of 200 seeds, 0 after). Seeds 65, 174, 184: a snap to a node (seed 65: an outline corner) whose other arm met
# at 27 to 39 degrees. Seed 24: a snap to a bend node whose short arm the build then merged away, which moved the node. (Ottakring above: two L streets of one round crossed.)
# Cannot see: an L that meets at under 60 degrees where the arm turns within 20 m; other inputs (Josefstadt and Ottakring measured 0, n6d/REPORT.md).
@pytest.mark.parametrize("seed", [24, 65, 174, 184])
def test_l_streets_meet_at_60_degrees_or_more(seed):
    assert l_far_angles(area.generate(make_zones(seed))) == []
