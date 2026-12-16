"""BV2 tests: the structure level. Each check here was seen red under a mutation (see the BV2 report). Test helpers come from test_building."""
import copy
import hashlib
import json
import math
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from polyfactory.citygen.building import build, check, data, geom, lot, structure
from tests.building.test_building import rect, make, one, vols

GOLD = json.loads((Path(__file__).parent / "bv1_gold.json").read_text())
VIENNA = "at_vienna_perimeter"


@pytest.fixture
def storeys(tmp_path, monkeypatch):
    """A library copy with Vienna styles t_v2 to t_v5 that always build 2 to 5 storeys."""
    for k in ("building_styles", "construction_systems", "footprints", "facade_kits"):
        shutil.copytree(data.DIR / k, tmp_path / k)
    for n in (2, 3, 4, 5):
        s = data.load("style", VIENNA)
        s["styleId"] = "t_v%d" % n
        for v in s["volumeTopology"]["volumes"]:
            v["storeysOptions"] = {str(n): 1.0}
        (tmp_path / "building_styles" / ("t_v%d.json" % n)).write_text(json.dumps(s))
    monkeypatch.setattr(data, "DIR", tmp_path)


def els(b, kind, **kw):
    return [e for e in b["elements"] if e["kind"] == kind and all(e.get(k) == v for k, v in kw.items())]


def outer_by_storey(b):
    """Thickness of the outer walls (not the party walls), one number per storey from the ground up."""
    return [sorted({w["thickness"] for w in els(b, "wall", role="outer") if w["parent"].endswith("/s%d" % n) and not w.get("party")}) for n in range(1, 1 + max(s["number"] for s in els(b, "storey")))]


def bad(c, edit, word):
    c = copy.deepcopy(c)
    edit(c["buildings"][0])
    errs = check.errors(c)
    assert any(word in e for e in errs), (word, errs)


@pytest.fixture(scope="module")
def vienna():
    """A 12.5 by 30 Vienna house: one volume, one spine wall."""
    c = make([rect("v", 30, 12.5)], VIENNA, "lot", 3)
    assert check.errors(c) == []
    return c


@pytest.fixture(scope="module")
def block():
    c = make([rect("blk", 60, 60, ("front", "side_street", "front", "side_street"))], VIENNA, "lot", 3)
    assert check.errors(c) == []
    return c


# --- the wall thickness: the August defect -------------------------------------------------------------------------------------
@pytest.mark.parametrize("n,want", [(2, [0.45, 0.45]), (3, [0.6, 0.45, 0.45]), (4, [0.6, 0.6, 0.45, 0.45]), (5, [0.75, 0.6, 0.6, 0.45, 0.45])])
def test_vienna_walls_count_from_the_top_storey_down(n, want, storeys):
    """Bauordnung 1883 par. 37: 0.45 m in the top storey, 0.15 m more every two storeys down. The numbers are written out here from the
    source, not computed. The ground-first table of August (0.75, 0.60, 0.60 from the ground) gives 0.75 for a 3 storey house and fails here."""
    c = make([rect("v", 30, 12.5)], "t_v%d" % n, "lot", 1)
    assert [t[0] for t in outer_by_storey(c["buildings"][0])] == want and all(len(t) == 1 for t in outer_by_storey(c["buildings"][0]))
    assert check.errors(c) == []


def test_the_top_wall_is_thicker_in_a_room_deeper_than_650_and_the_spine_thinner_below_four_storeys(storeys):
    """S4 of the audit. Friedel 1900 (Anhang I 2.1.1): top Hauptmauer 0.45 m up to a room depth of 6.50 m, else 0.60 m. 2.1.2: Mittelmauer 0.45 m with fewer
    than three Stockwerke (counted here as fewer than four storeys, see the sources line). The numbers are written from the source."""
    cs = [make([rect("v", 30, w)], "t_v3", "lot", 1) for w in (12.5, 17)]  # rooms about 5.6 m and 7.8 m deep
    shallow, deep = (c["buildings"][0] for c in cs)
    side = lambda b, n: next(w for w in els(b, "wall", parent=b["id"] + "/v1/s%d" % n, role="outer") if w["bearing"])["thickness"]
    assert [side(shallow, n) for n in (1, 2, 3)] == [0.6, 0.45, 0.45] and [side(deep, n) for n in (1, 2, 3)] == [0.75, 0.6, 0.6]
    top = lambda b: els(b, "slab", parent=b["id"] + "/v1/s3")[0]
    assert "room_m" not in top(shallow) and top(deep)["room_m"] > 6.5 and all("room_m" not in x for x in els(deep, "slab") if x is not top(deep))
    assert all(check.errors(c) == [] for c in cs)
    spine = lambda b, n: els(b, "wall", parent=b["id"] + "/v1/s%d" % n, role="spine")[0]["thickness"]
    for k, want in ((2, 0.45), (3, 0.45), (4, 0.6), (5, 0.6)):
        assert spine(make([rect("v", 30, 12.5)], "t_v%d" % k, "lot", 1)["buildings"][0], k) == want
    c = make([rect("v", 30, 17)], "t_v3", "lot", 1)
    bad(c, lambda b: top(b).pop("room_m"), "not the deep ones")
    bad(c, lambda b: top(b).__setitem__("room_m", 6.0), "room_m")
    bad(c, lambda b: [w.__setitem__("thickness", 0.45) for w in els(b, "wall", parent=b["id"] + "/v1/s3", role="outer")], "thickness")


def test_the_validator_fails_on_the_old_ground_first_counting(storeys, monkeypatch):
    monkeypatch.setattr(structure, "thickness", lambda spec, n, count, deep=False: spec["startM"] + spec["stepM"] * ((n - 1) // spec["everyStoreys"]) if spec["countFrom"] == "top" else spec["startM"])
    c = make([rect("v", 30, 12.5)], "t_v3", "lot", 1)
    assert any("counting from the top" in e for e in check.errors(c))


def test_spine_wall_thickness_and_the_systems_say_which_way_they_count(storeys):
    b = make([rect("v", 30, 12.5)], "t_v5", "lot", 3)["buildings"][0]
    assert [els(b, "wall", role="spine", parent=b["id"] + "/v1/s%d" % i)[0]["thickness"] for i in range(1, 6)] == [0.75, 0.6, 0.6, 0.6, 0.6]
    for name in data.names("system"):
        s = data.load("system", name)
        assert s["wallThickness"]["countFrom"] in ("top", "ground") and s["spine"]["countFrom"] in ("top", "ground")
    z = data.load("system", "at_ziegel_gruenderzeit")
    assert z["wallThickness"]["countFrom"] == "top" and any("§37" in x and "obersten Stockwerk" in x for x in z["sources"])


def test_new_system_values_are_marked_sourced_derived_or_unsourced():
    for name in data.names("system"):
        s = data.load("system", name)
        v2 = [x for x in s["sources"] if x.startswith("v2 ")]
        assert len(v2) >= 4 and all(("DERIVED" in x or "UNSOURCED" in x or "SOURCED" in x or "NOT STATED" in x) for x in v2), name
    z = data.load("system", "at_ziegel_gruenderzeit")
    assert z["bayMinM"] == 2.5 and any("fensterachsen-Distanz 2.50 bis 3.00" in x and "Friedel" in x for x in z["sources"])
    assert any(x.startswith("v2 slabThicknessM") and "UNSOURCED" in x for x in z["sources"])


# --- bays ------------------------------------------------------------------------------------------------------------------------
def test_bays_tile_every_outer_wall_piece_exactly_and_stay_in_the_band(block):
    """Independent of the validator: sums and bands are computed here from the stored data."""
    b = block["buildings"][0]
    z = data.load("system", "at_ziegel_gruenderzeit")
    by = {e["id"]: e for e in b["elements"]}
    groups = {}
    for e in els(b, "bay"):
        groups.setdefault(e["wall"], []).append(e)
    pieces = {w["id"] for w in els(b, "wall", role="outer") if w["parent"].endswith("/s1")}
    assert set(groups) == pieces and len(pieces) == 8  # four wings, two facades each
    for wid, bs in groups.items():
        (a, c) = by[wid]["line"]
        assert sum(x["u1"] - x["u0"] for x in bs) == pytest.approx(math.dist(a, c), abs=1e-6) and bs[0]["u0"] == 0
        assert all(z["bayMinM"] - 1e-6 <= x["u1"] - x["u0"] <= z["bayMaxM"] + 1e-6 for x in bs)
    assert len(groups[b["id"] + "/v1/s1/w1"]) == 22  # 60 m: 22 bays of 2.73 m, the count nearest the middle of the band 2.5 to 3.0


def test_a_bay_never_runs_around_a_corner(block):
    b = block["buildings"][0]
    for w in els(b, "wall", role="outer"):
        assert all(x["u1"] <= math.dist(*w["line"]) + 1e-6 for x in els(b, "bay", wall=w["id"]))
    assert all(e["wall"].rsplit("/", 1)[1] in {"w1", "w3"} for e in els(b, "bay") if e["parent"].endswith("/v1"))  # a wing has its street face and its court face, no corner face


def no_minimum(monkeypatch):
    """The styles without footprint.minAreaM2 and minWidthM, so a lot narrower than 3 m is built (these tests need thin volumes)."""
    real = data.load
    def load(kind, name):
        d = real(kind, name)
        if kind == "style":
            d["footprint"].pop("minAreaM2", None), d["footprint"].pop("minWidthM", None)
        return d
    monkeypatch.setattr(data, "load", load)


def test_the_band_is_the_usual_range_not_a_limit_and_only_a_bay_over_20_percent_outside_it_is_a_finding(monkeypatch):
    """Friedel 1900: the axis distance is 2.50 to 3.00 m in ordinary houses. The count of bays is the one whose width is nearest the band (S3 of the audit)."""
    no_minimum(monkeypatch)
    assert [structure.bay_count(L, 2.5, 3.0) for L in (2.0, 3.2, 3.65, 4.0, 5.5, 6.5, 7.2, 9.9, 60)] == [1, 1, 1, 2, 2, 2, 3, 4, 22]  # written from the rule, by hand
    assert structure.bay_count(12.0, 0, 5) == 3 and structure.bay_count(4.0, 0, 0) == 1  # a system with only a maximum: the fewest bays under it
    for width, kind in ((1.8, "bay_narrow"), (3.65, "bay_wide"), (2.0, None), (3.2, None)):
        c = make([rect("w%g" % width, width, 30)], VIENNA, "lot", 1)
        b = c["buildings"][0]
        assert {r["kind"] for r in b["report"] if r["kind"] in ("bay_narrow", "bay_wide")} == ({kind} if kind else set()) and els(b, "bay") and check.errors(c) == []
        if kind:
            bad(c, lambda b: b["report"].remove(next(r for r in b["report"] if r["kind"] == kind)), "missing")
    bad(c, lambda b: b["report"].append({"kind": "bay_wide", "wall": els(b, "bay")[0]["wall"], "width": 3.2, "max": 3.0}), "within 20 percent")
    bad(c, lambda b: els(b, "bay")[0].__setitem__("u1", els(b, "bay")[0]["u1"] * 0.5), "bays")

    def one_more(b):  # the same wall with one bay more: they still tile it and are equal, but the count is not the nearest the band
        mine = [x for x in els(b, "bay") if x["wall"] == els(b, "bay")[0]["wall"]]
        L, n = mine[-1]["u1"], len(mine) + 1
        for x in mine:
            b["elements"].remove(x)
        b["elements"] += [{**mine[0], "id": mine[0]["id"].rsplit("/b", 1)[0] + "/b%d" % (k + 1), "index": k + 1, "u0": L * k / n, "u1": L * (k + 1) / n} for k in range(n)]
    bad(make([rect("w", 14, 30)], VIENNA, "lot", 1), one_more, "nearest the band")


def test_the_einhof_bays_follow_the_span_when_no_bay_width_is_stated():
    b = one(rect("e", 20, 60), "at_streckhof", "fit")
    assert all(x["u1"] - x["u0"] <= 5 + 1e-6 for x in els(b, "bay")) and not any(r["kind"] == "bay_narrow" for r in b["report"])


# --- walls, spine, cross walls ---------------------------------------------------------------------------------------------------
def test_walls_lie_inside_their_storey_with_their_outer_face_on_the_footprint(block):
    b = block["buildings"][0]
    by = {e["id"]: e for e in b["elements"]}
    ring = [tuple(p) for p in b["footprint"]["outer"]] + [tuple(p) for p in b["footprint"]["holes"][0]]
    for w in els(b, "wall"):
        assert geom.contains([tuple(p) for p in by[w["parent"]]["polygon"]], [tuple(p) for p in w["polygon"]], 1e-6)
        if w["role"] == "outer" and w["parent"].endswith("/s1"):
            assert all(min(geom.ring_dist(tuple(p), [tuple(q) for q in r]) for r in (b["footprint"]["outer"], b["footprint"]["holes"][0])) < 1e-6 for p in w["line"])
    assert len(els(b, "wall", role="outer", parent=b["id"] + "/v1/s1")) == 2  # a ring wing has two outer walls, the ends are open to the next wing


def test_a_tract_deeper_than_the_span_gets_one_spine_wall_parallel_to_the_facade(vienna):
    b = vienna["buildings"][0]
    sp = els(b, "wall", role="spine", parent=b["id"] + "/v1/s1")
    assert len(sp) == 1 and sp[0]["bearing"]
    (a, c) = sp[0]["line"]
    assert abs(a[1] - c[1]) < 1e-6 and abs(a[1] - 6.25) < 1e-6 and math.dist(a, c) > 28  # the middle of the 12.5 m tract, along the 30 m street front
    assert all(s["span_m"] <= 6 for s in els(b, "slab")) and not [r for r in b["report"] if r["kind"] == "span_over_max"]
    thin = one(rect("t", 30, 5), VIENNA, "lot", 1)
    assert not els(thin, "wall", role="spine")  # 5 m clear is under the 6 m span, no spine


def test_a_span_no_spine_can_fix_is_a_warning_and_the_report_must_say_so():
    c = make([rect("deep", 40, 17)], VIENNA, "lot", 1)
    b = c["buildings"][0]
    assert [r["kind"] for r in b["report"] if r["kind"] == "span_over_max"] == ["span_over_max"] and check.errors(c) == []
    bad(c, lambda b: b["report"].__setitem__(slice(None), [r for r in b["report"] if r["kind"] != "span_over_max"]), "does not say so")
    ok = make([rect("v", 30, 12.5)], VIENNA, "lot", 3)
    bad(ok, lambda b: b["report"].append({"kind": "span_over_max", "volume": b["id"] + "/v1", "span": 7, "max": 6}), "no span is over the limit")


def test_cross_walls_stand_on_the_cuts_where_the_style_asks_for_them(storeys):
    """The Einhof has them (separate uses) and, since audit S2, the Vienna house has them where two wings meet, so a U or an L does not read as open."""
    b = one(rect("e", 20, 60), "at_streckhof", "fit")
    cw = els(b, "wall", role="cross")
    assert {w["parent"].rsplit("/s", 1)[0] for w in cw} <= {v["id"] for v in vols(b)}
    ground = [w for w in cw if w["parent"].endswith("/s1")]
    assert len(ground) == 2 and not any(w["bearing"] for w in ground)  # parallel to the joists, they carry nothing
    U = {"id": "u", "polygon": [[0, 0], [40, 0], [40, 50], [0, 50]], "roles": ["front", "side", "rear", "side"]}
    u = make([U], VIENNA, "fit", 8)
    bu = u["buildings"][0]
    assert bu["footprint"]["shape"]["id"] == "U" and check.errors(u) == []
    cuts = [w for w in els(bu, "wall", role="cross") if w["parent"].endswith("/s1")]
    assert len(cuts) == 2 and all(w["thickness"] == 0.75 and w["height"] == 4.2 for w in cuts)  # one wall where each arm meets the cross arm
    assert not els(one(rect("v", 30, 12.5), VIENNA, "lot", 3), "wall", role="cross")  # one volume has no cut
    f = data.DIR / "building_styles" / "t_v3.json"
    st = json.loads(f.read_text())
    st["styleId"], st["volumeTopology"]["crossWalls"] = "t_v3x", False
    (data.DIR / "building_styles" / "t_v3x.json").write_text(json.dumps(st))
    c = make([U], "t_v3x", "fit", 8)
    assert check.errors(c) == [] and not els(c["buildings"][0], "wall", role="cross")
    bad(c, lambda b: next(w for w in els(b, "wall", role="outer")).__setitem__("role", "cross"), "asks for no cross walls")


def test_a_spine_that_hugs_a_wall_is_a_joint_not_an_overlap():
    """The audit's b:ncv20 kind of case, from the stored numbers of b:ncv6 (Einhof, mode lot): a concave spine polygon (a strip that runs 0.03 m
    from the inner face of an outer wall) has its corner average inside the wall. The old test (corner average) said overlap, the shared area is 0.
    It cannot see a real overlap smaller than 1e-6 m2 (1 mm by 1 mm)."""
    wall = [[128.875762479, -22.484222572], [128.93116723, -35.163473337], [129.297758677, -35.52687492], [129.242353926, -22.847624156]]
    spine = [[129.018757267, -47.508173633], [129.383753782, -47.506578701], [129.276000461, -22.84747713], [129.242353926, -22.847624156], [129.297758677, -35.52687492], [128.966408697, -35.528322826]]
    assert geom.overlap(wall, spine) and geom.overlap_area(wall, spine) < check.JOINT <= 1e-5
    c = copy.deepcopy(make([rect("v", 30, 12.5)], VIENNA, "lot", 3))  # the validator: two walls of one storey get these polygons, no other check is looked at
    ws = els(c["buildings"][0], "wall", parent="b:v/v1/s1")
    ws[0]["polygon"], ws[1]["polygon"] = wall, spine
    assert not any("overlap" in e for e in check.errors(c))
    hole = [[-16.34250268, 97.598777794], [-12.888650092, 88.837897589], [-35.191402294, 80.045354303], [-25.579255033, 55.663633165], [-26.422587637, 55.331161264], [-39.488587486, 88.473762606]]
    wing = [[-19.626471844, 73.282740896], [2.676280359, 82.075284183], [-12.888650092, 88.837897589], [-35.191402294, 80.045354303]]  # a wing next to a concave courtyard (audit: 3 of 600 builds)
    assert geom.overlap(wing, hole) and geom.overlap_area(wing, hole) < check.JOINT
    b = c["buildings"][0]
    b["footprint"]["holes"], els(b, "volume")[0]["polygon"] = [hole[::-1]], wing
    assert not any("covers a courtyard" in e for e in check.errors(c))
    assert geom.overlap_area(wall, [[x + 0.1, z] for x, z in wall]) == pytest.approx(0.27 * 12.7, rel=0.05)  # a wall pushed 0.1 m sideways keeps 0.27 m of its 0.37 m thickness over its 12.7 m
    assert geom.overlap_area([(0, 0), (4, 0), (4, 4), (3, 4), (3, 1), (0, 1)], [(2, .5), (3.5, .5), (3.5, 3), (2, 3)]) == pytest.approx(1.75)  # a concave L against a rectangle


def row(n=4, style=None):
    """n Vienna lots side by side, each 40 m wide and 14 m deep, so the joists span the 14 m and the side walls run along them (they carry no joists)."""
    return [rect("r%d" % k, 40, 14, x=40 * k, **({"style": style} if style else {})) for k in range(n)]


def party(b, **kw):
    return [w for w in els(b, "wall", **kw) if w.get("party")]


def test_the_structure_is_made_from_the_exact_masses_not_the_rounded_ones():
    """Regression (found while fixing S2): the roof union of a rotated Einhof lot lost a corner when the wings had been rounded to 9 decimals first."""
    l = {"id": "rect25", "polygon": [[-25.88521544291386, -28.420213501171958], [-1.2510526079576856, -18.846127167049566], [-13.208385711701455, 11.92013923892771], [-37.84254854665763, 2.346052904805319]], "roles": ["front", "alley", "side", "side"]}
    c = make([l], "at_streckhof", "lot", 0)
    assert check.errors(c) == [] and len(els(c["buildings"][0], "roof")[0]["polygon"]) == 4


def test_a_party_wall_is_built_once_per_shared_edge_by_the_smaller_lot_id_and_has_no_bays(storeys):
    """S1 of the audit. Friedel 1900 Anhang I 2.1.3: 0.30 m, 0.45 m in the ground floor of a house of four storeys or more."""
    c = make(row(), "t_v5", "lot", 3)
    b0, b1, b2, b3 = c["buildings"]
    assert check.errors(c) == []
    n = lambda b: len({w["id"].rsplit("/", 1)[1] for w in party(b, parent=b["id"] + "/v1/s2")})  # party wall pieces of the second storey
    assert [n(b) for b in c["buildings"]] == [2, 1, 1, 1]  # 5 walls for 5 edges: two outer sides and three shared edges that have one wall for the pair
    assert {w["thickness"] for w in party(b0, parent=b0["id"] + "/v1/s1")} == {0.45} and {w["thickness"] for w in party(b0, parent=b0["id"] + "/v1/s2")} == {0.3}
    assert [(r["owner"], r["piece"] > 0) for r in b1["report"] if r["kind"] == "party_shared"] == [("b:r0", True)] and not [r for r in b0["report"] if r["kind"] == "party_shared"]
    bays = {e["wall"] for b in c["buildings"] for e in els(b, "bay")}
    assert party(b0) and not bays & {w["id"] for b in c["buildings"] for w in party(b)}  # no bay stands on a party wall
    assert all(els(b, "bay") for b in c["buildings"])  # the front and the rear still have bays
    c3 = make(row(2), "t_v3", "lot", 3)
    assert {w["thickness"] for b in c3["buildings"] for w in party(b)} == {0.3} and check.errors(c3) == []  # up to three storeys: 0.30 m at every storey
    # a party wall that carries the joists is a main wall: the thickness of the outer wall ladder
    w = make([rect("w", 14, 40)], "t_v5", "lot", 3)["buildings"][0]  # a front tract and a side wing: the joists of the wing span across it, so its party wall carries them
    assert {x["thickness"] for x in party(w, parent="b:w/v2/s1")} == {0.75} and {x["thickness"] for x in party(w, parent="b:w/v2/s5")} == {0.45}
    assert {x["thickness"] for x in party(w, parent="b:w/v1/s1")} == {0.45} and {x["thickness"] for x in party(w, parent="b:w/v1/s5")} == {0.3}  # the party walls of the front tract run along its joists


def test_a_neighbour_with_no_wall_on_the_edge_leaves_the_party_wall_to_this_building(storeys):
    c = make([rect("r0", 40, 14, style="at_streckhof"), rect("r1", 40, 14, x=40, style="t_v5")], None, "lot", 3)  # the Einhof keeps 3 m from its side edges
    b0, b1 = c["buildings"]
    assert check.errors(c) == [] and not party(b0) and party(b1, parent="b:r1/v1/s1") and not [r for r in b1["report"] if r["kind"] == "party_shared"]
    for edit, word in [(lambda b: party(b, parent=b["id"] + "/v1/s2")[0].__setitem__("thickness", 0.6), "(party wall)"),
                       (lambda b: party(b, parent=b["id"] + "/v1/s1")[0].pop("party"), "no party wall")]:
        bad(make(row(2), "t_v5", "lot", 3), edit, word)
    c = make(row(2), "t_v5", "lot", 3)
    c["buildings"][1]["report"][[r["kind"] for r in c["buildings"][1]["report"]].index("party_shared")]["owner"] = "b:r1"
    assert any("party_shared" in e for e in check.errors(c))
    c = make(row(2), "t_v5", "lot", 3)
    b1 = c["buildings"][1]
    b1["elements"].extend({**w, "id": w["id"] + "x"} for w in party(c["buildings"][0]))  # two party walls on one shared edge
    assert any("smaller-id neighbour" in e for e in check.errors(c))


def ncv_lot(i):
    """A random non-convex lot (L, U, T, Z or comb), rotated, with random roles: the kind of lot on which BV1 cuts bars with slivers and fins."""
    r = random.Random(1000 + i)
    k, w, d = "LUTZC"[i % 5], r.uniform(18, 70), r.uniform(18, 70)
    a, b, c = r.uniform(.25, .6) * w, r.uniform(.25, .6) * d, r.uniform(.2, .4) * w
    pts = {"L": [(0, 0), (w, 0), (w, b), (a, b), (a, d), (0, d)], "U": [(0, 0), (w, 0), (w, d), (w - c, d), (w - c, b), (c, b), (c, d), (0, d)],
           "T": [(0, 0), (w, 0), (w, b), (w - c, b), (w - c, d), (c, d), (c, b), (0, b)], "Z": [(0, 0), (w * .6, 0), (w * .6, b), (w, b), (w, d), (w * .4, d), (w * .4, b), (0, b)],
           "C": [(0, 0), (w, 0), (w, d), (w * .8, d), (w * .8, b), (w * .6, b), (w * .6, d), (w * .4, d), (w * .4, b), (w * .2, b), (w * .2, d), (0, d)]}[k]
    t = r.uniform(0, 2 * math.pi)
    pts = [[x * math.cos(t) - z * math.sin(t) + 100, x * math.sin(t) + z * math.cos(t) - 50] for x, z in pts]
    return {"id": "ncv%d" % i, "polygon": pts, "roles": ["front"] + [r.choice(lot.ROLES) for _ in pts[1:]]}


def test_no_volume_loses_all_its_walls_and_every_gap_in_the_walls_is_reported():
    """Over 25 non-convex lots in both styles and modes (audit M1: 35 buildings had a volume with no wall). The one finding left is the BV1
    mass finding that a courtyard wing covers the courtyard (not a structure error). It cannot see a wall in the wrong place."""
    n = 0
    for style in ("at_streckhof", VIENNA):
        for mode in ("lot", "fit"):
            c = make([ncv_lot(i) for i in range(25)], style, mode)
            errs = [e for e in check.errors(c) if "covers a courtyard" not in e]
            assert errs == [], errs[:3]
            n += sum(1 for b in c["buildings"] for v in els(b, "volume") if not els(b, "wall", parent=v["id"] + "/s1"))
    assert n == 0


def test_a_fin_narrower_than_a_wall_joins_its_neighbour_wall():
    fin = [[0, 0], [32, 0], [32, 0.32], [20, 0.32], [20, 8], [0, 8]]  # a body of 20 by 8 m with a fin 0.32 m wide and 12 m long (the audit's slivers)
    c = make([{"id": "fin", "polygon": fin, "roles": ["front", "side", "rear", "side", "rear", "side"], "footprint": fin}], VIENNA, "lot", 3)
    b = c["buildings"][0]
    ground = {w["id"].rsplit("/", 1)[1]: w for w in els(b, "wall", parent=b["id"] + "/v1/s1")}
    assert check.errors(c) == [] and {"w1", "w5", "w6", "w7"} <= set(ground)  # the body keeps its bottom (w1, up to the fin), right, top and left walls
    assert ground["w1"]["line"][1][0] == pytest.approx(20) and not [r for r in b["report"] if r["kind"] == "wall_dropped"]
    assert {r["piece"] for r in b["report"] if r["kind"] == "wall_joined"} == {2, 3, 4} and all(r["line"] for r in b["report"] if r["kind"] == "wall_joined")
    j = ground["w2"]  # BV3b: the fin is one wall joined to w1, its polygon starts with the fin's outline, so no slit
    assert j["join"].endswith("/w1") and j["outer"] == [[20, 0], [32, 0], [32, 0.32], [20, 0.32]] and geom.area([tuple(p) for p in j["polygon"]]) > 12 * 0.32 - 1e-6
    j["outer"], j["polygon"] = j["outer"][:2], j["polygon"][:2] + j["polygon"][3:]  # mutation: the joined wall loses the fin's end, a slit of 0.32 m
    assert any("gap of 0.32 m" in e for e in check.errors(c))


def test_a_volume_narrower_than_two_walls_gets_thin_walls_and_the_report_says_so(monkeypatch):
    no_minimum(monkeypatch)
    c = make([rect("sliver", 0.5, 30)], VIENNA, "lot", 1)  # narrower than two walls
    b = c["buildings"][0]
    thin = els(b, "wall", thin=True)
    assert thin and all(w["thickness"] < 0.25 + 1e-9 for w in thin) and {r["storey"] for r in b["report"] if r["kind"] == "wall_thin"} == {s["number"] for s in els(b, "storey")} and check.errors(c) == []
    tri = {"id": "cvx114", "polygon": [[-80.5109176178961, -68.2541108172755], [-93.48040130079214, -56.581443319600865], [-95.03765025881525, -56.985350926252345], [-95.76433383962615, -57.36068924415537]], "roles": ["front", "side", "side", "rear"]}
    c2 = make([tri], VIENNA, "lot", 1)  # a thin wedge from the audit sweep: a party wall that carries no joists is thin too, and thicker than its own 0.30 m
    assert any(w.get("party") and w.get("thin") and not w["bearing"] and w["thickness"] > 0.3 for w in els(c2["buildings"][0], "wall")) and check.errors(c2) == []
    wedge = {"id": "cvx48", "polygon": [[54.361277, -59.544543], [51.531291, -60.48275], [42.027003, -69.892929], [41.38529, -71.766887], [43.050478, -85.06037]], "roles": ["front", "side", "side", "side", "side"]}
    c3 = make([wedge], VIENNA, "lot", 3)  # a big wedge whose walls do not fit at a sharp corner: the fallback wall was 1.9 m, thicker than the table wall of 0.9 m
    assert all(w["thickness"] < 0.9 for w in els(c3["buildings"][0], "wall", thin=True)) and els(c3["buildings"][0], "wall", thin=True) and check.errors(c3) == []
    bad(c, lambda b: b["report"].remove(next(r for r in b["report"] if r["kind"] == "wall_thin")), "thin wall")
    bad(c, lambda b: [e.__setitem__("thin", False) for e in els(b, "wall")], "thickness")
    bad(make([rect("v", 30, 12.5)], VIENNA, "lot", 3), lambda b: els(b, "wall", role="outer")[0].__setitem__("thin", True), "thin wall")
    bad(c, lambda b: [b["elements"].remove(w) for w in els(b, "wall")], "volume has no wall")
    bad(make([rect("v", 30, 12.5)], VIENNA, "lot", 3), lambda b: b["elements"].remove(els(b, "wall", role="outer")[0]), "gap")
    bad(make([rect("v", 30, 12.5)], VIENNA, "lot", 3), lambda b: b["elements"].append({**els(b, "wall")[0], "id": "dup"}), "overlap")


# --- slabs ---------------------------------------------------------------------------------------------------------------------
def test_one_slab_per_storey_with_the_joists_across_the_shorter_side(vienna):
    b = vienna["buildings"][0]
    st = els(b, "storey")
    sl = els(b, "slab")
    assert len(sl) == len(st) and {s["parent"] for s in sl} == {s["id"] for s in st}
    assert all(abs(abs(s["span_dir"][1]) - 1) < 1e-9 and s["thickness"] == 0.3 for s in sl)  # across y: the street front is 30 m long and the lot 12.5 m deep
    assert all(abs(s["span_m"] - (6.25 - w - t / 2)) < 1e-6 for s in sl for w, t in [(next(x for x in els(b, "wall", role="outer", parent=s["parent"]) if not x.get("party"))["thickness"], next(x for x in els(b, "wall", role="spine", parent=s["parent"]))["thickness"])])


def raster_span(slab, walls, px=0.1):
    """The span by a raster scan, written apart from geom.clear_span: the slab and the walls drawn as pixels in a frame along the joists, and in every
    row the free stretches of the slab (outside every wall) run to the nearest support: a bearing pixel, a stretch of walls longer than 2.5 m, or the slab edge."""
    import re
    from PIL import Image, ImageChops, ImageDraw
    d = slab["span_dir"]
    tr = lambda poly: [(p[0] * d[0] + p[1] * d[1], -p[0] * d[1] + p[1] * d[0]) for p in poly]
    P = tr(slab["polygon"])
    t0, s0 = min(p[0] for p in P), min(p[1] for p in P)
    W, H = int((max(p[0] for p in P) - t0) / px) + 3, int((max(p[1] for p in P) - s0) / px) + 3

    def draw(polys):
        im = Image.new("L", (W, H), 0)
        for q in polys:
            ImageDraw.Draw(im).polygon([((p[0] - t0) / px + 1, (p[1] - s0) / px + 1) for p in q], fill=1)
        return im
    base, solid, sup = draw([P]), draw([tr(w["polygon"]) for w in walls]), draw([tr(w["polygon"]) for w in walls if w["bearing"]])
    free = ImageChops.subtract(base, solid)
    best = 0
    for y in range(H):
        row = lambda im: im.tobytes()[y * W:(y + 1) * W]
        stops = [m.span() for m in re.finditer(b"+", row(sup))] + [m.span() for m in re.finditer(b"+", row(solid)) if m.end() - m.start() > 2.5 / px]
        for a, b in (m.span() for m in re.finditer(b"+", row(base))):
            for m in re.finditer(b"+", row(free)[a:b]):
                x0, x1 = a + m.start(), a + m.end()
                best = max(best, min([b] + [c0 for c0, c1 in stops if c0 >= x1]) - max([a] + [c1 for c0, c1 in stops if c1 <= x0]))
    return best * px


def test_the_span_is_the_clear_distance_between_the_bearing_walls_along_the_joists():
    """Audit M3: the old span was the gap between the projections of the bearing walls, so a wall in one arm of an L hid the free run in the other arm.
    Differential check against the raster scan above on 40 skewed and non-convex slabs: no slab is over the limit without a warning, and the two agree to
    0.5 m on 97 percent of the slabs (they differ where a strip of floor is about 0.1 m wide, the resolution of the scan)."""
    L = [(0, 0), (20, 0), (20, 5), (5, 5), (5, 15), (0, 15)]
    wall = [(2, 5), (2.5, 5), (2.5, 15), (2, 15)]
    assert geom.clear_span(L, (1, 0), [wall]) == pytest.approx(20)  # the lower arm has no wall: the projections would say 17.5
    assert geom.clear_span(L, (1, 0), [wall, [(10, 0), (10.5, 0), (10.5, 5), (10, 5)]]) == pytest.approx(10)
    assert geom.clear_span([(0, 0), (20, 0), (20, 5), (0, 5)], (1, 0), [[(10, .05), (10.5, .05), (10.5, 5), (10, 5)]]) == pytest.approx(10)  # a gap of 0.05 m under a wall is no place for a joist
    cross = [(0, 4.9), (20, 4.9), (20, 5), (0, 5)]  # a wall along the joists with a bearing wall at its end: a line inside it is no joist line
    assert geom.clear_span([(0, 0), (20, 0), (20, 5), (0, 5)], (1, 0), [[(0, 0), (.5, 0), (.5, 5), (0, 5)]], [cross]) == pytest.approx(20 - .5)
    seen = off = 0
    for i in range(40):
        c = make([ncv_lot(i) if i % 2 else rect("j%d" % i, 12 + i % 17, 25 + i, x=i) | {"polygon": [[x + (z % 7) * .5, z] for x, z in rect("j", 12 + i % 17, 25 + i)["polygon"]]}], VIENNA if i % 4 < 2 else "at_streckhof", "lot")
        b = c["buildings"][0]
        mx, warned = data.load("system", data.load("style", b["style"])["constructionSystem"])["maxSpanM"], {r["volume"] for r in b["report"] if r["kind"] == "span_over_max"}
        for sl in els(b, "slab"):
            r = raster_span(sl, els(b, "wall", parent=sl["parent"]))
            seen += 1
            off += abs(r - sl["span_m"]) > 0.5
            assert not (r > mx + 0.5 and sl["parent"].rsplit("/", 1)[0] not in warned), (sl["id"], r, mx)
    assert seen > 100 and off <= 0.03 * seen


# --- roofs ---------------------------------------------------------------------------------------------------------------------
def test_roof_parameters_come_from_the_style_one_roof_per_cap_group(block):
    b = one(rect("e", 20, 60), "at_streckhof", "fit")
    (r,) = els(b, "roof")
    bar = b["footprint"]["outer"]
    long = max(zip(bar, bar[1:] + bar[:1]), key=lambda e: math.dist(*e))
    d = r["ridge_dir"]
    assert (r["family"], r["pitchDeg"], r["eaveM"]) == ("gable", 45, 0.35) and abs(d[0] * (long[1][1] - long[0][1]) - d[1] * (long[1][0] - long[0][0])) < 1e-6
    assert geom.area(r["polygon"]) == pytest.approx(geom.area(bar)) and r["z0"] == pytest.approx(max(v["z0"] + v["height"] for v in vols(b)))
    (r,) = els(block["buildings"][0], "roof")
    assert (r["family"], r["pitchDeg"]) == ("hip", 30) and len(r["holes"]) == 1 and geom.area(r["polygon"]) == pytest.approx(3600)  # all four wings are one cap group


# --- levels, byte identity ----------------------------------------------------------------------------------------------------------
def test_mass_only_output_is_the_bv1_output_byte_for_byte(monkeypatch):
    """Hashes of the BV1 output (commit b1105cc) for its fixtures and for 12 random lots; the code of BV1 made them. Cannot see: other lots.
    The Vienna style now has a ringFallback (a front tract and a side wing where the ring of wings folds). Without it (stripped here) every hash is
    the BV1 hash. With it, only the Vienna mode lot fixtures with a narrow lot change (rects, odd, row6 and the random lots): their new hashes are
    the `/tracts` entries; every other fixture keeps its BV1 hash."""
    R = lambda i, x, z, w, d, roles=("front", "side", "rear", "side"): rect(i, w, d, roles, x=x, z=z)
    fx = {"rects": [R("r15x40", 0, 0, 15, 40), R("r30x30", 30, 0, 30, 30)],
          "odd": [{"id": "trapezoid", "polygon": [[0, 0], [24, 0], [18, 36], [4, 36]], "roles": ["front", "side", "rear", "side"]},
                  {"id": "lshape", "polygon": [[40, 0], [70, 0], [70, 14], [54, 14], [54, 40], [40, 40]], "roles": ["front", "side", "side", "side", "rear", "side"]}],
          "blocks": [R("block60", 0, 0, 60, 60, ("front", "side_street", "front", "side_street")), R("corner", 80, 0, 40, 35, ("front", "front", "side", "rear"))],
          "row6": [R("row%d" % i, 15 * i, 0, 15, 40) for i in range(6)]}
    from tests.building.test_building import LOTS
    h = lambda c: hashlib.sha256(json.dumps(c, indent=1).encode()).hexdigest()[:16]
    got = {"%s/%s/%s" % (k, s, m): h(build.city(lot.load_lots(v), {s: 1.0}, m, 0, ("mass",))) for k, v in fx.items() for s in ("at_streckhof", VIENNA) for m in ("lot", "fit")}
    got["rand12/mix"] = h(build.city(lot.load_lots(LOTS), data.parse_mix(None), None, 5, ("mass",)))
    now = {k: GOLD.get(k + "/rect13", GOLD.get(k + "/tracts", GOLD[k])) for k in got}  # /rect13: Vienna rect depth at most 13 m (lead decision 2026-12-16); the four fixtures that fit a Vienna rect
    assert got == now and {k for k in GOLD if k.endswith("/tracts")} == {"rects/%s/lot/tracts" % VIENNA, "odd/%s/lot/tracts" % VIENNA, "row6/%s/lot/tracts" % VIENNA, "rand12/mix/tracts"} and len([k for k in GOLD if k.endswith("/rect13")]) == 4
    real = data.load
    def no_fallback(kind, name):
        d = real(kind, name)
        if kind == "style":
            d["volumeTopology"].pop("ringFallback", None)
            d["footprint"]["params"].pop("rect", None)
        return d
    monkeypatch.setattr(data, "load", no_fallback)
    again = {"%s/%s/%s" % (k, s, m): h(build.city(lot.load_lots(v), {s: 1.0}, m, 0, ("mass",))) for k, v in fx.items() for s in ("at_streckhof", VIENNA) for m in ("lot", "fit")}
    again["rand12/mix"] = h(build.city(lot.load_lots(LOTS), data.parse_mix(None), None, 5, ("mass",)))
    assert again == {k: GOLD[k] for k in again}


def test_levels_option_default_has_every_level_and_mass_only_has_none():
    lots = lot.load_lots([rect("a", 30, 12.5)])
    full, sh, mid, flat = (build.city(lots, {VIENNA: 1.0}, "lot", 1, lv)["buildings"][0]
                           for lv in (build.LEVELS, ("mass", "structure", "shell"), ("mass", "structure"), ("mass",)))
    assert full["levels"] == ["mass", "structure", "shell", "facade"] and mid["levels"] == ["mass", "structure"] and "levels" not in flat
    assert {e["level"] for e in flat["elements"]} == {"mass"} and {e["level"] for e in full["elements"]} == {"mass", "structure", "shell", "facade"}
    assert [e for e in full["elements"] if e["level"] == "mass"] == flat["elements"] and [e for e in full["elements"] if e["level"] in ("mass", "structure")] == mid["elements"]
    assert [e for e in full["elements"] if e["level"] != "facade"] == sh["elements"] and "colours" not in sh and "colours" in full
    assert {e["kind"] for e in full["elements"] if e["level"] == "structure"} == {"wall", "slab", "bay", "roof"}
    assert {e["kind"] for e in full["elements"] if e["level"] == "shell"} == {"opening"}
    assert {e["kind"] for e in full["elements"] if e["level"] == "facade"} == {"facade"}
    assert all(e["id"] and e["parent"] and e["level"] == "structure" for e in full["elements"] if e["level"] == "structure")


# --- the validator sees broken structure data ------------------------------------------------------------------------------------
def test_validator_rejects_broken_structure_data(vienna):
    wall = lambda b, n=1: next(w for w in els(b, "wall", role="outer") if w["parent"].endswith("/s%d" % n))
    bad(vienna, lambda b: wall(b, 5).__setitem__("thickness", 0.75), "thickness")
    bad(vienna, lambda b: [p.__setitem__(0, p[0] + 9) for p in wall(b)["polygon"]], "inside its storey")
    bad(vienna, lambda b: [[p.__setitem__(1, p[1] + 0.2) for p in ring] for ring in (wall(b)["polygon"], wall(b)["line"])], "outer face")
    up = lambda b: next(w for w in els(b, "wall", role="outer") if w["parent"].endswith("/s2"))  # above the ground only the volume outline is tested
    bad(vienna, lambda b: [[p.__setitem__(1, p[1] + 0.2) for p in ring] for ring in (up(b)["polygon"], up(b)["line"])], "outer face")

    def thin(b):  # the polygon is moved half way to its line: still inside, still simple, but not as thick as it says
        w = wall(b)
        for i, j in ((2, 1), (3, 0)):
            w["polygon"][i] = [(x + y) / 2 for x, y in zip(w["polygon"][i], w["line"][j])]
    bad(vienna, thin, "from its line")
    bad(vienna, lambda b: els(b, "bay")[0].__setitem__("u0", 0.1), "do not tile")
    bad(vienna, lambda b: els(b, "bay", wall=els(b, "bay")[0]["wall"])[-1].__setitem__("u1", 1.0), "do not tile")
    bad(vienna, lambda b: [b["elements"].remove(x) for x in els(b, "bay", wall=els(b, "bay")[0]["wall"])], "no bays")
    bad(vienna, lambda b: b["report"].append({"kind": "bay_narrow", "wall": els(b, "bay")[0]["wall"], "width": 2.0, "min": 2.5}), "within 20 percent")
    bad(vienna, lambda b: b["elements"].remove(els(b, "slab")[1]), "needs one slab")
    bad(vienna, lambda b: els(b, "slab")[1].__setitem__("polygon", [[0, 0], [1, 0], [1, 1]]), "needs one slab")
    bad(vienna, lambda b: els(b, "bay")[1].__setitem__("u0", els(b, "bay")[1]["u0"] + 0.1), "do not tile")
    bad(vienna, lambda b: wall(b).__setitem__("height", 1.0), "full height")
    bad(vienna, lambda b: wall(b).__setitem__("bearing", not wall(b)["bearing"]), "does not follow")
    bad(vienna, lambda b: els(b, "slab")[0].__setitem__("thickness", 0.5), "slab")
    bad(vienna, lambda b: els(b, "slab")[0].__setitem__("span_m", 1.0), "span_m")
    bad(vienna, lambda b: els(b, "slab")[0].__setitem__("span_dir", [1.0, 0.0]), "across the facade edge")
    bad(vienna, lambda b: els(b, "roof")[0].__setitem__("pitchDeg", 45), "not the style")
    bad(vienna, lambda b: els(b, "roof")[0].__setitem__("polygon", [[0, 0], [5, 0], [5, 5], [0, 5]]), "cover")
    bad(vienna, lambda b: els(b, "roof")[0].__setitem__("ridge_dir", [0.6, 0.8]), "ridge direction")
    bad(vienna, lambda b: wall(b).__setitem__("level", "mass"), "level")
    bad(vienna, lambda b: b.__setitem__("levels", ["mass"]), "levels list")
    bad(vienna, lambda b: [b["elements"].remove(x) for x in els(b, "wall", role="spine", parent=b["id"] + "/v1/s2")], "span_m")


def test_the_report_cannot_hide_an_unmet_span_or_claim_a_false_one():
    c = make([rect("deep", 40, 17)], VIENNA, "lot", 1)
    bad(c, lambda b: [b["report"].remove(r) for r in list(b["report"]) if r["kind"] == "span_over_max"], "does not say so")


# --- the picture, the command line, determinism ---------------------------------------------------------------------------------
def _draw(monkeypatch, city, **kw):
    """Renders the structure picture and records what render does: (image, texts [(text, x, y)], the k of every scale bar, labels that sit on a line).
    A label sits on a line when, before it is drawn, a pixel under its box has the colour of a wall, a slab, a bay mark, an arrow or the roof line."""
    from PIL import ImageDraw
    from polyfactory.citygen.building import render
    texts, ks, touch = [], [], []
    text, bar = ImageDraw.ImageDraw.text, render._scale_bar
    colours = (render.WALL, render.WALLN, render.BAYC, render.ROOF, render.OKC)

    def spy(self, xy, t, *a, **k):
        x0, y0, x1, y1 = (round(v) for v in self.textbbox(xy, t, font=k.get("font"), anchor=k.get("anchor")))
        px = self._image.im.getpixel if hasattr(self, "_image") else self.im.getpixel
        hit = [(x, y) for x in range(x0, x1, 2) for y in range(y0, y1, 2) if 0 <= x < self.im.size[0] and 0 <= y < self.im.size[1] and any(sum(abs(p - c) for p, c in zip(self.im.getpixel((x, y))[:3], col)) < 14 for col in colours)]
        texts.append((t, xy[0], xy[1]))
        if hit:
            touch.append((t, hit[0]))
        return text(self, xy, t, *a, **k)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)
    monkeypatch.setattr(render, "_scale_bar", lambda dr, x, y, k, *a, **kk: (ks.append(k), bar(dr, x, y, k, *a, **kk))[1])
    img = render.render_structure(city, **kw)
    monkeypatch.undo()
    return img, texts, ks, touch


def test_structure_picture_has_walls_bay_marks_and_span_arrows(tmp_path, block, monkeypatch):
    from polyfactory.citygen.building import render
    near = lambda im, c, tol=90: sum(1 for p in im.convert("RGB").get_flattened_data() if sum(abs(a - b) for a, b in zip(p, c)) < tol)  # thin lines are blended with the paper
    img, texts, ks, touch = _draw(monkeypatch, block)
    img.save(tmp_path / "s.png")
    w, h = img.size
    plans, sec = img.crop((0, 0, w * 6 // 10, h)), img.crop((w * 6 // 10, 0, w, h))
    assert w > 1500 and near(plans, render.WALL) > 6000 and near(plans, render.BAYC) > 150 and near(plans, render.OKC) > 150 and near(plans, render.WALLN, 12) > 1500
    assert near(sec, render.SLAB, 12) > 500 and near(sec, render.ROOF, 30) > 40  # the section has slabs and the roof line
    notes = [t for t, _, _ in texts if t.startswith("outer walls")]
    assert len(notes) == 2 and max(float(x) for x in notes[0].split(" m")[0].split()[2:] if x != "/") > max(float(x) for x in notes[1].split(" m")[0].split()[2:] if x != "/")  # the top storey has the thinner walls
    assert len(ks) == 3 and len(set(ks)) == 1  # two plans and the section at one scale (px per m)
    assert not touch, touch  # no label sits on a line
    many, *_ = _draw(monkeypatch, make([rect("a", 30, 12.5), rect("b", 30, 12.5, x=30)], VIENNA, "lot", 1))
    assert many.size[0] == 1000 and near(many, render.ROOF) < 100 and near(many, render.OKC) < 100  # a city plan has no span arrows


def test_a_span_over_the_limit_is_red_with_a_mark_and_one_within_it_is_green(monkeypatch):
    from polyfactory.citygen.building import render
    near = lambda im, c: sum(1 for p in im.convert("RGB").get_flattened_data() if sum(abs(a - b) for a, b in zip(p, c)) < 90)
    over, texts, *_ = _draw(monkeypatch, make([rect("deep", 40, 17)], VIENNA, "lot", 1))
    w, h = over.size
    assert any(t.startswith("! ") and t.endswith("> 6") for t, _, _ in texts) and near(over.crop((0, 0, w * 6 // 10, h)), render.ROOF) > 300
    ok, texts, *_ = _draw(monkeypatch, make([rect("v", 30, 12.5)], VIENNA, "lot", 3))
    w, h = ok.size
    assert not any(t.startswith("!") for t, _, _ in texts) and near(ok.crop((0, 0, w * 6 // 10, h)), render.ROOF) < 100 and near(ok, render.OKC) > 150


def test_the_section_shows_the_spine_thickness_of_every_storey_and_the_steps_of_the_walls(storeys, monkeypatch):
    c = make([rect("v", 30, 12.5)], "t_v5", "lot", 3)
    img, texts, ks, _ = _draw(monkeypatch, c)
    want = ["storey %d: outer %g m, spine %g m" % x for x in [(1, 0.75, 0.75), (2, 0.6, 0.6), (3, 0.6, 0.6), (4, 0.45, 0.6), (5, 0.45, 0.6)]]
    assert [t for t, _, _ in texts if t.startswith("storey")] == [x for x in want]  # from the data (Friedel): written here, not computed
    assert ks[0] == ks[-1] and ks[0] >= 20  # the step of 0.15 m is at least 3 px in the section
    from PIL import Image
    dark = lambda px: sum(abs(a - b) for a, b in zip(px, (20, 20, 22))) < 90
    row = lambda y: [x for x in range(img.size[0] * 6 // 10, img.size[0]) if dark(img.getpixel((x, y)))]
    ys = [y for y in range(img.size[1]) if row(y)]
    runs = lambda y: sum(1 for x in row(y)) if y in ys else 0
    thick = sorted({runs(y) for y in range(ys[0] + 3, ys[-1] - 3, 4)})
    assert len(thick) >= 3  # the number of black pixels per row steps from storey to storey (0.45, 0.6, 0.75 m walls)


def test_command_line_levels_and_structure_picture(tmp_path):
    f = tmp_path / "l.json"
    f.write_text(json.dumps([rect("a", 30, 12.5)]))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    run = lambda *a: subprocess.run([sys.executable, "-m", "polyfactory.citygen.building", *a], capture_output=True, text=True, env=env)
    r = run("build", str(f), "-o", str(tmp_path / "o.json"), "--style", VIENNA, "--mode", "lot", "--structure-png", str(tmp_path / "s.png"))
    assert r.returncode == 0 and (tmp_path / "s.png").stat().st_size > 5000 and run("check", str(tmp_path / "o.json")).stdout.strip() == "ok", r.stderr + r.stdout
    run("build", str(f), "-o", str(tmp_path / "m.json"), "--style", VIENNA, "--mode", "lot", "--levels", "mass")
    assert "structure" not in (tmp_path / "m.json").read_text()


def test_structure_is_deterministic_and_does_not_depend_on_the_other_lots():
    lots = [rect("a%d" % i, 12.5 + i, 30, x=40 * i) for i in range(4)]
    a = build.city(lot.load_lots(lots), {VIENNA: 1.0}, "lot", 2)
    assert json.dumps(a) == json.dumps(build.city(lot.load_lots(lots[::-1]), {VIENNA: 1.0}, "lot", 2))
    assert json.dumps(a["buildings"][2]) == json.dumps(build.city(lot.load_lots([lots[2]]), {VIENNA: 1.0}, "lot", 2)["buildings"][0])


def test_a_taller_building_owns_the_party_wall_above_its_lower_neighbour(storeys):
    """BV3b audit fix 3: the smaller lot id builds the party wall up to its own height; a taller neighbour with the bigger id builds the part above as a
    bare fire wall (before: storey 6 of arc15 b:main:L:2 beside L:1 had an open side of 18 m). Cannot see a wall that is thinner than it says."""
    at = lambda b: sorted({int(x["parent"].rsplit("/s", 1)[1]) for x in party(b) if all(abs(p[0] - 40) < 1e-6 for p in x["line"])})
    for lo_first, want in ((True, ([1, 2, 3], [4, 5])), (False, ([1, 2, 3, 4, 5], []))):
        c = make([rect("r0", 40, 14, style="t_v3" if lo_first else "t_v5"), rect("r1", 40, 14, x=40, style="t_v5" if lo_first else "t_v3")], None, "lot", 3)
        b0, b1 = c["buildings"]
        assert check.errors(c) == [] and (at(b0), at(b1)) == want
        assert [r["storeys"] for r in b1["report"] if r["kind"] == "party_shared"] == [[1, 2, 3]]  # r1 shares the storeys that r0 covers (lower, or all of its own)
    c = make([rect("r0", 40, 14, style="t_v3"), rect("r1", 40, 14, x=40, style="t_v5")], None, "lot", 3)
    b1 = c["buildings"][1]
    b1["elements"] = [e for e in b1["elements"] if not (e["kind"] == "wall" and e.get("party") and e["parent"].endswith("/s5"))]  # the open side the audit found
    assert any("s5" in e and "gap" in e for e in check.errors(c)), check.errors(c)
    c = make([rect("r0", 40, 14, style="t_v3"), rect("r1", 40, 14, x=40, style="t_v5")], None, "lot", 3)
    c["buildings"][1]["report"].append({**c["buildings"][0]["report"][0], "kind": "party_shared", "volume": "b:r1/v1", "piece": 1, "line": [[40, 0], [40, 14]], "owner": "b:r0", "storeys": [4]})
    assert any("party_shared says" in e for e in check.errors(c))  # r0 stops at storey 3
