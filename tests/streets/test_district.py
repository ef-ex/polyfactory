"""Checks for N7 (the district command, the grid drop and the flow guides): pytest tests/streets/test_district.py -q.
Each check has been seen red under a mutation (list in n7/REPORT.md). Every check says in its comment what it cannot see.
"""
import hashlib
import json
import math
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import example, given, settings, strategies as st

from polyfactory.citygen.streets import area, district, patterns
from polyfactory.citygen.streets.geom import inside, nearest

seeds = st.integers(0, 10 ** 6)


def make_district(seed):
    """A rotated rectangle with 1 to 3 arterials across it, and in its quarters (each with the chance 0.6) a park, an old core, a ring road
    and a river that bends by 90 degrees from the right edge to the bottom edge in the fourth quarter. Random style options."""
    rnd = random.Random(seed)
    w, h, a, c = rnd.uniform(700, 1000), rnd.uniform(600, 900), rnd.uniform(0, math.pi), (rnd.uniform(-300, 300), rnd.uniform(-300, 300))
    R = lambda p: [round(c[0] + p[0] * math.cos(a) - p[1] * math.sin(a), 6), round(c[1] + p[0] * math.sin(a) + p[1] * math.cos(a), 6)]
    box = lambda x0, z0, x1, z1: [R(p) for p in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]
    streets = []
    for i in range(rnd.randint(1, 3)):
        t, off = rnd.uniform(0, math.pi), rnd.uniform(-0.3, 0.3) * min(w, h)
        u, n = (math.cos(t), math.sin(t)), (-math.sin(t), math.cos(t))
        pts = [(n[0] * off + u[0] * s + rnd.uniform(-15, 15), n[1] * off + u[1] * s + rnd.uniform(-15, 15)) for s in (-1200, -400, 400, 1200)]
        streets.append({"name": "art%d" % i, "points": [R(p) for p in pts], "template": "collector"})
    d = {"outline": box(-w / 2, -h / 2, w / 2, h / 2), "streets": streets,
         "options": {"axis_tol": rnd.uniform(4, 10), "min_zone": rnd.uniform(10000, 30000), "cell": rnd.choice([10.0, 15.0]),
                     "organic_reach": rnd.choice([None, rnd.uniform(150, 300)])}}
    q = (w / 4, h / 4)
    if rnd.random() < 0.6:
        d["parks"] = [box(-q[0] - 60, -q[1] - 50, -q[0] + 60, -q[1] + 50)]
    if rnd.random() < 0.6:
        d["core"] = box(q[0] - 120, -q[1] - 110, q[0] + 120, -q[1] + 110)
    if rnd.random() < 0.6:
        ring = [R((-q[0] + 110 * math.cos(k * math.pi / 4), q[1] + 110 * math.sin(k * math.pi / 4))) for k in range(9)]
        d["streets"].append({"name": "ring", "points": ring, "template": "collector"})
    if rnd.random() < 0.6:  # a river from the right edge that turns by 90 degrees on an arc of 150 m radius round (q0 + 150, q1 + 150) to the bottom edge
        arc = [(q[0] + 150 + 150 * math.cos(t), q[1] + 150 + 150 * math.sin(t)) for t in (-math.pi / 2 - k * math.pi / 16 for k in range(9))]
        d["rivers"] = [{"points": [R((q[0] + 650, q[1]))] + [R(p) for p in arc] + [R((q[0], q[1] + 650))], "width": 30.0, "name": "river"}]
    return d


def top(zones, p):
    """The zones of the highest priority that contain p."""
    ins = [z for z in zones if inside([tuple(x) for x in z["outline"]], p)]
    m = max((z["priority"] for z in ins), default=None)
    return [z for z in ins if z["priority"] == m]


def edge_dist(zones, p):
    return min(nearest([tuple(x) for x in z["outline"] + z["outline"][:1]], p)[0] for z in zones)


# The zone choice on random districts. (a) The zones cover the outline once: every point of a 20 m lattice that lies more than 1 m from a
# zone border lies in exactly one zone of the top priority there. (b) No zone except a none zone is smaller than half of min_zone (the cells
# are rounded to the outline). (c) The rules, at points chosen from the input, not from the zones: the park centre is in a none zone; the
# core centre in an organic zone; a point 40 m outside the ring road in a grid zone that follows the ring; a point 70 m outside the bend
# of the river in a natural zone guided by the river; a point with no arterial within organic_reach + 120 m in an organic zone; and no flow
# zone comes from the outline, whose corners are corners and not bends. (d) A grid zone that names its arterial (axis_from) has its mean cell
# axis (the field of rule 2, over the cells in the zone) within snap_tol of that arterial's direction at the zone. (e) A zone border that runs
# within half a cell of an arterial for 6 cells or more lies on it (0.01 m). The code snaps runs of 3 cell corners within 1.5 cells between
# two breakpoints, so a border that crosses an arterial at a small angle near a breakpoint may run beside it for up to about 5 cells (76 m at 15 m cells, seed 248).
# (e) is skipped when an outline fell back to cell borders (raw_borders, 1 of 400 seeds: 91); then (a) and (f) still hold.
# (f) Every 3 m along each zone border: 1 m outside it lies a zone (no gap), 1 m inside it lies only this zone or one of higher priority (no
# overlap); points within 0.5 m of another border, 1.5 m of the outline or 3 m of a zone corner are skipped. So it cannot see a sliver of a
# few metres where a run along an arterial ends at a breakpoint (seen: about 2 m, seeds 12 and 23 of make_district).
# Cannot see: whether the zones look right (the pictures in n7/REPORT.md); the network (only the plan is made here); rings that are not loops; the organic check skips points within 2 cells of a park or core, because park zones follow the cell lattice (seed 618: 3 m off the input park).
@settings(max_examples=12, deadline=None)
@given(seeds)
@example(12).via("overlap after a spike at the ring start")
@example(16).via("pinch")
@example(118).via("thin region")
@example(343).via("strip of wall cells")
@example(618).via("park on the lattice")
def test_plan(seed):
    d = make_district(seed)
    a = district.plan(d)
    Z, s = a["zones"], district.style({}, d["options"])
    poly = area.canonical_outline(d["outline"])
    xs, zs = [p[0] for p in poly], [p[1] for p in poly]
    for x in range(int(min(xs)), int(max(xs)), 20):
        for z in range(int(min(zs)), int(max(zs)), 20):
            p = (x + 0.5, z + 0.5)
            if inside(poly, p) and edge_dist(Z, p) > 1.0:
                assert len(top(Z, p)) == 1, (seed, p, [z["id"] for z in top(Z, p)])
    for z in Z:
        assert z["why"] and z["pattern"] in ("grid", "organic", "natural", "none")
        assert z["pattern"] == "none" or area._area([tuple(p) for p in z["outline"]]) >= 0.5 * s["min_zone"], (seed, z["id"])
    at = lambda p: top(Z, tuple(p))[0]
    mid = lambda P: (sum(p[0] for p in P) / len(P), sum(p[1] for p in P) / len(P))
    if d.get("parks"):
        assert at(mid(d["parks"][0]))["pattern"] == "none", seed
    if d.get("core"):
        assert at(mid(d["core"]))["pattern"] == "organic", seed
    ring = next((x["points"] for x in d["streets"] if x["name"] == "ring"), None)
    if ring:
        c = mid(ring[:-1])
        p = (c[0] + (ring[0][0] - c[0]) * 150 / 110, c[1] + (ring[0][1] - c[1]) * 150 / 110)
        if not any(inside([tuple(q) for q in P], p) for P in d.get("parks", []) + ([d["core"]] if d.get("core") else [])):
            assert at(p)["options"].get("follow") and at(p)["options"]["angle"] == "road:ring", seed
    if d.get("rivers"):  # 70 m outside the middle of the arc
        P = d["rivers"][0]["points"]
        m = ((P[1][0] + P[9][0]) / 2, (P[1][1] + P[9][1]) / 2)
        p = (P[5][0] - (m[0] - P[5][0]) * 70 / math.dist(m, P[5]), P[5][1] - (m[1] - P[5][1]) * 70 / math.dist(m, P[5]))
        if inside(poly, p) and edge_dist(Z, p) > 1:
            assert at(p)["pattern"] == "natural" and at(p)["options"]["guides"] == [P], seed
    assert not any("the outline outline bends" in z["why"] for z in Z), seed
    if s["organic_reach"] is not None:
        far = lambda p: min(nearest([tuple(q) for q in x["points"]], p)[0] for x in d["streets"]) > s["organic_reach"] + 2 * s["cell"]
        feats = [P for P in d.get("parks", []) + ([d["core"]] if d.get("core") else [])]
        for x in range(int(min(xs)), int(max(xs)), 40):
            for z in range(int(min(zs)), int(max(zs)), 40):
                p = (x, z)
                disk = [(p[0] + r * math.cos(t), p[1] + r * math.sin(t)) for r in (0, 60, 120) for t in (0, 1.6, 3.1, 4.7)]
                if all(inside(poly, q) and far(q) for q in disk) and (not ring or min(math.dist(p, q) for q in ring) > s["ring_band"] + 130) \
                        and not any(inside([tuple(q) for q in F], p) or nearest([tuple(q) for q in F + F[:1]], p)[0] < 2 * s["cell"] for F in feats) and not d.get("rivers") and edge_dist(Z, p) > 1:
                    assert at(p)["pattern"] == "organic", (seed, p)
    st_, poly_, drawn, roads, R, axis, lab, bends = district.cells_of(d)
    names = {x["name"]: [tuple(q) for q in x["points"]] for x in d["streets"]}
    for z in Z:
        if z["options"].get("origin") == "road":
            P = [tuple(q) for q in z["outline"]]
            cells = [axis[k] for k, c in R["cells"].items() if top(Z, c) == [z]]
            ang = area.road([((z["axis_from"],), names[z["axis_from"]])], P, "road:" + z["axis_from"], min(area._options(P, {k: v for k, v in z["options"].items() if k not in ("angle", "origin", "follow")})["block"]) / 2)[2]
            assert district._ad(district._mean90(cells), ang) <= s["snap_tol"] + 0.5, (seed, z["id"])  # 0.5: the zone's cells against the region's
    c = s["cell"]
    rings = {z["id"]: [tuple(q) for q in z["outline"] + z["outline"][:1]] for z in Z}
    corners = [tuple(v) for z in Z for v in z["outline"]]
    for z in Z:  # (f) no gap and no overlap along the borders: 1 m outside a zone lies another zone, 1 m inside lies this zone on top
        R_ = rings[z["id"]]
        for p, q in zip(R_, R_[1:]):
            L = math.dist(p, q)
            for k in range(int(L // 3)):
                m, n = (p[0] + (q[0] - p[0]) * (k + 0.5) * 3 / L, p[1] + (q[1] - p[1]) * (k + 0.5) * 3 / L), ((q[1] - p[1]) / L, -(q[0] - p[0]) / L)
                o, i = (m[0] + n[0], m[1] + n[1]), (m[0] - n[0], m[1] - n[1])
                clear = lambda x: all(nearest(rings[w["id"]], x)[0] > 0.5 for w in Z if w is not z) and nearest(poly + poly[:1], x)[0] > 1.5                     and min(math.dist(x, v) for v in corners) > 3.0
                if clear(o) and inside(poly, o):
                    assert top(Z, o), (seed, z["id"], "gap", o)
                if clear(i) and inside(R_, i):  # (a zone thinner than 1 m there has i outside itself)
                    assert len(top(Z, i)) == 1 and (top(Z, i)[0] is z or top(Z, i)[0]["priority"] > z["priority"]), (seed, z["id"], "overlap", i)
    for z in Z if not a["district"]["raw_borders"] else []:  # (e) not after the fallback to cell borders (raw_borders)
        ring_ = [tuple(q) for q in z["outline"] + z["outline"][:1]]
        smp = []
        for p, q in zip(ring_, ring_[1:]):
            m = max(1, math.ceil(math.dist(p, q) / 2))
            smp += [(p[0] + (q[0] - p[0]) * i / m, p[1] + (q[1] - p[1]) * i / m) for i in range(m)]
        dd = [min(nearest(r, p)[0] for r in roads) for p in smp]
        run = 0
        for p, e in zip(smp + smp, dd + dd):  # twice round: a run may pass the start
            run = run + 2 if 0.01 < e < 0.5 * c and nearest(poly + poly[:1], p)[0] > 2 * c else 0
            assert run < 6 * c, (seed, z["id"], p, e)


# Rule 3, organic_reach: in a square with one arterial along its west edge and organic_reach 300, the cells 150 m from the arterial are grid
# and those 450 m from it are organic. Cannot see: the reach measured round another arterial (the distance does not cross one; test_plan).
def test_reach():
    d = {"outline": [[0, 0], [1000, 0], [1000, 1000], [0, 1000]], "streets": [{"name": "w", "points": [[20, -50], [20, 1050]], "template": "collector"}],
         "options": {"organic_reach": 300.0}}
    Z = district.plan(d)["zones"]
    for z0 in range(100, 950, 100):
        assert top(Z, (170.0, z0 + 0.5))[0]["pattern"] == "grid" and top(Z, (470.0, z0 + 0.5))[0]["pattern"] == "organic", z0


# Determinism: the same plan with the streets, parks and rivers in reverse order and the outline starting at another corner, and the same
# plan (by its hash) in three new processes with hash seeds 1, 2 and 3. Cannot see: a different result on another Python version or platform.
@settings(max_examples=4, deadline=None)
@given(seeds)
def test_plan_order(seed):
    d = make_district(seed)
    e = json.loads(json.dumps(d))
    e["streets"].reverse()
    e["outline"] = e["outline"][2:] + e["outline"][:2]
    for k in ("parks", "rivers"):
        e.get(k, []).reverse()
    assert json.dumps(district.plan(d), sort_keys=True) == json.dumps(district.plan(e), sort_keys=True), seed


def test_plan_process():
    d = make_district(2)  # 4 zones name 2 or 3 arterials in their why, in an order that must not depend on the hash seed
    code = "import json, sys, hashlib; from polyfactory.citygen.streets import district; print(hashlib.sha256(json.dumps(district.plan(json.loads(sys.stdin.read())), sort_keys=True).encode()).hexdigest())"
    root = Path(__file__).parents[2]
    outs = {subprocess.run([sys.executable, "-c", code], input=json.dumps(d), capture_output=True, text=True, check=True, cwd=root,
                           env={**os.environ, "PYTHONHASHSEED": h, "PYTHONPATH": str(root / "polyfactory/scripts/python")}).stdout.strip() for h in ("1", "2", "3")}
    assert outs == {hashlib.sha256(json.dumps(district.plan(d), sort_keys=True).encode()).hexdigest()}


# Outlines along arterials: on the first 40 districts of make_district no zone outline falls back to cell borders (raw_borders 0; seen
# 1 in 400). The fallback hides a self-crossing outline, so this check sees the repairs of rule 5 (_untouch, spikes) that test_plan cannot.
# Cannot see: a fallback on other inputs (the count is in the plan, district.raw_borders).
def test_no_raw():
    raw = {s: district.plan(make_district(s))["district"]["raw_borders"] for s in range(40)}
    assert not any(raw.values()), raw


# The command: district writes the area file next to the network, and `area` on that file gives the same network (an agent can edit a
# zone and rerun area); the report has one district_zone entry per zone with its why. Cannot see: an edited area file (only the unedited one).
def test_command(tmp_path):
    d = {"outline": [[0, 0], [500, 0], [500, 400], [0, 400]], "streets": [{"name": "main", "points": [[-50, 150], [550, 230]], "template": "collector"}],
         "style": "vienna_suburb"}
    (tmp_path / "d.json").write_text(json.dumps(d))
    root = Path(__file__).parents[2]
    env = {**os.environ, "PYTHONPATH": str(root / "polyfactory/scripts/python")}
    r = subprocess.run([sys.executable, "-m", "polyfactory.citygen.streets", "district", str(tmp_path / "d.json"), "-o", str(tmp_path / "n.json")],
                       capture_output=True, text=True, cwd=root, env=env)
    assert r.returncode == 0, r.stderr
    spec = json.loads((tmp_path / "n.area.json").read_text(encoding="utf-8"))
    net = json.loads((tmp_path / "n.json").read_text())
    assert sorted(x["id"] for x in net["report"] if x["kind"] == "district_zone") == sorted(z["id"] for z in spec["zones"])
    assert all(z["id"] + " (" in r.stdout for z in spec["zones"])
    again = area.generate(spec)
    assert json.dumps(again["streets"], sort_keys=True) == json.dumps(net["streets"], sort_keys=True)


# The option seam_dead_ends (audit M-1): the plan of a district gives it to every zone, true by default and false when the district options say false.
# Cannot see: what the zones do with it (test_zones.py has the dead end rules).
def test_plan_gives_seam_dead_ends_to_the_zones():
    d = {"outline": [[0, 0], [500, 0], [500, 400], [0, 400]], "streets": [{"name": "main", "points": [[-50, 150], [550, 230]], "template": "collector"}], "style": "vienna_suburb"}
    got = lambda o: {z["options"]["seam_dead_ends"] for z in district.plan(dict(d, options=o))["zones"]}
    assert got({}) == {True} and got({"seam_dead_ends": False}) == {False}


# The why of a grid zone without an arterial on its border (audit S-2): with an arterial elsewhere in the district it says that the field of the arterials gives the axis; with no
# arterial drawn it says that the axis is the longest edge of the outline. A district of 1200 by 300 m with a river across it and a stub arterial at the west end (or none).
# Cannot see: the other texts of why.
def test_why_of_a_grid_zone_without_an_arterial_names_where_the_axis_comes_from():
    d = {"outline": [[0, 0], [1200, 0], [1200, 300], [0, 300]], "streets": [{"name": "stub", "points": [[0, 150], [150, 150]], "template": "collector"}],
         "rivers": [{"points": [[600, -50], [600, 350]], "width": 40}], "style": "vienna_suburb"}
    far = next(z for z in district.plan(d)["zones"] if z["pattern"] == "grid" and z["axis_from"] is None)["why"]
    assert "no arterial borders it" in far and "field of the arterials" in far and "longest edge" not in far, far
    none = [z["why"] for z in district.plan(dict(d, streets=[]))["zones"] if z["pattern"] == "grid"]
    assert none and all("no arterial is drawn" in w and "longest edge of the outline" in w for w in none), none


def moved_streets(A, B, skip, tol=0.5):
    """Own brute force: the streets of A (not of zone skip) that have a point (every 10 m) with no segment of the streets of B within tol m."""
    cell, grid = 60.0, {}
    for s in B:
        for a, b in zip(s["points"], s["points"][1:]):
            for x in range(int((min(a[0], b[0]) - tol) // cell), int((max(a[0], b[0]) + tol) // cell) + 1):
                for z in range(int((min(a[1], b[1]) - tol) // cell), int((max(a[1], b[1]) + tol) // cell) + 1):
                    grid.setdefault((x, z), []).append([tuple(a), tuple(b)])
    covered = lambda p: any(nearest(t, p)[0] <= tol for t in grid.get((int(p[0] // cell), int(p[1] // cell)), []))
    out = []
    for s in A:
        n = [max(1, math.ceil(math.dist(a, b) / 10)) for a, b in zip(s["points"], s["points"][1:])]
        pts = [(a[0] + (b[0] - a[0]) * k / m, a[1] + (b[1] - a[1]) * k / m) for (a, b), m in zip(zip(s["points"], s["points"][1:]), n) for k in range(m)] + [tuple(s["points"][-1])]
        if s["provenance"].get("zone") != skip and not all(covered(p) for p in pts):
            out.append(s)
    return out


# Editing one zone of the area file that `district` writes (audit M-2): the grid zones keep the phase that the build found (options origin), so the zones after the edited one do not take a
# new phase from its streets. On random district 2 (9 zones, 3 of them with a phase from the neighbours) with the block of grid0 times 1.3: at most 8 streets of other zones move by more than 0.5 m
# farther than 200 m from grid0 (measured 4 of the 22 that move; without the stored phases 192 of 246). The real rule is in the report of the N8 audit fixes: streets within about
# one block of the edited zone change; a long straight street whose end at a seam moves swings as a whole (up to 73 m in the Ottakring window, 5 m in Josefstadt, beyond a block).
# Cannot see: an edit of another kind (organic, a moved outline), a district with other zone orders, and the swing of one long street (this input has none).
def test_editing_one_zone_leaves_the_streets_far_away_alone():
    spec, base = district.run(make_district(2))
    assert all(z["options"].get("origin") is not None for z in spec["zones"] if z["pattern"] == "grid")
    assert json.dumps(area.generate(spec)["streets"], sort_keys=True) == json.dumps(base["streets"], sort_keys=True)  # the stored phases are the ones that the build found (zones are built in priority order)
    b = json.loads(json.dumps(spec))
    z = next(z for z in b["zones"] if z["id"] == "grid0")
    z["options"]["block"] = [x * 1.3 for x in z["options"].get("block", [100.0, 70.0])]
    ring = z["outline"] + z["outline"][:1]
    new = area.generate(b)
    gone = moved_streets(base["streets"], new["streets"], "grid0") + moved_streets(new["streets"], base["streets"], "grid0")
    far = [s["id"] for s in gone if min(nearest(ring, tuple(p))[0] for p in s["points"]) > 200 and not inside(z["outline"], tuple(s["points"][len(s["points"]) // 2]))]
    assert gone and len(far) <= 8, (len(gone), far)  # something changed (the check sees), and at most a few far away (measured 4 of 22; without the stored phases 192 of 246)


# Styles: every preset in the library loads with known keys, and an unknown key or name is refused. Cannot see: whether a preset's numbers
# fit its district (the preset sweep in n7/REPORT.md).
def test_styles():
    names = sorted(p.stem for p in district.DIR.glob("*.json"))
    assert {"vienna_inner", "vienna_suburb"} <= set(names)
    for n in names:
        assert district.style(n)["name"] == n
    for bad, err in (({"block": 80}, ValueError), ("nowhere", KeyError)):
        try:
            district.style(bad)
            raised = False
        except err:
            raised = True
        assert raised, bad


# The grid drop (area option drop): on random lines, every part that _drop keeps is a piece of an input part, every gap it leaves runs from a
# family a line to a family a line (the across coordinates of its ends are line offsets), and drop 0 keeps all; on a built grid zone, drop 1 leaves
# no crossing of two grid streets (every junction of family a and b is a T). Cannot see: whether the chance of a drop is drop (the seed decides).
@settings(max_examples=40, deadline=None)
@given(seeds, st.floats(0, 1))
def test_drop(seed, q):
    rnd = random.Random(seed)
    n = (math.cos(rnd.uniform(0, 6.3)), 0.0)
    n = (n[0], math.sqrt(1 - n[0] ** 2))
    o = {"origin": [rnd.uniform(-50, 50), rnd.uniform(-50, 50)], "seed": seed, "drop": q}
    offs = sorted({(k, k * 60 + rnd.uniform(-10, 10)) for k in range(-6, 7)})
    a = (o["origin"][0] - 500 * n[0] + rnd.uniform(-30, 30), o["origin"][1] - 500 * n[1])
    b = (o["origin"][0] + 500 * n[0] + rnd.uniform(-30, 30), o["origin"][1] + 500 * n[1])
    f = lambda p: (p[0] - o["origin"][0]) * n[0] + (p[1] - o["origin"][1]) * n[1]
    out = area._drop([(a, b)], offs, o, 3, n)
    assert out and (q > 0 or out == [(a, b)])
    for p, r in out:
        assert all(abs((x[0] - a[0]) * (b[1] - a[1]) - (x[1] - a[1]) * (b[0] - a[0])) < 1e-6 * 1e3 for x in (p, r))
    for (_, r), (p, _) in zip(out, out[1:]):
        assert min(abs(x - f(r)) for _, x in offs) < 1e-6 and min(abs(x - f(p)) for _, x in offs) < 1e-6, seed


def test_drop_all():
    out = lambda q: area.generate({"outline": [[0, 0], [600, 0], [600, 500], [0, 500]], "streets": [],
                                   "options": {"block": [100, 70], "angle": 10, "drop": q, "outline_street": False}})
    deg = lambda net: [sum((s["node_a"], s["node_b"]).count(n["id"]) for s in net["streets"]) for n in net["nodes"]]
    assert deg(out(0.0)).count(4) > 10 and deg(out(1.0)).count(4) == 0


# Flow guides: a guide line turns the flow like a drawn street: the flow streets within 100 m of a diagonal guide in a zone with angle 0 run
# closer to the guide's direction (by 15 degrees on average) than without it. Cannot see: how far the guide reaches; that it adds no street
# (flow() returns no drawn street either; the river's none zone keeps the streets off the water).
def test_guides():
    poly = [(0.0, 0.0), (800.0, 0.0), (800.0, 800.0), (0.0, 800.0)]
    g = [[0.0, 800.0], [800.0, 0.0]]
    run = lambda guides: patterns.flow(poly, area._options(poly, {"pattern": "natural", "angle": 0, "curvature": 0, "guides": guides, "outline_street": False}))
    def dev(streets):
        v = []
        for s in streets:
            if s["name"].startswith("g:natural:flow"):
                for p, q in zip(s["points"], s["points"][1:]):
                    m = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
                    if abs(m[0] + m[1] - 800) / math.sqrt(2) < 100:
                        v.append(min(abs((math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) - x + 90) % 180 - 90) for x in (135, 45)))
        return sum(v) / len(v)
    with_g, without = run([g]), run(None)
    assert dev(with_g) < dev(without) - 15
