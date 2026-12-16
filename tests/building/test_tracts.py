"""BV2 fix: a narrow deep Vienna lot is a front tract, a side wing and a courtyard (not one block), and the Mittelmauer runs parallel to the
facade of its tract. Every number here is measured from the raw lot and the output, never with the builder's own functions."""
import json
import math
import random
from pathlib import Path

import pytest

from polyfactory.citygen.building import build, check, data, geom, lot
from tests.building.test_building import make, one, rect, vols
from tests.building.test_structure import bad, els

VIENNA = "at_vienna_perimeter"
D = 12.0  # the tract depth of the style (courtyardDepthM, Fierro 2023)


def kinds(b):
    return [r["kind"] for r in b["report"]]


def grounds(b):
    return [v for v in vols(b) if v["z0"] == 0]


def extent(poly, d):
    t = [p[0] * d[0] + p[1] * d[1] for p in poly]
    return max(t) - min(t)


def width(poly):
    """The least width of a polygon, by scanning every 0.05 degree (written apart from geom.feret, which walks the edges; the scan is 0.02 m too wide at most)."""
    return min(extent(poly, (math.cos(math.radians(a / 20)), math.sin(math.radians(a / 20)))) for a in range(3600))


def front_dir(raw):
    """The unit direction of the longest edge with role front, from the raw lot (counter-clockwise)."""
    P, R = raw["polygon"], raw["roles"]
    a, b = max(((P[i], P[(i + 1) % len(P)]) for i in range(len(P)) if R[i] == "front"), key=lambda e: math.dist(*e))
    return ((b[0] - a[0]) / math.dist(a, b), (b[1] - a[1]) / math.dist(a, b))


def deep_blocks(b, raw):
    """Ground volumes with a corner farther than two tracts from the street front and wider than one tract: blocks with no courtyard."""
    P, R = raw["polygon"], raw["roles"]
    F = [(P[i], P[(i + 1) % len(P)]) for i in range(len(P)) if R[i] == "front"]
    return [v["id"] for v in grounds(b) if max(min(geom.point_seg(tuple(p), *f) for f in F) for p in v["polygon"]) > 2 * D + 1e-6 and width(v["polygon"]) > D + 0.03]


def test_a_narrow_deep_lot_is_a_front_tract_a_side_wing_and_an_open_courtyard():
    raw = rect("n", 13.5, 32)
    c = make([raw], VIENNA, "lot", 3)
    b = c["buildings"][0]
    front, wing = sorted(grounds(b), key=lambda v: min(p[1] for p in v["polygon"]))
    assert check.errors(c) == [] and kinds(b).count("courtyard_l") == 1 and "courtyard_none" not in kinds(b)
    assert geom.area(front["polygon"]) == pytest.approx(13.5 * D) and max(p[1] for p in front["polygon"]) == pytest.approx(D)  # the front tract: the full width, 12 m deep
    xs = sorted({p[0] for p in wing["polygon"]})
    assert xs in ([0.0, 7.0], [6.5, 13.5]) and min(p[1] for p in wing["polygon"]) == pytest.approx(D) and max(p[1] for p in wing["polygon"]) == pytest.approx(32)  # the wing steps by 0.5 m from 12 m: 7.5 m leaves a court of exactly 6 m, which is not wider than 6 m, so 7.0 m
    assert geom.area(wing["polygon"]) == pytest.approx(7.0 * 20)
    fp = b["footprint"]
    assert fp["holes"] == [] and len(fp["outer"]) == 6 and geom.area(fp["outer"]) == pytest.approx(13.5 * D + 7.0 * 20)  # an L, the courtyard is open at the rear
    assert 13.5 * 32 - geom.area(fp["outer"]) == pytest.approx(6.5 * 20)  # the open court beside the wing: 130 m2, over the 64 m2 of the style
    entry = next(r for r in b["report"] if r["kind"] == "courtyard_l")
    assert (entry["tractM"], entry["wingM"]) == (D, 7.0)
    wide = one(rect("w", 28, 40), VIENNA, "lot", 3)  # a wider lot: the wing is as deep as the tract, 12 by 28 m
    assert sorted(geom.area(v["polygon"]) for v in grounds(wide)) == pytest.approx([336, 336])


def test_a_lot_too_narrow_or_too_short_for_a_wing_gets_the_front_tract_alone_and_the_rest_stays_open():
    b = one(rect("n", 10, 32), VIENNA, "lot", 3)  # 10 m is less than a 5 m wing and a 6 m court
    assert [v["polygon"] for v in grounds(b)] and len(grounds(b)) == 1 and geom.area(grounds(b)[0]["polygon"]) == pytest.approx(10 * D)
    assert "front_only" in kinds(b) and "courtyard_l" not in kinds(b) and geom.area(b["footprint"]["outer"]) == pytest.approx(10 * D)
    short = one(rect("s", 30, 24), VIENNA, "lot", 3)  # 12 m of tract, 12 m left: a wing needs a court of 64 m2 and 6 m beside it
    assert len(grounds(short)) == 2 and "courtyard_l" in kinds(short)
    short = one(rect("s", 20, 24), VIENNA, "lot", 3)  # a wing of 5 m leaves a court of 15 by 12 m, enough. 20 by 24 is an L
    assert "courtyard_l" in kinds(short)
    tiny = one(rect("t", 8, 24), VIENNA, "lot", 3)  # 8 by 12 m behind the tract is a court (6 m wide, 96 m2), no wing fits next to it
    assert "front_only" in kinds(tiny)


def test_the_full_lot_is_built_only_when_nothing_is_left_behind_the_front_tract_for_a_courtyard():
    for d in (17, 17.9, 9, 12):  # under 12 + 6 m the rest is no courtyard, a lot not deeper than the tract is all tract
        b = one(rect("f", 30, d), VIENNA, "lot", 3)
        assert kinds(b).count("courtyard_none") == 1 and len(grounds(b)) == 1 and geom.area(grounds(b)[0]["polygon"]) == pytest.approx(30 * d), d
    for d in (18.1, 20):
        assert "courtyard_none" not in kinds(one(rect("f", 30, d), VIENNA, "lot", 3)), d


def test_the_wing_stands_on_the_street_side_when_there_is_one_and_the_side_is_drawn_by_the_seed():
    street = [rect("c", 30, 40, ("front", "side_street", "rear", "side"))] * 1
    for seed in range(6):  # the side_street edge is edge 1, at x = 30
        b = one(street[0], VIENNA, "lot", seed)
        assert next(r for r in b["report"] if r["kind"] == "courtyard_l")["wingEdge"] == 1
    sides = {next(r for r in one(rect("c", 30, 40), VIENNA, "lot", s)["report"] if r["kind"] == "courtyard_l")["wingEdge"] for s in range(12)}
    assert sides == {1, 3}  # both party walls get a wing for some seed
    assert one(rect("c", 30, 40), VIENNA, "lot", 4) == one(rect("c", 30, 40), VIENNA, "lot", 4)


def narrow_lot(i):
    """A random narrow deep lot: 7 to 22 m wide, 20 to 70 m deep, the sides sheared up to 20 percent, rotated."""
    r = random.Random(7000 + i)
    w, d = r.uniform(7, 22), r.uniform(20, 70)
    s, t = r.uniform(0.8, 1.2), r.uniform(-0.1, 0.1) * w
    a = r.uniform(0, 2 * math.pi)
    pts = [(0, 0), (w, 0), (w * s + t, d), (t, d)]
    return {"id": "nar%d" % i, "polygon": [[x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)] for x, y in pts], "roles": ["front", "side", "rear", "side"]}


ARC15 = json.loads((Path(__file__).parent / "cases" / "arc15_lots.json").read_text())


def test_no_vienna_lot_is_one_deep_block_on_the_arc15_network_or_on_random_narrow_deep_lots():
    raws = [narrow_lot(i) for i in range(60)] + lot.load_lots(ARC15)
    for raw in raws:
        c = make([raw], VIENNA, "lot", 3)
        b = c["buildings"][0]
        loaded = lot.load_lots([raw])[0]  # the lot as the builder reads it (counter-clockwise, roles of a network lot)
        assert deep_blocks(b, loaded) == [] and check.errors(c) == [], raw["id"]
        if raw["id"].startswith("nar"):
            assert "courtyard_none" not in kinds(b), raw["id"]  # every one of them is deeper than 18 m: a tract, a wing or both
    c = make(lot.load_lots(ARC15), VIENNA, "lot", 3)
    assert check.errors(c) == []
    assert sum("courtyard_l" in kinds(b) or "front_only" in kinds(b) for b in c["buildings"]) >= 4  # the arc15 lots are 30 m deep: they are tracts now


def no_fallback(monkeypatch):
    """The Vienna style as BV1 had it: no ringFallback, so a ring that folds gives the full lot (courtyard_none)."""
    real = data.load

    def load(kind, name):
        d = real(kind, name)
        if kind == "style":
            d["volumeTopology"].pop("ringFallback", None)
        return d
    monkeypatch.setattr(data, "load", load)


def test_the_validator_says_a_block_with_no_courtyard_is_deeper_than_two_tracts(monkeypatch):
    """Without the fallback the 13.5 by 32 lot is one block and the report says courtyard_none, which the validator allows (the lot could not be
    built any other way). When that entry is removed, the block is 32 m from the street front and 13.5 m wide and the validator must refuse it."""
    c2 = make([rect("n", 13.5, 32)], VIENNA, "lot", 3)  # with the fallback: the footprint is part of the envelope, so the report must say so
    no_fallback(monkeypatch)
    c = make([rect("n", 13.5, 32)], VIENNA, "lot", 3)
    b = c["buildings"][0]
    assert kinds(b).count("courtyard_none") == 1 and len(grounds(b)) == 1 and check.errors(c) == []
    bad(c, lambda b: b["report"].clear(), "a block 32.0 m from the street front and 13.5 m wide with no courtyard")
    bad(c, lambda b: b["report"].append({"kind": "front_only"}), "the footprint is the envelope but the report says front_only")
    bad(c2, lambda b: b["report"].clear(), "the footprint is not the envelope")


def facade_of(raw, v):
    """The direction a tract's Mittelmauer must have: the front edge of the lot when the volume stands on it, else the volume's longest edge."""
    P, R = raw["polygon"], raw["roles"]
    fronts = [(P[i], P[(i + 1) % len(P)]) for i in range(len(P)) if R[i] == "front"]
    poly = v["polygon"]
    for a, c in zip(poly, poly[1:] + poly[:1]):
        for f in fronts:
            on = all(abs((f[1][0] - f[0][0]) * (p[1] - f[0][1]) - (f[1][1] - f[0][1]) * (p[0] - f[0][0])) < 1e-6 * math.dist(*f) for p in (a, c))
            if on and (c[0] - a[0]) * (f[1][0] - f[0][0]) + (c[1] - a[1]) * (f[1][1] - f[0][1]) > 0:
                return (f[1][0] - f[0][0]) / math.dist(*f), (f[1][1] - f[0][1]) / math.dist(*f), True
    a, c = max(zip(poly, poly[1:] + poly[:1]), key=lambda e: math.dist(*e))
    return (c[0] - a[0]) / math.dist(a, c), (c[1] - a[1]) / math.dist(a, c), False


def angle(u, v):
    return math.degrees(math.acos(min(1.0, abs(u[0] * v[0] + u[1] * v[1]))))


ROW = [rect("r%d" % k, 14, 32, x=14 * k) for k in range(4)]
BLOCK = [rect("blk", 60, 60, ("front", "side_street", "front", "side_street")), rect("corner", 40, 35, ("front", "front", "side", "rear"), x=80)]
TRAP = [{"id": "trap", "polygon": [[0, 0], [24, 0], [18, 36], [4, 36]], "roles": ["front", "side", "rear", "side"]}]


@pytest.mark.parametrize("name,raws", [("row", ROW), ("block", BLOCK), ("trapezoid", TRAP), ("narrow", [narrow_lot(i) for i in range(8)])])
def test_every_spine_is_parallel_to_the_facade_of_its_tract_and_the_front_walls_carry_the_joists(name, raws):
    c = make(lot.load_lots(raws), VIENNA, "lot", 3)
    assert check.errors(c) == []
    n_spine = n_front = 0
    by_raw = {r["id"]: lot.load_lots([r])[0] for r in raws}
    for b in c["buildings"]:
        raw = by_raw[b["lot"]]
        for v in grounds(b):
            fx, fy, on_front = facade_of(raw, v)
            for w in els(b, "wall", role="spine", parent=v["id"] + "/s1"):
                (a, d) = w["line"]
                assert angle((d[0] - a[0], d[1] - a[1]), (fx, fy)) <= 1.0, (b["id"], v["id"])  # within 1 degree
                n_spine += 1
            if on_front:  # the walls on the street front carry the joists
                F = [(raw["polygon"][i], raw["polygon"][(i + 1) % len(raw["polygon"])]) for i, r in enumerate(raw["roles"]) if r == "front"]
                for w in els(b, "wall", role="outer", parent=v["id"] + "/s1"):
                    if all(min(geom.point_seg(tuple(p), *f) for f in F) < 1e-6 for p in w["line"]):
                        assert w["bearing"], w["id"]
                        n_front += 1
    assert n_spine >= len(raws) and n_front >= len(raws)  # the check looked at something


def test_a_system_without_the_parallel_rule_keeps_the_shorter_extent():
    """The Einhof system (at_lehm_massiv) has no spine.parallelTo: its joists still run across the shorter extent of the tract."""
    assert "parallelTo" not in data.load("system", "at_lehm_massiv")["spine"] and data.load("system", "at_ziegel_gruenderzeit")["spine"]["parallelTo"] == "front"
    b = one(rect("e", 20, 60), "at_streckhof", "fit")
    assert els(b, "slab") and all(abs(s["span_dir"][0]) > 0.999 for s in els(b, "slab"))  # across x: the bar is about 5 m wide and 45 m long


def test_the_wing_leaves_a_court_of_the_style_area_and_is_one_convex_piece():
    b = one(rect("a", 19, 19), VIENNA, "lot", 3)  # 7 m behind the tract: a wing of 12 m leaves 7 by 7 = 49 m2, the style wants 64 m2
    w = next(r for r in b["report"] if r["kind"] == "courtyard_l")["wingM"]
    assert w == 9.5 and 19 * 19 - geom.area(b["footprint"]["outer"]) == pytest.approx((19 - w) * 7) and (19 - w) * 7 >= 64
    L = {"id": "l", "polygon": [[0, 0], [30, 0], [30, 32], [20, 32], [20, 20], [0, 20]], "roles": ["front", "side", "side", "rear", "side", "side"]}
    for seed in range(4):  # a wing 12 m deep along the right side would reach around the notch (an L), so it is 10 m
        b = one(L, VIENNA, "lot", seed)
        assert next(r for r in b["report"] if r["kind"] == "courtyard_l")["wingM"] == 10.0 and all(geom.convex([tuple(p) for p in v["polygon"]]) for v in vols(b))


def test_a_party_wall_made_of_the_tract_wall_and_the_wing_wall_covers_the_piece_of_the_next_lot():
    """r0 is a tract with a wing on its street side x = 14, so its party wall on x = 14 is two walls (0 to 12 m and 12 to 32 m). r1 is a block 17 m deep
    next to it: its piece is 17 m long and is built by r0 (party_shared). The validator must add the two walls up (a mutation that took one wall seen red)."""
    c = make([rect("r0", 14, 32, ("front", "side_street", "rear", "side")), rect("r1", 14, 17, x=14)], VIENNA, "lot", 3)
    b0, b1 = c["buildings"]
    assert "courtyard_l" in kinds(b0) and "party_shared" in kinds(b1) and check.errors(c) == []
    on = [w for w in els(b0, "wall") if w.get("party") and w["parent"].endswith("/s1") and all(abs(p[0] - 14) < 1e-6 for p in w["line"])]
    assert sorted(round(abs(w["line"][0][1] - w["line"][1][1])) for w in on) == [12, 20]
