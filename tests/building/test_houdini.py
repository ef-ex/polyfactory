"""The pf_citygen_buildings HDA, checked in a fresh hython session (hython_checks.py) on buildings files made here. Skipped without Houdini.
Cannot see: anything hython_checks.py cannot see.
"""
import json
import os
import random
import re
import subprocess
from pathlib import Path

import pytest

from polyfactory.citygen.building import build, data, houdini, lot
from tests.building.test_building import rect

HYTHON = os.environ.get("HYTHON", "C:/Program Files/Side Effects Software/Houdini 22.0.442/bin/hython.exe")
ROOT = Path(__file__).parents[2]
ENV = dict(os.environ, PYTHONPATH=str(ROOT / "polyfactory/scripts/python") + os.pathsep + str(ROOT))
LOT_U = [{"id": "u", "polygon": [[0, 0], [40, 0], [40, 50], [0, 50]], "roles": ["front", "side", "rear", "side"]}]


def city(tmp_path, name, lots, mix, mode, seed=0):
    c = build.city(lot.load_lots(lots), data.parse_mix(mix), mode, seed)
    (tmp_path / (name + ".json")).write_text(json.dumps(c), encoding="utf-8")
    return c, str(tmp_path / (name + ".json"))


def random_lots(n, rnd):
    """n sheared quads of 12 to 40 m on a grid 60 m apart, 400 m from the origin."""
    out = []
    for i in range(n):
        w, d, sh = rnd.uniform(12, 40), rnd.uniform(12, 40), rnd.uniform(-6, 6)
        x, z = 400 + 60 * (i % 20), 400 + 60 * (i // 20)
        out.append({"id": "q%03d" % i, "polygon": [[x, z], [x + w, z], [x + w + sh, z + d], [x + sh, z + d]]})
    return out


# The Streckhof (gable, dwelling, stable and barn in one line), a Vienna courtyard block (hip ring), a Vienna L and U in mode fit, a row of four
# Vienna lots (party walls, fire wall gables), the 12 lots of the arc15 network, 200 random lots, and the BV3a audit lots in mode lot (an L lot, a
# curved lot and a hexagon with two abut edges whose roofs failed to cook with any other building; the re-check's curved lots c000 alone and c001
# between two neighbours (every edge abuts), the trapezoid v019 with its neighbours, L lots with one eave edge (fire walls that rise to a raised roof)
# and a rectangle 0.5 micrometre from a square (two skeleton nodes 5e-7 m apart)) for both styles. Ceilings for the facade cook (BV3b): 1 s for
# arc15, 7 s and 300 MB for the 200 lots (4.7 s and 218 MB measured, three quarters of it the Python marshalling of 150 000 facade rows).
@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_hda_builds_closed_walls_holes_and_roofs(tmp_path):
    files = [city(tmp_path, "streckhof", [rect("e", 20, 60)], "at_streckhof", "fit")[1],
             city(tmp_path, "block", [rect("blk", 60, 60, roles=("front", "side_street", "front", "side_street"))], "at_vienna_perimeter", "lot")[1]]
    for name, seed in (("L", 0), ("U", 8)):
        c, f = city(tmp_path, name, LOT_U, "at_vienna_perimeter", "fit", seed)
        assert c["buildings"][0]["footprint"]["shape"]["id"] == name  # the seed still draws the shape
        files.append(f)
    files.append(city(tmp_path, "row", [rect("r%d" % i, 14, 32, x=14 * i) for i in range(4)], "at_vienna_perimeter", "lot")[1])
    files.append(city(tmp_path, "arc15", json.loads((ROOT / "tests/building/cases/arc15_lots.json").read_text())["lots"], "at_streckhof:0.5,at_vienna_perimeter:0.5", None)[1])
    files.append(city(tmp_path, "rand200", random_lots(200, random.Random(11)), "at_streckhof:0.5,at_vienna_perimeter:0.5", None, 3)[1])
    bv3a = json.loads((ROOT / "tests/building/cases/bv3a_lots.json").read_text())["lots"]  # an L lot, a curved lot, three network lots with abut edges
    files += [city(tmp_path, "bv3a_" + s, bv3a, s, "lot")[1] for s in ("at_vienna_perimeter", "at_streckhof")]
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_checks.py"), "--ceiling", "9,9,9,9,9,1,7", *files], capture_output=True, text=True, env=ENV)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count(" ok") == 9, r.stdout
    mb = float(re.search(r"rand200.json: .* instances \(at most \d+ of one\), ([\d.]+) MB", r.stdout).group(1))
    assert mb < 300, r.stdout  # the facade level of 200 random lots, packed: 218 MB measured (unpacked 1344 MB)


# BV4: a mixed district (two zones, a block mix, a lot mix, an override of storeys and palette, keep, a refusal) cooks and passes the same checks.
@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_hda_cooks_a_mixed_district(tmp_path):
    lots = [rect("m%d_%d" % (b, k), 14, 34, x=14 * k, z=60 * b, block="B%d" % b, zone="z1" if b < 2 else "z2") for b in range(4) for k in range(6)] + [rect("tiny", 8, 20, x=200, z=0, block="B0", zone="z1")]
    pal = {"walls": [{"name": "red", "wall": [0.7, 0.2, 0.2], "trim": [0.9, 0.9, 0.9]}]}
    mixes = {"city": "at_vienna_perimeter:0.5,at_streckhof:0.5;choice=stratified", "zone": {"z2": [{"style": "at_vienna_perimeter", "override": {"storeys": {"3": 1, "4": 1, "5": 1}, "palette": pal}}]},
             "block": {"B1": {"styles": [{"style": "at_vienna_perimeter"}], "keep": {"storeys": 1}}, "B3": "at_streckhof"}, "lot": {"tiny": "at_streckhof"}}
    c = build.city(lot.load_lots(lots), {}, None, 6, mixes=mixes)
    assert {b["style"] for b in c["buildings"]} == {"at_streckhof", "at_vienna_perimeter"} and {b["mix_from"] for b in c["buildings"]} == {"city", "zone", "block", "lot"}
    assert any("override" in b for b in c["buildings"]) and any(r["kind"] == "style_refused" for b in c["buildings"] for r in b["report"])
    f = tmp_path / "mixed.json"
    f.write_text(json.dumps(c), encoding="utf-8")
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_checks.py"), "--ceiling", "9", str(f)], capture_output=True, text=True, env=ENV)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count(" ok") == 1, r.stdout


@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_facade_timing_ceiling_is_the_best_of_three_cooks_and_can_still_fail(tmp_path):
    """BV7 audit S7: a ceiling on one cook failed on a loaded machine (7.06 s over 7.00 s). The check takes the best of three cooks when the first is over. A ceiling that the asset cannot
    keep (1 ms) must still fail, with the message. Cannot see: a load that lasts through all three cooks."""
    f = city(tmp_path, "t", [rect("t", 14, 12)], "at_vienna_perimeter", "lot")[1]
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_checks.py"), "--ceiling", "0.001", f], capture_output=True, text=True, env=ENV)
    assert r.returncode == 1 and "is over the ceiling 0.00 s" in r.stdout, r.stdout[-800:] + r.stderr[-400:]
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_checks.py"), "--ceiling", "9", f], capture_output=True, text=True, env=ENV)
    assert r.returncode == 0, r.stdout[-800:] + r.stderr[-400:]


# The asset finds its package next to its own file, without PYTHONPATH; a copy elsewhere says where it looked. Cannot see: $POLYFACTORY (set by hand).
FIND = """import hou, sys
hou.hda.installFile(sys.argv[2])
n = hou.node("/obj").createNode("geo").createNode("pf_citygen_buildings")
n.parm("buildings").set(sys.argv[1])
try:
    n.cook(force=True)
except hou.OperationFailed:
    pass
print(n.errors() or len(n.geometry().prims()))
"""


@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_hda_finds_its_package_or_says_where_it_looked(tmp_path):
    _, f = city(tmp_path, "one", [rect("a", 30, 12.5)], "at_vienna_perimeter", "lot")
    (tmp_path / "otls").mkdir()
    (tmp_path / "otls/copy.hda").write_bytes(Path(houdini.HDA).read_bytes())
    (tmp_path / "find.py").write_text(FIND)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "POLYFACTORY")}
    out = [subprocess.run([HYTHON, str(tmp_path / "find.py"), f, str(h)], capture_output=True, text=True, env=env).stdout.strip()
           for h in (houdini.HDA, tmp_path / "otls/copy.hda")]  # one session each: a package imported once stays imported
    assert out[0].isdigit() and int(out[0]) > 0, out
    assert "cannot import polyfactory.citygen.building" in out[1] and str(tmp_path / "scripts" / "python").replace("\\", "/") in out[1].replace("\\\\", "/").replace("\\", "/"), out


# BV6: the construction level of a Vienna house and a Streckhof (hython_construction.py: fill, overlap, openings, outside, rest, rafters, masses,
# ids, connections, report), each also alone (its pieces must not change), and a file with lowered limits (one building large, one refused).
TWO = [{"id": "v1", "front": [[0, 0], [16, 0]], "polygon": [[0, 0], [16, 0], [16, -13], [0, -13]]},
       {"id": "s1", "front": [[40, 0], [52, 0]], "polygon": [[40, 0], [52, 0], [52, -40], [40, -40]]}]
TWO_MIX = {"lot": {"v1": "at_vienna_perimeter", "s1": "at_streckhof"}}


def construct(tmp_path, name, construct, lots=TWO, mixes=TWO_MIX):
    c = build.city(lot.load_lots(lots), {}, "lot", 0, mixes=mixes, construct=construct)
    (tmp_path / (name + ".json")).write_text(json.dumps(c), encoding="utf-8")
    return str(tmp_path / (name + ".json"))


@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_hda_builds_the_construction_level(tmp_path):
    from polyfactory.citygen.building import construction
    two, v1, s1 = construct(tmp_path, "two", ("b:*",)), construct(tmp_path, "v1", ("b:v1",)), construct(tmp_path, "s1", ("b:s1",))
    c = build.city(lot.load_lots([rect("a", 14, 12), rect("b", 14, 12, x=30)]), data.parse_mix("at_vienna_perimeter"), "lot", 0)
    construction.add(c["buildings"][0], {"warnPieces": 1000, "maxPieces": 10 ** 9})
    construction.add(c["buildings"][1], {"warnPieces": 10, "maxPieces": 100})
    assert [b["levels"][-1] for b in c["buildings"]] == ["construction", "facade"]
    (tmp_path / "limits.json").write_text(json.dumps(c), encoding="utf-8")
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_construction.py"), two, str(tmp_path / "limits.json"), "--alone", v1, "--alone", s1],
                       capture_output=True, text=True, env=ENV)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count(" ok") == 4, r.stdout
    mb = float(re.search(r"two.json: cook [\d.]+ s, \d+ pieces \(\d+ prototypes\), ([\d.]+) MB", r.stdout).group(1))
    assert mb < 200, r.stdout  # 143 MB measured for 236 326 pieces


@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_construction_level_of_party_walls_l_and_curved_lots(tmp_path):
    """The lots of the BV6 audit (hython_construction.py, all checks with the connections): a 3-storey house beside a 2-storey one (the fire wall
    above the lower neighbour stands on its own walls), the L lot a001 and the curved lot rc_c000 of BV3a at 2 storeys (slanted corners and
    wall joins, an inner roof corner)."""
    cases = {l["id"]: l for l in json.loads((Path(__file__).parent / "cases" / "bv3a_lots.json").read_text(encoding="utf-8"))["lots"]}
    low = lambda i, n=2: [{"style": "at_vienna_perimeter", "override": {"storeys": {str(n): 1}}}]
    files = [construct(tmp_path, "tall", ("b:*",), [rect("a", 12, 13), rect("b", 12, 13, x=12)], {"lot": {"a": low("a"), "b": low("b", 3)}}),
             construct(tmp_path, "l2", ("b:*",), [cases["a001"]], {"lot": {"a001": low("a001")}}),
             construct(tmp_path, "c2", ("b:*",), [cases["rc_c000"]], {"lot": {"rc_c000": low("rc_c000")}})]
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_construction.py")] + files, capture_output=True, text=True, env=ENV)
    assert r.returncode == 0 and r.stdout.count(" ok") == 3, r.stdout + r.stderr


@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_interior_walls_and_the_ceiling_joists_do_not_overlap(tmp_path):
    """BV7 audit M3: with an interior, the bricks of an inner wall in the top storey stop under the ceiling joists (before the fix: 4 pieces of a partition shared up to 0.25 m with a
    joist on the Streckhof 12x40 of today and on the Vienna 14x22). hython_construction.py --only overlap: no two pieces share more than 1 mm. Cannot see: the other checks of that
    script on inner walls (they are made for outer walls: fill, outside, bond and stand report on the partitions and are not part of this check)."""
    files = []
    for style, w, d in (("at_vienna_perimeter", 14, 22), ("at_streckhof", 12, 40)):
        c = build.city(lot.load_lots([rect("r0", w, d)]), data.parse_mix(style), "lot", 0, interior=("b:*",), era="today", construct=("b:*",))
        f = tmp_path / (style + ".json")
        f.write_text(json.dumps(c), encoding="utf-8")
        files.append(str(f))
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_construction.py"), "--only", "overlap", *files], capture_output=True, text=True, env=ENV)
    assert r.returncode == 0 and r.stdout.count(" ok") == 2 and re.findall(r"overlap: \d+ pairs tested, 0 overlap", r.stdout).__len__() == 2, r.stdout[-2500:] + r.stderr[-800:]


@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_construction_level_rests_and_breaks_in_an_rbd_solver(tmp_path):
    f = construct(tmp_path, "s1", ("b:s1",), lots=TWO[1:])
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_rbd.py"), f, str(tmp_path)], capture_output=True, text=True, env=ENV)
    assert r.returncode == 0 and "rbd ok" in r.stdout, r.stdout + r.stderr


# BV7: the interior level (hython_interior.py: volume, holes, leaves, treads, slabs, rungs) of a Vienna house in both eras and a Streckhof in both eras.
@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_hda_builds_the_interior_level(tmp_path):
    files = []
    for style, w, d, era in (("at_vienna_perimeter", 18, 30, "historical"), ("at_vienna_perimeter", 18, 30, "today"), ("at_streckhof", 10, 30, "historical"), ("at_streckhof", 10, 30, "today")):
        c = build.city(lot.load_lots([rect("r0", w, d)]), data.parse_mix(style), "lot", 0, interior=("b:*",), era=era)
        f = tmp_path / ("%s_%s.json" % (style, era))
        f.write_text(json.dumps(c), encoding="utf-8")
        files.append(str(f))
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_interior.py"), *files], capture_output=True, text=True, env=ENV)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
    assert r.stdout.count("solids measured") == 4 and "0 failures" in r.stdout, r.stdout
