"""The building edit list (plan 0.6): the commands that change buildings, and the replay that builds the city from the input and the list.

The list is one JSON file next to the input, <input>.buildings_edits.json: {"version": 1, "build": options or {}, "edits": [entry, ...]}. It is a file of its own, so the
agent appends and removes edits without touching what Hannes drew, and a git diff shows what changed. An entry: {"id": "e3", "op": ..., "target": an id or a pattern,
...arguments, "note": "why"}. The id comes from a counter, so an entry that is taken out does not renumber the others. `build` holds the options of the build (style
mix, mode, seed, levels) so that every command builds the same city.

Replay order is list order. An edit after another wins (a later set_style over an earlier one). Edits on one building:
  keep, unkeep: pin the style (with the override of its mix entry), the shape mode, the seed and the mix facts of a building, so that a change of the mix, of
    the seed or of the other lots does not change them. unkeep takes every pin of the building away (also those of set_style, set_storeys, set_mode, set_seed).
  set_style, set_storeys, set_mode, set_seed: pin one of them. The seed changes every draw of the building except its style (set_style names that).
  delete, restore: a deleted lot has no building (report building_deleted); restore takes the delete away.
Edits on elements (the target is a pattern over element ids, * and ?, for example b:l1/v1/s2/w*/o*/hood): set (a field and a value), swap_module (one kit module),
  replace (geometry from a .obj file, see replace.py). A value that the style does not allow is refused with the allowed values.
Areas: freeze_area stores the buildings of the lots in a shape (or of ids) and pins them; the stored building is used as it is at every replay, also when the
  lots, the mix or the seed change. unfreeze_area takes it out. A command on a frozen building rebuilds that building from its pins (report in_frozen_area).
  A lot that the streets freeze (streets 0.6b, the `edits` of the network file) holds is frozen here too: see streets_freeze.

An edit whose target is gone is reported (edit_missed, with its index and why) and stays in the list. The file of a build with an edit list has `edits` (ids and a
digest) and `edit_report`; a build with no entry in the list is the plain build, byte for byte.
"""
import difflib
import hashlib
import json
import math
from collections import Counter
from fnmatch import fnmatchcase
from pathlib import Path

from . import build, check as checker, data, facade, plan as planmod, replace
from .geom import contains, edges, inside, overlap, point_seg
from .plan import Plan

OPS = {"keep": ((), ()), "unkeep": ((), ()), "set_style": (("style",), ()), "set_storeys": (("storeys",), ()), "set_mode": (("mode",), ()), "set_seed": (("seed",), ()),
       "set": (("field", "value"), ()), "swap_module": (("module",), ()), "replace": (("file",), ()), "delete": ((), ()), "restore": ((), ()),
       "freeze_area": ((), ("shape", "ids", "exact")), "unfreeze_area": ((), ()), "construct": ((), ("shape",)),
       "interior": ((), ("shape",)), "set_era": (("era",), ()), "delete_wall": ((), ()), "move_wall": (("by",), ()), "merge_flats": (("unit",), ())}  # op: (required arguments, optional arguments)
TARGET = {"set": "pattern", "swap_module": "pattern (an element id, or a pattern)", "replace": "element id or pattern", "freeze_area": None, "unfreeze_area": "id of the freeze to take out (e3)", "construct": "building id or pattern (b:l1, b:*), or none with --shape",
          "interior": "building id or pattern (b:l1, b:*), or none with --shape", "delete_wall": "partition id or pattern (b:l1/v1/s2/p3)", "move_wall": "partition id (b:l1/v1/s2/p3)", "merge_flats": "unit id (b:l1/v1/s2/u1)"}
HELP = {"keep": "pin the style, mode, seed and mix facts of a building as they are now", "unkeep": "take every pin of a building away",
        "set_style": "give a building another style", "set_storeys": "give a building another storey count (the style must allow it)",
        "set_mode": "give a building the shape mode lot or fit", "set_seed": "give a building another seed (the style stays)",
        "set": "set a field of the elements that match the pattern: a kit part (%s) takes a module name or none, wall and plinth a palette name, storey_height metres" % ", ".join(planmod.ROLES),
        "swap_module": "give the openings that the pattern names (a piece id like b:l1/v1/s2/w1/o3/hood) another kit module of the same role",
        "replace": "replace the elements by the geometry of a .obj file, fitted to the box of the element; the id stays", "delete": "remove the building of a lot",
        "restore": "undo a delete",
        "interior": "build the interior level (rooms, inner walls, doors, stairs, floors) of the buildings that the pattern names or whose lots overlap --shape (the era of the style, or the one of --era at build; off unless asked)",
        "set_era": "give a building the interior era historical or today (and build its interior)", "delete_wall": "take an inner wall away: the two rooms beside it become one (they must make a rectangle)",
        "move_wall": "move an inner wall by --by metres across its length (positive: towards the higher x or z of its frame); both rooms must stay 1 m wide", "merge_flats": "join the flat of the unit id with the flat --unit of the same storey by a door in their wall",
        "construct": "build the construction level (masonry, joists, roof frame, connections) of the buildings that the pattern names or whose lots overlap --shape; it is large, so it is off unless asked (undo takes it away)", "freeze_area": "keep the buildings of the lots in --shape (or of the --ids: lot, block or building ids) as they are",
        "unfreeze_area": "take a freeze out again; a lot that two freezes hold belongs to the later freeze, and unfreezing that one frees the lot (the earlier freeze does not get it back)"}
VALUE = {"era": "historical|today", "by": "METRES", "unit": "UNITID", "style": "NAME", "storeys": "N", "mode": "lot|fit", "seed": "N", "field": "FIELD", "value": "VALUE", "module": "NAME", "file": "FILE.obj", "shape": "X Z X Z X Z [...]", "ids": "ID [ID ...]"}
BAD = {"edit_missed", "edit_no_effect", "lot_error", "fp_nofit", "footprint_too_small", "inset_empty", "freeze_lot_missing", "freeze_lot_changed", "streets_freeze_open", "interior_skipped", "edit_retargeted"}


def ops_help():
    """One line per op: its name, the target, its arguments and what it does. For `edit -h` and for an unknown op."""
    out = []
    for op, (need, may) in OPS.items():
        t = TARGET.get(op, "building id")
        arg = lambda k: ("--" + ("to" if op.startswith("set_") and op != "set" else k) + " " + VALUE.get(k, "")).strip()
        out.append("  %s %s\n      %s" % (op, " ".join(["<%s>" % t] * (t is not None) + [arg(k) for k in need] + ["[%s]" % arg(k) for k in may]), HELP[op]))
    return "\n".join(out)


class Missed(Exception):
    """The edit has no target, or cannot be done; the text says why."""


def doc_path(input_path):
    p = Path(input_path)
    return p.with_name(p.stem + ".buildings_edits.json")


class ListError(ValueError):
    """The edit list file cannot be used; the text says why."""


def load_doc(path):
    """The edit list of a file (an empty one if there is no file). ListError if the file is not a usable list."""
    p = Path(path)
    if not p.is_file():
        return {"version": 1, "build": {}, "edits": []}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError) as x:
        raise ListError("%s is not a readable edit list: %s" % (p, x))
    if not isinstance(doc, dict) or doc.get("version", 1) != 1 or not isinstance(doc.get("edits", []), list) or not isinstance(doc.get("build", {}), dict):
        raise ListError('%s is not an edit list: it must be {"version": 1, "build": {...}, "edits": [...]}' % p)
    bad = [i for i, e in enumerate(doc.get("edits", [])) if not isinstance(e, dict)]
    if bad:
        raise ListError("%s is not a usable edit list: entry %d of edits is not an object" % (p, bad[0]))
    return {"version": 1, "build": {}, "edits": [], **doc}


def save_doc(doc, path):
    Path(path).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8", newline="\n")


def next_id(doc):
    return "e%d" % (1 + max([int(e["id"][1:]) for e in doc["edits"] if str(e.get("id", "")).startswith("e") and e["id"][1:].isdigit()] or [0]))


def state_key(lots, opts, doc, base, hold):
    """A hash of everything that makes a city: lots, options, edits, the replacement files, the streets freeze, the code and the style data. A buildings file that holds
    the key of the list and options now is the city that a replay would make."""
    h = hashlib.sha256()
    for part in (lots, opts, doc["edits"], hold):
        h.update(json.dumps(part, sort_keys=True, default=str).encode())
    for f in sorted({e["file"] for e in doc["edits"] if e.get("op") == "replace" and isinstance(e.get("file"), str)}):
        try:
            h.update(replace.file_sha(Path(f) if Path(f).is_absolute() else Path(base or ".") / f).encode())
        except OSError:
            h.update(b"missing")
    for p in sorted(Path(__file__).parent.glob("*.py")) + sorted(p for p in data.DIR.rglob("*") if p.is_file()):
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()[:16]


def digest(doc):
    """A short hash of the edits, so that a buildings file can say which list made it."""
    return hashlib.sha256(json.dumps(doc["edits"], sort_keys=True).encode()).hexdigest()[:16]


def check(e):
    """Raise ValueError with a readable text if the entry is not a well-formed edit."""
    if not isinstance(e, dict) or e.get("op") not in OPS or not isinstance(e.get("id"), str):
        raise ValueError("an edit needs an id and an op, one of: " + ", ".join(OPS))
    need, may = OPS[e["op"]]
    if e["op"] in ("construct", "interior") and not (isinstance(e.get("target"), str) or e.get("shape")):
        raise ValueError("%s needs a target (a building id or pattern) or a shape" % e["op"])
    if e["op"] not in ("freeze_area", "construct", "interior") and not isinstance(e.get("target"), str):
        raise ValueError("%s needs a target" % e["op"])
    miss = [k for k in need if k not in e]
    if miss:
        raise ValueError("%s needs: %s" % (e["op"], ", ".join(miss)))
    for k in ("style", "mode", "module", "file", "field"):
        if k in need and not isinstance(e[k], str):
            raise ValueError("%s needs %s as text" % (e["op"], k))
    if e["op"] == "freeze_area" and (e.get("shape") is not None and not (isinstance(e["shape"], list) and all(isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in p) for p in e["shape"]))
                                     or e.get("ids") is not None and not (isinstance(e["ids"], list) and all(isinstance(i, str) for i in e["ids"]))):
        raise ValueError("freeze_area: shape is a list of [x, z] numbers and ids a list of texts")
    if e["op"] == "keep":
        pin = e.get("pin")
        if not isinstance(pin, dict) or not isinstance(pin.get("style"), str) or type(pin.get("seed")) is not int or pin.get("mode", "lot") not in ("lot", "fit"):
            raise ValueError("keep needs a pin with a style name, a whole seed and a mode lot or fit (the command line makes it)")
        try:
            data.load("style", pin["style"])
        except (ValueError, KeyError, OSError):
            raise ValueError("keep: the pin names a style that does not exist: %r" % pin["style"])
    if e["op"] == "freeze_area" and not (e.get("shape") or e.get("ids") or e.get("lots")):
        raise ValueError("freeze_area needs a shape or ids")
    if e["op"] == "set_era" and e.get("era") not in ("historical", "today"):
        raise ValueError("set_era needs an era: historical or today")
    if e["op"] == "move_wall" and not (isinstance(e.get("by"), (int, float)) and not isinstance(e.get("by"), bool) and math.isfinite(e["by"])):
        raise ValueError("move_wall needs --by, a finite number of metres")
    if e["op"] in ("freeze_area", "construct", "interior") and e.get("shape") and len(e["shape"]) < 3:
        raise ValueError("a shape needs at least 3 points (it is a closed outline); it has %d" % len(e["shape"]))
    if e["op"] == "set":
        if e["field"] not in planmod.FIELDS:
            raise ValueError("set: the field is one of %s" % ", ".join(planmod.FIELDS))
        if e["field"] == "storey_height" and not (isinstance(e["value"], (int, float)) and not isinstance(e["value"], bool) and math.isfinite(e["value"])):
            raise ValueError("set storey_height needs a finite number of metres")
        if e["field"] in planmod.BUILDING_FIELDS and "/" in e["target"]:
            raise ValueError("%s is a field of a whole building: the target is a building id or a pattern for building ids, not an element" % e["field"])
    if e["op"] == "set_mode" and e["mode"] not in ("lot", "fit"):
        raise ValueError("the mode is lot or fit")
    if e["op"] in ("set_storeys", "set_seed") and type(e[{"set_storeys": "storeys", "set_seed": "seed"}[e["op"]]]) is not int:
        raise ValueError("%s needs a whole number" % e["op"])
    if e["op"] == "swap_module" and "role" not in e:
        raise ValueError("swap_module needs the role of the module (the command line finds it in the kits)")


def module_role(name):
    """The role of a kit module, searched in every kit of the library. ValueError if no kit has it."""
    roles = {m["pc_role"] for k in (data.DIR / "facade_kits").iterdir() for n, m in facade.kit(k.name)["modules"].items() if n == name}
    if not roles:
        raise ValueError("no kit has a module %r" % name)
    return roles.pop()


def lot_of(target):
    return target[2:] if target.startswith("b:") else target


# --- the plan: what an edit list asks of the build ----------------------------------------------------------------------------------

def pin_of(b):
    """The pin that keeps building b as it is: its style, mode, seed, the override of its mix entry and its mix facts."""
    pin = {"style": b["style"], "seed": b["seed"], "override": b.get("override", {}),
           "pick": {"level": b.get("mix_from"), "key": b.get("mix_key"), "refused": [{k: v for k, v in r.items() if k != "kind"} for r in b["report"] if r["kind"] == "style_refused"],
                    "all_refused": any(r["kind"] == "style_refused_all" for r in b["report"]), "notes": [r for r in b["report"] if r["kind"] in ("keep_no_block", "keep_not_met")]}}
    if b["mode"] in ("lot", "fit"):
        pin["mode"] = b["mode"]
    return pin


def streets_frozen(raw):
    """{lot id: freeze id} of the lots that the streets freeze (streets 0.6b) holds, read from the `edits` of a network file; {} for any other input. An unfreeze entry
    takes its freeze out again."""
    out = {}
    for e in (raw.get("edits") or []) if isinstance(raw, dict) else []:
        if e.get("op") == "freeze_area" and "snapshot" in e:
            out.update({l["id"]: e["id"] for l in e["snapshot"].get("lots", [])})
        elif e.get("op") == "unfreeze_area":
            out = {k: v for k, v in out.items() if v != e.get("target")}
    return out


def make_plan(doc, lots, hold=None):
    """The Plan of the edit list for these lots (normalised, see lot.load_lots). hold: {lot id: streets freeze id}, from streets_frozen."""
    P, ids, frozen, thawed = Plan(), {l["id"] for l in lots}, {}, set()
    by, last = {l["id"]: l for l in lots}, {}

    def supersede(key, e):  # a later edit of the same thing wins: say so, so that an agent sees why the earlier one did nothing
        if key in last:
            P.notes.append({"kind": "edit_superseded", "edit": e["id"], "superseded": last[key], "why": "this edit sets again what %s set; only the later value is used" % last[key]})
        last[key] = e["id"]

    def lot(e):
        i = lot_of(e["target"])
        if i not in ids:
            near = difflib.get_close_matches(e["target"], ["b:" + k for k in sorted(ids)], 3)
            raise Missed("no building %s (no lot %s)%s" % (e["target"], i, "; the nearest building ids: " + ", ".join(near) if near else ""))
        if i in frozen and i not in thawed:
            thawed.add(i)
            P.notes.append({"kind": "in_frozen_area", "edit": e["id"], "op": e["op"], "target": e["target"], "freeze": frozen[i][0],
                            "msg": "the command changed a frozen building: it is built again from its pins and this edit, not taken from the freeze"})
        return i
    for index, e in enumerate(doc["edits"]):
        if isinstance(e.get("sig"), dict) and isinstance(e.get("id"), str):
            P.sig_in[e["id"]] = e["sig"]
        try:
            check(e)
            op = e["op"]
            if op in ("keep", "set_style", "set_storeys", "set_mode", "set_seed", "unkeep"):
                i = lot(e)
                if op == "unkeep":
                    for k in [k for k in last if k[:2] == ("pin", i)]:
                        del last[k]
                    if not P.pins.pop(i, None):
                        raise Missed("building %s has no pin" % e["target"])
                    continue
                pin = P.pins.setdefault(i, {})
                pin.setdefault("edits", []).append(e["id"])
                if op != "keep":
                    supersede(("pin", i, op), e)
                if op == "keep":
                    pin.update({k: v for k, v in e["pin"].items()})
                elif op == "set_style":
                    data.load("style", e["style"])
                    for k in ("style", "override", "pick"):
                        pin.pop(k, None)
                    pin["style"] = e["style"]
                elif op == "set_storeys":
                    pin.update(storeys=e["storeys"], storeys_edit=e["id"])
                else:
                    pin[op[4:]] = e[op[4:]]
            elif op in ("delete", "restore"):
                i = lot(e)
                if op == "delete":
                    P.deleted[i] = e["id"]
                elif P.deleted.pop(i, None) is None:
                    raise Missed("building %s is not deleted" % e["target"])
            elif op in ("set", "swap_module"):
                for i in sorted(ids):
                    if i in frozen and i not in thawed and fnmatchcase("b:" + i, e["target"].split("/")[0]):
                        lot({**e, "target": i})
                supersede(("set", e["target"], e.get("field") or e["role"]), e)
                P.sets.append((e["id"], e["target"], e.get("field") or e["role"], e.get("value", e.get("module"))))
            elif op == "replace":
                if ("replace", e["target"]) in last:  # an earlier replace of the same target is not used any more
                    P.replaces = [r for r in P.replaces if r[0] != last[("replace", e["target"])]]
                    P.superseded.add(last[("replace", e["target"])])
                supersede(("replace", e["target"]), e)
                P.replaces.append((e["id"], e["target"], e["file"]))
            elif op == "construct":
                P.construct.append((e["id"], e.get("target"), [tuple(map(float, p)) for p in e["shape"]] if e.get("shape") else None))
            elif op in ("interior", "set_era"):
                P.interior.append((e["id"], e.get("target"), [tuple(map(float, p)) for p in e["shape"]] if e.get("shape") else None, e.get("era")))
            elif op in ("delete_wall", "move_wall", "merge_flats"):
                P.layout.append((e["id"], op, e["target"], e.get("by", e.get("unit"))))
            elif op == "freeze_area":
                for i in e["lots"]:
                    if i not in ids:
                        P.notes.append({"kind": "freeze_lot_missing", "edit": e["id"], "lot": i, "why": "the lot of a frozen building is gone: its building is not built"})
                        continue
                    old = e["lot_snapshot"][i]
                    if [list(p) for p in by[i]["polygon"]] != [list(map(float, p)) for p in old["polygon"]] or by[i]["roles"] != old["roles"]:
                        P.notes.append({"kind": "freeze_lot_changed", "edit": e["id"], "lot": i, "why": "the lot is not the lot that was frozen: the stored building stays, it may not fit the lot"})
                    if e.get("streets_freeze") and i not in (hold or {}):
                        P.notes.append({"kind": "streets_freeze_released", "edit": e["id"], "lot": i, "why": "the streets freeze no longer holds this lot but its building stays frozen; run `edit <input> unfreeze_area %s` to free it" % e["id"]})
                    frozen[i] = (e["id"], e["snapshot"][i])
                    thawed.discard(i)
                    P.pins[i] = {**e["pins"][i], "from": e["id"], "edits": [e["id"]]}
            elif op == "unfreeze_area":
                if not any(f == e["target"] for f, _ in frozen.values()):
                    raise Missed("no active freeze with the id %s before this edit" % e["target"])
                for i in [i for i, (f, _) in frozen.items() if f == e["target"]]:
                    frozen.pop(i)
                    thawed.discard(i)
                    if P.pins.get(i, {}).get("from") == e["target"]:
                        P.pins.pop(i)
        except (ValueError, KeyError, Missed) as m:
            P.notes.append({"kind": "edit_missed", "index": index, "edit": e.get("id"), "op": e.get("op"), "target": e.get("target"), "why": str(m).strip("'\"") if isinstance(m, KeyError) else str(m)})
    for i, f in sorted((hold or {}).items()):  # a lot of the streets freeze needs a freeze here too (`edit` makes it; a plain build only says so)
        if i in ids and i not in frozen:
            P.notes.append({"kind": "streets_freeze_open", "lot": i, "streets_freeze": f, "why": "the streets freeze %s holds this lot but its building is not frozen: run `edit <input> replay`" % f})
    P.frozen = {i: v for i, v in frozen.items() if i not in thawed}
    return P


# --- replay -----------------------------------------------------------------------------------------------------------------------------

def finish(c, P, doc, base=None):
    """The replacements, the missed edits and the keys `edits` and `edit_report` of a file made with plan P (changes c)."""
    base = Path(base or ".")
    bs = {b["id"]: b for b in c["buildings"]}
    for i, (_, snap) in P.frozen.items():  # the sets and replacements that a stored building holds count as used
        b = bs["b:" + i]
        b["frozen"] = P.frozen[i][0]
        for eid in b.get("edited", []):
            P.hits.setdefault(eid, set()).add(b["id"])
    bad = {}
    want_sha = {e["id"]: e.get("sha") for e in doc["edits"] if isinstance(e.get("id"), str)}
    for eid, pat, file in P.replaces:
        path = Path(file) if Path(file).is_absolute() else base / file
        try:
            now = replace.file_sha(path)
        except OSError as x:
            bad.setdefault(eid, set()).add("the file cannot be read: %s" % x)
            continue
        if want_sha.get(eid) and want_sha[eid] != now:
            bad.setdefault(eid, set()).add("the file %s is not the file that this edit was made with (its content changed); make the replace again" % path)
            continue
        for b in c["buildings"]:
            if not b["footprint"] or not fnmatchcase(b["id"], pat.split("/")[0]):
                continue
            by = {e["id"]: e for e in b["elements"]}
            K = facade.kit(data.styled(b["style"], b.get("override"))["facade"]["kit"])["modules"] if "facade" in b.get("levels", []) else {}
            for e in b["elements"]:
                if fnmatchcase(e["id"], pat):
                    try:
                        e["replace"] = {"file": str(path).replace("\\", "/"), "matrix": build.clean(replace.matrix(e, by, K, path))}
                        P.hit(eid, b["id"], e["id"])
                        b["edited"] = sorted(set(b.get("edited", [])) | {eid})
                    except (OSError, ValueError) as x:
                        bad.setdefault(eid, set()).add(str(x))
    for e in doc["edits"]:  # an edit of the interior layout keeps the signature of the walls and rooms that it first met (interior.apply_edits compares them on every replay)
        if e.get("id") in P.sig_out and "sig" not in e:
            e["sig"] = P.sig_out[e["id"]]
    notes = list(P.notes)
    for e in doc["edits"]:
        if e.get("op") in ("set", "swap_module", "replace", "construct", "interior", "set_era", "delete_wall", "move_wall", "merge_flats") and isinstance(e.get("id"), str) and e["id"] not in P.superseded and not P.hits.get(e["id"]) and not any(n["edit"] == e["id"] for n in notes):
            why = sorted(w for (eid, w) in P.rejected if eid == e["id"]) + sorted(bad.get(e["id"], ()))
            if "target" not in e:  # construct with a shape
                notes.append({"kind": "edit_missed", "edit": e["id"], "op": e["op"], "shape": e["shape"], "why": "; ".join(why) or "no lot touches the shape"})
                continue
            mine = [b for b in c["buildings"] if fnmatchcase(b["id"], e["target"].split("/")[0])]  # the ids to compare with: only those of the buildings that the pattern names
            gone = not mine
            if not why and not gone and (e["op"] in ("delete_wall", "move_wall", "merge_flats") or e.get("field") == "room_type") and not any("interior" in b.get("levels", []) for b in mine):
                why = ["the building has no interior level: build with --interior, or use the op interior or set_era first"]
            near = difflib.get_close_matches(e["target"], [b["id"] for b in c["buildings"]] if gone else [x["id"] for b in mine[:20] for x in b["elements"]], 3) if not why else []
            notes.append({"kind": "edit_missed", "edit": e["id"], "op": e["op"], "target": e["target"], "why": "; ".join(why) or "no %s matches the pattern%s" % (
                "building" if gone else "element", "; the nearest ids: " + ", ".join(near) if near else "")})
    for (eid, why), bids in sorted(P.rejected.items()):
        if P.hits.get(eid):
            notes.append({"kind": "edit_rejected", "edit": eid, "buildings": sorted(bids), "why": why})
    for b in c["buildings"]:
        for r in b["report"]:
            if r["kind"] == "edit_no_effect":
                notes.append({**r, "building": b["id"]})
    if doc["edits"]:
        c["edits"] = {"ids": [e.get("id") for e in doc["edits"]], "digest": digest(doc)}
    if doc["edits"] or notes:
        c["edit_report"] = sorted(build.clean(notes), key=json.dumps)
    return c


def replay(lots, opts, doc, base=None, hold=None):
    """The city that the lots, the build options and the edit list give. opts: {mix, mode, seed, levels, mixes}."""
    P = make_plan(doc, lots, hold)
    c = build.city(lots, opts["mix"], opts["mode"], opts["seed"], opts["levels"], opts["mixes"], P if doc["edits"] or hold else None, opts.get("construct") or (),
                   opts.get("interior") or (), opts.get("era"))
    c = finish(c, P, doc, base) if doc["edits"] or P.notes else c
    if doc["edits"]:
        c["edits"]["state"] = state_key(lots, opts, doc, base, hold)
    return c


def _key(b, r):
    return json.dumps([b, {k: v for k, v in r.items() if k not in ("msg", "why", "index")}], sort_keys=True)


def diff(before, after):
    """(changed building ids, gone, new, element ids added, removed, changed) between two cities."""
    bb, ab = {b["id"]: b for b in before["buildings"]}, {b["id"]: b for b in after["buildings"]}
    ch = sorted(i for i in ab if i in bb and ab[i] != bb[i])
    add, rem, mod = [], [], []
    for i in ch:
        x, y = {e["id"]: e for e in bb[i]["elements"]}, {e["id"]: e for e in ab[i]["elements"]}
        add, rem, mod = add + sorted(y.keys() - x.keys()), rem + sorted(x.keys() - y.keys()), mod + sorted(k for k in x.keys() & y.keys() if x[k] != y[k])
    return ch, sorted(bb.keys() - ab.keys()), sorted(ab.keys() - bb.keys()), add, rem, mod


def entries(c):
    """Every report entry of a city as a Counter of (building or "", entry): the buildings' reports and the edit_report."""
    return Counter([_key(b["id"], r) for b in c["buildings"] for r in b["report"]] + [_key("", r) for r in c.get("edit_report", [])])


def changes(before, after, errs=None):
    """(lines to print, bad). before may be None (nothing to compare). bad is True when the edit made a new check error or a new entry of a BAD kind (a missed edit, an edit
    with no effect, a lost footprint, a broken freeze, a lot_error). Other new entries get a line, no WARNING. errs: the check errors of `after`, if the caller has them
    (the check of a district takes seconds; `before` is only checked when `after` has errors)."""
    if before is None:
        return [], False
    ch, gone, new, add, rem, mod = diff(before, after)
    kb, ka = entries(before), entries(after)
    fresh = ka - kb
    errs = checker.errors(json.loads(json.dumps(after))) if errs is None else errs
    if errs:
        old = set(checker.errors(json.loads(json.dumps(before))))
        errs = [e for e in errs if e not in old]
    fmt = lambda c: ", ".join("%s x%d" % (k, n) for k, n in sorted(c.items())) or "none"
    few = lambda xs: ", ".join(xs[:6]) + (", ... (%d more)" % (len(xs) - 6) if len(xs) > 6 else "")
    lines = ["changes: %d of %d buildings changed (%s); elements +%d -%d ~%d; new: %s; gone: %s" % (
        len(ch), len(after["buildings"]), few(ch), len(add), len(rem), len(mod), fmt(Counter(json.loads(k)[1]["kind"] for k in fresh.elements())),
        fmt(Counter(json.loads(k)[1]["kind"] for k in (kb - ka).elements())))] + ["  %s elements %s: %s" % (w, n, few(xs)) for w, n, xs in (("+", "added", add), ("-", "removed", rem), ("~", "changed", mod)) if xs]
    if gone or new:
        lines.append("buildings gone: %s; new: %s" % (", ".join(gone) or "none", ", ".join(new) or "none"))
    bad = []
    for k in sorted(fresh):
        b, r = json.loads(k)
        if r["kind"] in BAD:
            bad.append(r["kind"])
            lines.append("WARNING %s %s %s" % (r["kind"], b or r.get("edit", ""), r.get("why") or r.get("msg", "")))
    lines += ["WARNING error: " + e for e in errs]
    return lines, bool(errs or bad)


def freeze_make(city, lots, eid, shape, ids, exact):
    """The fields of a freeze entry for the lots that the shape (or the ids) picks from the city: their ids, their buildings, their lots and their pins. ValueError says why
    nothing can be frozen: no lot picked, or a building that is broken (lot_error, lot_invalid)."""
    by = {l["id"]: l for l in lots}
    picked = set()
    if shape:
        ring = [tuple(map(float, p)) for p in shape]
        picked |= {i for i, l in by.items() if (contains(ring, l["polygon"]) if exact else overlap(l["polygon"], ring))}
    for x in ids or []:
        picked |= {i for i, l in by.items() if i == lot_of(x) or l.get("block") == x}
    if not picked:
        raise ValueError("no lot in the shape or the ids; the lot ids are %s" % ", ".join(sorted(by)[:6]))
    bs = {b["lot"]: b for b in city["buildings"]}
    broken = sorted(i for i in picked if any(r["kind"] in ("lot_error", "lot_invalid", "fp_invalid") for r in bs[i]["report"]))
    if broken:
        raise ValueError("the building of lot %s is broken (%s): fix it first" % (broken[0], ", ".join(r["kind"] for r in bs[broken[0]]["report"] if r["kind"] in ("lot_error", "lot_invalid", "fp_invalid"))))
    need, todo = set(), sorted(picked)  # a party wall belongs to the neighbour with the smaller lot id: if that one changes, the frozen building loses a wall
    while todo:
        owners = {r["owner"][2:] for r in bs[todo.pop()]["report"] if r["kind"] == "party_shared"} - picked - need
        need |= owners
        todo += sorted(owners)
    if need:
        raise ValueError("the frozen building would lose a party wall if its neighbour changed: also freeze the lots %s (they own its party walls, and in turn theirs)" % ", ".join(sorted(need)))
    snap = {i: {k: v for k, v in bs[i].items() if k != "frozen"} for i in sorted(picked)}
    return {"lots": sorted(picked), "snapshot": snap, "lot_snapshot": {i: {"polygon": by[i]["polygon"], "roles": by[i]["roles"]} for i in sorted(picked)},
            "pins": {i: pin_of(snap[i]) for i in sorted(picked)}}


def freeze_problem(lots, opts, doc, base, hold, city):
    """Why the freeze entry that ends the list would not hold, or None. city is the replay of doc. The replay with the next seed must keep every frozen building as stored and
    must not make a check error for a frozen building that the replay with this seed does not have (a neighbour that grew into it)."""
    e = doc["edits"][-1]
    other = replay(lots, {**opts, "seed": opts["seed"] + 1}, doc, base, hold)
    bs, os = {b["lot"]: b for b in other["buildings"]}, {b["lot"]: b for b in city["buildings"]}
    for i in e["lots"]:
        if bs[i] != os[i]:
            return "the frozen building of lot %s is not the same after a change of the seed" % i
    old = set(checker.errors(json.loads(json.dumps(city))))
    for m in checker.errors(json.loads(json.dumps(other))):
        if m not in old and m.startswith(tuple("b:%s: " % i for i in e["lots"])):
            return "after a change of the seed a neighbour that is not frozen breaks the frozen building: %s; freeze its neighbours too" % m
    return None


def nearest(city, p, n=5, y=None):
    """([(distance, building id, text)], [(distance, element id, kind)]) nearest to the point p = (x, z) in the plan. A building's distance is 0 inside its lot."""
    lots = {l["id"]: l for l in city["lots"]}
    bl = []
    for b in city["buildings"]:
        poly = [tuple(q) for q in lots[b["lot"]]["polygon"]]
        d = 0.0 if inside(poly, p) else min(point_seg(p, *e) for e in edges(poly))
        bl.append((d, b["id"], "style %s, mode %s, %s storeys, lot %s%s" % (b["style"], b["mode"], "/".join(str(e["storeys"]) for e in b["elements"] if e["kind"] == "volume") or "no", b["lot"], ", frozen" if b.get("frozen") else "")))
    els = []
    for b in city["buildings"]:
        by = {e["id"]: e for e in b["elements"]}
        for e in b["elements"]:
            k = e["kind"]
            if k == "facade" and e["part"] == "band" or k not in ("opening", "facade", "wall", "storey", "slab"):
                continue
            w = by[e["parent"] if k == "opening" else e["wall"]] if k in ("opening", "facade") else None
            if w:
                (ax, az), (bx, bz) = w["line"]
                L = ((bx - ax) ** 2 + (bz - az) ** 2) ** 0.5
                u = (e["u0"] + e["u1"]) / 2 if k == "opening" else e["u"]
                q, z0, z1 = (ax + (bx - ax) * u / L, az + (bz - az) * u / L), e["z0"], e["z0"] + e["height"]
                d = ((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2) ** 0.5
            else:
                poly = [tuple(q) for q in e["polygon"]]
                z0, z1 = e["z0"], e["z0"] + e.get("height", e.get("thickness", 0))
                d = 0.0 if inside(poly, p) else min(point_seg(p, *g) for g in edges(poly))
            els.append((round(d + (0 if y is None else max(z0 - y, y - z1, 0)), 6), ("opening", "facade", "wall", "storey", "slab").index(k), e["id"], k + (" " + e["part"] if k == "facade" else "")))
    return sorted(bl)[:n], [(d, i, t) for d, _, i, t in sorted(els)[:n]]  # at equal distance (a point inside a storey) the windows and pieces come before the storey and the slab
