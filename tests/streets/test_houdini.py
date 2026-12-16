"""The pf_citygen_streets HDA, checked in a fresh hython session (hython_checks.py) on networks made here. Skipped without Houdini.
Cannot see: anything hython_checks.py cannot see; networks with eaten streets or invalid junctions (none here).
"""
import json
import math
import os
import subprocess
from pathlib import Path

import pytest

from polyfactory.citygen.streets import area, blocks, build, geom, houdini, network, single
from tests.streets import fixtures
from tests.streets.test_lots import S_CURVE

HYTHON = os.environ.get("HYTHON", "C:/Program Files/Side Effects Software/Houdini 22.0.442/bin/hython.exe")
ASYM = {"name": "asym", "corner_radius": 5.0, "centre_offset": 4.0, "elements": [{"type": "sidewalk", "width": 2.0}, {"type": "verge", "width": 1.5},
        {"type": "lane", "width": 3.0}, {"type": "lane", "width": 3.0}, {"type": "parking", "width": 2.5}, {"type": "sidewalk", "width": 3.0}]}
L_SHAPE = [[0, 0], [600, 0], [600, 200], [300, 200], [300, 500], [0, 500]]


def run(tmp_path, nets, *args):
    files = []
    for name, net in nets.items():
        network.save(net, tmp_path / (name + ".json"))
        files.append(str(tmp_path / (name + ".json")).replace("\\", "/"))
    root = Path(__file__).parents[2]
    env = dict(os.environ, PYTHONPATH=str(root / "polyfactory/scripts/python") + os.pathsep + str(root))
    return subprocess.run([HYTHON, str(Path(__file__).parent / "hython_checks.py"), *args, *files], capture_output=True, text=True, env=env)


# Four networks: a curved street with lots and dead-end side streets, a grid with a curve, a diagonal, an asymmetric template with a verge and
# skeleton lots, a natural L shape with frontage lots and block interiors 1.2 km from the origin (float32 P would round 6e-5 m there), and a natural area of 1.3 km by 1.3 km for the time (2 s ceiling; 0.2 s measured).
@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_hda_builds_seamless_strips_kerbs_junctions_and_lots(tmp_path):
    nets = {"s_curve": single.street({"name": "main", "points": S_CURVE, "template": "local_residential", "left": "townhouse", "right": "shops",
                                       "options": {"side_streets": True}}),
            "grid": blocks.fill(build.build(fixtures.grid_curved() + [fixtures.st("asym", [(-20, 260), (320, 280)], ASYM)])),
            "bend": build.build([fixtures.st("a", [(0, 0), (100, 0)]), fixtures.st("b", [(100, 0), (200, 17.6)], "boulevard_bus_bike"),  # a 10 degree shared mouth,
                                 fixtures.st("u", [(0, 60), (30, 60), (32, 62), (32, 90)], "local_residential")]),  # a bend that folds the inner edge
            "far": blocks.fill(area.generate({"outline": [[x + 1200, z + 1200] for x, z in L_SHAPE], "options": {"pattern": "natural", "cells": True, "regularity": 0.5}}), "suburban"),
            "big": area.generate({"outline": [[0, 0], [1300, 0], [1300, 1300], [0, 1300]], "options": {"pattern": "natural", "cells": True}})}
    r = run(tmp_path, nets)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count(" ok") == 5, r.stdout


# The VEX offset of the shipped asset (offsetline of its build wrangle, run in a detail wrangle at 64 bit) gives the points of geom.offset within 1e-6 m on 200 random
# polylines with hairpins and end lines near parallel to their segments, where the miter limit pulls points back (B-1 of the streets v2 audit). Cannot see: the
# other functions of the wrangle (the scene checks above see their output).
OFFSET_VEX = """import hou, sys, json
hou.hda.installFile(sys.argv[1])
geo = hou.node("/obj").createNode("geo")
snip = geo.createNode("pf_citygen_streets").node("build").parm("snippet").eval()
w = geo.createNode("attribwrangle")
w.parm("class").set(0)
w.parm("vex_precision").set("64")
w.parm("snippet").set(snip[snip.index("vector meet("):snip.index("// A face on the points")] + open(sys.argv[2]).read())
print(json.dumps([list(w.geometry().floatListAttribValue("o%d" % i)) for i in range(int(sys.argv[3]))]))
"""


@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_vex_offset_is_geom_offset(tmp_path):
    rnd, cases, body, pulled = __import__("random").Random(5), [], "", 0
    for i in range(200):
        pts = [(rnd.uniform(-50, 50), rnd.uniform(-50, 50)) for _ in range(rnd.randint(2, 5))]
        if rnd.random() < 0.5:  # a hairpin
            pts.append((pts[-2][0] + rnd.uniform(-1, 1), pts[-2][1] + rnd.uniform(-1, 1)))
        u0, u1 = geom.unit(pts[0], pts[1]), geom.unit(pts[-2], pts[-1])
        ends = [(math.cos(a), math.sin(a)) for a in (math.atan2(u0[1], u0[0]) + rnd.uniform(-0.2, 0.2), math.atan2(u1[1], u1[0]) + rnd.uniform(-0.2, 0.2))]
        d = rnd.choice([1, -1]) * rnd.uniform(1, 10)
        cases.append(geom.offset(pts, d, ends))
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(geom, "MITER", math.inf)
            pulled += geom.offset(pts, d, ends) != cases[-1]
        vec = lambda q: "set(%r, 0, %r)" % tuple(q)
        body += "{vector O[]; offsetline(array(%s), %r, %s, %s, O); float f[]; foreach (vector q; O) { append(f, q.x); append(f, q.z); } adddetailattrib(0, \"o%d\", f); setdetailattrib(0, \"o%d\", f);}\n" % (
            ", ".join(map(vec, pts)), d, vec(ends[0]), vec(ends[1]), i, i)
    (tmp_path / "body.vfl").write_text(body)
    (tmp_path / "off.py").write_text(OFFSET_VEX)
    r = subprocess.run([HYTHON, str(tmp_path / "off.py"), houdini.HDA, str(tmp_path / "body.vfl"), str(len(cases))], capture_output=True, text=True)
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert pulled >= 10 and max(math.dist(q, (v[2 * j], v[2 * j + 1])) for c, v in zip(cases, got) for j, q in enumerate(c)) < 1e-6, (pulled, r.stderr[-2000:])


# The asset finds its package next to its own file, without PYTHONPATH; a copy elsewhere says where it looked. Cannot see: $POLYFACTORY (set by hand).
FIND = """import hou, sys
hou.hda.installFile(sys.argv[2])
n = hou.node("/obj").createNode("geo").createNode("pf_citygen_streets")
n.parm("network").set(sys.argv[1])
try:
    n.cook(force=True)
except hou.OperationFailed:
    pass
print(n.errors() or len(n.geometry().prims()))
"""


@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_hda_finds_its_package_or_says_where_it_looked(tmp_path):
    network.save(build.build([fixtures.st("a", [(0, 0), (50, 0)])]), tmp_path / "n.json")
    (tmp_path / "otls").mkdir()
    (tmp_path / "otls/copy.hda").write_bytes(Path(houdini.HDA).read_bytes())
    (tmp_path / "find.py").write_text(FIND)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "POLYFACTORY")}
    out = [subprocess.run([HYTHON, str(tmp_path / "find.py"), str(tmp_path / "n.json"), str(f)], capture_output=True, text=True, env=env).stdout.strip()
           for f in (houdini.HDA, tmp_path / "otls/copy.hda")]  # one session each: a package imported once stays imported
    assert out[0].isdigit() and int(out[0]) > 0, out
    assert "cannot import polyfactory.citygen.streets" in out[1] and str(tmp_path / "scripts" / "python").replace("\\", "/") in out[1].replace("\\\\", "/").replace("\\", "/"), out


# v1 is retired (polyfactory/legacy/citygen_v1). No shipped file (the package, the otls, the VEX, the toolbar, devScripts) names a retired asset, and in a fresh hython session that
# installs every shipped asset, none of the retired types exists, the package loads and the v2 asset cooks. Cannot see: a scene file that still holds a v1 node.
RETIRED = ["pf_citygen_field_grid", "pf_citygen_field_radial", "pf_citygen_junction", "pf_citygen_mesh", "pf_citygen_segmenter", "pf_citygen_solver", "pf_citygen_tracer",
           "pf_streetfield", "pf_streetgraph", "pf_streetjunction", "pf_streetlots"]


def test_no_shipped_file_names_a_retired_asset():
    root = Path(__file__).parents[2]
    hits = [str(f.relative_to(root)) for top in ("polyfactory", "devScripts", "tests") for f in (root / top).rglob("*") if f.is_file() and "legacy" not in f.relative_to(root).parts
            and f.suffix not in (".pyc", ".png", ".md") and f != Path(__file__) and any(n.encode() in f.read_bytes() for n in RETIRED)]  # tests: a baseline key of a retired asset counts (the notes in .md files may tell the history)
    assert not hits, hits


CHECK = """import glob, hou, sys
for f in sorted(glob.glob(sys.argv[1] + "/otls/*.hda")):
    hou.hda.installFile(f)
names = {t.name() for c in hou.nodeTypeCategories().values() for t in c.nodeTypes().values()}
left = [n for n in sys.argv[3:] if n in names]
from polyfactory.citygen.streets import houdini
node = hou.node("/obj").createNode("geo").createNode("pf_citygen_streets")
node.parm("network").set(sys.argv[2])
node.cook(force=True)
rings = [p for p in houdini.review(node).geometry().prims() if p.attribValue("pf_freeze_id")]
print(left, node.errors(), len(node.geometry().prims()) > 100, len(rings), [p.attribValue("pf_freeze_id") for p in rings][:3])
"""


@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_without_v1_the_package_loads_and_the_asset_cooks_and_outlines_the_freeze(tmp_path):
    from tests.streets.test_edits import frozen
    _, d, net = frozen()
    network.save(net, tmp_path / "a.network.json")  # the asset finds a.edits.json beside it
    (tmp_path / "a.edits.json").write_text(json.dumps(d))
    (tmp_path / "check.py").write_text(CHECK)
    root = Path(__file__).parents[2]
    env = dict(os.environ, PYTHONPATH=str(root / "polyfactory/scripts/python") + os.pathsep + str(root))
    r = subprocess.run([HYTHON, str(tmp_path / "check.py"), str(root / "polyfactory"), str(tmp_path / "a.network.json").replace("\\", "/"), *RETIRED], capture_output=True, text=True, env=env)
    n = len(d["edits"][-1]["snapshot"]["outline"])
    assert r.stdout.strip() == "[] () True %d %s" % (n, ["e1"] * min(n, 3)), r.stdout + r.stderr
