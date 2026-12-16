"""BV6: the construction level (construction.py) in the data: off unless asked, only for the buildings asked for, its validator and its limit.
The bricks, the roof frame and the connections are made by the asset: hython_construction.py checks them (test_houdini.py starts it).
Every check here was seen red under a mutation (F:/cache/citygen-v2/bv6/REPORT.md)."""
import copy
import json

from polyfactory.citygen.building import build, check, construction, data, edits, lot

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
