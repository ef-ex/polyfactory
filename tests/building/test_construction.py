"""BV6: the construction level (construction.py) in the data: off unless asked, only for the buildings asked for, its validator and its limit.
The bricks, the roof frame and the connections are made by the asset: hython_construction.py checks them (test_houdini.py starts it).
Every check here was seen red under a mutation (F:/cache/citygen-v2/bv6/REPORT.md)."""
import copy
import json
import math

from polyfactory.citygen.building import build, check, construction, data, edits, geom, lot

from .test_building import rect

VIENNA, STRECK = "at_vienna_perimeter", "at_streckhof"


def city(lots, style, construct=(), **kw):
    return json.loads(json.dumps(build.city(lot.load_lots(lots), data.parse_mix(style), "lot", 0, construct=construct, **kw)))


def by(c):
    return {b["id"]: b for b in c["buildings"]}


def row(n, style_gap=10):
    return [rect("r%d" % i, 14, 16, x=(14 + style_gap) * i) for i in range(n)]


def test_off_by_default_and_only_for_the_buildings_asked():
    """Without --construct the file is the bytes it was before BV6; with it, only the named buildings change, and only by the construction level.
    Cannot see: a change in a building that no test builds (the other gold tests cover the shipped cases)."""
    lots = row(3)
    plain = build.city(lot.load_lots(lots), data.parse_mix(VIENNA), "lot", 0)
    assert json.dumps(plain) == json.dumps(build.city(lot.load_lots(lots), data.parse_mix(VIENNA), "lot", 0, construct=()))
    assert not any("construction" in b["levels"] or "construction" in b for b in plain["buildings"])
    c, p = city(lots, VIENNA, ("b:r1",)), by(json.loads(json.dumps(plain)))
    for i, b in by(c).items():
        if i != "b:r1":
            assert b == p[i]
            continue
        assert b["levels"][-1] == "construction" and b["construction"]["pieces"] > 0
        assert [e for e in b["elements"] if e["level"] != "construction"] == p[i]["elements"]
        assert {k: v for k, v in b.items() if k not in ("levels", "elements", "construction", "report")} == {k: v for k, v in p[i].items() if k not in ("levels", "elements", "report")}
    assert check.errors(c) == []


def test_ids_do_not_depend_on_the_other_buildings():
    """The construction elements of a building are the same when its neighbours are made with or without theirs, and with a pattern.
    Cannot see: the piece names inside the asset (hython_construction.py --alone)."""
    lots = row(2) + [rect("s0", 12, 40, x=60)]
    one = by(city(lots, "%s:0.5,%s:0.5" % (VIENNA, STRECK), ("b:r1",)))["b:r1"]
    every = by(city(lots, "%s:0.5,%s:0.5" % (VIENNA, STRECK), ("b:*",)))
    assert every["b:r1"] == one
    assert all("construction" in b["levels"] for b in every.values())


def test_the_edit_op_construct_by_pattern_and_by_shape_and_its_undo():
    """The edit op construct makes the level for the buildings its pattern names or whose lot its shape touches; a list without it is the build
    without it. Cannot see: the command line (test_command_line_construct)."""
    lots = row(3)
    o = {"mix": {}, "mode": "lot", "seed": 0, "levels": build.LEVELS, "mixes": {"city": VIENNA}}
    doc = lambda *es: {"version": 1, "build": {}, "edits": [{"id": "e%d" % i, **e} for i, e in enumerate(es, 1)]}
    run = lambda d: by(json.loads(json.dumps(edits.replay(lot.load_lots(lots), o, d))))
    on = lambda c: sorted(i for i, b in c.items() if "construction" in b["levels"])
    assert on(run(doc({"op": "construct", "target": "b:r[02]"}))) == ["b:r0", "b:r2"]
    assert on(run(doc({"op": "construct", "shape": [[30, 2], [34, 2], [34, 6]]}))) == ["b:r1"]  # inside lot r1 (x 24 to 38)
    assert on(run(doc())) == []
    far = edits.replay(lot.load_lots(lots), o, doc({"op": "construct", "shape": [[500, 500], [504, 500], [504, 504]]}))
    assert [n["why"] for n in far["edit_report"] if n["kind"] == "edit_missed"] == ["no lot touches the shape"]


def test_command_line_construct(tmp_path):
    from .test_edits import cli
    f = tmp_path / "l.json"
    f.write_text(json.dumps({"lots": row(2)}))
    r = cli("build", str(f), "-o", str(tmp_path / "a.json"), "--style", VIENNA, "--mode", "lot", "--construct", "b:r0")
    assert r.returncode == 0, r.stdout + r.stderr
    a = by(json.loads((tmp_path / "a.json").read_text()))
    assert "construction" in a["b:r0"]["levels"] and "construction" not in a["b:r1"]["levels"]
    r = cli("edit", str(f), "construct", "b:r1", "--style", VIENNA, "--mode", "lot")
    assert r.returncode == 0, r.stdout + r.stderr
    b = by(json.loads((tmp_path / "l.buildings.json").read_text()))
    assert "construction" in b["b:r1"]["levels"]
    assert cli("edit", str(f), "undo").returncode == 0
    assert "construction" not in by(json.loads((tmp_path / "l.buildings.json").read_text()))["b:r1"]["levels"]


def mutated(c, bid, fn):
    m = copy.deepcopy(c)
    fn(by(m)[bid])
    return check.errors(m)


def test_the_validator_sees_a_joist_off_its_wall_and_masses_that_do_not_add_up():
    """Each mutation of the data is red in check.errors; the unmutated file is green. Cannot see: the bricks (the asset lays them)."""
    cs = {"b:v": city([rect("v", 16, 13)], VIENNA, ("b:*",)), "b:s": city([rect("s", 12, 40)], STRECK, ("b:*",))}
    for bid, c in cs.items():
        assert by(c)[bid]["style"] == (VIENNA if bid == "b:v" else STRECK)
        assert check.errors(c) == []
        els = lambda b, k: [e for e in b["elements"] if e["kind"] == k]

        def short(b):  # a joist that stops 0.1 m into its wall (under REST)
            j = next(e for e in els(b, "member") if e["role"] in ("joist", "ceiling"))
            d = [j["b"][i] - j["a"][i] for i in range(3)]
            n = sum(x * x for x in d) ** 0.5
            cut = 0.1  # the joist rests 0.15 m deep: 0.05 m stay, under REST
            j["b"] = [j["b"][i] - d[i] / n * cut for i in range(3)]
            j["mass"] = j["section"][0] * j["section"][1] * (n - cut) * j["density"]
            b["construction"]["mass_kg"] -= j["section"][0] * j["section"][1] * cut * j["density"]
        assert any("does not rest" in m for m in mutated(c, bid, short)), bid

        def heavy(b):
            els(b, "member")[0]["mass"] *= 1.01
        assert any("is not volume * density" in m for m in mutated(c, bid, heavy)), bid

        def total(b):
            b["construction"]["mass_kg"] *= 1.0001
        assert any("is not the sum of its elements" in m for m in mutated(c, bid, total)), bid

        def level(b):
            b["levels"].remove("construction")
        assert any("levels list and the construction elements" in m for m in mutated(c, bid, level)), bid

        def orphan(b):
            els(b, "masonry")[0]["parent"] = b["id"] + "/v1"
        assert any("not under the id of a wall" in m for m in mutated(c, bid, orphan)), bid
    def vault(b):
        els = [e for e in b["elements"] if e["kind"] == "vault"]
        els[0]["mass"] *= 0.99
    assert any("is not volume * density" in m for m in mutated(cs["b:v"], "b:v", vault))


def test_a_building_over_the_limit_is_refused_and_a_large_one_warned():
    """The piece count is estimated before anything is built; over maxPieces the level is not made and the report says why, over warnPieces it is
    made with a warning. Cannot see: the real piece count of the asset (printed by hython_construction.py; 234 421 against 208 836 estimated)."""
    c = city([rect("v", 16, 13)], VIENNA)
    b = c["buildings"][0]
    els, rep, s = construction.make(b, {"warnPieces": 10, "maxPieces": 10 ** 9})
    assert els and [r["kind"] for r in rep if r["kind"].startswith("construction_")] == ["construction_large"]
    els, rep, s = construction.make(b, {"maxPieces": 1000})
    assert not els and rep[-1]["kind"] == "construction_refused" and s["pieces"] > 1000
    limits = data.load("system", "at_ziegel_gruenderzeit")["construction"]["limits"]
    assert s["pieces"] < limits["warnPieces"] < limits["maxPieces"]  # the shipped limits let a Vienna house through without a warning


# BV6 audit fixes: the data that the asset lays. A taller house beside a lower one (2 and 3 storeys), the BV3a L lot and curved lot at 2 storeys.
TALL = {"lot": {"a": [{"style": VIENNA, "override": {"storeys": {"2": 1}}}], "b": [{"style": VIENNA, "override": {"storeys": {"3": 1}}}]}}
LOW = lambda ids: {"lot": {i: [{"style": VIENNA, "override": {"storeys": {"2": 1}}}] for i in ids}}


def mixed(lots, mixes):
    return json.loads(json.dumps(build.city(lot.load_lots(lots), {}, "lot", 0, mixes=mixes, construct=("b:*",))))


def bv3a(*ids):
    cases = {l["id"]: l for l in json.loads(open(__file__.replace("test_construction.py", "cases/bv3a_lots.json"), encoding="utf-8").read())["lots"]}
    return [cases[i] for i in ids]


def quads(e):
    """The plan quads of the rows of a masonry element: [(parity, quad)]."""
    fr = (tuple(e["line"][0]), None, tuple(e["in"]), None)
    a = e["line"][0]
    L = math.dist(*e["line"])
    u = ((e["line"][1][0] - a[0]) / L, (e["line"][1][1] - a[1]) / L)
    n = e["in"]
    P = lambda uu, ww: (a[0] + u[0] * uu + n[0] * ww, a[1] + u[1] * uu + n[1] * ww)
    return [(r[0], [P(r[4], r[2]), P(r[5], r[2]), P(r[5], r[3]), P(r[4], r[3])]) for r in e["rows"]]


def test_the_rows_of_two_walls_never_share_ground():
    """The rows of the masonry of the walls of one storey, course parity by parity, share no area (to 1e-6 m2), at square, slanted, reflex and
    flat corners and at wall joins (the rows that bind in reach into the other wall, whose units are cut by holes there, so the holes are taken
    off). Seen red: without the cut of the other wall's rows at a corner (the BV6 overlap at the curved lot's corners). Cannot see: the holes."""
    for c in (mixed(bv3a("rc_c000", "a001"), LOW(["rc_c000", "a001"])),):
        for b in c["buildings"]:
            ms = [e for e in b["elements"] if e["kind"] == "masonry" and "slope" not in e]
            tooth = {(e["id"], j) for e in ms for j in e["joins"]}
            bad = []
            for x in ms:
                for y in ms:
                    if x["id"] >= y["id"] or abs(x["z0"] - y["z0"]) > 1e-6:
                        continue
                    for px, qx in quads(x):
                        for py, qy in quads(y):
                            if px == py and geom.overlap_area(qx, qy) > 1e-6:
                                ox, oy = x["parent"].rsplit("/mw")[0], y["parent"]
                                hole_cut = any(h[2] < x["z0"] + 0.2 for h in y["holes"]) and (x["id"], y["parent"]) in tooth or any(h[2] < y["z0"] + 0.2 for h in x["holes"]) and (y["id"], x["parent"]) in tooth
                                if not hole_cut:
                                    bad.append((x["id"], y["id"], px))
            assert not bad, bad[:5]


def test_a_fire_wall_above_a_lower_neighbour_stands_on_walls_and_no_board_enters_a_wall():
    """The taller house lays its own wall under its bare fire wall in every storey (supports), as thick as the system's party wall, and its spine
    stops at that wall's face; no board strip of either house, nor of the curved lot (a spine that ends slanted on an outer wall), shares ground
    with a wall that stands on its floor. Seen red: supports() returning the walls unchanged (no base walls), trim_strip() returning the strip
    unchanged (the BV6 audit M1: 151 overlaps), trim_strip() without the narrowing at a slanted wall end. Cannot see: the bricks."""
    c = mixed([rect("a", 12, 13, x=0), rect("b", 12, 13, x=12)], TALL)
    curved = json.loads(json.dumps(build.city(lot.load_lots(bv3a("rc_c000")), data.parse_mix(VIENNA), "lot", 0, construct=("b:*",))))
    b = by(c)["b:b"]
    base = sorted(e["id"] for e in b["elements"] if "/base" in e["id"])
    assert base == ["b:b/v1/s3/w4/base1/mw", "b:b/v1/s3/w4/base2/mw"], base
    assert [by(c)["b:b"]["elements"][[e["id"] for e in b["elements"]].index(i)]["thickness"] for i in base] == [0.3, 0.3]
    for bb in c["buildings"] + curved["buildings"]:
        walls = [e for e in bb["elements"] if e["kind"] == "wall"] + [dict(e, kind="wall") for e in bb["elements"] if "/base" in e["id"]]
        for cov in (e for e in bb["elements"] if e["kind"] == "covering"):
            d = next(e for e in bb["elements"] if e["id"] == cov["parent"])["span_dir"]
            n = (-d[1], d[0])
            for q in cov["strips"]:
                h = q[4] / 2
                rect_ = [(q[0] - n[0] * h, q[1] - n[1] * h), (q[2] - n[0] * h, q[3] - n[1] * h), (q[2] + n[0] * h, q[3] + n[1] * h), (q[0] + n[0] * h, q[1] + n[1] * h)]
                for w in walls:
                    if abs(w["z0"] - (cov["z0"] - 0.24)) < 0.3 and w["z0"] <= cov["z0"] < w["z0"] + w["height"]:
                        assert geom.overlap_area(rect_, [tuple(p) for p in w["polygon"]]) < 1e-6, (cov["id"], w["id"])


def test_the_estimate_counts_the_units_the_asset_lays():
    """The piece estimate counts the units as the asset lays them: a wall of 2 x 1 m, 0.29 m thick, in Blockverband (courses of 0.075 m, units
    0.29 x 0.14 m), counted by hand. Seen red: the old estimate from the wall volume (175). Cannot see: the asset (the hython check count compares
    the real count within 20 percent)."""
    m = {"unitM": [0.29, 0.14, 0.065], "headJointM": 0.01, "bedJointM": 0.01, "bond": "block", "material": "brick"}
    w = {"id": "w", "line": [[0, 0], [2, 0]], "polygon": [[0, 0], [2, 0], [2, 0.29], [0, 0.29]], "thickness": 0.29, "z0": 0.0, "height": 1.0}
    e = construction.masonry("w/mw", "w", w, m, {"brick": {"densityKgM3": 1800}})
    # 14 courses (13 whole, the top one 0.025 m): 7 even, 7 odd. Even: two stretcher rows, each a 3/4 brick (0.2175) and six more, the last cut at
    # 2 m: 7 units per row. Odd: one header row, a unit every 0.15 m from 0 to 1.95 (the last 0.05 long): 14 units.
    assert construction.count_units(e)[0] == 7 * 14 + 7 * 14


def test_a_file_whose_buildings_together_pass_the_warn_limit_warns():
    """The limits act per building, so the asset also warns when the built construction levels of a file pass the warn limit together (BV6 audit
    S4). Seen red: total_warning() returning None. Cannot see: the node warning itself (houdini.construction_report adds it)."""
    c = city(row(3), VIENNA, ("b:*",))
    n = sum(b["construction"]["pieces"] for b in c["buildings"])
    for b in c["buildings"]:
        b["construction"]["limits"]["warnPieces"] = n
    assert construction.total_warning(c) is None
    c["buildings"][1]["construction"]["limits"]["warnPieces"] = n - 1
    w = construction.total_warning(c)
    assert w and w.startswith("the construction level of 3 buildings has about %d pieces" % sum(b["construction"]["pieces"] for b in c["buildings"]))
