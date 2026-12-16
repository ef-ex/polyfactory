"""BV3b tests: the facade level (bands, cornices and the kit pieces of every opening) and its validator. Each check was seen red under a mutation
(the BV3b report lists them). Cannot see: the geometry (hython_checks.py builds it) and the look."""
import copy
import random

import pytest

from polyfactory.citygen.building import check, data, facade
from tests.building.test_building import make, rect
from tests.building.test_houdini import random_lots
from tests.building.test_structure import VIENNA, bad, els

STRECK = "at_streckhof"


@pytest.fixture(scope="module")
def row():
    """Four 14 by 32 Vienna lots side by side: party walls between them, five storeys, a courtyard wing."""
    return make([rect("r%d" % i, 14, 32, x=14 * i) for i in range(4)], VIENNA, "lot", 0)


@pytest.fixture(scope="module")
def block():
    """A 60 by 60 Vienna courtyard block on four streets: the bands run round every corner."""
    return make([rect("blk", 60, 60, roles=("front", "side_street", "front", "side_street"))], VIENNA, "lot", 0)


def parts(b, oid):
    return {e["id"][len(oid) + 1:]: e for e in els(b, "facade") if e["parent"] == oid}


def test_generated_cities_are_valid_in_both_styles_and_both_modes():
    """The validator finds nothing on 40 random lots per style and mode (the 300-lot sweep and arc15 run in the report)."""
    lots = random_lots(40, random.Random(5))
    for style in (VIENNA, STRECK):
        for mode in ("lot", "fit"):
            c = make(lots, style, mode, 2)
            assert sum(len(els(b, "facade")) for b in c["buildings"]) > 0
            assert check.errors(c) == [], (style, mode, check.errors(c)[:3])


def test_the_storey_rules_of_the_high_gruenderzeit(row):
    """The Beletage (storey 3) has the balustrade and the pediment on brackets, storey 4 the segment hood (and no apron: the pediment below takes
    the room up to its sill), the top storey no crown (and no surround: its head would cover the hole under the cornice), storey 2 an apron and a keystone, the ground storey a keystone and no apron (MEASURED.md A11
    to A13, WB133)."""
    b = row["buildings"][1]
    vid = b["id"] + "/v1"
    want = {1: {"frame", "sash.l", "sash.r", "sash.t", "surround", "sill", "keystone"},
            2: {"frame", "sash.l", "sash.r", "sash.t", "surround", "sill", "keystone", "apron"},
            3: {"frame", "sash.l", "sash.r", "sash.t", "surround", "sill", "apron", "hood", "bracket.l", "bracket.r"},
            4: {"frame", "sash.l", "sash.r", "sash.t", "surround", "sill", "hood", "bracket.l", "bracket.r"},  # the pediment below fills the room
            5: {"frame", "sash.l", "sash.r", "sash.t", "sill", "apron"}}  # 0.05 m under the main cornice: no room for the surround's head
    for n, names in want.items():
        o = next(o for o in els(b, "opening", type="window") if o["parent"].startswith("%s/s%d/" % (vid, n)))
        got = parts(b, o["id"])
        assert set(got) == names, (n, sorted(got))
    o3 = next(o for o in els(b, "opening") if o["parent"].startswith(vid + "/s3/"))
    assert parts(b, o3["id"])["hood"]["module"] == "hood_pediment" and parts(b, o3["id"])["apron"]["module"] == "balustrade"
    o4 = next(o for o in els(b, "opening") if o["parent"].startswith(vid + "/s4/"))
    assert parts(b, o4["id"])["hood"]["module"] == "hood_segment"
    door = next(o for o in els(b, "opening", type="door"))
    assert set(parts(b, door["id"])) == {"surround", "keystone", "leaf.l", "leaf.r", "fanlight"}


def test_the_crown_below_and_the_apron_above_stack_without_overlap(row):
    """In one window column the crown of a storey ends where the band or the apron of the storey above begins. The hood is cut down to the room
    it has: storey 4's segment hood of 1.0 m nominal ends at the gurt band under the top storey."""
    b = row["buildings"][1]
    vid = b["id"] + "/v1"
    col = {n: parts(b, "%s/s%d/w1/o2" % (vid, n)) for n in range(1, 6)}
    top = lambda ps: max(p["z0"] + p["height"] for p in ps.values())
    bottom = lambda ps: min(p["z0"] for p in ps.values())
    for n in range(1, 5):
        assert top(col[n]) <= bottom(col[n + 1]) + 1e-9, n
    assert col[4]["hood"]["height"] < facade.kit("gruenderzeit_high")["modules"]["hood_segment"]["pc_size"][1] - 0.1  # cut down to the gurt band
    assert check.errors(row) == []


def test_bands_stop_at_fire_walls_and_run_round_street_corners(row, block):
    """A row house's street bands end at both party walls (no prev or next); the block's bands join at all four outer corners."""
    b = row["buildings"][1]
    front = [e for e in els(b, "facade", part="band") if e["wall"].endswith("/v1/s2/w1")]  # the street wall between the two party walls
    assert len(front) == 1 and all(e["prev"] is None and e["next"] is None for e in front)
    assert not any(by_wall(b, e).get("party") for e in els(b, "facade", part="band"))
    bb = block["buildings"][0]
    ring = [e for e in els(bb, "facade", part="band") if e["module"] == "main_cornice" and facade.wall_index(e["wall"]) <= 4]
    joined = [e for e in ring if e["next"]]
    assert len(joined) >= 4 and all(next(f for f in ring if f["id"] == e["next"])["prev"] == e["id"] for e in joined)


def by_wall(b, e):
    return next(w for w in els(b, "wall") if w["id"] == e["wall"])


def test_the_streckhof_has_straight_hoods_a_plinth_and_the_eave_band():
    c = make([rect("e", 20, 60)], STRECK, "fit", 0)
    b = c["buildings"][0]
    assert {e["module"] for e in els(b, "facade", part="hood")} == {"hood_straight"}
    assert {e["module"] for e in els(b, "facade", part="band")} == {"plinth", "eave"}
    pal = data.load("style", STRECK)["facade"]["palette"]
    assert b["colours"]["name"] in [w["name"] for w in pal["walls"]] and b["colours"]["plinth"] in [p["rgb"] for p in pal["plinths"]]


def test_the_wall_colour_is_drawn_by_lot_and_seed():
    lots = [rect("c%d" % i, 14, 32, x=20 * i) for i in range(12)]
    names = {b["colours"]["name"] for b in make(lots, VIENNA, "lot", 0)["buildings"]}
    assert names == {"light grey", "beige", "pale yellow"}
    assert [b["colours"] for b in make(lots, VIENNA, "lot", 0)["buildings"]] == [b["colours"] for b in make(lots, VIENNA, "lot", 0)["buildings"]]


def test_validator_rejects_broken_facade_data(row, block):
    one = lambda b, part, k=0: [e for e in els(b, "facade", part=part)][k]
    bad(row, lambda b: one(b, "hood").__setitem__("u", one(b, "hood")["u"] + 0.05), "centred")
    bad(row, lambda b: one(b, "sill").__setitem__("u", one(b, "sill")["u"] - 0.05), "centred")
    bad(row, lambda b: one(b, "keystone").__setitem__("u", -0.5), "not on its wall")
    bad(row, lambda b: one(b, "frame").__setitem__("z0", one(b, "frame")["z0"] - 0.3), "its hole")
    bad(row, lambda b: one(b, "apron").__setitem__("z0", one(b, "apron")["z0"] - 1.0), "overlaps")
    s4hood = lambda b: next(e for e in els(b, "facade", part="hood") if "/s4/" in e["id"])  # a gurt band lies above it (6 m up at most)
    bad(row, lambda b: s4hood(b).__setitem__("height", 6.0), "crosses the band")
    no_sash = lambda b, o: b["elements"].__setitem__(slice(None), [e for e in b["elements"] if not (e["kind"] == "facade" and e["part"] == "sash" and e["parent"] == o)])
    bad(row, lambda b: no_sash(b, one(b, "sash")["parent"]), "needs")
    bad(row, lambda b: b["elements"].remove(next(e for e in els(b, "facade", part="hood"))), "not the ones the style")
    bad(row, lambda b: one(b, "band").__setitem__("gaps", []), "gaps")
    bad(row, lambda b: b["colours"].__setitem__("wall", [1, 0, 0]), "colours")
    bad(row, lambda b: [e.__setitem__("height", 1.6) for e in els(b, "facade", part="band") if e["module"] == "main_cornice"], "height of its module")
    bad(block, lambda b: next(e for e in els(b, "facade", part="band") if e["next"]).__setitem__("next", None), "continues it")
    bad(block, lambda b: next(e for e in els(b, "facade", part="band") if e["next"]).__setitem__("z0", 0.3), "does not continue it")
    party = lambda b: next(w for w in els(b, "wall") if w.get("party"))
    bad(row, lambda b: one(b, "band").__setitem__("wall", party(b)["id"]), "not a band on the outer face")


def test_validator_sees_a_module_over_the_legal_limit(row, monkeypatch):
    """A module deeper than the BO1883 limit without overLimit is an error; the shipped kits state their reasons (Sockel 0.20 m, decoration
    0.10 m, FACADE_RESEARCH A3.2)."""
    k = copy.deepcopy(facade.kit("gruenderzeit_high"))
    k["modules"]["keystone"]["solids"][0]["z"] = [0, 0.3]
    monkeypatch.setattr(facade, "kit", lambda name: k if name == "gruenderzeit_high" else facade.kit.__wrapped__(name))
    errs = check.errors(copy.deepcopy(row))
    assert any("over the limit" in e and "keystone" in e for e in errs), errs[:3]
