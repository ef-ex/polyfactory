"""BV7: the interior level (interior.py) in the data: off unless asked, both eras, rooms that tile, doors, stairs, edits, the construction level on top.
The boxes of the level are made by the asset: hython_interior.py checks them (test_houdini.py starts it).
Every check here was seen red under a mutation (F:/cache/citygen-v2/bv7/REPORT.md). The data mutations in test_the_validator_sees_each_damage turn the stored file bad by hand."""
import copy
import json
import math
import random

import pytest

from polyfactory.citygen.building import build, check, data, edits, geom, interior, lot

from .test_building import rand_lot, rect

VIENNA, STRECK = "at_vienna_perimeter", "at_streckhof"
RULES = {s: data.load("interior", n) for s, n in ((VIENNA, "at_zinshaus"), (STRECK, "at_streckhof"))}


def city(lots, style, interior_=("b:*",), era=None, **kw):
    return json.loads(json.dumps(build.city(lot.load_lots(lots), data.parse_mix(style), "lot", 0, interior=interior_, era=era, **kw)))


def one(style, w, d, era=None, **kw):
    b = city([rect("r0", w, d)], style, era=era, **kw)["buildings"][0]
    assert b["levels"][-1] == "interior", b["report"]  # a layout that breaks a check is not made (interior_skipped): that is a failure here
    return b


def kind(b, k):
    return [e for e in b["elements"] if e["kind"] == k]


def poly(e):
    return [tuple(p) for p in e["polygon"]]


SIZES = [(VIENNA, 18, 30), (VIENNA, 25, 40), (VIENNA, 14, 22), (STRECK, 10, 30), (STRECK, 12, 40)]


def test_off_by_default_and_only_for_the_buildings_asked():
    """Without --interior the file is what it was before BV7; with it, only the named building gets the interior level, and only that level is added.
    Cannot see: a change in a building that no test builds (the gold tests of BV1 to BV5 cover the shipped cases byte for byte)."""
    lots = [rect("r%d" % i, 14, 22, x=24 * i) for i in range(3)]
    plain = build.city(lot.load_lots(lots), data.parse_mix(VIENNA), "lot", 0)
    assert json.dumps(plain) == json.dumps(build.city(lot.load_lots(lots), data.parse_mix(VIENNA), "lot", 0, interior=(), era=None))
    assert not any("interior" in b["levels"] or "interior" in b for b in plain["buildings"])
    c, p = city(lots, VIENNA, ("b:r1",)), {b["id"]: b for b in json.loads(json.dumps(plain))["buildings"]}
    for b in c["buildings"]:
        if b["id"] != "b:r1":
            assert b == p[b["id"]]
            continue
        assert b["levels"][-1] == "interior" and b["interior"]["counts"]["room"] > 0
        assert [e for e in b["elements"] if e["level"] != "interior"] == p[b["id"]]["elements"]


@pytest.mark.parametrize("style,w,d", SIZES)
@pytest.mark.parametrize("era", ["historical", "today"])
def test_the_validator_is_clean_and_the_rooms_tile(style, w, d, era):
    """The rooms, the partitions and the structure walls of every volume storey add up to its outline (measured here, not by the validator), and nothing is reported as an error.
    Cannot see: a good plan; only that it is whole."""
    c = city([rect("r0", w, d)], style, era=era)
    assert check.errors(c) == []
    b = c["buildings"][0]
    assert b["levels"][-1] == "interior", b["report"]
    assert b["interior"]["era"] == era
    els = {e["id"]: e for e in b["elements"]}
    for s in (e for e in b["elements"] if e["kind"] == "storey"):
        v = els[s["parent"]]
        mine = [e for e in b["elements"] if e["parent"] == s["id"] and e["kind"] in ("room", "partition", "wall")]
        assert sum(abs(geom.sarea(poly(e))) for e in mine) == pytest.approx(geom.area(poly(v)), abs=1e-6), s["id"]


def reach(b, level_z):
    """The rooms that the roots reach, from the doors only (an own breadth-first search: no use of interior.reach), open links by shared edges of two rooms."""
    rooms = [r for r in kind(b, "room") if abs(r["z0"] - level_z) < 1e-6]
    els = {e["id"]: e for e in b["elements"]}
    g = {r["id"]: set() for r in rooms}
    for d in kind(b, "door"):
        a, c = d["rooms"]
        if a in g and c in g:
            g[a].add(c), g[c].add(a)
    for i, ra in enumerate(rooms):  # an open link: the two rooms share a stretch of edge longer than 0.8 m and no wall stands between them
        for rb in rooms[i + 1:]:
            for p, q in geom.edges(poly(ra)):
                for r, s in geom.edges(poly(rb)):
                    L = geom.dist(p, q)
                    d = ((q[0] - p[0]) / L, (q[1] - p[1]) / L)
                    if geom.point_seg(r, p, q) < 1e-5 and geom.point_seg(s, p, q) < 1e-5 and geom.dist(r, s) > 0.8:
                        g[ra["id"]].add(rb["id"]), g[rb["id"]].add(ra["id"])
    roots = [r["id"] for r in rooms if r["type"] in ("stairhall", "entry") or any(els[o]["type"] == "door" for o in r["window"])]
    seen, todo = set(roots), list(roots)
    while todo:
        for n in g[todo.pop()]:
            if n not in seen:
                seen.add(n), todo.append(n)
    return rooms, seen, roots


@pytest.mark.parametrize("style,w,d", SIZES)
def test_every_room_is_reached_from_the_stair_or_the_entrance(style, w, d):
    b = one(style, w, d)
    for z in sorted({round(r["z0"], 3) for r in kind(b, "room")}):
        rooms, seen, roots = reach(b, z)
        assert roots, z
        assert [r["id"] for r in rooms if r["id"] not in seen] == [], z


@pytest.mark.parametrize("style,w,d", SIZES)
def test_every_window_opens_into_a_room_and_no_wall_runs_through_an_opening(style, w, d):
    b = one(style, w, d)
    els = {e["id"]: e for e in b["elements"]}
    lit = {o for r in kind(b, "room") for o in r["window"]}
    ops = [o for o in kind(b, "opening") if els[o["parent"]]["role"] != "spine"]
    assert ops and all(o["id"] in lit for o in ops)
    for o in ops:
        w_ = els[o["parent"]]
        l0, l1 = w_["line"]
        L = geom.dist(l0, l1)
        u, n = ((l1[0] - l0[0]) / L, (l1[1] - l0[1]) / L), (-(l1[1] - l0[1]) / L, (l1[0] - l0[0]) / L)
        foot = [(l0[0] + u[0] * s + n[0] * t, l0[1] + u[1] * s + n[1] * t) for s, t in ((o["u0"], 0), (o["u1"], 0), (o["u1"], w_["thickness"]), (o["u0"], w_["thickness"]))]
        for p in (p for p in kind(b, "partition") if p["parent"] == w_["parent"]):
            assert geom.overlap_area(foot, poly(p)) < 1e-6, (o["id"], p["id"])


@pytest.mark.parametrize("style,w,d", [x for x in SIZES if x[0] == VIENNA])
def test_the_stair_keeps_the_sourced_rise_and_run_and_a_hole_in_every_slab(style, w, d):
    """Riser at most 0.16 m, tread at least 0.29 m, width at least 1.10 m, rail 1.00 m (the rules, SOURCED: Bauordnung Wien 1883 par. 39), a hole in the slab above each stair,
    2.0 m of head over every tread under a slab. Cannot see: the look of the stair, wedge treads."""
    b = one(style, w, d)
    St = RULES[style]["stair"]
    els = {e["id"]: e for e in b["elements"]}
    stairs = kind(b, "stair")
    assert len(stairs) == 5  # six storeys, a stair from each to the next
    for s in stairs:
        assert 0 < s["riser"] <= St["riserMaxM"] and s["tread"] >= St["treadM"] and s["width"] >= St["widthTopM"] and s["rail"] >= St["railM"]
        assert s["risers"] * s["riser"] == pytest.approx(s["rise"])
        fl = [f for f in kind(b, "flight") if f["parent"] == s["id"]]
        assert sum(f["risers"] for f in fl) == s["risers"]
        hole = [h for h in kind(b, "hole") if h["stair"] == s["id"]]
        assert len(hole) == 1 and hole[0]["parent"] == s["to"] + "/slab"
        assert geom.area(poly(hole[0])) == pytest.approx(geom.area([tuple(p) for p in s["well"]]))
        assert sum(geom.area([tuple(p) for p in q]) for q in hole[0]["pieces"]) == pytest.approx(geom.area(poly(els[s["to"] + "/slab"])) - geom.area(poly(hole[0])))
    assert all(s["width"] >= St["widthLowM"] - 1e-9 for s in stairs[:3]) and stairs[-1]["width"] == pytest.approx(St["widthTopM"])


def test_each_era_makes_what_its_rules_say():
    """The era values come from the rules file: wc at the corridor end and no bath in the historical house, a bath and a living kitchen today, a lift is not built. An era
    in the mix entry or the build option or an edit wins in that order (edit, build, mix, style)."""
    h, t = one(VIENNA, 18, 30), one(VIENNA, 18, 30, "today")
    types = lambda b: {r["type"] for r in kind(b, "room")}
    assert {"wc", "zimmer", "kabinett", "kueche"} <= types(h) and "bath" not in types(h) and "living_kitchen" not in types(h)
    assert {"bath", "living_kitchen", "living", "bedroom"} <= types(t) and "wc" not in types(t) and "zimmer" not in types(t)
    assert h["interior"]["era_from"] == "style" and t["interior"]["era_from"] == "build"
    mean = {era: sum(p["axes"] for p in RULES[VIENNA][era]["flats"]) / len(RULES[VIENNA][era]["flats"]) for era in ("historical", "today")}
    assert mean["today"] > mean["historical"]  # two small flats become one
    assert len({r["unit"] for r in kind(h, "room") if r["parent"].endswith("/v1/s2") and r["unit"]}) > len({r["unit"] for r in kind(t, "room") if r["parent"].endswith("/v1/s2") and r["unit"]})
    s = one(STRECK, 10, 30, "historical")
    assert [r["type"] for r in sorted(kind(s, "room"), key=lambda r: -max(p[1] for p in r["polygon"]))][-5:] and {"stube", "kueche", "kammer", "stable", "barn"} == {r["type"] for r in kind(s, "room")}
    assert [r["feature"] for r in kind(s, "room") if r["type"] == "kueche"] == ["open"]
    st = one(STRECK, 10, 30, "today")
    assert {"living", "hall", "bath", "bedroom", "living_kitchen", "store"} == {r["type"] for r in kind(st, "room")} and not any("feature" in r for r in kind(st, "room"))
    assert [e["type"] for e in kind(s, "stair")] == ["ladder"]
    mixed = json.loads(json.dumps(build.city(lot.load_lots([rect("r0", 18, 30)]), {}, "lot", 0, mixes={"city": [{"style": VIENNA, "override": {"interior": {"era": "today"}}}]}, interior=("b:*",))))
    assert "interior" in mixed["buildings"][0]["levels"], mixed["buildings"][0]["report"]
    assert mixed["buildings"][0]["interior"]["era"] == "today" and mixed["buildings"][0]["interior"]["era_from"] == "mix" and check.errors(mixed) == []


def test_ids_are_stable_and_the_output_is_deterministic():
    a, b = city([rect("r0", 18, 30)], VIENNA), city([rect("r0", 18, 30)], VIENNA)
    assert json.dumps(a) == json.dumps(b)
    ids = [e["id"] for e in a["buildings"][0]["elements"]]
    assert len(ids) == len(set(ids))
    wider = city([rect("r0", 18, 30), rect("r1", 14, 22, x=40)], VIENNA)  # a second building does not change the ids or the elements of the first
    assert [e for e in wider["buildings"][0]["elements"] if e["level"] == "interior"] == [e for e in a["buildings"][0]["elements"] if e["level"] == "interior"]


def test_the_construction_level_lays_the_inner_walls_in_bricks_and_leaves_the_stair_hole_open():
    """With --construct too: every partition and every door has masonry with a hole, no floor joist crosses a stair hole, the validator is clean.
    Cannot see: the bricks as the asset lays them (hython_interior.py)."""
    c = city([rect("r0", 14, 22)], VIENNA, construct=("b:*",))
    assert check.errors(c) == []
    b = c["buildings"][0]
    assert "interior" in b["levels"] and "construction" in b["levels"], b["report"]
    mas = {e["parent"]: e for e in kind(b, "masonry")}
    assert all(p["id"] in mas and mas[p["id"]]["estimate"]["units"] > 0 for p in kind(b, "partition"))
    for d in kind(b, "door"):
        assert d["parent"] in mas and any(h[0] <= d["u0"] + 1e-6 and h[1] >= d["u1"] - 1e-6 and h[2] <= d["z0"] + 1e-6 and h[3] >= d["z0"] + d["height"] - 1e-6 for h in mas[d["parent"]]["holes"])
    holes = kind(b, "hole")
    assert holes
    for h in holes:
        hp = poly(h)
        for j in (e for e in kind(b, "member") if e["parent"] == h["parent"] and e["role"] in ("joist", "beam")):
            for p, q in geom.edges(hp):
                assert geom.seg_seg((j["a"][0], j["a"][2]), (j["b"][0], j["b"][2]), p, q) > j["section"][0] / 2 - 1e-6
            assert not geom.inside(hp, ((j["a"][0] + j["b"][0]) / 2, (j["a"][2] + j["b"][2]) / 2))
    plain = city([rect("r0", 14, 22)], VIENNA, interior_=(), construct=("b:*",))["buildings"][0]
    assert len([e for e in kind(b, "member") if e["role"] == "joist"]) < len([e for e in kind(plain, "member") if e["role"] == "joist"])  # the joists at the hole are left out


@pytest.fixture
def raw(monkeypatch):
    """The layout as it comes out of the rules: the self-check of interior.add that drops a bad level is off, so that the tests below see the bad level."""
    monkeypatch.setattr(check, "interior_errors", lambda b: [])


def flats_of(b):
    """Own code, from the file only: {flat id: facts}. A door counts for a flat if one of its two rooms is a room of the flat."""
    unit_of = {r["id"]: r["unit"] for r in kind(b, "room")}
    out = {}
    for u in (e for e in kind(b, "unit") if e["type"] == "flat"):
        mine = set(u["rooms"])
        own = [d for d in kind(b, "door") if set(d["rooms"]) <= mine]
        into = [d for d in kind(b, "door") if len(set(d["rooms"]) & mine) == 1]
        seen, todo = {u["rooms"][0]}, [u["rooms"][0]]
        while todo:
            r = todo.pop()
            for d in own:
                if r in d["rooms"]:
                    for x in d["rooms"]:
                        if x not in seen:
                            seen.add(x)
                            todo.append(x)
        out[u["id"]] = {"types": {r["type"] for r in kind(b, "room") if r["unit"] == u["id"]}, "public": [d for d in into if unit_of[(set(d["rooms"]) - mine).pop()] is None],
                        "other": [d for d in into if unit_of[(set(d["rooms"]) - mine).pop()] not in (None, u["id"])], "joined": seen == mine}
    return out


@pytest.mark.parametrize("era", ["historical", "today"])
@pytest.mark.parametrize("w,d", [(18, 30), (25, 40), (14, 22), (40, 14)])
def test_a_flat_is_a_flat(raw, era, w, d):
    """BV7 audit B1: no door joins two flats, a flat has exactly one door to a public room (its entrance), a kitchen, and its rooms are joined by its own doors.
    Cannot see: a good plan. The self-check of the build is off here (raw), so a layout that breaks the rule fails this test, not the build."""
    b = one(VIENNA, w, d, era)
    flats = flats_of(b)
    assert len(flats) >= 6
    kitchen = {"historical": {"kueche"}, "today": {"living_kitchen"}}[era]
    for u, f in flats.items():
        assert len(f["public"]) == 1, (u, f["public"])
        assert not f["other"], (u, f["other"])
        assert f["types"] & kitchen, (u, f["types"])
        assert f["joined"], u


def test_an_edit_keeps_the_flats_flats(raw):
    """A room that an edit turns into another type (a Zimmer into a wc) still gets a door from its own flat, never from the next one."""
    base = replay([])
    t = next(r for r in rooms_of(base).values() if r["kind"] == "room" and r["type"] == "zimmer")
    c = replay([{"op": "set", "target": t["id"], "field": "room_type", "value": "wc"}])
    assert rooms_of(c)[t["id"]]["type"] == "wc"
    flats = flats_of(c["buildings"][0])
    assert flats and all(f["joined"] and not f["other"] and len(f["public"]) == 1 for f in flats.values())


def test_a_fallback_door_joins_rooms_of_one_flat_and_never_through_a_bath():
    """interior.fallback_doors on two rooms with one wall between them: no door when the rooms are in two flats, one door when they are in one, none from a bath."""
    wall = {"id": "w", "polygon": [(0, 0), (2, 0), (2, 0.25), (0, 0.25)], "line": [(0, 0), (2, 0)], "thickness": 0.25}
    room = lambda i, y0, y1, typ, uid: {"id": i, "type": typ, "uid": uid, "poly": [(0, y0), (2, y0), (2, y1), (0, y1)]}
    R = {"door": {"innerM": 0.9, "jambM": 0.1}, "noThrough": ["bath"]}

    def doors(ta, ua, ub, tb="zimmer"):
        a, b = room("a", 0.25, 2, ta, ua), room("b", -2, 0, tb, ub)
        rep = []
        return interior.fallback_doors([a, b], [wall], [], [], ["a"], R, rep), rep
    assert len(doors("kueche", "u1", "u1")[0]) == 1
    assert doors("kueche", "u1", "u2")[0] == [] and doors("kueche", "u1", "u2")[1][0]["kind"] == "room_unreachable"
    assert doors("bath", "u1", "u1")[0] == []  # a bath is no way to a room


def test_the_historical_flats_follow_the_oeaw_plan(raw):
    """OEAW figure 3.1/1 (Bassena type): from the street wall the Zimmer and Kabinett row, the Mittelmauer, the kitchens, the corridor along the court wall; the flat is entered
    through its kitchen, and the Zimmer and Kabinett are entered through the kitchen or the Zimmer. The wc and the Bassena are public and at the end of the corridor. House 18 x 30, street at y = 0,
    Mittelmauer at y = 6, court wall at y = 12. Cannot see: the sizes of the rooms."""
    b = one(VIENNA, 18, 30, "historical")
    st = "b:r0/v1/s2"
    rooms = [r for r in kind(b, "room") if r["parent"] == st]
    cy = lambda r: sum(p[1] for p in r["polygon"]) / len(r["polygon"])
    for r in rooms:
        if r["type"] in ("zimmer", "kabinett"):
            assert cy(r) < 6.0, r["id"]
        if r["type"] == "kueche":
            assert 6.0 < cy(r) < max(cy(c) for c in rooms if c["type"] == "corridor"), r["id"]
    cor = next(r for r in rooms if r["type"] == "corridor")
    assert cy(cor) > 9.0 and all(cy(r) < cy(cor) for r in rooms if r["type"] == "kueche")
    by = {r["id"]: r for r in kind(b, "room")}
    for d in kind(b, "door"):
        if d["rooms"][0] in by and by[d["rooms"][0]]["parent"] == st:
            a, c = by[d["rooms"][0]], by[d["rooms"][1]]
            if d["type"] == "flat":  # the entrance: corridor and kitchen
                assert {a["type"], c["type"]} == {"corridor", "kueche"}
            if "zimmer" in (a["type"], c["type"]) and "corridor" in (a["type"], c["type"]):
                raise AssertionError("a Zimmer opens on the public corridor: %s" % d["id"])
    assert all(r["unit"] is None for r in rooms if r["type"] in ("wc", "bassena", "corridor", "stairhall"))
    assert {"wc", "bassena"} <= {r["type"] for r in kind(b, "room") if r["parent"].endswith("/s2")}  # at the end of the corridor of the wing
    k = [r for r in rooms if r["type"] == "kabinett"]
    z = [r for r in rooms if r["type"] == "zimmer"]
    area = lambda r: abs(geom.sarea(poly(r)))
    assert k and max(area(r) for r in k) < min(area(r) for r in z), "a Kabinett is the small room"


# ---- the validator must be able to fail: each test damages the stored file by hand and wants the named error

def damaged(fn, style=VIENNA, w=14, d=22, **kw):
    c = city([rect("r0", w, d)], style, **kw)
    b = c["buildings"][0]
    fn(b)
    return check.errors(c)


def first(b, k, **where):
    return next(e for e in b["elements"] if e["kind"] == k and all(e.get(a) == v for a, v in where.items()))


def test_the_validator_sees_each_damage():
    def has(errs, text):
        assert any(text in e for e in errs), (text, errs[:3])

    def lose_room(b):
        b["elements"].remove(first(b, "room"))
    has(damaged(lose_room), "cover")

    def overlap_room(b):
        r = [e for e in kind(b, "room")][1]
        r["polygon"] = [[x + 0.05, y] for x, y in r["polygon"]]
    has(damaged(overlap_room), "overlap")

    def lose_door(b):
        r = first(b, "room", type="zimmer")
        gone = [d for d in kind(b, "door") if r["id"] in d["rooms"]]
        for d in gone:
            b["elements"].remove(d)
        b["interior"]["counts"]["door"] -= len(gone)
    has(damaged(lose_door), "no door or open link reaches")

    def loose_window(b):
        r = next(r for r in kind(b, "room") if r["window"])
        r["window"] = []
    has(damaged(loose_window), "needs a window") if False else has(damaged(loose_window), "the opening is on no room")

    def wrong_type(b):
        r = next(r for r in kind(b, "room") if not r["window"])
        r["type"] = "zimmer"
        r["floor"] = "boards"
    has(damaged(wrong_type), "needs a window and has none")

    def steep(b):
        s = first(b, "stair", type="u")
        s["riser"] = 0.2
        s["risers"] = round(s["rise"] / 0.2)
    has(damaged(steep), "is outside the rules (riser at most")

    def short_tread(b):
        first(b, "stair", type="u")["tread"] = 0.25
    has(damaged(short_tread), "tread 0.2500")

    def no_hole(b):
        h = first(b, "hole")
        b["elements"].remove(h)
        b["interior"]["counts"]["hole"] -= 1
    has(damaged(no_hole), "no hole")

    def low_head(b):
        for e in b["elements"]:
            if e["kind"] == "hole":
                e["polygon"] = [[x + 3.0, y] for x, y in e["polygon"]]
    has(damaged(low_head), "under the slab above")

    def partition_over_window(b):
        o = next(o for o in kind(b, "opening") if o["type"] == "window")
        w = next(e for e in b["elements"] if e["id"] == o["parent"])
        p = next(p for p in kind(b, "partition") if p["parent"] == w["parent"])
        l0, l1 = w["line"]
        L = geom.dist(l0, l1)
        u = ((l1[0] - l0[0]) / L, (l1[1] - l0[1]) / L)
        n = (-u[1], u[0])
        c = (o["u0"] + o["u1"]) / 2
        q = (l0[0] + u[0] * c + n[0] * 0.5, l0[1] + u[1] * c + n[1] * 0.5)
        p["polygon"] = [[q[0] - 0.3 * u[0] - 0.075 * n[0], q[1] - 0.3 * u[1] - 0.075 * n[1]], [q[0] + 0.3 * u[0] - 0.075 * n[0], q[1] + 0.3 * u[1] - 0.075 * n[1]],
                        [q[0] + 0.3 * u[0] + 0.075 * n[0], q[1] + 0.3 * u[1] + 0.075 * n[1]], [q[0] - 0.3 * u[0] + 0.075 * n[0], q[1] - 0.3 * u[1] + 0.075 * n[1]]]
    has(damaged(partition_over_window), "cuts this opening")

    def partition_on_the_inner_face(b):  # the audit case: a wall that stands on the inner face of an outer wall under a window, so that it does not overlap the wall thickness
        o = next(o for o in kind(b, "opening") if o["type"] == "window")
        w = next(e for e in b["elements"] if e["id"] == o["parent"])
        p = next(p for p in kind(b, "partition") if p["parent"] == w["parent"])
        l0, l1 = w["line"]
        L = geom.dist(l0, l1)
        u = ((l1[0] - l0[0]) / L, (l1[1] - l0[1]) / L)
        n = (-u[1], u[0])
        c, t = (o["u0"] + o["u1"]) / 2 + 0.1, w["thickness"]
        q = lambda a, d: [l0[0] + u[0] * (c + a) + n[0] * d, l0[1] + u[1] * (c + a) + n[1] * d]
        p["polygon"] = [q(-0.075, t), q(0.075, t), q(0.075, t + 1.0), q(-0.075, t + 1.0)]
    has(damaged(partition_on_the_inner_face), "cuts this opening")

    def landing_low(b):  # the audit case: the landing one riser below the top of the first flight
        first(b, "landing")["z0"] -= first(b, "flight")["riser"]
    has(damaged(landing_low), "the landing is not at the top of the first flight")

    def door_off_centre(b):  # the audit case: a leaf door 5 cm from the room corner, no jamb
        d = next(d for d in kind(b, "door") if d["leaf"])
        w = next(e for e in b["elements"] if e["id"] == d["parent"])
        r0 = next(r for r in kind(b, "room") if r["id"] == d["rooms"][0])
        fw = interior.faces(w)
        sa, sb = interior.on_faces([{**r, "poly": [tuple(q) for q in r["polygon"]]} for r in (r0, next(r for r in kind(b, "room") if r["id"] == d["rooms"][1]))], fw)
        lo = max(min(x[1] for x in sa if x[0]["id"] == d["rooms"][0]), min(x[1] for x in sb if x[0]["id"] == d["rooms"][1])) + interior.shift_of(w)
        wd = d["u1"] - d["u0"]
        d["u0"], d["u1"] = lo + 0.05, lo + 0.05 + wd
    has(damaged(door_off_centre), "from each end (the jamb)")

    def door_between_flats(b):
        a = next(r for r in kind(b, "room") if r["type"] == "zimmer" and r["unit"])
        c = next(r for r in kind(b, "room") if r["unit"] and r["unit"] != a["unit"] and r["parent"] == a["parent"])
        d = dict(first(b, "door", leaf=True))
        d["id"] = d["id"] + "x"
        d["rooms"] = [a["id"], c["id"]]
        b["elements"].append(d)
        b["interior"]["counts"]["door"] += 1
    has(damaged(door_between_flats, w=18, d=30), "a door between the flats")

    def second_entrance(b):
        k = next(r for r in kind(b, "room") if r["type"] == "zimmer" and r["unit"])
        cor = next(r for r in kind(b, "room") if r["type"] == "corridor" and r["parent"] == k["parent"])
        d = dict(first(b, "door", leaf=True))
        d["id"] = d["id"] + "y"
        d["rooms"] = [k["id"], cor["id"]]
        b["elements"].append(d)
        b["interior"]["counts"]["door"] += 1
    has(damaged(second_entrance, w=18, d=30), "a flat has one entrance")

    def unjoined_room(b):  # a room of a flat that its own doors do not reach (it is entered from the corridor instead: two entrances)
        u = next(u for u in kind(b, "unit") if u["type"] == "flat" and len(u["rooms"]) >= 3)
        by = {r["id"]: r for r in kind(b, "room")}
        r = next(by[i] for i in u["rooms"] if by[i]["type"] in ("kabinett", "zimmer", "store"))
        cor = next(x for x in kind(b, "room") if x["type"] == "corridor" and x["parent"] == r["parent"])
        gone = [d for d in kind(b, "door") if r["id"] in d["rooms"]]
        for d in gone:
            b["elements"].remove(d)
        d = dict(gone[0])
        d["id"] += "z"
        d["rooms"] = [r["id"], cor["id"]]
        b["elements"].append(d)
        b["interior"]["counts"]["door"] += 1 - len(gone)
    has(damaged(unjoined_room, w=18, d=30), "not joined to the others by its own doors")

    def spine_note_lost(b):  # the shell's spine wall ends on a window (14 x 22): the report must name it
        b["report"] = [r for r in b["report"] if r["kind"] != "window_on_spine"]
    has(damaged(spine_note_lost), "report has no window_on_spine note")

    def no_kitchen(b):
        r = next(r for r in kind(b, "room") if r["type"] == "kueche")
        r["type"], r["floor"] = "store", "stone"
    has(damaged(no_kitchen), "has no kitchen")

    def door_head(b):
        first(b, "door", leaf=True)["height"] = 3.5
    has(damaged(door_head), "head 0.5 m under the wall top")

    def door_elsewhere(b):
        d = first(b, "door", leaf=True)
        d["u0"] += 500.0
        d["u1"] += 500.0
    has(damaged(door_elsewhere), "the door is not inside the wall")

    def era(b):
        b["interior"]["era"] = "today"
    has(damaged(era), "is not the era")

    def pieces(b):
        first(b, "hole")["pieces"] = first(b, "hole")["pieces"][:1]
    has(damaged(pieces), "pieces of the slab")

    def levels(b):
        b["levels"].remove("interior")
    has(damaged(levels), "levels list")

    def joist_through(b):
        h = first(b, "hole")
        hp = poly(h)
        cx, cz = sum(p[0] for p in hp) / 4, sum(p[1] for p in hp) / 4
        j = next(e for e in kind(b, "member") if e["parent"] == h["parent"] and e["role"] in ("joist", "beam"))
        j["a"] = [cx - 0.5, j["a"][1], cz]
        j["b"] = [cx + 0.5, j["b"][1], cz]
    has(damaged(joist_through, construct=("b:*",)), "crosses the stair hole")

    def no_masonry_hole(b):
        d = first(b, "door", leaf=True)
        m = next(e for e in kind(b, "masonry") if e["parent"] == d["parent"])
        m["holes"] = []
    has(damaged(no_masonry_hole, construct=("b:*",)), "no hole for it")


# ---- edits

LOT = [rect("r0", 18, 30)]


def replay(doc_edits, lot_=None, **kw):
    """The city of the edit list (a list of entries without ids) with the interior asked for on b:*."""
    doc = {"build": {}, "edits": [{"id": "e%d" % (i + 1), **e} for i, e in enumerate(doc_edits)]}
    lots = lot.load_lots(lot_ or LOT)
    opts = {"mix": data.parse_mix(VIENNA), "mode": "lot", "seed": 0, "levels": build.LEVELS, "mixes": None, "construct": (), "interior": ("b:*",), "era": None, **kw}
    return json.loads(json.dumps(edits.replay(lots, opts, doc)))


def rooms_of(c, s="b:r0/v2/s2"):
    return {e["id"]: e for e in c["buildings"][0]["elements"] if e["kind"] in ("room", "partition") and e["parent"] == s}


def test_delete_wall_merges_two_rooms_and_the_other_ids_stay():
    base = replay([])
    els = rooms_of(base)
    done = None
    for p in (e for e in els.values() if e["kind"] == "partition" and e["role"] == "inner"):
        c = replay([{"op": "delete_wall", "target": p["id"]}])
        if not c.get("edit_report"):
            done = (p, c)
            break
    assert done, "no inner wall of the storey can be deleted"
    p, c = done
    assert check.errors(c) == []
    refused = 0  # a wall whose two rooms do not make a rectangle is refused, never built into a broken plan
    for q in (e for e in els.values() if e["kind"] == "partition" and e["role"] == "inner"):
        r = replay([{"op": "delete_wall", "target": q["id"]}])
        if r.get("edit_report"):
            refused += 1
            continue
        assert "interior" in r["buildings"][0]["levels"] and check.errors(r) == [], q["id"]
    assert refused, "no inner wall was refused: the rectangle rule is not tested"
    after = rooms_of(c)
    n = lambda d: len([e for e in d.values() if e["kind"] == "room"])
    assert p["id"] not in after and n(after) == n(els) - 1
    assert len(set(els) - set(after)) == 2  # the wall and one room
    same = [i for i in set(els) & set(after) if poly(els[i]) == poly(after[i])]
    assert len(same) >= len(after) - 2  # every id keeps its place: only the merged room changes


def p_ends(p):
    return tuple(p["polygon"][0]), tuple(p["polygon"][1])


def test_move_wall_and_room_type_and_set_era_and_merge_flats_and_rejections():
    base = replay([])
    els = rooms_of(base)
    inner = [e for e in els.values() if e["kind"] == "partition" and e["role"] == "inner"]
    # a wall between two rooms in a row: moving it changes both rooms and nothing else of the storey
    moved = None
    for p in inner:
        c = replay([{"op": "move_wall", "target": p["id"], "by": 0.2}])
        if not c.get("edit_report") and check.errors(c) == []:
            moved = (p, c)
            break
    assert moved, "no inner wall can be moved by 0.2 m"
    p, c = moved
    assert poly(rooms_of(c)[p["id"]]) != poly(p)
    changed = [i for i in rooms_of(c) if i in els and poly(rooms_of(c)[i]) != poly(els[i])]
    assert 3 <= len(changed) <= 6
    big = replay([{"op": "move_wall", "target": p["id"], "by": 30.0}])
    assert [r["kind"] for r in big["edit_report"]] == ["edit_missed"] and "narrower than 1 m" in big["edit_report"][0]["why"]
    t = next(r for r in els.values() if r["kind"] == "room" and r["type"] == "zimmer")
    c = replay([{"op": "set", "target": t["id"], "field": "room_type", "value": "wc"}])
    assert rooms_of(c)[t["id"]]["type"] == "wc"
    bad = replay([{"op": "set", "target": t["id"], "field": "room_type", "value": "ballroom"}])
    assert bad.get("edit_report"), "an unknown room type must be reported"
    assert bad["edit_report"][0]["kind"] in ("edit_missed", "edit_rejected") and "not a room type" in bad["edit_report"][0]["why"]
    e = replay([{"op": "set_era", "target": "b:r0", "era": "today"}], interior=())
    assert e["buildings"][0]["interior"]["era"] == "today" and e["buildings"][0]["interior"]["era_from"].startswith("edit:")
    units = sorted({r["unit"] for r in els.values() if r["kind"] == "room" and r["unit"]})
    flats = [(a, b_) for a in units for b_ in units if a < b_]
    got = None
    for a, b_ in flats:
        c = replay([{"op": "merge_flats", "target": a, "unit": b_}])
        if not c.get("edit_report"):
            got = (a, b_, c)
            break
    assert got
    a, b_, c = got
    assert {r["unit"] for r in rooms_of(c).values() if r["kind"] == "room" and r["unit"]} == {u for u in units if u != b_}
    assert check.errors(c) == []
    assert len(kind(c["buildings"][0], "door")) == len(kind(base["buildings"][0], "door")) + 1
    nothing = replay([{"op": "delete_wall", "target": "b:r0/v1/s2/p999"}])
    assert nothing["edit_report"][0]["kind"] == "edit_missed"
    noint = replay([{"op": "delete_wall", "target": p["id"]}], interior=())
    assert "no interior level" in noint["edit_report"][0]["why"]


def test_move_wall_onto_a_window_is_refused_with_its_reason():
    """BV7 audit M1: moving an inner wall by 0.4 or 0.8 m used to put it into a window with exit 0 and no WARNING. Now such a move is refused and says why; a move that is
    built leaves no partition on an opening. 40 x 14 house, every inner and flat wall, four moves each. Cannot see: a wall that ends on a door of a spine wall."""
    lt = [rect("r0", 40, 14)]
    base = replay([], lt)
    ids = [e["id"] for e in base["buildings"][0]["elements"] if e["kind"] == "partition" and e["role"] in ("inner", "flat") and e["id"].split("/")[2] == "s2"]
    refused = built = 0
    for pid in ids:
        for by in (-0.8, -0.4, 0.4, 0.8):
            c = replay([{"op": "move_wall", "target": pid, "by": by}], lt)
            why = " ".join(r["why"] for r in c.get("edit_report", []))
            if "would end on a window or a door" in why:
                refused += 1
            elif not c.get("edit_report"):
                built += 1
                assert not [e for e in check.errors(c) if "cuts this opening" in e], (pid, by)
    assert refused >= 4 and built >= 4, (refused, built)


def test_the_command_line_warns_when_the_interior_is_skipped_and_when_an_edit_does_damage(tmp_path, capsys):
    """BV7 audit S3: a skipped interior prints a WARNING line (a build still exits 0: a lot can be too narrow); an edit that ends in a skipped interior exits 1."""
    from polyfactory.citygen.building import __main__ as cli
    f = tmp_path / "n.json"
    f.write_text(json.dumps([rect("r0", 9, 40)]))
    assert cli.main(["build", str(f), "-o", str(tmp_path / "n.out.json"), "--style", VIENNA, "--interior", "b:*"]) == 0
    assert "WARNING interior_skipped b:r0" in capsys.readouterr().out
    f.write_text(json.dumps([rect("r0", 14, 22)]))  # the shell puts a window where the spine wall of the wing ends (audit M2, fallback)
    assert cli.main(["build", str(f), "-o", str(tmp_path / "n.out.json"), "--style", VIENNA, "--interior", "b:*"]) == 0
    assert "WARNING window_on_spine b:r0: 6 openings" in capsys.readouterr().out
    f.write_text(json.dumps([rect("r0", 9, 40)]))
    g = tmp_path / "m.json"
    g.write_text(json.dumps([rect("r0", 40, 14)]))
    args = ["--interior", "b:*", "--style", VIENNA, "-o", str(tmp_path / "m.out.json")]
    pid = next(e["id"] for e in replay([], [rect("r0", 40, 14)])["buildings"][0]["elements"] if e["kind"] == "partition" and e["role"] == "inner" and e["id"].split("/")[2] == "s2")
    codes = {cli.main(["edit", str(g), "move_wall", pid, "--by", str(by), *args]) for by in (-0.8, -0.4, 0.4, 0.8)}
    assert 1 in codes, codes
    assert "WARNING" in capsys.readouterr().out
    h = tmp_path / "k.json"  # a kitchen turned into a wc leaves a flat with no kitchen: the interior is dropped and the edit says so
    h.write_text(json.dumps(LOT))
    ho = ["--interior", "b:*", "--style", VIENNA, "-o", str(tmp_path / "k.out.json")]
    k = next(r["id"] for r in replay([])["buildings"][0]["elements"] if r["kind"] == "room" and r["type"] == "kueche" and r["parent"] == "b:r0/v1/s2")
    assert cli.main(["edit", str(h), "set", k, "--field", "room_type", "--value", "wc", *ho]) == 1
    assert "WARNING interior_skipped" in capsys.readouterr().out


def test_the_command_line_builds_the_interior_and_edits_it(tmp_path):
    from polyfactory.citygen.building import __main__ as cli
    f = tmp_path / "l.json"
    f.write_text(json.dumps(LOT))
    out = tmp_path / "o.json"
    assert cli.main(["build", str(f), "-o", str(out), "--style", VIENNA, "--interior", "b:*", "--era", "today"]) == 0
    b = json.loads(out.read_text())["buildings"][0]
    assert "interior" in b, b["report"]
    assert b["interior"]["era"] == "today" and b["interior"]["era_from"] == "build"
    p = next(e["id"] for e in b["elements"] if e["kind"] == "partition")
    assert cli.main(["edit", str(f), "move_wall", p, "--by", "0.1", "--interior", "b:*", "--style", VIENNA, "--era", "today", "-o", str(out)]) == 0  # a wall 0.1 m aside keeps off every opening: the edit succeeds
    assert cli.main(["edit", str(f), "list"]) == 0


def test_a_replay_after_an_input_change_warns_when_an_edited_wall_or_room_is_not_the_same(tmp_path, capsys):
    """BV7 audit S4: the ids of the layout (p3, rm1, u2) are places, not names. An edit keeps the types and sizes of the rooms and the wall that it first met (field sig of its
    entry); a replay that finds other ones says edit_retargeted (a WARNING, exit 1). The same input replays without a word. Cannot see: an input change that leaves the sizes
    of the edited wall and its rooms the same (then the id still names a wall of that size: nothing is lost)."""
    from polyfactory.citygen.building import __main__ as cli
    f, o = tmp_path / "l.json", str(tmp_path / "l.out.json")
    f.write_text(json.dumps(LOT))
    args = ["--interior", "b:*", "--style", VIENNA, "--era", "today", "-o", o]
    pid = next(e["id"] for e in replay([])["buildings"][0]["elements"] if e["kind"] == "partition" and e["role"] == "inner" and e["id"].split("/")[2] == "s2")
    kid = next(e["id"] for e in replay([])["buildings"][0]["elements"] if e["kind"] == "room" and e["parent"] == "b:r0/v1/s2")
    assert cli.main(["edit", str(f), "move_wall", pid, "--by", "0.1", *args]) == 0
    assert cli.main(["edit", str(f), "set", kid, "--field", "room_type", "--value", "store", *args]) in (0, 1)
    capsys.readouterr()
    assert cli.main(["edit", str(f), "replay", *args]) == 0 and "edit_retargeted" not in capsys.readouterr().out
    f.write_text(json.dumps([rect("r0", 20, 30)]))  # the same ids name other walls and rooms
    code = cli.main(["edit", str(f), "replay", *args])
    out = capsys.readouterr().out
    assert code == 1 and "WARNING edit_retargeted" in out, out[-1500:]


def test_a_wall_keeps_off_the_windows_of_the_wall_it_meets():
    """Lay.cut puts an inner wall where it does not cut an opening of the wall that it meets (blk: axis, from, to, position of each opening); with no free place within
    reach it stays and says so. Cannot see: whether the layout code asks for the right openings (the validator measures the result)."""
    F = [(0.0, 9.0), (20.0, 9.0), (20.0, 11.0), (0.0, 11.0)]
    foot = lambda lo, hi: [(lo - 0.05, 9.7), (hi + 0.05, 9.7), (hi + 0.05, 10.3), (lo - 0.05, 10.3)]  # the opening in the plane of its wall, as the check sees it
    window = ("x", 4.9, 6.1, 10.0, foot(4.9, 6.1))
    lay = interior.Lay([window], F)
    got = lay.cut(5.5, 0.15, 9.0, 11.0, "a wall")
    assert got <= 4.9 - 0.075 - interior.MARGIN + 1e-9 or got >= 6.1 + 0.075 + interior.MARGIN - 1e-9
    assert abs(got - 5.5) <= 0.8 and lay.report == []
    assert interior.Lay([], F).cut(5.5, 0.15, 9.0, 11.0, "a wall") == 5.5
    far = interior.Lay([("x", 0.0, 20.0, 10.0, foot(0.0, 20.0))], F)
    assert far.cut(5.5, 0.15, 9.0, 11.0, "a wall") == 5.5 and far.report[0]["kind"] == "interior_wall_blocked"


def test_two_rooms_and_their_wall_must_make_a_rectangle_to_be_joined():
    """rect_union_ok: rooms a and b with the wall p between them (x0 x1 y0 y1). Cannot see: a case that the layouts make (all their walls join aligned rooms)."""
    a, p, b = (0, 4, 0, 3), (4, 4.15, 0, 3), (4.15, 8, 0, 3)
    assert interior.rect_union_ok(a, b, p)
    assert not interior.rect_union_ok(a, (4.15, 8, 0, 2), p)  # the room beside is shorter: an L
    assert not interior.rect_union_ok(a, (4.15, 8, 1, 4), p)  # shifted: an S


@pytest.mark.parametrize("w,d,era,built", [(9, 40, "historical", False), (9, 40, "today", False), (11, 30, "historical", True), (11, 30, "today", False)])
def test_a_narrow_vienna_lot_has_one_flat_with_a_kitchen_on_each_storey_or_no_interior_and_a_reason(w, d, era, built):
    """BV7 audit M6: on a 9 to 11 m lot the stair hall leaves no room for two tracts. Either every storey is one flat that has a kitchen (and each storey above the ground floor
    a Zimmer), or the interior is skipped and the report says the lot is too narrow. Cannot see: whether a one-flat storey is a good plan (it is looked at in REPORT.md)."""
    c = json.loads(json.dumps(build.city(lot.load_lots([rect("r0", w, d)]), data.parse_mix(VIENNA), "lot", 0, interior=("b:*",), era=era)))
    b = c["buildings"][0]
    if not built:
        assert "interior" not in b["levels"]
        assert [r["why"] for r in b["report"] if r["kind"] == "interior_skipped" and "too narrow" in r["why"]], b["report"]
        return
    els = b["elements"]
    rooms = {e["id"]: e for e in els if e["kind"] == "room"}
    flats = [e for e in els if e["kind"] == "unit" and e["type"] == "flat"]
    storeys = {r["parent"] for r in rooms.values()}
    assert len(flats) == len(storeys)  # one flat per storey
    for f in flats:
        types = [rooms[r]["type"] for r in f["rooms"]]
        assert "kueche" in types
        if not f["id"].rsplit("/", 2)[-2].endswith("s1"):
            assert "zimmer" in types, (f["id"], types)


REPAIRS = [  # (rand_lot seed, era, the report note of the repair that lets the building have its interior): each lot was skipped by the flat, reach or opening checks before the repair
    (2, "today", "flat_joined"),           # the flat that a slanted wall leaves without entrance or kitchen joins its neighbour
    (6, "historical", "corridor_corner"),  # the corridors of two wings do not meet: the Gang turns the corner
    (10, "historical", "room_absorbed"),   # a cell cut to a sliver joins the cell beside it, a hall cut too small is a corridor
    (3, "historical", "window_on_spine"),  # the note and the validator see the spine wall on a window with the same foot
    (4, "historical", "window_on_spine"),  # a partition keeps off the opening as the validator sees it (its foot, on a slanted wall)
    (0, "historical", "interior_no_stair"),  # a stair hall without a stair is no root of the level
    (6, "today", "flat_dissolved"),        # nothing of a flat is left beside a cell: its rooms are public stores off the corridor
]


@pytest.mark.parametrize("seed,era,note", REPAIRS)
def test_a_lot_with_slanted_walls_gets_an_interior_by_a_repair_that_the_report_names(seed, era, note):
    """BV7 audit fix of the coverage: on a jittered lot the strict flat checks (one entrance, a kitchen, own doors), the reach check and the opening check drop the interior unless
    the layout adapts. The building has an interior, no check error, and the report names the repair. Cannot see: whether the repaired plan is a good plan (the plans are looked at)."""
    c = json.loads(json.dumps(build.city(lot.load_lots([rand_lot(seed)]), data.parse_mix(VIENNA), None, seed, interior=("b:*",), era=era)))
    b = c["buildings"][0]
    assert "interior" in b["levels"], [r["why"][:150] for r in b["report"] if r["kind"] == "interior_skipped"]
    assert check.errors(c) == []
    assert any(r["kind"] == note for r in b["report"]), note


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("style", [VIENNA, STRECK])
def test_on_odd_lots_the_interior_is_whole_or_missing_with_a_reason(seed, style):
    """On a jittered, rotated or L-shaped lot the layout may not fit: then no interior level is made and the report says why (interior_skipped), it is never made broken.
    Cannot see: how often the layout fits (the sweep in REPORT.md counts that)."""
    c = json.loads(json.dumps(build.city(lot.load_lots([rand_lot(seed)]), data.parse_mix(style), None, seed, interior=("b:*",))))
    assert check.errors(c) == []
    b = c["buildings"][0]
    if not b.get("footprint"):
        return  # no footprint, no building
    if "interior" not in b["levels"]:
        assert any(r["kind"].startswith("interior_") for r in b["report"]), b["report"]
    else:
        assert b["interior"]["counts"]["room"] > 0
