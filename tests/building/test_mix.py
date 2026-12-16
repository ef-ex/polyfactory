"""BV4: style mixes per city, zone, block and lot (mix.py). Mass level only where the style is the point: the levels above it do not read the mix.
Each check was seen red under a mutation (see F:/cache/citygen-v2/bv4/REPORT.md)."""
import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from polyfactory.citygen.building import build, check, data, lot, mix

from .test_building import rect

ROOT = Path(__file__).parents[2]
VIE, STR = "at_vienna_perimeter", "at_streckhof"


def district(blocks=80, per=8, w=14.0, d=30.0):
    """blocks * per rectangular lots (640 by default), each block a row of `per` lots, the first half of the blocks in zone z1, the rest in z2."""
    out = []
    for b in range(blocks):
        for k in range(per):
            out.append(rect("L%03d_%d" % (b, k), w, d, x=k * w, z=b * 50.0, block="B%03d" % b, zone="z1" if b < blocks // 2 else "z2"))
    return lot.load_lots(out)


def pick(lots, mixes, seed=0, mode=None):
    return mix.assign(lots, mix.normalise(mixes, lots), mode, seed)


def share(p, style, ids=None):
    ids = ids or list(p)
    return sum(p[i]["style"] == style for i in ids) / len(ids)


def test_shares_follow_the_weights_on_a_district_of_640_lots():
    """70/30 over 640 lots: the share of the first style is within 0.06 (three standard deviations are 0.054) for 20 seeds, and the weights are kept
    at every level (a 20/80 zone). Cannot see: the shares of a small block, which hashing does not keep (see the stratified test)."""
    lots = district()
    for seed in range(20):
        p = pick(lots, {"city": [{"style": VIE, "weight": 0.7}, {"style": STR, "weight": 0.3}]}, seed)
        assert abs(share(p, VIE) - 0.7) < 0.06, seed
    p = pick(lots, {"city": f"{VIE}:0.7,{STR}:0.3", "zone": {"z2": f"{VIE}:0.2,{STR}:0.8"}})
    z2 = [l["id"] for l in lots if l["zone"] == "z2"]
    assert abs(share(p, VIE, z2) - 0.2) < 0.07


def test_stratified_choice_keeps_a_small_block_within_one_lot_and_hashing_does_not():
    """Measured on 80 blocks of 8 lots at 70/30: stratified is within one lot of 5.6 or 6 in every block, plain hashing is not."""
    lots = district()
    m = {"city": {"styles": [{"style": VIE, "weight": 0.7}, {"style": STR, "weight": 0.3}], "choice": "stratified"}}
    h = {"city": [{"style": VIE, "weight": 0.7}, {"style": STR, "weight": 0.3}]}
    dev = lambda p: [abs(sum(p["L%03d_%d" % (b, k)]["style"] == VIE for k in range(8)) - 5.6) for b in range(80)]
    assert max(dev(pick(lots, m))) <= 0.6 + 1e-9
    assert max(dev(pick(lots, h))) > 1.6  # some block of 8 is off by two lots or more


def test_a_choice_does_not_depend_on_the_other_lots():
    """Removing a lot, or adding one, changes the style of no other lot (hash choice). Seen red when the draw used the list index."""
    lots = district(20)
    m = {"city": f"{VIE}:0.5,{STR}:0.5", "zone": {"z2": f"{VIE}:0.3,{STR}:0.7"}, "block": {"B003": f"{STR}:1"}}
    full = pick(lots, m)
    less = pick(lots[:57] + lots[58:], m)
    assert all(less[i]["style"] == full[i]["style"] for i in less)
    extra = lot.load_lots([rect("L000_a", 14, 30, x=-20, z=0, block="B000", zone="z1")])[0]
    more = pick(sorted(lots + [extra], key=lambda l: l["id"]), m)
    assert all(more[i]["style"] == full[i]["style"] for i in full)


def test_the_most_specific_level_wins_and_inherit_passes_down():
    lots = lot.load_lots([rect("a", 14, 30, block="B1", zone="Z"), rect("b", 14, 30, x=20, block="B1", zone="Z"), rect("c", 14, 30, x=40, block="B2", zone="Z"),
                          rect("d", 14, 30, x=60, block="B3", zone="Y"), rect("e", 14, 30, x=80, style=VIE)])
    m = mix.normalise({"city": STR, "zone": {"Z": VIE, "Y": "inherit"}, "block": {"B1": STR, "B2": "inherit"}, "lot": {"b": VIE, "e": STR}}, lots)
    got = {l["id"]: mix.source(l, m)[:2] for l in lots}
    assert got == {"a": ("block", "B1"), "b": ("lot", "b"), "c": ("zone", "Z"), "d": ("city", None), "e": ("lot", "e")}  # e: its own style wins over mixes.lot
    p = mix.assign(lots, m)
    assert [p[i]["style"] for i in "abcde"] == [STR, VIE, VIE, STR, VIE]
    assert mix.source(lots[0], mix.normalise({}))[0] == "default"


def test_a_style_that_refuses_gives_the_lot_to_its_fallback_then_to_the_mix():
    """Streckhof refuses a 8 x 20 lot (under 10.25 m front and 250 m2): the fallback is Vienna. With every style refusing, the pick is built and
    the report says so."""
    lots = lot.load_lots([rect("small", 8, 20), rect("big", 20, 40, x=30)])
    p = pick(lots, {"city": STR})
    assert (p["small"]["style"], p["big"]["style"]) == (VIE, STR)
    assert p["small"]["refused"][0]["style"] == STR and "area" in p["small"]["refused"][0]["why"]
    tiny = lot.load_lots([rect("tiny", 4, 8)])
    q = pick(tiny, {"city": STR})["tiny"]
    assert q["style"] == STR and q["all_refused"] and len(q["refused"]) == 2
    c = json.loads(json.dumps(build.city(lots + tiny, {}, None, 0, ("mass",), {"city": STR})))
    kinds = {b["lot"]: [r["kind"] for r in b["report"]] for b in c["buildings"]}
    assert "style_refused" in kinds["small"] and "style_refused_all" in kinds["tiny"] and "style_refused" not in kinds["big"]
    assert check.errors(c) == []


def test_a_style_can_refuse_an_explicit_mode(monkeypatch):
    real = data.load
    monkeypatch.setattr(data, "load", lambda k, n: {**real(k, n), "refuse": {"modes": ["lot"], "fallback": [VIE]}} if (k, n) == ("style", STR) else real(k, n))
    lots = lot.load_lots([rect("a", 20, 40)])
    assert pick(lots, {"city": STR}, mode="lot")["a"]["style"] == VIE
    assert pick(lots, {"city": STR}, mode="fit")["a"]["style"] == STR


def test_keep_holds_the_street_volumes_of_a_block_in_a_storey_band():
    """A mix with 3 to 6 storeys, keep storeys 1: in every block the storey counts differ by at most 2. Without keep some block differs by 3."""
    lots = district(40, 8)
    def spread(m):
        bs = build.city(lots, {}, "lot", 0, ("mass",), m)["buildings"]
        n = [max(e["storeys"] for e in b["elements"] if e["kind"] == "volume") for b in bs]
        return max(max(n[i:i + 8]) - min(n[i:i + 8]) for i in range(0, len(n), 8))
    free = {"city": [{"style": VIE, "override": {"storeys": {"3": 1, "4": 1, "5": 1, "6": 1}}}]}
    kept = {"city": {"styles": free["city"], "keep": {"storeys": 1}}}
    assert spread(kept) <= 2
    assert spread(free) == 3


def test_keep_eave_uses_the_height_of_each_style():
    """keep eave: the Vienna storey count that is nearest the block's reference height is used, even if the band holds no option (nearest wins)."""
    lots = district(10, 8)
    m = {"city": {"styles": [{"style": VIE, "override": {"storeys": {"3": 1, "5": 1}}}], "keep": {"eave": 4.0}}}
    p = pick(lots, m)
    for b in range(10):
        opts = {tuple(sorted(p["L%03d_%d" % (b, k)]["override"]["storeys"])) for k in range(8)}
        assert len(opts) == 1 and len(next(iter(opts))) == 1  # 3 storeys (12.2 m) and 5 (20.2 m) are 8 m apart: one of them for the whole block


def test_override_changes_the_style_of_that_building_only(tmp_path):
    lots = lot.load_lots([rect("a", 14, 40), rect("b", 14, 40, x=30)])
    pal = {"walls": [{"name": "red", "wall": [0.7, 0.2, 0.2], "trim": [0.9, 0.9, 0.9]}]}
    m = {"city": VIE, "lot": {"b": [{"style": VIE, "override": {"storeys": {"6": 1}, "palette": pal}}]}}
    c = json.loads(json.dumps(build.city(lots, {}, "lot", 0, tuple(build.LEVELS), m)))
    a, b = c["buildings"]
    assert "override" not in a and b["override"]["storeys"] == {"6": 1}
    assert max(e["storeys"] for e in b["elements"] if e["kind"] == "volume") == 6 and b["colours"]["name"] == "red" and a["colours"]["name"] != "red"
    assert check.errors(c) == []
    with pytest.raises(ValueError):
        mix.normalise({"city": [{"style": VIE, "override": {"roofs": 1}}]})
    with pytest.raises(KeyError):
        mix.normalise({"city": "no_such_style"})


def test_every_building_says_where_its_mix_came_from_and_the_report_has_asked_and_got():
    lots = district(6, 4)
    m = {"city": f"{VIE}:0.5,{STR}:0.5", "block": {"B001": STR}}
    c = json.loads(json.dumps(build.city(lots, {}, None, 3, ("mass",), m)))
    by = {b["lot"]: b for b in c["buildings"]}
    assert by["L001_2"]["mix_from"] == "block" and by["L001_2"]["mix_key"] == "B001" and by["L001_2"]["style"] == STR
    assert by["L002_0"]["mix_from"] == "city" and "mix_key" not in by["L002_0"]
    rows = {(r["level"], r["key"]): r for r in c["mix_report"]}
    assert rows[("block", "B001")]["asked"] == {STR: 1.0} and rows[("block", "B001")]["got"] == {STR: 1.0} and rows[("block", "B001")]["lots"] == 4
    assert rows[("city", None)]["lots"] == 20 and rows[("city", None)]["asked"] == {VIE: 0.5, STR: 0.5}
    assert check.errors(c) == []
    # the validator sees a wrong claim
    flip = lambda d, by: by["L002_0"].update(style=STR if by["L002_0"]["style"] == VIE else VIE)
    for edit, text in ((lambda d, by: by["L002_0"].update(mix_from="zone", mix_key="z1"), "mix_from"), (flip, "weights"), (lambda d, by: d["mix_report"][0].update(lots=99), "mix_report")):
        d = copy.deepcopy(c)
        edit(d, {b["lot"]: b for b in d["buildings"]})
        assert any(text in e for e in check.errors(d)), text


def test_zone_of_a_network_lot_is_the_zone_of_its_street():
    net = {"streets": [{"id": "s1", "provenance": {"zone": "ne"}}, {"id": "s2", "provenance": {}}],
           "lots": [rect("l1", 14, 30, street="s1", block="B"), rect("l2", 14, 30, x=20, street="s2")]}
    a, b = lot.load_lots(net)
    assert a["zone"] == "ne" and a["block"] == "B" and "zone" not in b


def test_no_mix_given_gives_the_old_bytes_and_no_new_keys():
    """The CLI without any mix and the old call give the same file, and no key of BV4 is in it."""
    src = ROOT / "tests/building/cases/network_lots.json"
    old = build.city(lot.load_lots(json.loads(src.read_text())), data.parse_mix(None), None, 0, ("mass", "structure"))
    out = Path(os.environ.get("TMP", ".")) / "bv4_nomix.json"
    r = subprocess.run([sys.executable, "-m", "polyfactory.citygen.building", "build", str(src), "-o", str(out), "--levels", "mass,structure"], capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": str(ROOT / "polyfactory/scripts/python")})
    assert r.returncode == 0, r.stdout + r.stderr
    build.save(old, str(out) + ".old")
    assert out.read_bytes() == Path(str(out) + ".old").read_bytes()
    text = out.read_text()
    assert not any(k in text for k in ("mix_from", "mix_report", '"mixes"', '"override"'))


def test_the_result_is_the_same_in_two_processes(tmp_path):
    """Two processes with different hash seeds write the same bytes (the choice uses sha256, not hash())."""
    src = tmp_path / "in.json"
    src.write_text(json.dumps({"lots": [{**l, "polygon": [list(p) for p in l["polygon"]]} for l in district(6, 6)], "mixes": {"city": f"{VIE}:0.6,{STR}:0.4;choice=stratified", "zone": {"z2": f"{VIE}:0.1,{STR}:0.9;keep=storeys:1"}}}))
    outs = []
    for hs in ("1", "777"):
        o = tmp_path / ("o%s.json" % hs)
        r = subprocess.run([sys.executable, "-m", "polyfactory.citygen.building", "build", str(src), "-o", str(o), "--levels", "mass", "--seed", "5"], capture_output=True, text=True,
                           env={**os.environ, "PYTHONHASHSEED": hs, "PYTHONPATH": str(ROOT / "polyfactory/scripts/python")})
        assert r.returncode == 0, r.stdout + r.stderr
        outs.append(o.read_bytes())
    assert outs[0] == outs[1] and b"mix_from" in outs[0]


def test_command_line_flags_name_mixes_and_win_over_the_file(tmp_path):
    src = tmp_path / "in.json"
    lots = [rect("a", 14, 40, block="B1", zone="z1"), rect("b", 14, 40, x=30, block="B2", zone="z2")]
    src.write_text(json.dumps({"lots": lots, "mixes": {"block": {"B1": STR}, "city": VIE}}))
    o = tmp_path / "o.json"
    r = subprocess.run([sys.executable, "-m", "polyfactory.citygen.building", "build", str(src), "-o", str(o), "--levels", "mass", "--block-mix", "B1=" + VIE, "--zone-mix", "z2=" + STR],
                       capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "polyfactory/scripts/python")})
    assert r.returncode == 0, r.stdout + r.stderr
    got = {b["lot"]: (b["style"], b["mix_from"]) for b in json.loads(o.read_text())["buildings"]}
    assert got == {"a": (VIE, "block"), "b": (STR, "zone")} and "mix zone z2" in r.stdout
