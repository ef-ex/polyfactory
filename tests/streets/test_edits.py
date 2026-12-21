"""Checks for the edit list and the freeze area (edits.py, freeze.py). Each check has been seen red under a mutation (list in n5/REPORT.md).
Every check says in its comment what it cannot see.
"""
import copy
import json
import math
import random

import pytest
from hypothesis import example, given, settings

from polyfactory.citygen.streets import __main__ as cli, build, edits, freeze, geom, network
from tests.streets import fixtures
from tests.streets.fixtures import FIXTURES, grid, grid_diagonals, star
from tests.streets.test_area import seeds
from tests.streets.test_streets import dist_to_line

N, S = "x:h1|v1|0", "h2@x:h2|v1|0..x:h2|v2|0"  # a junction and a street of grid4x4 (50 m grid)
# min_cross_angle 30: the value these checks were made with. With 20 (the N6 default) seed 6 turns a frozen block at an acute outline junction into
# another block, and the replay reports freeze_block_missing (see n6/REPORT.md, open problems).
AREA = {"outline": [[0, 0], [400, 0], [420, 300], [200, 380], [-20, 320]], "options": {"pattern": "natural", "cells": True, "block": 90, "seed": 3, "regularity": 0.6, "min_cross_angle": 30},
        "streets": [{"name": "main", "points": [[-40, 150], [200, 170], [440, 140]], "template": "arterial_median"}]}
SHAPE = [[100, 80], [300, 80], [300, 220], [100, 220]]
WIDE = [[-30, 100], [200, 100], [200, 320], [-30, 320]]  # two whole blocks of the seed 3 network; it cuts streets at its edge
JOG = [fixtures.st("h", [(-40, 0), (60, 0)]), fixtures.st("a", [(0, -40), (0, 40)], "local_residential"), fixtures.st("b", [(20, -40), (20, 40)], "local_residential")]  # two junctions 20 m apart
G3 = {"name": "main", "points": [[0, 0], [300, 0]], "template": "local_residential", "options": {"side_every": 100}}


def doc(*es, lots=None):
    return {"version": 1, "lots": lots, "edits": [dict(e, id="e%d" % (i + 1)) for i, e in enumerate(es)]}


def at(net, i):
    return next((n["x"], n["z"]) for n in net["nodes"] if n["id"] == i)


def street(net, i):
    return next(s for s in net["streets"] if s["id"] == i)


def ids(net):
    return {s["id"] for s in net["streets"]}, {n["id"] for n in net["nodes"]}


# Each command on grid4x4: its effect by id, a valid network, the entry kept in the list. Cannot see: the look of the result (the Houdini checks do).
EFFECT = {
    "move_junction": ({"target": N, "to": [55, 52]}, lambda b, n: at(n, N) == (55, 52) and all(street(n, s["id"])["points"][i] == [55, 52] for s in b["streets"] for i, k in ((0, "node_a"), (-1, "node_b")) if s[k] == N)),
    "reroute_street": ({"target": S, "through": [[75, 106]]}, lambda b, n: [75, 106] in street(n, S)["points"]),
    "merge_junctions": ({"target": "x:a|h|0", "with": ["x:b|h|0"]}, lambda b, n: "x:b|h|0" not in ids(n)[1] and at(n, "x:a|h|0") == (10, 0)),
    "split_street": ({"target": S, "at": [75, 100]}, lambda b, n: at(n, "e1:split") == (75, 100) and street(n, S)["node_b"] == "e1:split" and len(n["streets"]) == len(b["streets"]) + 1),
    "delete_street": ({"target": S}, lambda b, n: S not in ids(n)[0] and len(n["streets"]) == len(b["streets"]) - 1),
    "set_template": ({"target": S, "template": "alley"}, lambda b, n: street(n, S)["template"] == "alley"),
    "set_class": ({"target": S, "class": "x"}, lambda b, n: street(n, S)["class"] == "x"),
    "unlock": ({"target": S}, lambda b, n: not street(n, S)["locked"]),
    "lock": ({"target": S}, lambda b, n: street(n, S)["locked"]),
    "add_street": ({"target": "new", "points": [[0, 30], [150, 80]], "template": "local_residential"}, lambda b, n: street(n, "e1:new")["locked"] and len(n["streets"]) > len(b["streets"]) + 1),
}


@pytest.mark.parametrize("op", EFFECT)
def test_each_command_applies_by_id_and_a_missing_target_is_reported(op):
    args, effect = EFFECT[op]
    spec = JOG if op == "merge_junctions" else FIXTURES["grid4x4"]()
    base = edits.rebuild(spec, doc())
    net = edits.rebuild(spec, doc(dict(args, op=op)))
    assert network.errors(net) == [] and not [r for r in net["report"] if r["kind"] == "edit_missed"] and len(net["edits"]) == 1
    assert effect(base, net)
    miss = edits.rebuild(spec, doc(dict(args, op=op, **({"template": "nope"} if op == "add_street" else {"target": "nope"}))))  # a new street has no target to miss: its template is wrong
    r = [r for r in miss["report"] if r["kind"] == "edit_missed"]
    assert len(r) == 1 and r[0]["index"] == 0 and r[0]["why"] and len(miss["edits"]) == 1  # reported and kept
    assert [miss[k] for k in ("nodes", "streets")] == [base[k] for k in ("nodes", "streets")]  # nothing else happened


# A bad entry (an argument is missing, an unknown op, a move that leaves a street with no length) is reported at its index and the rest of the list runs.
# Cannot see: other kinds of wrong arguments (a point that is not a pair).
def test_a_bad_entry_is_reported_and_the_next_edits_run():
    d = doc({"op": "move_junction", "target": N}, {"op": "jump", "target": N}, {"op": "set_class", "target": S, "class": "x"}, {"op": "merge_junctions", "target": N, "with": [N]})
    net = edits.rebuild(FIXTURES["grid4x4"](), d)
    assert [r["index"] for r in net["report"] if r["kind"] == "edit_missed"] == [0, 1, 3] and street(net, S)["class"] == "x"


# Stubs belong to a G3 street; in the other modes they are reported.
def test_show_and_hide_stubs():
    n = lambda *es: len(edits.rebuild(G3, doc(*es))["streets"])
    assert n() == 1 and n({"op": "show_stubs", "target": "main"}) > 3 and n({"op": "show_stubs", "target": "main"}, {"op": "hide_stubs", "target": "main"}) == 1
    net = edits.rebuild(FIXTURES["grid4x4"](), doc({"op": "show_stubs", "target": "main"}))
    assert [r["kind"] for r in net["report"] if r["kind"] == "edit_missed"] == ["edit_missed"]


# A rebuild from the same input and list gives the same bytes, with all commands, the freeze and the lots. Cannot see: another machine or another Python.
def test_replay_is_byte_identical():
    d = doc(*[dict(EFFECT[o][0], op=o) for o in ("move_junction", "split_street", "add_street", "set_template")], lots="urban")
    spec = FIXTURES["grid4x4"]()
    assert json.dumps(edits.rebuild(spec, d)) == json.dumps(edits.rebuild(spec, copy.deepcopy(d)))


# 30 random networks (a grid, a grid with diagonals, a star), 5 random edits each (move a junction by up to 5 m, reroute through one point, delete, set a template, split):
# every street and node that no edit reported as touched keeps its id, its position and its nodes. Cannot see: trims, mouth lines and junction polygons (they follow
# the templates), and what an edit changes through a merge of junctions, which the small moves avoid.
# Audit M-3: seeds 774960, 2358 and 1898 (found by a fresh database) split a street and then reroute it through a point that lies past the new end of the piece. The line folded
# back over its sibling (15.4, 6.4 and 9.1 m on top of each other). reroute_street now reports edit_missed with the reason, and the three seeds run as examples.
@example(774960)
@example(2358)
@example(1898)
@settings(max_examples=30, deadline=None)
@given(seeds)
def test_untouched_elements_keep_their_id_and_position(seed):
    rnd = random.Random(seed)
    spec = rnd.choice([lambda: grid(rnd.randint(3, 5), rnd.uniform(60, 90)), lambda: grid_diagonals(rnd.randint(3, 4), rnd.uniform(80, 100), 3.0), star])()
    base = build.build(spec)
    nodes, streets = sorted(n["id"] for n in base["nodes"]), sorted(s["id"] for s in base["streets"])
    es = []
    for _ in range(5):
        op, s, nd = rnd.choice(["move_junction", "reroute_street", "delete_street", "set_template", "split_street"]), street(base, rnd.choice(streets)), rnd.choice(nodes)
        if op == "split_street" and geom.length(s["points"]) < 70:
            op = "set_template"  # a node closer than 15 m to another one is merged with it (the cluster rule), and that is not what this check is about
        mid = geom.point_at(s["points"], geom.length(s["points"]) / 2)
        es.append({"move_junction": {"target": nd, "to": [at(base, nd)[0] + rnd.uniform(-5, 5), at(base, nd)[1] + rnd.uniform(-5, 5)]},
                   "reroute_street": {"target": s["id"], "through": [[mid[0] + rnd.uniform(-4, 4), mid[1] + rnd.uniform(-4, 4)]]},
                   "delete_street": {"target": s["id"]}, "set_template": {"target": s["id"], "template": "alley"},
                   "split_street": {"target": s["id"], "dist": geom.length(s["points"]) * rnd.uniform(0.4, 0.6)}}[op] | {"op": op})
    log = []
    net = edits.rebuild(spec, doc(*es), log)
    assert network.errors(net) == []
    touched = {i for _, t, _ in log for i in t}
    b, n = {s["id"]: s for s in base["streets"]}, {s["id"]: s for s in net["streets"]}
    for i in set(b) - touched:
        assert i in n and n[i]["points"] == b[i]["points"] and (n[i]["node_a"], n[i]["node_b"]) == (b[i]["node_a"], b[i]["node_b"]), i
    for i in set(nodes) - touched:
        assert at(net, i) == at(base, i), i


# Audit M-3, by hand: reroute_street refuses a line that folds back (edit_missed, "folds back", the street stays) (a) over itself: through a point at 80 % and one at 30 % of the street;
# (b) over the sibling piece of an earlier split: through a point 15 m past the new end of the piece. A bend through one point beside the street is applied. Cannot see: other ways to stack a line.
@pytest.mark.parametrize("case", ["self", "sibling", "bend"])
def test_reroute_that_folds_back_is_refused(case):
    spec = FIXTURES["grid4x4"]()
    base = edits.rebuild(spec, doc())
    pts, L = street(base, S)["points"], geom.length(street(base, S)["points"])
    P = lambda f, side=0.0: [round(c, 6) for c in (lambda p: (p[0] + side * 0.0, p[1] + side))(geom.point_at(pts, f * L))]
    pre = [{"op": "split_street", "target": S, "dist": 0.4 * L}] if case == "sibling" else []
    through = {"self": [P(0.8), P(0.3)], "sibling": [P(0.4 + 15 / L)], "bend": [P(0.5, 6.0)]}[case]
    net = edits.rebuild(spec, doc(*pre, {"op": "reroute_street", "target": S, "through": through}))
    miss = [r for r in net["report"] if r["kind"] == "edit_missed"]
    assert network.errors(net) == []
    if case == "bend":
        assert miss == [] and len(street(net, S)["points"]) > 2
    else:
        assert len(miss) == 1 and "folds back" in miss[0]["why"], miss
        assert street(net, S)["points"] == street(edits.rebuild(spec, doc(*pre)), S)["points"]


# --- freeze -------------------------------------------------------------------------------------------------------------------------

def frozen(shape=SHAPE, exact=False, *before, seed=3, lots="urban"):
    """AREA with the given seed, the edits `before`, and a freeze of the shape: returns (spec, doc, the network at freeze time)."""
    spec = copy.deepcopy(AREA)
    d, log = doc(*before, lots=lots), []
    net = edits.rebuild(spec, d, log)
    e = {"id": "e%d" % (len(before) + 1), "op": "freeze_area", "shape": shape, "exact": exact}
    e.update(freeze.make(net, e["id"], shape, None, exact, log))
    d["edits"].append(e)
    return spec, d, edits.rebuild(spec, d)


def same(a, b, keys):
    return all(a[k] == b[k] for k in keys)


# The freeze snapshot against the same area with another seed (3 seeds, whole blocks and exact): every frozen street, node and lot is there with the same id, points, template and
# polygon; the outside is not the same network (so the check is not empty). Cannot see: the order of the lists, and a network whose outside is the same by chance.
@pytest.mark.parametrize("exact, seed", [(False, 4), (False, 5), (True, 6)])
def test_a_freeze_keeps_its_elements_when_the_seed_changes(exact, seed):
    spec, d, first = frozen(WIDE if exact else SHAPE, exact)  # an exact shape freezes the blocks that lie wholly inside it
    sn = d["edits"][-1]["snapshot"]
    other = copy.deepcopy(spec)
    other["options"]["seed"] = seed
    net = edits.rebuild(other, d)
    assert network.errors(net) == [] and len(sn["streets"]) > 10 and len(sn["lots"]) > 20
    for key, ks in (("streets", ("points", "template", "node_a", "node_b", "class")), ("nodes", ("x", "z")), ("lots", ("polygon", "street", "block"))):
        got = {x["id"]: x for x in net[key]}
        assert all(x["id"] in got and same(got[x["id"]], x, ks) for x in sn[key]), key
    assert {x["id"] for x in net["streets"]} != {x["id"] for x in first["streets"]}


# The edge: every street end sits on its node (no gap over 1e-6 m); a connection point has a generated street joined to it or is reported as open; no street of the generator
# touches a frozen block or crosses a frozen street (sampled every metre; the connection points are the shared nodes). Cannot see: a crossing inside a junction polygon.
@pytest.mark.parametrize("exact", [False, True])
def test_the_freeze_edge_is_connected_and_generation_stays_out(exact):
    spec, d, _ = frozen(WIDE if exact else SHAPE, exact)
    sn = d["edits"][-1]["snapshot"]
    other = copy.deepcopy(spec)
    other["options"]["seed"] = 4
    net = edits.rebuild(other, d)
    pos, fz = {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}, {s["id"] for s in sn["streets"]}
    assert all(geom.dist(s["points"][0], pos[s["node_a"]]) < 1e-6 and geom.dist(s["points"][-1], pos[s["node_b"]]) < 1e-6 for s in net["streets"])
    deg = {}
    for s in net["streets"]:
        for k in ("node_a", "node_b"):
            deg[s[k]] = deg.get(s[k], 0) + 1
    open_report = {r["node"] for r in net["report"] if r["kind"] == "freeze_open"}
    assert all(deg[i] > 1 or i in open_report for i in sn["open"]) and any(deg[i] > 1 for i in sn["open"])
    blocks = [[tuple(q) for q in b["polygon"]] for b in sn["blocks"]]
    ring = lambda p: [tuple(q) for q in p] + [tuple(p[0])]
    for s in net["streets"]:
        if s["id"] in fz:
            continue
        pts = [tuple(p) for p in s["points"]]
        for p in (geom.point_at(pts, t) for t in [i + 0.5 for i in range(int(geom.length(pts)))]):
            assert not any(geom.inside(b, p) and min(dist_to_line(p, ring(b)), 1e9) > 0.5 for b in blocks), (s["id"], p)
        for f in sn["streets"]:
            shared = {s["node_a"], s["node_b"]} & {f["node_a"], f["node_b"]}
            for p, q in zip(pts, pts[1:]):
                for r, u in zip(f["points"], f["points"][1:]):
                    h = geom.seg_isect(p, q, tuple(r), tuple(u))
                    assert not h or any(geom.dist(h[2], pos[i]) < 1e-6 for i in shared), (s["id"], f["id"], h[2])


# A command on a frozen element applies and is reported (in_frozen_area); an edit before the freeze whose result is inside it is absorbed, not missed, when the seed changes.
# Cannot see: an edit that is partly inside the area (it is not absorbed and is reported as missed when its target is gone).
def test_commands_in_a_frozen_area_and_absorbed_edits():
    spec, d, first = frozen()
    sn = d["edits"][-1]["snapshot"]
    inner = next(n for n in sn["nodes"] if n["id"] not in sn["open"] and not n["id"].startswith("e1:"))["id"]
    d2 = copy.deepcopy(d)
    d2["edits"].append({"id": "e2", "op": "move_junction", "target": inner, "to": [at(first, inner)[0] + 2, at(first, inner)[1]]})
    net = edits.rebuild(spec, d2)
    r = [r for r in net["report"] if r["kind"] == "in_frozen_area"]
    assert len(r) == 1 and r[0]["freeze"] == "e1" and at(net, inner) == (at(first, inner)[0] + 2, at(first, inner)[1]) and network.errors(net) == []
    node = next(n["id"] for n in first["nodes"] if geom.inside([tuple(q) for q in SHAPE], (n["x"], n["z"])) and n["id"] in {x["id"] for x in sn["nodes"]} and n["id"] not in sn["open"])
    spec3, d3, _ = frozen(SHAPE, False, {"op": "move_junction", "target": node, "to": [at(first, node)[0] + 1.5, at(first, node)[1] + 1]})
    assert d3["edits"][-1]["absorbs"] == ["e1"]
    other = copy.deepcopy(spec3)
    other["options"]["seed"] = 4
    net = edits.rebuild(other, d3)
    assert [r["kind"] for r in net["report"] if r["kind"] in ("edit_absorbed", "edit_missed")] == ["edit_absorbed"] and at(net, node) == (at(first, node)[0] + 1.5, at(first, node)[1] + 1)


# unfreeze_area takes the freeze out (the seed change then moves the area), and a freeze by ids works the same as one by shape.
def test_unfreeze_and_freeze_by_ids():
    spec, d, _ = frozen()
    other = copy.deepcopy(spec)
    other["options"]["seed"] = 4
    sn = d["edits"][-1]["snapshot"]
    d["edits"].append({"id": "e2", "op": "unfreeze_area", "target": "e1"})
    net = edits.rebuild(other, d)
    assert not all(any(s["id"] == f["id"] and s["points"] == f["points"] for s in net["streets"]) for f in sn["streets"] if f["id"].startswith("g:"))
    lot = sn["lots"][0]
    e = freeze.make(edits.rebuild(spec, doc(lots="urban")), "e1", None, [lot["id"]])
    assert lot["block"] in {b["id"] for b in e["snapshot"]["blocks"]}
    with pytest.raises(ValueError):
        freeze.make(edits.rebuild(spec, doc(lots="urban")), "e1", [[1000, 1000], [1010, 1000], [1010, 1010]])


# The command line: an edit is appended to <input>.edits.json with the next free id, undo takes the last one off, list prints them, a wrong argument is refused.
# Cannot see: the picture and the network file that it writes (the pictures are looked at).
def test_command_line_edit_list(tmp_path, capsys):
    f = tmp_path / "g.json"
    f.write_text(json.dumps(FIXTURES["grid4x4"]()))
    run = lambda *a: cli.main(["edit", str(f), *a])
    assert run("move_junction", N, "--to", "55", "52", "--note", "why") == 0 and run("delete_street", S) == 0 and run("undo") == 0 and run("split_street", S, "--dist", "20") == 0
    d = json.loads((tmp_path / "g.edits.json").read_text())
    assert [(e["id"], e["op"]) for e in d["edits"]] == [("e1", "move_junction"), ("e2", "split_street")] and d["edits"][0]["note"] == "why"
    capsys.readouterr()
    run("list")
    assert "e2 split_street" in capsys.readouterr().out
    for bad in (("move_junction", N), ("delete_street", S, "--to", "1", "2")):
        with pytest.raises(SystemExit):
            run(*bad)
    assert json.loads((tmp_path / "g.network.json").read_text())["edits"] == d["edits"]


# The agent must see what an edit broke: after every edit the command line prints the lot count before and after and the new and gone report kinds, one warning line per
# new junction_invalid, block_skipped or error, and exits non-zero (and says that the edit stays in the list) for a new invalid junction, a new error or a missed edit.
# Cannot see: damage that the report does not name (a lot that looks wrong).
def test_command_line_shows_damage_and_a_missed_edit(tmp_path, capsys):
    f = tmp_path / "g.json"
    f.write_text(json.dumps(FIXTURES["grid4x4"]()))
    def run(*a):
        capsys.readouterr()
        rc = cli.main(["edit", str(f), *a])
        return rc, capsys.readouterr().out
    KEPT = "the edit was kept in the list; run undo to remove it"
    rc, out = run("set_class", S, "--class", "x", "--lots", "urban")
    assert rc == 0 and "changes: lots 0 -> 26; new: none; gone: none" in out and KEPT not in out
    rc, out = run("move_junction", N, "--to", "10", "20")  # the junction folds into its arms
    assert rc == 1 and "changes: lots 26 -> 18" in out and "new: block_skipped x3, infeasible x3, junction_invalid x1" in out
    assert "WARNING junction_invalid x:h1|v0|0 " in out and out.count("WARNING block_skipped") == 3 and KEPT in out
    assert "WARNING lots_dropped 8 of 26 lots (31 %)" in out  # more than 10 percent of the lots are gone (audit N5 finding 7)
    nolots = {"report": [], "streets": [], "nodes": []}  # a build without a lots key, then lots dropped: no crash, no warning
    assert edits.changes(nolots, {"report": [{"kind": "lot_dropped"}], "streets": [], "nodes": []})[0][1:] == []
    rc, out = run("undo")
    assert rc == 0 and "gone: block_skipped x3" in out and KEPT not in out
    rc, out = run("delete_street", "nope")
    assert rc == 1 and "WARNING edit_missed e2" in out and KEPT in out and len(json.loads((tmp_path / "g.edits.json").read_text())["edits"]) == 2
    base = edits.rebuild(FIXTURES["grid4x4"](), doc())  # a new validator error (here a street with no length) is a warning line and bad too
    broken = copy.deepcopy(base)
    broken["streets"][0]["points"] = [broken["streets"][0]["points"][0]] * 2
    lines, bad = edits.changes(base, broken)
    assert bad and any(x.startswith("WARNING error: street") for x in lines) and edits.changes(base, base) == (["changes: lots 0 -> 0; new: none; gone: none"], False)
    split = dict(base, report=[{"kind": "freeze_split", "street": "s", "parts": 0, "msg": "m"}])  # a replay that breaks a freeze (a generation option changed) is flagged too
    assert edits.changes(base, split)[1] and "WARNING freeze_split s m" in edits.changes(base, split)[0][1]


# A merge of junctions farther apart than 2 times the larger junction trim is refused as edit_missed, with the distance and the limit in the reason (50 m apart here, the limit is 23.1 m).
# Cannot see: a merge that is allowed by the distance and still ruins the blocks.
def test_merge_of_far_junctions_is_refused():
    net = edits.rebuild(FIXTURES["grid4x4"](), doc({"op": "merge_junctions", "target": N, "with": ["x:h1|v2|0"]}))
    r = [r for r in net["report"] if r["kind"] == "edit_missed"]
    assert len(r) == 1 and "50.00 m apart" in r[0]["why"] and "= 23.10 m" in r[0]["why"] and "x:h1|v2|0" in ids(net)[1]
    jog = [JOG[0], JOG[1], fixtures.st("b", [(25, -40), (25, 40)], "local_residential")]  # 25 m is over the limit, the 20 m of JOG is under it
    assert [r["kind"] for r in edits.rebuild(jog, doc({"op": "merge_junctions", "target": "x:a|h|0", "with": ["x:b|h|0"]}))["report"] if r["kind"] == "edit_missed"] == ["edit_missed"]


# add_street on a network where the new street lies inside a block (not on its edge) gives lots over its surface. The command line refuses it: exit 1, the list and the network file stay as they were.
# The cause is not an invalid junction (the network has none before or after). Cannot see: a refusal that is too strict for a good street (the other add_street tests keep passing).
def test_add_street_that_gives_lots_over_a_street_is_refused(tmp_path, capsys):
    f = tmp_path / "d.json"
    f.write_text(json.dumps(fixtures.grid_curved()))
    run = lambda *a: cli.main(["edit", str(f), *a, "--lots", "urban"])
    assert run("move_junction", "x:curve|v3|0", "--to", "294", "71.5") == 0
    before = [(tmp_path / n).read_text() for n in ("d.edits.json", "d.network.json")]
    capsys.readouterr()
    assert run("add_street", "new", "--points", "103.8", "181.1", "135.1", "192.8", "--template", "local_residential") == 1
    out = capsys.readouterr().out
    assert "WARNING error: lot" in out and "add_street refused, nothing was changed" in out and "junction_invalid" not in out
    assert before == [(tmp_path / n).read_text() for n in ("d.edits.json", "d.network.json")]


# unfreeze_area of a freeze that is no longer active (a second unfreeze) is edit_missed, and so is one of an id that no freeze entry made. Cannot see: a freeze that a later freeze entry covers.
def test_a_second_unfreeze_is_missed():
    spec, d = FIXTURES["grid4x4"](), doc(lots="urban")
    e = {"id": "e1", "op": "freeze_area", "shape": [[10, 10], [90, 10], [90, 90], [10, 90]]}
    e.update(freeze.make(edits.rebuild(spec, d), "e1", e["shape"]))
    d["edits"] += [e, {"id": "e2", "op": "unfreeze_area", "target": "e1"}]
    assert [r for r in edits.rebuild(spec, d)["report"] if r["kind"] == "edit_missed"] == []
    d["edits"] += [{"id": "e3", "op": "unfreeze_area", "target": "e1"}, {"id": "e4", "op": "unfreeze_area", "target": "e9"}]
    assert [(r["index"], r["edit"]) for r in edits.rebuild(spec, d)["report"] if r["kind"] == "edit_missed"] == [(2, "e3"), (3, "e4")]


# The help names every op with its arguments, says that a seed change misses edits on generated ids, and says that the target of add_street is the new name; an unknown op, a shape of
# two points and a freeze with no block are refused with a readable text (SystemExit, no traceback) and add nothing to the list. Cannot see: the wording.
def test_command_line_help_and_refusals(tmp_path, capsys):
    f = tmp_path / "g.json"
    f.write_text(json.dumps(FIXTURES["grid4x4"]()))
    run = lambda *a: cli.main(["edit", str(f), *a])
    with pytest.raises(SystemExit) as h:
        cli.main(["edit", "-h"])
    out = capsys.readouterr().out
    assert h.value.code == 0 and all(op + " " in out and edits.HELP[op] in out for op in edits.OPS) and "--to X Z" in out and "NEW street name" in out and "seed change" in out
    for bad, text in ((("bogus", N), "unknown op 'bogus'"), (("freeze_area", "--shape", "0", "0", "50", "50"), "at least 3 points"), (("freeze_area", "--shape", "900", "900", "950", "900", "950", "950"), "refused, nothing was added")):
        with pytest.raises(SystemExit) as r:
            run(*bad)
        assert text in str(r.value) and (all(op in str(r.value) for op in edits.OPS) if "bogus" in text else True) and not (tmp_path / "g.edits.json").exists()


# A wrong id says what kind of id it is, and for an op with a point it lists the 3 nearest ids of the wanted kind. Cannot see: the wording.
def test_wrong_id_says_its_kind_and_the_nearest_ids():
    net = edits.rebuild(FIXTURES["grid4x4"](), doc({"op": "move_junction", "target": S, "to": [55, 52]}, {"op": "set_template", "target": N, "template": "alley"}))
    a, b = [r["why"] for r in net["report"] if r["kind"] == "edit_missed"]
    assert "this id is the id of a street" in a and "the nearest nodes to (55.0, 52.0): " + N + " (5.4 m), " in a and a.count(" m)") == 3
    assert "this id is the id of a node" in b and "nearest" not in b
    c = edits.rebuild(FIXTURES["grid4x4"](), doc({"op": "set_template", "target": "g:natural:1_2|3_1", "template": "alley"}))["report"][0]["why"]
    assert "a generated id (g:...) is gone when the seed" in c  # the seed change path (audit S12)


# find prints the nearest ids of each kind, nearest first, with the distance. Cannot see: the order of equal distances.
def test_find_prints_the_nearest_ids(tmp_path, capsys):
    f = tmp_path / "g.json"
    f.write_text(json.dumps(FIXTURES["grid4x4"]()))
    assert cli.main(["edit", str(f), "replay", "--lots", "urban"]) == 0
    capsys.readouterr()
    assert cli.main(["find", str(f), "--at", "52", "3", "--n", "2"]) == 0
    out = capsys.readouterr().out.splitlines()
    near = lambda head: out[out.index(head) + 1]
    assert near("streets near (52, 3):").split()[:3] == ["2.0", "m", "v1@x:h0|v1|0..x:h1|v1|0"] and "template local_residential" in near("streets near (52, 3):")
    assert near("nodes near (52, 3):").split()[:3] == ["3.6", "m", "x:h0|v1|0"] and near("lots near (52, 3):").startswith("  8.6 m  h0@x:h0|v1|0..x:h0|v2|0:R:0") and len(out) == 9
    assert cli.main(["find", str(f), "--at", "52", "3", "--kind", "node", "--n", "1"]) == 0 and capsys.readouterr().out.count("\n") == 2


# A freeze refuses (SystemExit with the reason, nothing added to the list) when the area holds an invalid junction, and when generation would cut or touch a frozen street after a seed change
# (an exact shape: it cuts a street at a point of its own, and generation then joins the cut: freeze_split, a gap in the street; whole blocks do not do this since the stubs are long). A clean freeze of the same kind is accepted. Cannot see: a refusal for a reason that the replay does not report,
# and a freeze that breaks only after a seed change (no such shape was found in 25 random shapes, so the seed replay in freeze_problem has no red mutation).
def test_a_freeze_is_refused_for_damage_and_for_a_gap(tmp_path, capsys):
    g = tmp_path / "g.json"
    g.write_text(json.dumps(FIXTURES["grid4x4"]()))
    run = lambda f, *a: cli.main(["edit", str(f), *a])
    assert run(g, "replay", "--lots", "urban") == 0 and run(g, "move_junction", N, "--to", "10", "20") == 1  # x:h1|v0|0 is invalid now
    count = lambda f: len(json.loads(f.with_name(f.stem + ".edits.json").read_text())["edits"])
    with pytest.raises(SystemExit) as r:
        run(g, "freeze_area", "--shape", "-10", "-10", "110", "-10", "110", "110", "-10", "110")
    assert "invalid junction (node x:h1|v0|0)" in str(r.value) and count(g) == 1
    assert run(g, "undo") == 0 and run(g, "freeze_area", "--shape", "-10", "-10", "110", "-10", "110", "110", "-10", "110") == 0 and count(g) == 1
    a = tmp_path / "a.json"
    a.write_text(json.dumps(AREA))
    with pytest.raises(SystemExit) as r:
        run(a, "freeze_area", "--shape", "279", "226", "355", "226", "355", "301", "279", "301", "--exact")
    assert "freeze_split" in str(r.value) and not (tmp_path / "a.edits.json").exists()
    assert run(a, "freeze_area", "--shape", *map(str, sum(SHAPE, []))) == 0 and count(a) == 1


# An edit before a freeze on a street that the freeze cut: the part inside follows the freeze (the snapshot holds the edit's result), the part outside (it has another id now) gets the
# edit and the report says edit_mapped; a delete finds nothing outside and is mapped too; a reroute cannot be mapped and is missed with a reason that names the freeze and the frozen part.
# Cannot see: lines that the generator splits in several outside parts that all join the freeze (all of them get the edit), and a street of another line that joins the connection point (the same-line test keeps it out).
GRID = {"outline": [[0, 0], [420, 0], [420, 300], [0, 300]], "options": {"pattern": "grid", "block": [100, 70]}, "streets": []}
CUT = "g:grid:b:-1:0@x:g:grid:a:0:0|g:grid:b:-1:0|0..x:g:grid:b:-1:0|outline|1"  # x = 140, from the crossing at z = 150 to the outline; the freeze below cuts it at its node


def test_an_edit_on_a_street_that_a_freeze_cut_is_mapped_to_the_part_outside():
    def frz(*before):
        d, log = doc(*before), []
        net = edits.rebuild(GRID, d, log)
        shape = [[145, 10], [205, 10], [205, 140], [145, 140]]
        d["edits"].append(dict({"id": "e%d" % (len(before) + 1), "op": "freeze_area", "shape": shape}, **freeze.make(net, "e%d" % (len(before) + 1), shape, None, False, log)))
        return edits.rebuild(GRID, d)
    net = frz({"op": "set_template", "target": CUT, "template": "alley"})
    r = [r for r in net["report"] if r["kind"] in ("edit_missed", "edit_mapped")]
    assert [x["kind"] for x in r] == ["edit_mapped"] and r[0]["parts"] == ["g:grid:b:-1:0"] and street(net, "g:grid:b:-1:0")["template"] == "alley"
    assert street(net, "e2:" + CUT + ":a")["template"] == "alley" and network.errors(net) == []  # the frozen part has it too
    net = frz({"op": "delete_street", "target": CUT})
    assert [(x["kind"], x["parts"]) for x in net["report"] if x["kind"] in ("edit_missed", "edit_mapped")] == [("edit_mapped", [])]
    net = frz({"op": "reroute_street", "target": CUT, "through": [[142, 220]]})
    r = [x for x in net["report"] if x["kind"] == "edit_missed"]
    assert len(r) == 1 and "the freeze e2 cut this street" in r[0]["why"] and "e2:" + CUT + ":a" in r[0]["why"]


# Edits before a freeze that touch the streets of a frozen block (a reroute that the freeze does not absorb, a delete that merges blocks) must not make the replay lay the lots of the block
# again: the snapshot holds them. Only a command after the freeze entry does that. The check is freeze_problem (every frozen street, node and lot is the same). Cannot see: a command after the freeze.
def test_edits_before_a_freeze_keep_the_frozen_lots():
    d = doc({"op": "reroute_street", "target": "g:grid:b:-2:0@x:g:grid:a:0:0|g:grid:b:-2:0|0..x:g:grid:b:-2:0|outline|1", "through": [[100, 235]]}, {"op": "delete_street", "target": CUT}, lots="urban")
    log, shape = [], [[150, 60], [350, 60], [350, 250], [150, 250]]
    d["edits"].append(dict({"id": "e3", "op": "freeze_area", "shape": shape}, **freeze.make(edits.rebuild(GRID, d, log), "e3", shape, None, False, log)))
    net = edits.rebuild(GRID, d)
    assert d["edits"][-1]["absorbs"] == ["e2"] and edits.freeze_problem(GRID, d, net) is None and len(d["edits"][-1]["snapshot"]["lots"]) > 20


# An edit must never raise: moving a junction of the 4x4 grid to (60, 0) made the skeleton lots look for a kerb edge that is not on the block (StopIteration, no network, a traceback at the command line).
# Now the block falls back to frontage mode and says so. Cannot see: other positions (a 7 x 16 sweep of the move over the grid found only this one).
def test_a_move_that_breaks_a_corner_claim_does_not_crash():
    net = edits.rebuild(FIXTURES["grid4x4"](), doc({"op": "move_junction", "target": "x:h1|v1|0", "to": [60, 0]}, lots="urban"))
    assert [r["why"] for r in net["report"] if r["kind"] == "block_fallback"] == ["a corner claim names no edge of the block: frontage mode"] and net["lots"]


# A street that an add_street made inside a block (not on its edge) is not in the freeze snapshot, so the freeze must not absorb the edit: the replay makes the street again. Before, the street was lost
# without a word (found in the drawn session of the audit fix). Cannot see: a street of another op that the snapshot lacks.
def test_a_freeze_does_not_absorb_a_street_that_it_does_not_hold():
    spec, log = FIXTURES["grid4x4"](), []
    d = doc({"op": "add_street", "target": "new", "points": [[25, 15], [25, 35]], "template": "local_residential"}, lots="urban")
    shape = [[-10, -10], [110, -10], [110, 110], [-10, 110]]
    d["edits"].append(dict({"id": "e2", "op": "freeze_area", "shape": shape}, **freeze.make(edits.rebuild(spec, d, log), "e2", shape, None, False, log)))
    net = edits.rebuild(spec, d)
    assert d["edits"][-1]["absorbs"] == [] and street(net, "e1:new") and network.errors(net) == []


# The promise of a freeze after an edit session: every street, node, lot and block of the snapshot is there by id with the same points, template, polygon (blocks: the same outline) after any change of
# the generation (3 seeds; for the grid, a block size that is not a scale of the old one), and the report has no freeze_split or freeze_block_missing. Natural: 6 edits, then the freeze. Grid: 6 edits,
# then the freeze; the block size 90 x 75 made a generated crossing 1 m beyond a 9 m stub, the stub was merged away (cluster) and the street was lost. The elements outside the freeze must differ (not empty).
# Cannot see: a change of the generation that no option makes, and blocks outside the freeze (they have other ids on purpose).
GRID_MAIN = dict(GRID, streets=[{"name": "main", "points": [[-30, 130], [450, 160]], "template": "arterial_median"}])
SESSIONS = {
    "natural": (AREA, [("seed", 4), ("seed", 5), ("seed", 6)], [[200, 100], [400, 100], [400, 240], [200, 240]], [
        {"op": "move_junction", "target": "x:g:natural:2_5|4_4|g:natural:2_5|5_6|0", "to": [198, 256]}, {"op": "reroute_street", "target": "g:natural:3_1|3_2", "through": [[172, 118]]},
        {"op": "split_street", "target": "g:natural:5_-1|7_1", "dist": 20}, {"op": "delete_street", "target": "g:natural:5_6|6_5"},
        {"op": "set_template", "target": "g:natural:1_2|3_1", "template": "collector"}, {"op": "lock", "target": "g:natural:5_6|6_5"}]),
    "grid": (GRID_MAIN, [("block", [90, 75]), ("block", [120, 60]), ("block", [110, 80])], [[150, 60], [350, 60], [350, 250], [150, 250]], [
        {"op": "move_junction", "target": "x:g:grid:b:0:0|main|0", "to": [225, 108]}, {"op": "reroute_street", "target": "g:grid:b:-2:0@x:g:grid:b:-2:0|main|0..x:g:grid:b:-2:0|outline|1", "through": [[100, 235]]},
        {"op": "split_street", "target": "g:grid:b:1:0@x:g:grid:b:1:0|outline|0..x:g:grid:b:1:0|main|0", "dist": 40}, {"op": "delete_street", "target": "g:grid:b:-1:0@x:g:grid:b:-1:0|main|0..x:g:grid:b:-1:0|outline|1"},
        {"op": "set_template", "target": "g:grid:b:2:0@x:g:grid:b:2:0|main|0..x:g:grid:b:2:0|outline|1", "template": "collector"}, {"op": "add_street", "target": "new", "points": [[20, 20], [120, 60]], "template": "local_residential"}]),
}


def freeze_after(spec, shape, before):
    d, log = doc(*before, lots="urban"), []
    net = edits.rebuild(spec, d, log)
    e = {"id": "e%d" % (len(before) + 1), "op": "freeze_area", "shape": shape}
    e.update(freeze.make(net, e["id"], shape, None, False, log))
    d["edits"].append(e)
    return d, edits.rebuild(spec, d)


def snapshot_differs(sn, net):
    """What of the snapshot is not in the network by id and value."""
    bad = []
    for key, ks in (("streets", ("points", "template", "node_a", "node_b", "class")), ("nodes", ("x", "z")), ("lots", ("polygon", "street", "block")), ("blocks", ("streets", "mode"))):
        got = {x["id"]: x for x in net["lots" if key == "lots" else key]}
        bad += [(key, x["id"]) for x in sn[key] if x["id"] not in got or not same(got[x["id"]], x, ks)]
    got = {b["id"]: b for b in net["blocks"]}
    ring = lambda p: [tuple(q) for q in p] + [tuple(p[0])]
    return bad + [("block outline", b["id"]) for b in sn["blocks"] if b["id"] in got and any(geom.nearest(ring(got[b["id"]]["polygon"]), q)[0] > 1e-6 for q in b["polygon"])]


@pytest.mark.parametrize("name", SESSIONS)
def test_a_freeze_after_an_edit_session_holds_when_the_generation_changes(name):
    spec, changes, shape, before = SESSIONS[name]
    d, first = freeze_after(spec, shape, before)
    sn = d["edits"][-1]["snapshot"]
    assert len(sn["streets"]) > 10 and len(sn["lots"]) > 15 and snapshot_differs(sn, first) == []
    for key, v in changes:
        other = copy.deepcopy(spec)
        other["options"][key] = v
        net = edits.rebuild(other, d)
        assert snapshot_differs(sn, net) == [] and not [r for r in net["report"] if r["kind"] in ("freeze_split", "freeze_block_missing")], (key, v)
        assert {s["id"] for s in net["streets"]} != {s["id"] for s in first["streets"]}


# A freeze on a valid network must not make a junction invalid or a block skipped: the stub of a street that leaves the area ended before the corners of the junction at its frozen end (seeds 4, 6 and 8 of
# the natural area, the rectangle of the audit: junction_invalid x:g:natural:5_6|5_8|outline|0), or just after a bend, where its kerb no longer met the junction (block_skipped). freeze_problem also names
# an invalid junction on a frozen node, so that a freeze that does it is refused. Cannot see: a stub that is long enough at the freeze and not at a later replay (the replay keeps the stored streets).
@pytest.mark.parametrize("seed", [4, 17])
def test_a_freeze_adds_no_invalid_junction_and_no_skipped_block(seed):
    spec, shape = copy.deepcopy(AREA), SESSIONS["natural"][2]
    spec["options"]["seed"] = seed
    bad = lambda n: sorted(r["kind"] for r in n["report"] if r["kind"] in ("junction_invalid", "block_skipped"))
    d, net = freeze_after(spec, shape, [])
    assert bad(edits.rebuild(spec, doc(lots="urban"))) == [] and bad(net) == [] and network.errors(net) == []
    sn = d["edits"][-1]["snapshot"]
    net["report"].append({"kind": "junction_invalid", "node": next(n["id"] for n in sn["nodes"] if n["id"] not in sn["open"])})
    assert "makes the junction" in edits.freeze_problem(spec, d, net)
