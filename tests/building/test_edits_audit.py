"""Audit fixes of BV5 (F:/cache/citygen-v2/audit_bv5/AUDIT.md): replay damage, undo of options, bad input, replace refusals, notes, speed. Each check was seen red under a
mutation (F:/cache/citygen-v2/bv5/REPORT.md, "Audit fixes"). They run the command line on small rows; none can see a district of more than a few lots."""
import json
import sys
import types

import pytest

from polyfactory.citygen.building import __main__ as cmd, edits, houdini, replace

from .test_edits import MIX, D, cli, obj, row, run

ST = "at_vienna_perimeter"


def setup(tmp_path, lots=None, **extra):
    f = tmp_path / "l.json"
    f.write_text(json.dumps({"lots": lots or row(4, gap=10), **extra}))
    return f, tmp_path / "l.buildings.json", tmp_path / "l.buildings_edits.json"


def test_replay_warns_and_exits_1_on_new_damage(tmp_path):
    """M1: after a frozen lot leaves the input, `replay` prints WARNING freeze_lot_missing and exits 1; a hand-written bad edit does the same; an unchanged replay exits 0;
    with no saved buildings file it says so. Cannot see: damage that was in the saved file already (it is not new)."""
    lots = row(4, gap=10)
    f, out, lst = setup(tmp_path, lots)
    assert cli("edit", str(f), "freeze_area", "--ids", "r01", "--style", ST).returncode == 0
    r = cli("edit", str(f), "replay")
    assert r.returncode == 0 and "WARNING" not in r.stdout, r.stdout
    f.write_text(json.dumps({"lots": [l for l in lots if l["id"] != "r01"]}))
    r = cli("edit", str(f), "replay")
    assert r.returncode == 1 and "WARNING freeze_lot_missing" in r.stdout, r.stdout + r.stderr
    f.write_text(json.dumps({"lots": lots}))
    cli("edit", str(f), "replay")
    d = json.loads(lst.read_text())
    d["edits"].append({"id": "e9", "op": "set_seed", "target": "b:r02", "seed": "x"})
    lst.write_text(json.dumps(d))
    r = cli("edit", str(f), "replay")
    assert r.returncode == 1 and "WARNING edit_missed" in r.stdout, r.stdout + r.stderr
    out.unlink()
    r = cli("edit", str(f), "replay")
    assert "no saved buildings file" in r.stdout


def test_undo_gives_back_the_build_options_of_the_removed_edit(tmp_path):
    """M2: an edit with --seed 9 is undone: the list and the buildings file are the bytes from before the edit, and the city is the one with the old options."""
    f, out, lst = setup(tmp_path, row(4), mixes=MIX)
    assert cli("edit", str(f), "keep", "b:r02").returncode == 0
    before = (out.read_bytes(), lst.read_bytes())
    assert cli("edit", str(f), "set_seed", "b:r01", "--to", "1", "--seed", "9").returncode == 0
    assert out.read_bytes() != before[0]
    r = cli("edit", str(f), "undo")
    assert r.returncode == 0 and (out.read_bytes(), lst.read_bytes()) == before, r.stdout
    assert json.loads(lst.read_text())["build"] == {}
    assert cli("edit", str(f), "undo", "--seed", "3").returncode != 0  # options on undo are refused


BAD_CLI = [("whole number", "set_storeys", "b:r01", "--to", "abc"), ("whole number", "set_seed", "b:r01", "--to", "1.5"), ("finite number", "set", "b:r01/v1/s2", "--field", "storey_height", "--value", "nan"),
           ("finite number", "set", "b:r01/v1/s2", "--field", "storey_height", "--value", "inf"), ("number of metres", "set", "b:r01/v1/s2", "--field", "storey_height", "--value", "abc")]


@pytest.mark.parametrize("args", BAD_CLI)
def test_a_bad_value_on_the_command_line_gives_a_message_and_writes_nothing(tmp_path, args):
    word, *args = args
    """S1, S3: no traceback, exit 1, nothing written."""
    f, out, lst = setup(tmp_path)
    r = cli("edit", str(f), *args, "--style", ST)
    assert r.returncode != 0 and "Traceback" not in r.stderr and "refused" in r.stdout + r.stderr and word in r.stdout + r.stderr, r.stdout + r.stderr
    assert not lst.exists()


def hand(tmp_path, text):
    f, out, lst = setup(tmp_path)
    lst.write_text(text)
    return f, lst


@pytest.mark.parametrize("text", ['{"version": 1, "build": {}, "edits": ["x"]}', '{"version": 1, "edits": [null]}', "[1]", '{"version": 1, "edits": "no"}', "{broken", '{"version": 99, "edits": []}'])
def test_a_list_file_that_is_not_a_list_gives_a_message(tmp_path, text):
    """S1, S7: a corrupt list, an array, edits as text, an entry that is no object, version 99: a message and no traceback, for edit and for build."""
    f, lst = hand(tmp_path, text)
    for c in (("edit", str(f), "replay"), ("build", str(f), "-o", str(tmp_path / "b.json"))):
        r = cli(*c)
        assert r.returncode != 0 and "Traceback" not in r.stderr and "edit list" in r.stdout + r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("e", [{"op": "set_seed", "target": "b:r01", "seed": 1}, {"id": "e1", "op": "set_style", "target": "b:r01", "style": None}, {"id": "e1", "op": "replace", "target": "b:r01", "file": 123},
                               {"id": "e1", "op": "keep", "target": "b:r01", "pin": {"style": ST, "seed": "x"}}, {"id": "e1", "op": "keep", "target": "b:r01", "pin": {"style": "zzz", "seed": 1}},
                               {"id": "e1", "op": "set", "target": "b:r01", "field": "storey_height", "value": float("nan")}, {"id": "e1", "op": "freeze_area", "shape": "abc"},
                               {"id": "e1", "op": "set_storeys", "target": "b:r01", "storeys": 2.5}, {"id": "e1", "op": "set_seed", "target": "b:r01", "seed": True}])
def test_a_wrong_field_in_a_hand_written_edit_is_a_missed_edit_not_a_crash(tmp_path, e):
    """S1, S3, S7: the entry stays in the list, replay reports edit_missed and exits 1, and no building is built with a wrong pin."""
    f, lst = hand(tmp_path, json.dumps({"version": 1, "build": {}, "edits": [e]}))
    r = cli("edit", str(f), "replay", "--style", ST)
    assert r.returncode == 1 and "WARNING edit_missed" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr
    assert "NaN" not in (tmp_path / "l.buildings.json").read_text()


def test_replace_refuses_files_that_cannot_work_and_sees_a_changed_file(tmp_path):
    """S2, S4: an .obj with no faces, with nan or inf, or with a short vertex line is refused at entry; a file that changes after the edit is reported at replay."""
    f, out, lst = setup(tmp_path)
    for name, text in (("nofaces", "v 0 0 0\nv 1 1 1\nv 2 0 1\n"), ("nan", "v 0 0 0\nv nan 1 1\nv 2 0 1\nf 1 2 3\n"), ("inf", "v 0 0 0\nv inf 1 1\nv 2 0 1\nf 1 2 3\n"), ("short", "v 1 2\nv 0 0 0\nf 1 2 2\n")):
        p = tmp_path / (name + ".obj")
        p.write_text(text)
        r = cli("edit", str(f), "replace", "b:r01/v1/s1", "--file", str(p), "--style", ST)
        assert r.returncode != 0 and "Traceback" not in r.stderr and "refused" in r.stdout + r.stderr and not lst.exists(), (name, r.stdout + r.stderr)
    p = obj(tmp_path / "ok.obj")
    assert cli("edit", str(f), "replace", "b:r01/v1/s1", "--file", p, "--style", ST).returncode == 0
    obj(p, hi=(6, 9, 5))
    r = cli("edit", str(f), "replay")
    assert r.returncode == 1 and "WARNING edit_missed" in r.stdout and "content changed" in r.stdout, r.stdout


def test_obj_box_is_the_box_of_the_vertices(tmp_path):
    """S4: the one-pass reader gives the min and max of the vertices that a plain read gives."""
    p = obj(tmp_path / "a.obj", lo=(-1, 2, 3.5), hi=(4, 9, 5))
    assert replace.obj_box(p) == ([-1, 2, 3.5], [4, 9, 5])


def test_a_later_edit_of_the_same_thing_is_reported_as_superseding():
    """S6: set, swap_module, set none and set on one hood: the later three each name the edit that they took over. A different target is not reported."""
    t = "b:r01/v1/s2/w*/o*/hood"
    c = run(row(3, gap=10), {"city": ST}, d=D({"op": "set", "target": t, "field": "hood", "value": "none"}, {"op": "swap_module", "target": t, "role": "hood", "module": "hood_segment"},
                                              {"op": "set", "target": "b:r01/v1/s3/w*/o*/hood", "field": "hood", "value": "none"}, {"op": "set", "target": t, "field": "hood", "value": "none"}))
    sup = [(r["edit"], r["superseded"]) for r in c["edit_report"] if r["kind"] == "edit_superseded"]
    assert sup == [("e2", "e1"), ("e4", "e2")], sup
    s = run(row(3, gap=10), {"city": ST}, d=D({"op": "set_seed", "target": "b:r01", "seed": 1}, {"op": "set_seed", "target": "b:r02", "seed": 2}, {"op": "set_seed", "target": "b:r01", "seed": 3}))
    assert [(r["edit"], r["superseded"]) for r in s["edit_report"]] == [("e3", "e1")]


def test_help_names_the_freeze_rule_and_the_quiet_warnings():
    """S5, S10."""
    h = cli("edit", "-h").stdout
    assert "belongs to the later freeze" in h and "facade_dropped" in h


def test_the_building_freeze_of_a_streets_freeze_says_when_the_streets_freeze_is_gone(tmp_path):
    """S8: the building freeze made from a streets freeze stays after the streets freeze is removed, and replay says so (streets_freeze_released)."""
    lots = row(4)
    f = tmp_path / "net.json"
    f.write_text(json.dumps({"lots": lots, "edits": [{"id": "e1", "op": "freeze_area", "snapshot": {"lots": [{"id": "r00"}]}}]}))
    assert cli("edit", str(f), "set_seed", "b:r03", "--to", "2", "--style", ST).returncode == 0
    f.write_text(json.dumps({"lots": lots}))
    r = cli("edit", str(f), "replay")
    assert "streets_freeze_released" in r.stdout and "r00" in r.stdout, r.stdout


def test_an_edit_uses_the_saved_file_as_the_city_before_and_gives_the_same_bytes(tmp_path, monkeypatch, capsys):
    """S9: the second `edit` replays once (the city after), not twice, and the bytes equal those of a run that has no saved file. A change of options does not take the saved
    file as the city before (the line says that one building changed). Cannot see: a stale file whose key is right (the key hashes the input, the options, the list, the code and the
    style data)."""
    f, out, lst = setup(tmp_path, row(5), mixes=MIX)
    assert cmd.main(["edit", str(f), "keep", "b:r02"]) == 0
    calls = []
    real = edits.replay
    monkeypatch.setattr(edits, "replay", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert cmd.main(["edit", str(f), "set_storeys", "b:r01", "--to", "4"]) == 0
    assert len(calls) == 1, calls
    a = (out.read_bytes(), lst.read_bytes())
    cmd.main(["edit", str(f), "undo"])
    out.unlink()
    cmd.main(["edit", str(f), "set_storeys", "b:r01", "--to", "4"])
    assert (out.read_bytes(), lst.read_bytes()) == a
    capsys.readouterr()
    assert cmd.main(["edit", str(f), "set_style", "b:r03", "--to", "at_streckhof", "--seed", "5"]) == 0
    assert "changes: 1 of 5 buildings changed (b:r03)" in capsys.readouterr().out


def test_houdini_asset_warns_about_a_missing_list_and_not_about_an_empty_one(tmp_path, monkeypatch):
    """S7: the `edits` parameter that names a file that is not there gives a warning; a list with no edits next to a plain buildings file gives none."""
    class Node:
        def __init__(self, edits):
            self.w = []
            self.p = types.SimpleNamespace(evalParm=lambda n: {"buildings": str(tmp_path / "x.buildings.json"), "edits": edits}[n], parm=lambda n: types.SimpleNamespace(evalAsString=lambda: "mass"))

        def parent(self): return self.p
        def addWarning(self, m): self.w.append(m)
        def geometry(self): return None

    monkeypatch.setitem(sys.modules, "hou", types.SimpleNamespace(NodeError=RuntimeError))
    monkeypatch.setattr(houdini, "marshal", lambda *a: None)
    (tmp_path / "x.buildings.json").write_text(json.dumps({"buildings": []}))
    n = Node(str(tmp_path / "nope.json"))
    houdini.sop(n)
    assert any("does not exist" in w for w in n.w), n.w
    (tmp_path / "x.buildings_edits.json").write_text(json.dumps({"version": 1, "build": {}, "edits": []}))
    n = Node("")
    houdini.sop(n)
    assert n.w == []
