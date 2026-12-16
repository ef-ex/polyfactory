"""BV3a tests: the shell level (openings) and the roofs per top height. Each check was seen red under a mutation (see the BV3a report)."""
import copy
import math
import random

import pytest

from polyfactory.citygen.building import build, check, data, geom, lot, shell
from tests.building.test_building import make, rect
from tests.building.test_structure import VIENNA, bad, els

EINHOF = "at_streckhof"


@pytest.fixture(scope="module")
def row():
    """Four 14 by 32 Vienna lots side by side (front tract and side wing, party walls between them)."""
    c = make([rect("r%d" % i, 14, 32, x=14 * i) for i in range(4)], VIENNA, "lot", 0)
    assert check.errors(c) == []
    return c


def tall_einhof():
    """A Streckhof whose dwelling has 2 storeys and stable and barn 1 (a test variant of the style: the Streckhof has one storey since the BV3a
    audit fix, but a roof per top height is still the rule for every style)."""
    style = copy.deepcopy(data.load("style", EINHOF))
    style["volumeTopology"]["volumes"][0]["storeys"] = 2
    real = data.load
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(data, "load", lambda k, n: style if (k, n) == ("style", EINHOF) else real(k, n))
        return make([rect("e", 20, 60)], EINHOF, "fit", 0)


def test_a_roof_starts_on_the_walls_under_it_and_has_no_gable_where_a_taller_part_stands():
    b = tall_einhof()["buildings"][0]
    top = lambda v: v["z0"] + v["height"]
    rs = els(b, "roof")
    assert sorted(r["z0"] for r in rs) == [3.3, 6.6]
    for r in rs:  # the volumes under a roof have their top at its z0
        under = [v for v in els(b, "volume") if geom.contains([tuple(p) for p in r["polygon"]], [tuple(p) for p in v["polygon"]])]
        assert under and all(abs(top(v) - r["z0"]) < 1e-9 for v in under)
    low = min(rs, key=lambda r: r["z0"])
    (i,) = low["abut"]
    a, c = low["polygon"][i], low["polygon"][(i + 1) % len(low["polygon"])]
    dwell = next(v for v in els(b, "volume") if v["storeys"] == 2)
    assert all(min(math.dist(p, q) for q in dwell["polygon"]) < 1e-9 for p in (a, c))  # the edge against the taller dwelling
    assert max(rs, key=lambda r: r["z0"])["abut"] == []


def test_a_roof_with_every_edge_on_a_party_line_is_a_hip_roof_without_overhang():
    """Re-check of the BV3a fixes: when every outline edge abuts (no street edge, as on lot c001 between two curved neighbours), the roof cannot
    end in fire walls only. It is a hip roof (enclosed, abut empty), as the asset builds it. Cannot see: the geometry (the hython checks build lot
    c001 of tests/building/cases/bv3a_lots.json)."""
    c = make([rect("a", 14, 20, roles=("side",) * 4)], VIENNA, "lot", 0)
    (r,) = els(c["buildings"][0], "roof")
    assert (r.get("enclosed"), r["abut"]) == (True, []) and check.errors(c) == []
    (r,) = els(make([rect("b", 14, 20)], VIENNA, "lot", 0)["buildings"][0], "roof")  # a street edge: the roof keeps its fire walls
    assert not r.get("enclosed") and len(r["abut"]) == 2


def test_a_roof_edge_on_a_party_line_abuts_and_no_street_edge_does(row):
    """Row houses: the roof ends in a fire wall gable on the side lot edges (party walls), never on the street front."""
    for b, l in zip(row["buildings"], row["lots"]):
        (r,) = els(b, "roof")
        on = lambda e, roles: any(all(geom.point_seg(p, *le) < 1e-9 for p in e) for le, role in zip(geom.edges([tuple(p) for p in l["polygon"]]), l["roles"]) if role in roles)
        ed = geom.edges([tuple(p) for p in r["polygon"]])
        assert r["abut"] and all(on(ed[i], ("side",)) for i in r["abut"])
        assert all(i in r["abut"] for i, e in enumerate(ed) if on(e, ("side",))) and not any(on(ed[i], ("front",)) for i in r["abut"])


def test_one_opening_per_bay_per_storey_on_facade_walls_none_on_party_walls_or_joints(row):
    for c in (row, tall_einhof()):
        for b in c["buildings"]:
            ops = els(b, "opening")
            walls = {w["id"]: w for w in els(b, "wall")}
            dropped = {(r["wall"], i) for r in b["report"] if r["kind"] == "opening_dropped" for i in r["bays"]}
            assert all(walls[o["parent"]]["role"] == "outer" and not walls[o["parent"]].get("party") for o in ops)
            for w in walls.values():
                if w["role"] != "outer" or w.get("party"):
                    continue
                vid = w["id"].rsplit("/s", 1)[0]
                k = w["id"].rsplit("/w", 1)[1]
                bays = els(b, "bay", parent=vid)
                bays = [x for x in bays if x["id"].startswith("%s/w%s/" % (vid, k))]
                mine = {int(o["id"].rsplit("/o", 1)[1]) for o in ops if o["parent"] == w["id"]}
                if mine or any((w["id"], x["index"]) in dropped for x in bays):
                    assert mine | {i for (wid, i) in dropped if wid == w["id"]} == {x["index"] for x in bays}
            assert sum(o["type"] == "door" for o in ops) == 1
    party = [w for b in row["buildings"] for w in els(b, "wall") if w.get("party")]
    assert party and not any(o["parent"] == w["id"] for b in row["buildings"] for o in els(b, "opening") for w in party)
    b = tall_einhof()["buildings"][0]
    joint = b["id"] + "/v1/s2/w3"  # the upper wall of the dwelling over the stable: an outer wall with bays, but it faces the stable roof
    assert els(b, "wall", id=joint) and els(b, "bay", parent=b["id"] + "/v1") and not [o for o in els(b, "opening") if o["parent"] == joint]


def test_openings_are_centred_on_their_bay_with_the_style_size_and_the_door_is_on_the_front(row):
    style = data.load("style", VIENNA)
    for b in row["buildings"]:
        by = {e["id"]: e for e in b["elements"]}
        for o in els(b, "opening"):
            bay, w = by[o["bay"]], by[o["parent"]]
            s = by[w["parent"]]
            spec = shell.size(style, o["type"], s["number"])
            assert abs((o["u0"] + o["u1"]) / 2 - (bay["u0"] + bay["u1"]) / 2) < 1e-9 and abs(o["u1"] - o["u0"] - spec["widthM"]) < 1e-9
            assert abs(o["z0"] - (s["z0"] + by[s["id"] + "/slab"]["thickness"] + spec["sillM"])) < 1e-9
        (door,) = [o for o in els(b, "opening") if o["type"] == "door"]
        w = by[door["parent"]]
        assert by[w["parent"]]["number"] == 1 and all(abs(p[1]) < 1e-9 for p in w["line"])  # on the street front (z = 0)
        mid = math.dist(*w["line"]) / 2
        bays = [x for x in els(b, "bay") if x["wall"].rsplit("/s", 1)[0] == w["id"].rsplit("/s", 1)[0] and x["id"].split("/w")[-1].split("/")[0] == w["id"].rsplit("/w", 1)[1]]
        assert abs((door["u0"] + door["u1"]) / 2 - mid) <= min(abs((x["u0"] + x["u1"]) / 2 - mid) for x in bays) + 1e-9


def test_sizes_come_from_the_style_data_not_from_code(monkeypatch):
    load, edit = data.load, {}
    def styled(kind, name):
        s = load(kind, name)
        if kind == "style":
            s["openings"]["window"].update(edit)
        return s
    monkeypatch.setattr(data, "load", styled)
    edit.update(widthM=0.5, byStorey={"2": {"widthM": 0.7}})
    b = make([rect("v", 30, 12.5)], VIENNA, "lot", 3)["buildings"][0]
    by = {e["id"]: e for e in b["elements"]}
    w = {by[by[o["parent"]]["parent"]]["number"]: round(o["u1"] - o["u0"], 6) for o in els(b, "opening", type="window")}
    assert w[2] == 0.7 and {v for k, v in w.items() if k != 2} == {0.5}
    edit.update(heightM=3.0, byStorey={"1": {"heightM": 2.4}})  # 0.3 slab + 0.9 sill + 3.0 is over a 3.5 m storey, the 4.2 m ground storey holds it
    c = make([rect("v", 30, 12.5)], VIENNA, "lot", 3)
    b, by = c["buildings"][0], {e["id"]: e for e in c["buildings"][0]["elements"]}
    assert check.errors(c) == [] and {by[by[o["parent"]]["parent"]]["number"] for o in els(b, "opening")} == {1}
    assert {r["why"] for r in b["report"] if r["kind"] == "opening_dropped"} >= {"top"}
    edit.update(heightM=2.0, widthM=2.7, byStorey={})  # wider than a bay of 2.5 to 3 m less the margin: only bays over 2.75 m keep a window
    c = make([rect("v", 30, 12.5)], VIENNA, "lot", 3)
    ops = els(c["buildings"][0], "opening", type="window")
    assert check.errors(c) == [] and "bay" in {r["why"] for r in c["buildings"][0]["report"] if r["kind"] == "opening_dropped"}
    assert not any(x is not o and x["parent"] == o["parent"] and x["u0"] < o["u1"] + shell.MARGIN - 1e-9 and o["u0"] < x["u1"] + shell.MARGIN - 1e-9 for o in ops for x in ops)


def test_no_hole_cuts_a_corner_or_its_neighbour_or_the_wall_top_on_random_lots():
    rnd = random.Random(7)
    lots = []
    for i in range(30):
        w, d, sh = rnd.uniform(12, 40), rnd.uniform(12, 40), rnd.uniform(-6, 6)
        lots.append({"id": "q%d" % i, "polygon": [[0, 0], [w, 0], [w + sh, d], [sh, d]]})
    for style in (VIENNA, EINHOF):
        for mode in ("lot", "fit"):
            c = build.city(lot.load_lots([dict(l) for l in lots]), {style: 1.0}, mode, 1)
            assert check.errors(c) == []
            for b in c["buildings"]:
                by = {e["id"]: e for e in b["elements"]}
                for o in els(b, "opening"):
                    w = by[o["parent"]]
                    (a, e), p = w["line"], w["polygon"]
                    u = ((e[0] - a[0]) / math.dist(a, e), (e[1] - a[1]) / math.dist(a, e))
                    ends = [u[0] * (q[0] - a[0]) + u[1] * (q[1] - a[1]) for q in (p[3], p[2])]
                    assert max(0, ends[0]) + shell.MARGIN - 1e-6 <= o["u0"] < o["u1"] <= min(math.dist(a, e), ends[1]) - shell.MARGIN + 1e-6
                    assert o["z0"] + o["height"] <= w["z0"] + w["height"] - shell.MARGIN + 1e-6
                    assert not any(x is not o and x["parent"] == o["parent"] and x["u0"] < o["u1"] + shell.MARGIN - 1e-6 and o["u0"] < x["u1"] + shell.MARGIN - 1e-6 for x in els(b, "opening"))


def test_validator_rejects_broken_shell_data(row):
    first = lambda b: els(b, "opening")[0]
    bad(row, lambda b: first(b).__setitem__("u0", first(b)["u0"] + 0.1), "centred on its bay")
    bad(row, lambda b: first(b).__setitem__("height", 1.0), "centred on its bay")
    bad(row, lambda b: b["elements"].remove(first(b)), "one per bay")
    bad(row, lambda b: [o.__setitem__("type", "door") for o in els(b, "opening")[:2]], "one door")
    bad(row, lambda b: first(b).__setitem__("parent", els(b, "wall", party=True)[0]["id"]), "facade wall")
    bad(row, lambda b: first(b).__setitem__("level", "structure"), "level")
    bad(row, lambda b: b["levels"].remove("shell"), "no shell level")


def heads_under_eave(c, gap):
    """(opening id, head, limit) of every opening on a top-storey wall whose head is less than gap under the eave edge of the roof over its volume
    (roof z0 minus eaveM x tan(pitch)). Cannot see: an opening of a lower storey (no roof edge is near it)."""
    bad = []
    for b in c["buildings"]:
        by = {e["id"]: e for e in b["elements"]}
        for o in els(b, "opening"):
            v = by[by[by[o["parent"]]["parent"]]["parent"]]
            for r in els(b, "roof"):
                if abs(r["z0"] - v["z0"] - v["height"]) < 1e-9 and geom.contains([tuple(p) for p in r["polygon"]], [tuple(p) for p in v["polygon"]]):
                    limit = r["z0"] - r["eaveM"] * math.tan(math.radians(r["pitchDeg"])) - gap
                    if o["z0"] + o["height"] > limit + 1e-9:
                        bad.append((o["id"], o["z0"] + o["height"], limit))
    return bad


def test_streckhof_openings_stay_0_3_m_under_the_eave_edge_with_two_street_windows_and_the_yard_door_in_the_middle():
    """The measured Streckhof (MEASURED.md 3): every head at least 0.3 m under the eave edge (audit M2), two windows of 0.75 x 1.0 on the street
    gable, the door 1.10 x 2.10 in the middle bay of a long side. 60 random lots, both modes."""
    rnd = random.Random(4)
    lots = [rect("s%d" % i, rnd.uniform(12, 40), rnd.uniform(25, 70), x=80 * i) for i in range(60)]
    for mode in ("fit", "lot"):
        c = make(lots, EINHOF, mode, 0)
        assert check.errors(c) == []
        assert heads_under_eave(c, 0.3) == []
        for b in c["buildings"]:
            if not b["footprint"] or mode == "lot":
                continue
            by = {e["id"]: e for e in b["elements"]}
            street = [o for o in els(b, "opening") if all(abs(p[1]) < 1e-6 + 2.0 for p in by[o["parent"]]["line"]) and o["type"] == "window"]
            assert len(street) == 2 and all((o["width"], o["height"], round(o["z0"], 9)) == (0.75, 1.0, 1.0) for o in street), b["id"]
            (door,) = [o for o in els(b, "opening") if o["type"] == "door"]
            w = by[door["parent"]]
            assert (door["width"], door["height"]) == (1.1, 2.1) and abs(w["line"][0][0] - w["line"][1][0]) < 1e-6  # a long side, not the gable
            assert abs((door["u0"] + door["u1"]) / 2 / math.dist(*w["line"]) - 0.5) < 0.15  # the middle bay


def test_vienna_top_storey_heads_leave_the_cornice_zone_and_window_sizes_follow_the_storey():
    """High Gruenderzeit (MEASURED.md 2): every top-storey hole ends at least corniceZoneM (1.5 m, the Hauptgesims) under the wall top (audit M3),
    and the window heights follow byStorey (taller in storeys 2 and 3, lower at the top). Cannot see: the cornice itself (BV3b)."""
    style = data.load("style", VIENNA)
    zone = style["corniceZoneM"]
    rnd = random.Random(5)
    lots = [rect("v%d" % i, rnd.uniform(13, 40), rnd.uniform(14, 45), x=60 * i) for i in range(30)]
    c = make(lots, VIENNA, "lot", 0)
    assert check.errors(c) == []
    tops, heights = 0, {}
    for b in c["buildings"]:
        by = {e["id"]: e for e in b["elements"]}
        for o in els(b, "opening"):
            w = by[o["parent"]]
            s, v = by[w["parent"]], by[by[w["parent"]]["parent"]]
            heights.setdefault(s["number"] if s["number"] < v["storeys"] else "top", set()).add(o["height"] if o["type"] == "window" else None)
            if s["number"] == v["storeys"]:
                tops += 1
                assert s["z0"] + w["height"] - (o["z0"] + o["height"]) >= zone - 1e-9, o["id"]
    assert tops > 100 and heights["top"] == {1.4} and heights[2] == {2.5} and heights[3] == {2.6}


def test_the_builder_and_the_check_choose_the_same_door_bay_on_lots_given_in_millimetres():
    """Re-check of the BV3a fixes: on L lots with coordinates in mm, the two middle bays of an even count lie exactly the same distance from the
    middle, and a rounding step (round to 1e-6) split that tie differently before and after build.clean, so the check moved the door by one bay.
    Cannot see: a tie closer than 1e-6 m between two walls of different length (it counts as equal)."""
    rnd = random.Random(1)
    lots = []
    for i in range(30):
        w, d = rnd.uniform(14, 30), rnd.uniform(20, 40)
        nw, nd = rnd.uniform(0.3, 0.6) * w, rnd.uniform(0.3, 0.6) * d
        q = [(0, 0), (w, 0), (w, d - nd), (w - nw, d - nd), (w - nw, d), (0, d)]
        lots.append({"id": "l%02d" % i, "polygon": [[round(2600 + 40 * i + x, 3), round(2600 + z, 3)] for x, z in q]})
    assert check.errors(make(lots, EINHOF, "lot", 0)) == []
