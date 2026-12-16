"""BV5: the building edit list (edits.py, plan.py, replace.py). Every check was seen red under a mutation (F:/cache/citygen-v2/bv5/REPORT.md).
The rows are lots in a line: with gap 0 they share party walls (a neighbour can change a building through them), with gap 10 they are alone."""
import copy
import hashlib
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from polyfactory.citygen.building import build, check, data, edits, facade, lot, replace

from .test_building import rect

ROOT = Path(__file__).parents[2]
HYTHON = os.environ.get("HYTHON", "C:/Program Files/Side Effects Software/Houdini 22.0.442/bin/hython.exe")
ENV = dict(os.environ, PYTHONPATH=str(ROOT / "polyfactory/scripts/python") + os.pathsep + str(ROOT))
MIX = {"city": "at_vienna_perimeter:0.6,at_streckhof:0.4"}
LEVELS = build.LEVELS


def row(n=6, gap=0, z=0.0, pre="r", w=14.0):
    return [rect("%s%02d" % (pre, i), w, 32, x=(w + gap) * i, z=z, block="B" + pre) for i in range(n)]


def D(*es):
    return {"version": 1, "build": {}, "edits": [{"id": "e%d" % i, **e} for i, e in enumerate(es, 1)]}


def run(lots, mixes=MIX, seed=0, mode=None, d=None):
    """The city of the lots and the edit list d, as it is after a trip through a file."""
    o = {"mix": {}, "mode": mode, "seed": seed, "levels": LEVELS, "mixes": mixes}
    return json.loads(json.dumps(edits.replay(lot.load_lots(lots), o, d or D())))


def bm(c):
    return {b["id"]: b for b in c["buildings"]}


def ids(b):
    return {e["id"]: e for e in b["elements"]}


def keep(c, i):
    return {"op": "keep", "target": i, "pin": edits.pin_of(bm(c)[i])}


def freeze(c, lots, eid, picked):
    return {"op": "freeze_area", **edits.freeze_make(c, lot.load_lots(lots), eid, None, picked, False)}


def other_same(a, b, i):
    """Every building but i is equal in a and b, and so is every key of the file that no edit writes."""
    skip = ("edits", "edit_report", "mix_report")  # the mix report counts the styles of the buildings, so a new style changes it
    assert {k: v for k, v in a.items() if k not in skip + ("buildings",)} == {k: v for k, v in b.items() if k not in skip + ("buildings",)}
    assert [x for x in bm(a) if x != i] == [x for x in bm(b) if x != i]
    assert [x for x in bm(a).values() if x["id"] != i] == [x for x in bm(b).values() if x["id"] != i]


def first(b, part, storey):
    return next(e["id"] for e in b["elements"] if e["kind"] == "facade" and e.get("part") == part and "/s%d/" % storey in e["id"])


# --- the BV1 to BV4 output without an edit list ---------------------------------------------------------------------------------

def cli(*a, cwd=None):
    return subprocess.run([sys.executable, "-m", "polyfactory.citygen.building", *a], capture_output=True, text=True, env=ENV, cwd=cwd)


def test_without_an_edit_list_the_output_is_the_bytes_of_bv4(tmp_path):
    """Five inputs of BV1 to BV4 build to the bytes that BV4 wrote (sha256 in cases/bv5_gold.json), also with an edit list that has no entry.
    Cannot see: an input that none of the five covers."""
    gold = json.loads((ROOT / "tests/building/cases/bv5_gold.json").read_text())["cases"]
    for name, g in gold.items():
        inp = tmp_path / g["input"]
        inp.write_bytes((ROOT / "tests/building/cases" / g["input"]).read_bytes())
        for empty in (False, True):
            if empty:
                (tmp_path / (inp.stem + ".buildings_edits.json")).write_text('{"version": 1, "build": {}, "edits": []}')
            r = cli("build", str(inp), "-o", str(tmp_path / "o.json"), *g["args"])
            assert r.returncode == 0, r.stderr
            assert hashlib.sha256((tmp_path / "o.json").read_bytes()).hexdigest() == g["sha256"], (name, empty)


# --- an edit changes only its targets -----------------------------------------------------------------------------------------------

def cases(c):
    b = bm(c)["b:r02"]
    hood = first(b, "hood", 3) if b["style"] == "at_vienna_perimeter" else None
    return [("set_style", {"op": "set_style", "target": "b:r02", "style": "at_streckhof" if b["style"] != "at_streckhof" else "at_vienna_perimeter"}),
            ("set_storeys", {"op": "set_storeys", "target": "b:r02", "storeys": 4}), ("set_mode", {"op": "set_mode", "target": "b:r02", "mode": "fit" if b["mode"] == "lot" else "lot"}),
            ("set_seed", {"op": "set_seed", "target": "b:r02", "seed": 9}), ("delete", {"op": "delete", "target": "b:r02"}),
            ("hoods", {"op": "set", "target": "b:r02/v1/s3/w*/o*/hood", "field": "hood", "value": "none"}),
            ("swap", {"op": "swap_module", "target": hood, "role": "hood", "module": "hood_straight"}),
            ("colour", {"op": "set", "target": "b:r02", "field": "wall", "value": "beige"}),
            ("height", {"op": "set", "target": "b:r02/v1/s2", "field": "storey_height", "value": 4.4})]


def test_an_edit_changes_only_its_targets():
    """On lots that stand alone, each op changes building r02 and nothing else: every other building, and every other key of the file, is equal. Inside r02 the
    element ops change only the ids that they name and the ones above them in the column (the apron of the window above a hood). Cannot see: a change that the
    JSON does not hold (the geometry is checked by the hython test)."""
    lots = row(5, gap=10)
    base = run(lots, {"city": "at_vienna_perimeter"})
    assert bm(base)["b:r02"]["style"] == "at_vienna_perimeter" and first(bm(base)["b:r02"], "hood", 3)
    for name, e in cases(base):
        c = run(lots, {"city": "at_vienna_perimeter"}, d=D(e))
        other_same(base, c, "b:r02")
        mark = lambda b: {k: v for k, v in b.items() if k not in ("edited", "pinned")}  # the markers alone are a difference too
        assert mark(bm(c)["b:r02"]) != mark(bm(base)["b:r02"]), name
        if name in ("hoods", "swap"):
            x, y = ids(bm(base)["b:r02"]), ids(bm(c)["b:r02"])
            moved = {k for k in x.keys() | y.keys() if x.get(k) != y.get(k)}
            assert moved and all(k.rsplit("/", 1)[-1] in ("hood", "apron") and ("/s3/" in k or "/s4/" in k) for k in moved), (name, sorted(moved)[:5])  # the hoods of storey 3, the aprons above them
        if name == "swap":
            assert ids(bm(c)["b:r02"])[e["target"]]["module"] == "hood_straight"
    c = run(lots, {"city": "at_vienna_perimeter"}, d=D(*[e for _, e in cases(base)[:2]]))  # two edits on one building: still nobody else
    other_same(base, c, "b:r02")


def test_ids_stay_the_same_under_edits_elsewhere():
    """Every element id is built from the place (lot, volume, storey, wall, opening, part). Edits to r02, a new lot and a deleted neighbour leave the ids of
    the other buildings as they were (in a row with party walls only the neighbours' shared walls may move: measured below). Cannot see: ids that are stable
    but point at another place (the geometry test of the check does that)."""
    lots = row(6, gap=10)
    base = run(lots)
    for _, e in cases(base):
        c = run(lots, d=D(e))
        assert {i: set(ids(b)) for i, b in bm(c).items() if i != "b:r02"} == {i: set(ids(b)) for i, b in bm(base).items() if i != "b:r02"}
    more = run(lots + row(1, z=100, pre="z"))
    assert all(ids(bm(more)[i]) == ids(b) for i, b in bm(base).items())
    tight = row(6)
    base, c = run(tight), run(tight, d=D({"op": "set", "target": "b:r02/v1/s2", "field": "storey_height", "value": 4.4}))
    x, y = ids(bm(base)["b:r02"]), ids(bm(c)["b:r02"])  # a taller storey can split the roof group of the edited building (r0 becomes r0.1, r0.2) and change where it stands over a party wall
    assert all((x.get(k) or y[k])["kind"] in ("roof", "wall") for k in x.keys() ^ y.keys())
    assert all(set(ids(b)) == set(ids(bm(base)[i])) for i, b in bm(c).items() if i != "b:r02")


def test_keep_survives_a_mix_change_and_a_seed_change():
    """A kept building keeps its style, mode, seed, footprint, volumes and storeys through other mixes and seeds. Alone, the whole building is equal. In a row
    its walls on a party wall can change with the neighbour, so there only the mass level (building, volume, storey elements) is compared. Each case also has
    the unkept building change, so the test cannot pass because nothing moved. Cannot see: a change of a neighbour's walls that the kept building shows."""
    for gap in (10, 0):
        lots = row(6, gap=gap)
        a = run(lots)
        k = keep(a, "b:r02")
        moved = 0
        for mixes, seed in (({"city": "at_streckhof"}, 0), (MIX, 7), ({"city": "at_vienna_perimeter:0.1,at_streckhof:0.9;choice=stratified"}, 3), ({"city": "at_vienna_perimeter"}, 1)):
            c, plain = run(lots, mixes, seed, d=D(k)), run(lots, mixes, seed)
            x, y = bm(c)["b:r02"], bm(a)["b:r02"]
            assert {q: x[q] for q in ("style", "mode", "seed", "footprint", "mix_from", "override") if q in y} == {q: y[q] for q in ("style", "mode", "seed", "footprint", "mix_from", "override") if q in y}
            mass = lambda b: [e for e in b["elements"] if e["level"] == "mass"]
            assert mass(x) == mass(y)
            if gap:
                assert {q: v for q, v in x.items() if q not in ("pinned", "edited")} == y
            moved += bm(plain)["b:r02"] != y
        assert moved >= 2, "the mix and seed changes must change the unkept building"
        un = run(lots, {"city": "at_streckhof"}, d=D(k, {"op": "unkeep", "target": "b:r02"}))  # unkeep: the building follows the mix again
        assert un["buildings"] == run(lots, {"city": "at_streckhof"})["buildings"]


# --- freeze -----------------------------------------------------------------------------------------------------------------------------

def test_freeze_survives_a_lot_change_a_mix_change_and_a_seed_change():
    """Four lots of a row of eight are frozen. After other mixes, seeds, a deleted lot, a moved lot and a new lot, every frozen building is the stored one and the
    file has no check error. A frozen lot that changed or is gone is reported. Cannot see: a change of the lot shape that moves a frozen building's neighbour
    walls (the lots next to a frozen one stay put in these cases)."""
    lots = row(8)
    a = run(lots)
    f = freeze(a, lots, "e1", ["r00", "r01", "r02", "r03"])
    d = D(f)
    snap = {i: {k: v for k, v in bm(a)[i].items()} for i in ("b:r00", "b:r01", "b:r02", "b:r03")}
    strip = lambda b: {k: v for k, v in b.items() if k not in ("frozen", "edited", "pinned")}
    changed = 0
    moved = copy.deepcopy(lots)
    moved[6]["polygon"] = [[p[0] + 3, p[1] + 2] for p in moved[6]["polygon"]]
    for ls, mixes, seed in ((lots, {"city": "at_streckhof"}, 0), (lots, MIX, 7), (lots[:5] + lots[6:], MIX, 2), (moved, {"city": "at_vienna_perimeter"}, 4), (lots + row(2, z=60, pre="n"), MIX, 1)):
        c = run(ls, mixes, seed, d=d)
        for i, b in snap.items():
            assert strip(bm(c)[i]) == strip(b) and bm(c)[i]["frozen"] == "e1", (i, seed)
        assert check.errors(c) == [], check.errors(c)[:2]
        changed += sum(strip(bm(c)[i]) != strip(bm(run(ls, mixes, seed))[i]) for i in snap)
    assert changed >= 3, "the plain build must differ from the frozen one"
    gone = run([l for l in lots if l["id"] != "r01"], d=d)
    assert [r["kind"] for r in gone["edit_report"]] == ["freeze_lot_missing"] and "b:r01" not in bm(gone)
    shifted = copy.deepcopy(lots)
    shifted[1]["polygon"] = [[p[0], p[1] + 1] for p in shifted[1]["polygon"]]
    c = run(shifted, d=d)
    assert any(r["kind"] == "freeze_lot_changed" and r["lot"] == "r01" for r in c["edit_report"])
    assert strip(bm(c)["b:r01"]) == strip(snap["b:r01"])  # the stored building stays, though its lot moved
    an = run(lots, {"city": "at_streckhof"}, 3, d=D(f, {"op": "unfreeze_area", "target": "e1"}))
    assert an["buildings"] == run(lots, {"city": "at_streckhof"}, 3)["buildings"]  # unfrozen: the buildings follow the mix and the seed again


def test_a_freeze_that_would_not_hold_is_refused():
    """A frozen building loses a wall when the neighbour that owns its party wall changes: the freeze names the lots to add. A broken building cannot be frozen."""
    lots = row(6)
    a = run(lots)
    with pytest.raises(ValueError, match="also freeze the lots r01 "):
        edits.freeze_make(a, lot.load_lots(lots), "e1", None, ["r02"], False)
    edits.freeze_make(a, lot.load_lots(lots), "e1", None, ["r01", "r02"], False)
    with pytest.raises(ValueError, match="no lot"):
        edits.freeze_make(a, lot.load_lots(lots), "e1", None, ["nope"], False)
    a["buildings"][3]["report"].append({"kind": "lot_error", "why": "x"})
    with pytest.raises(ValueError, match="broken"):
        edits.freeze_make(a, lot.load_lots(lots), "e1", None, ["r00", "r01", "r02", "r03"], False)


def test_the_buildings_of_the_streets_freeze_are_frozen_too(tmp_path):
    """The input is a network file whose `edits` hold a streets freeze_area with a snapshot of lots (streets 0.6b): `edit` first freezes the buildings of those lots
    as they are, then does its command; a plain `build` warns streets_freeze_open. After that a seed change leaves them as they were. Cannot see: the other
    shapes of the streets freeze (it is read only for its lot ids)."""
    lots = row(6)
    f = tmp_path / "net.json"
    f.write_text(json.dumps({"lots": lots, "edits": [{"id": "e1", "op": "freeze_area", "snapshot": {"lots": [{"id": "r00"}, {"id": "r01"}]}}]}))
    o = tmp_path / "o.json"
    r = cli("build", str(f), "-o", str(o), "--style", "at_vienna_perimeter")
    assert "streets_freeze_open" in r.stdout and r.returncode == 1
    before = {b["id"]: b for b in json.loads(o.read_text())["buildings"]}
    r = cli("edit", str(f), "set_seed", "b:r05", "--to", "3", "-o", str(o), "--style", "at_vienna_perimeter")
    assert r.returncode == 0 and "froze 2 buildings of the streets freeze" in r.stdout, r.stdout + r.stderr
    r = cli("edit", str(f), "replay", "-o", str(o), "--seed", "9")
    c = json.loads(o.read_text())
    assert r.returncode == 0 and all(bm(c)[i]["frozen"] == "e1" and {k: v for k, v in bm(c)[i].items() if k != "frozen"} == {k: v for k, v in before[i].items()} for i in ("b:r00", "b:r01"))
    assert not any(r["kind"] == "streets_freeze_open" for r in c.get("edit_report", []))


# --- replace ----------------------------------------------------------------------------------------------------------------------------

def obj(path, lo=(1, 2, 3), hi=(4, 9, 5)):
    """An .obj with the 8 corners of the box lo to hi (a hand-made box, off the origin and not a cube)."""
    c = [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    Path(path).write_text("".join("v %g %g %g\n" % p for p in c) + "".join("f %d %d %d %d\n" % q for q in ((1, 2, 4, 3), (5, 6, 8, 7), (1, 2, 6, 5), (3, 4, 8, 7), (1, 3, 7, 5), (2, 4, 8, 6))))
    return str(path)


def test_replace_puts_the_hand_made_geometry_where_the_element_was(tmp_path):
    """The matrix puts the 8 corners of the file's box on the 8 corners of the element's box, for a building, a volume, a wall, an opening on a wall that runs along
    +x and one that runs along -x (the rear), and a facade piece; a stale matrix is a check error; a flat file and a band are refused. The element's box is written
    out here from the stored numbers (the wall line, u0, u1, z0, height, thickness). Cannot see: the final position in Houdini (test_the_hda_places...)."""
    lots = row(3, gap=10)
    f = obj(tmp_path / "h.obj")
    corners = [(x, y, z) for x in (1, 4) for y in (2, 9) for z in (3, 5)]
    plain = bm(run(lots, {"city": "at_vienna_perimeter"}))["b:r01"]
    pl = ids(plain)
    back = next(e["id"] for e in plain["elements"] if e["kind"] == "opening" and pl[e["parent"]]["line"][1][0] < pl[e["parent"]]["line"][0][0])  # on a wall that runs along -x
    targets = ("b:r01", "b:r01/v1", "b:r01/v1/s2/w1/o1", back, first(plain, "hood", 3), "b:r01/v1/s2/w1")
    c = run(lots, {"city": "at_vienna_perimeter"}, d=D(*[{"op": "replace", "target": t, "file": f} for t in targets]))
    b = bm(c)["b:r01"]
    by = ids(b)
    assert check.errors(c) == [] and not [r for r in c["edit_report"]]
    for eid in targets:
        e = by[eid]
        got = [replace.apply(e["replace"]["matrix"], p) for p in corners]
        lo, hi = [min(p[i] for p in got) for i in range(3)], [max(p[i] for p in got) for i in range(3)]
        if e["kind"] in ("building", "volume", "wall"):
            xs, zs = [p[0] for p in e["polygon"]], [p[1] for p in e["polygon"]]
            want = [min(xs), e["z0"], min(zs)], [max(xs), e["z0"] + e["height"], max(zs)]
        else:
            wall = by[e["parent"] if e["kind"] == "opening" else e["wall"]]
            (ax, az), (bx, bz) = wall["line"]
            L = ((bx - ax) ** 2 + (bz - az) ** 2) ** 0.5
            u, n = ((bx - ax) / L, (bz - az) / L), (-(bz - az) / L, (bx - ax) / L)
            s0, s1 = (e["u0"], e["u1"]) if e["kind"] == "opening" else (e["u"] - e["width"] / 2, e["u"] + e["width"] / 2)
            t0, t1 = (0.0, wall["thickness"]) if e["kind"] == "opening" else (-facade.depth(facade.kit("gruenderzeit_high")["modules"][e["module"]]), 0.0)
            ps = [(ax + u[0] * s + n[0] * t, az + u[1] * s + n[1] * t) for s in (s0, s1) for t in (t0, t1)]
            want = [min(p[0] for p in ps), e["z0"], min(p[1] for p in ps)], [max(p[0] for p in ps), e["z0"] + e["height"], max(p[1] for p in ps)]
        assert all(abs(a - b) < 1e-5 for a, b in zip(lo + hi, want[0] + want[1])), (eid, lo, hi, want)
    assert by[back]["replace"]["matrix"][0] < 0 < by["b:r01/v1/s2/w1/o1"]["replace"]["matrix"][0]  # the rear opening is turned round
    by[back]["replace"]["matrix"][12] += 0.01  # a matrix that is off by 1 cm
    assert any("matrix does not put" in x for x in check.errors(c))
    flat = obj(tmp_path / "flat.obj", hi=(4, 2, 5))
    r = run(lots, d=D({"op": "replace", "target": "b:r01/v1/s2/w1", "file": flat}))
    assert any(x["kind"] == "edit_missed" and "no extent along y" in x["why"] for x in r["edit_report"])
    band = next(e["id"] for e in bm(run(lots))["b:r01"]["elements"] if e["kind"] == "facade" and e["part"] == "band")
    r = run(lots, d=D({"op": "replace", "target": band, "file": f}))
    assert any(x["kind"] == "edit_missed" and "band" in x["why"] for x in r["edit_report"])


# --- missed edits -------------------------------------------------------------------------------------------------------------------------

def test_missed_edits_are_reported_and_stay_in_the_list(tmp_path):
    """Seven edits that cannot work each give an edit_missed entry with the id of the edit and a reason; the good edit next to them still works. Through the command
    line the exit code is 1 and the entry stays in the file. Cannot see: a missed edit that the list does not make (an edit on a lot that the input renames)."""
    lots = row(4, gap=10)
    bad = [{"op": "set_style", "target": "b:nope", "style": "at_streckhof"}, {"op": "set_style", "target": "b:r01", "style": "no_such_style"},
           {"op": "set_storeys", "target": "b:r01", "storeys": 40}, {"op": "set", "target": "b:r01/v9/*", "field": "hood", "value": "none"},
           {"op": "set", "target": "b:r01/v1/s2/w*/o*/hood", "field": "hood", "value": "hood_nope"}, {"op": "set", "target": "b:r01/v1/s2", "field": "storey_height", "value": 9},
           {"op": "restore", "target": "b:r01"}]
    good = {"op": "set", "target": "b:r01", "field": "wall", "value": "beige"}
    c = run(lots, {"city": "at_vienna_perimeter"}, d=D(*bad, good))
    rep = {r["edit"]: r for r in c["edit_report"] if r["kind"] == "edit_missed"}
    assert sorted(rep) == ["e%d" % i for i in range(1, 8)] and all(r["why"] and r["target"] for r in rep.values()), rep
    assert "allowed" in rep["e5"]["why"] and "range" in rep["e6"]["why"] and rep["e1"]["index"] == 0
    assert bm(c)["b:r01"]["colours"]["name"] == "beige"
    f = tmp_path / "l.json"
    f.write_text(json.dumps({"lots": lots}))
    r = cli("edit", str(f), "set", "b:r01/v9/*", "--field", "hood", "--value", "none", "--style", "at_vienna_perimeter")
    assert r.returncode == 1 and "WARNING edit_missed" in r.stdout and "undo" in r.stdout, r.stdout + r.stderr
    assert len(json.loads((tmp_path / "l.buildings_edits.json").read_text())["edits"]) == 1
    r = cli("edit", str(f), "replay")
    assert r.returncode == 0 and "edit_missed" in json.dumps(json.loads((tmp_path / "l.buildings.json").read_text())["edit_report"])
    f.write_text(json.dumps({"lots": row(2, gap=10)}))  # the lot of the target is gone: the edit stays and is missed again
    r = cli("edit", str(f), "set_style", "b:r03", "--to", "at_streckhof")
    assert "no building b:r03" in r.stdout and r.returncode == 1


# --- the command line ---------------------------------------------------------------------------------------------------------------------

def test_undo_gives_back_the_bytes_and_replay_is_deterministic(tmp_path):
    """After each of several edits, `undo` writes the buildings file and the edit list that were there before it, byte for byte; `replay` twice gives the same bytes.
    Cannot see: an edit whose undo leaves a file that equals the old one by luck (the list is compared too)."""
    f = tmp_path / "l.json"
    f.write_text(json.dumps({"lots": row(5), "mixes": MIX}))
    out, lst = tmp_path / "l.buildings.json", tmp_path / "l.buildings_edits.json"
    assert cli("edit", str(f), "keep", "b:r02").returncode == 0
    steps = [("set_storeys", "b:r01", "--to", "4"), ("set", "b:r03/v1/s2", "--field", "storey_height", "--value", "4.4"), ("delete", "b:r04"), ("swap_module", "b:r00", "--module", "hood_straight"),
             ("freeze_area", None, "--ids", "r00", "r01"), ("set_seed", "b:r03", "--to", "5")]
    for op, tgt, *rest in steps:
        before = (out.read_bytes(), lst.read_bytes())
        r = cli("edit", str(f), op, *([tgt] if tgt else []), *rest)
        assert r.returncode in (0, 1), r.stderr
        if (out.read_bytes(), lst.read_bytes()) == before:
            continue  # refused: nothing was written
        assert cli("edit", str(f), "undo").returncode == 0
        assert (out.read_bytes(), lst.read_bytes()) == before, op
        assert cli("edit", str(f), op, *([tgt] if tgt else []), *rest).returncode in (0, 1)
    a = out.read_bytes()
    assert cli("edit", str(f), "replay").returncode == 0 and out.read_bytes() == a
    assert cli("build", str(f), "-o", str(tmp_path / "b.json")).returncode == 0 and (tmp_path / "b.json").read_bytes() == a


def test_command_line_find_list_refusal_and_exit_code(tmp_path):
    f = tmp_path / "l.json"
    f.write_text(json.dumps({"lots": row(3, gap=10)}))
    r = cli("find", str(f), "--at", "24", "5", "--style", "at_vienna_perimeter")
    assert r.returncode == 0 and r.stdout.split("buildings near")[1].split("\n")[1].split()[2] == "b:r01", r.stdout
    assert cli("edit", str(f), "nonsense", "x").returncode != 0 and not (tmp_path / "l.buildings_edits.json").exists()
    r = cli("edit", str(f), "freeze_area", "--shape", "0", "0", "1", "1")
    assert r.returncode != 0 and "needs at least 3 points" in r.stdout + r.stderr and not (tmp_path / "l.buildings_edits.json").exists()
    r = cli("edit", str(f), "set_style", "b:r01", "--to", "at_streckhof", "--note", "a barn", "--style", "at_vienna_perimeter")
    assert r.returncode == 0 and "changes: 1 of 3 buildings changed (b:r01)" in r.stdout, r.stdout
    assert "e1 set_style b:r01" in cli("edit", str(f), "list").stdout and "# a barn" in cli("edit", str(f), "list").stdout
    r = cli("edit", str(f), "replay", "--seed", "4", "--style", "at_vienna_perimeter:0.5,at_streckhof:0.5")  # a replay that changes the options says what that changed
    assert r.returncode == 0 and "changes: 0 of" not in r.stdout and "changes: " in r.stdout, r.stdout
    r = cli("edit", str(f), "set_style", "b:r01", "--to", "at_streckhof", "--field", "x")
    assert r.returncode != 0 and "does not take: --field" in r.stdout + r.stderr


# --- a session --------------------------------------------------------------------------------------------------------------------------

def session(rnd, lots, c):
    """One random edit entry for a city."""
    b = rnd.choice([b for b in c["buildings"] if b["footprint"]])
    els = [e for e in b["elements"] if e["kind"] in ("facade", "opening", "storey")]
    kind = rnd.choice(["keep", "style", "storeys", "mode", "seed", "set", "swap", "height", "wall", "delete", "freeze", "bad"])
    t = b["id"]
    if kind == "keep":
        return keep(c, t)
    if kind == "style":
        return {"op": "set_style", "target": t, "style": rnd.choice(["at_vienna_perimeter", "at_streckhof"])}
    if kind == "storeys":
        return {"op": "set_storeys", "target": t, "storeys": rnd.randint(1, 6)}
    if kind == "mode":
        return {"op": "set_mode", "target": t, "mode": rnd.choice(["lot", "fit"])}
    if kind == "seed":
        return {"op": "set_seed", "target": t, "seed": rnd.randint(0, 9)}
    if kind == "set":
        return {"op": "set", "target": "%s/v1/s%d/w*/o*/%s" % (t, rnd.randint(1, 4), rnd.choice(["hood", "sill", "apron", "bracket"])), "field": rnd.choice(["hood", "sill", "apron", "bracket"]), "value": "none"}
    if kind == "swap":
        return {"op": "swap_module", "target": "%s/v1/s%d/w*/o%d/hood" % (t, rnd.randint(2, 4), rnd.randint(1, 3)), "role": "hood", "module": rnd.choice(["hood_straight", "hood_segment", "hood_pediment"])}
    if kind == "height":
        return {"op": "set", "target": "%s/v1/s%d" % (t, rnd.randint(1, 3)), "field": "storey_height", "value": rnd.choice([3.4, 3.8, 4.4])}
    if kind == "wall":
        return {"op": "set", "target": t, "field": "wall", "value": rnd.choice(["beige", "pale yellow", "light grey"])}
    if kind == "delete":
        return {"op": "delete", "target": t} if rnd.random() < 0.5 else {"op": "restore", "target": t}
    if kind == "freeze":
        return {"op": "freeze_area", "ids": [t.split(":")[1]]}
    return {"op": "set", "target": t + "/v1/*", "field": "hood", "value": "hood_nope"}


def test_a_random_edit_session_on_a_district_replays_the_same_twice(tmp_path):
    """40 random edits, twice (seeded, the seed is in the failure text) on 3 blocks of 6 lots, each added the way the command line adds it (a refused freeze is not added).
    Replaying the list twice gives equal files; the list written to a file and read back gives the same city; every edit that is not a planned miss leaves no
    check error. Cannot see: errors that need more than 40 edits, or an edit order that the generator never makes."""
    lots = [l for z in range(3) for l in row(6, z=60.0 * z, pre="b%d" % z)]
    for seed in (1, 2):
        rnd = random.Random(seed)
        d, c = D(), run(lots)  # the keep pins of the plain city
        for _ in range(40):
            e = session(rnd, lots, c)
            e["id"] = edits.next_id(d)
            if e["op"] == "freeze_area":  # a freeze stores the city as it is with the edits so far
                try:
                    e.update(edits.freeze_make(run(lots, d=d), lot.load_lots(lots), e["id"], None, e["ids"], False))
                except ValueError:
                    continue
            d["edits"].append(e)
        c = run(lots, d=d)
        a, b = c, run(lots, d=d)
        assert a == b, "seed %d" % seed
        f = tmp_path / ("d%d.json" % seed)
        edits.save_doc(d, f)
        assert run(lots, d=edits.load_doc(f)) == a
        errs = check.errors(a)
        assert errs == [], (seed, errs[:3])
        assert len(a["edit_report"]) < 40 and {r["kind"] for r in a["edit_report"]} <= {"edit_missed", "edit_rejected", "in_frozen_area", "edit_no_effect", "freeze_lot_missing", "freeze_lot_changed", "building_deleted", "edit_superseded"}, seed


# --- the Houdini asset ----------------------------------------------------------------------------------------------------------------

@pytest.mark.skipif(not Path(HYTHON).is_file(), reason="no hython")
def test_the_hda_places_the_hand_made_geometry_where_the_element_was(tmp_path):
    """In a fresh hython, the asset (with its Edit List parameter) builds a file with replacements: the hand prims carry the element ids, nothing generated is left
    under them, and their bounding box equals the box of what the unreplaced build made for the same element (opening reveals and a facade piece, to 1e-4 m).
    The asset warns when the edit list is not the one that made the file. Cannot see: the look of the geometry."""
    lots = row(3, gap=10)
    base = run(lots, {"city": "at_vienna_perimeter"})
    b = bm(base)["b:r01"]
    hood = first(b, "hood", 3)
    f = obj(tmp_path / "h.obj", (0, 0, 0), (2, 3, 1))
    d = D(*[{"op": "replace", "target": t, "file": f} for t in ("b:r00", "b:r01/v1/s2/w1/o2", hood)])
    for name, city in (("base", base), ("hand", run(lots, {"city": "at_vienna_perimeter"}, d=d))):
        (tmp_path / (name + ".buildings.json")).write_text(json.dumps(city))
    edits.save_doc(d, tmp_path / "hand.buildings_edits.json")
    (tmp_path / "hand.buildings_edits.json").write_text((tmp_path / "hand.buildings_edits.json").read_text().replace("e3", "e9"))  # a list that did not make the file
    r = subprocess.run([HYTHON, str(Path(__file__).parent / "hython_hands.py"), str(tmp_path / "base.buildings.json"), str(tmp_path / "hand.buildings.json"), "b:r00*", "b:r01/v1/s2/w1/o2", hood],
                       capture_output=True, text=True, env=ENV)
    assert r.returncode == 0 and r.stdout.count(" ok") == 3 and "WARNING-OK" in r.stdout, r.stdout + r.stderr
