"""The edit list (plan 0.6): the commands that change a network, and the replay that builds the network from the input and the list.

The list is one JSON file next to the input, <input>.edits.json: {"version": 1, "lots": preset or null, "edits": [entry, ...]}. It is a file of its
own, not a part of the input, so the agent appends and removes edits without touching what Hannes drew, and a git diff shows what changed.
An entry: {"id": "e3", "op": ..., "target": an id, ...arguments, "note": "why"}. The id comes from a counter, so an entry that is taken out
does not renumber the others. An id that an edit makes is <edit id>:<name> (e3:split for a node, e3:main for a street part).

Replay order is list order: generate (G1, G2 or G3 from the input; freeze entries and show_stubs/hide_stubs act here), apply the other edits
in order, solve the junctions, fill the blocks with lots. An edit whose target is missing is reported (edit_missed, with its index and why) and
stays in the list. A command works on a frozen element too and reports in_frozen_area.

Arguments by op (see OPS): move_junction to; reroute_street through; merge_junctions with (and at); split_street at or dist; delete_street;
set_template template; set_class class; lock; unlock; show_stubs; hide_stubs; add_street points, template (and class); freeze_area shape or ids
(and exact); unfreeze_area.
"""
import collections
import copy
import json
import math
import re
from pathlib import Path

from . import area, blocks, build, freeze, network, single, templates
from .geom import dist, inside, length, nearest, point_at, seg_isect

OPS = {"move_junction": (("to",), ()), "reroute_street": (("through",), ()), "merge_junctions": (("with",), ("at",)), "split_street": ((), ("at", "dist")),
       "delete_street": ((), ()), "set_template": (("template",), ()), "set_class": (("class",), ()), "lock": ((), ()), "unlock": ((), ()),
       "show_stubs": ((), ("every", "length")), "hide_stubs": ((), ()), "add_street": (("points", "template"), ("class",)),
       "freeze_area": ((), ("shape", "ids", "exact")), "unfreeze_area": ((), ())}  # op: (required arguments, optional arguments)
TARGET = {"move_junction": "node id", "merge_junctions": "node id (the one that stays)", "add_street": "the NEW street name (its id becomes <edit>:<name>)",
          "lock": "street or node id", "unlock": "street or node id", "show_stubs": "name of the street of mode G3", "hide_stubs": "name of the street of mode G3",
          "freeze_area": None, "unfreeze_area": "id of the freeze to take out (e3)"}  # what the target slot of an op takes; the others take a street id
HELP = {"move_junction": "move a junction; the ends of its streets move with it", "reroute_street": "give a street a new centre line through the points; its ends stay",
        "merge_junctions": "join junctions (at most 2 x the larger junction trim apart) at their mean point or --at, and drop the streets between them",
        "split_street": "cut a street in a new node at --at or --dist metres from its start", "delete_street": "remove a street and the nodes that nothing uses",
        "set_template": "give a street another template (a name or a JSON object)", "set_class": "give a street another class", "lock": "lock a street or a node",
        "unlock": "unlock a street or a node", "show_stubs": "show the side street stubs of a G3 street", "hide_stubs": "hide them again",
        "add_street": "add a locked street along --points; its ends join a node or a street within the snap distance", "freeze_area": "keep the blocks in --shape (or the --ids) as they are",
        "unfreeze_area": "take a freeze out again"}


VALUE = {"to": "X Z", "at": "X Z", "through": "X Z [X Z ...]", "with": "ID [ID ...]", "dist": "D", "template": "NAME|JSON", "class": "NAME", "points": "X Z X Z [...]",
         "shape": "X Z X Z X Z [...]", "ids": "ID [ID ...]", "every": "D", "length": "D"}


def ops_help():
    """One line per op: its name, the target, its arguments and what it does. For `edit -h` and for an unknown op."""
    out = []
    for op, (need, may) in OPS.items():
        t = TARGET.get(op, "street id")
        arg = lambda k: ("--" + k + " " + VALUE.get(k, "")).strip()
        args = " ".join(["<%s>" % t] * (t is not None) + [arg(k) for k in need] + ["[%s]" % arg(k) for k in may])
        out.append("  %s %s\n      %s" % (op, args, HELP[op]))
    return "\n".join(out)


GENERATION = ("freeze_area", "unfreeze_area", "show_stubs", "hide_stubs")  # these act before the network exists


class Missed(Exception):
    """The edit has no target, or cannot be done; the text says why."""


def doc_path(input_path):
    p = Path(input_path)
    return p.with_name(p.stem + ".edits.json")


def load_doc(path):
    p = Path(path)
    return json.loads(p.read_text()) if p.is_file() else {"version": 1, "lots": None, "edits": []}


def save_doc(doc, path):
    Path(path).write_text(json.dumps(doc, indent=1) + "\n")


def next_id(doc):
    return "e%d" % (1 + max([int(e["id"][1:]) for e in doc["edits"] if str(e.get("id", "")).startswith("e") and e["id"][1:].isdigit()] or [0]))


def check(e):
    """Raise ValueError with a readable text if the entry is not a well-formed edit."""
    if not isinstance(e, dict) or e.get("op") not in OPS or not isinstance(e.get("id"), str):
        raise ValueError("an edit needs an id and an op, one of: " + ", ".join(OPS))
    need, may = OPS[e["op"]]
    if e["op"] != "freeze_area" and not isinstance(e.get("target"), str):
        raise ValueError("%s needs a target id" % e["op"])
    miss = [k for k in need if k not in e]
    if miss:
        raise ValueError("%s needs: %s" % (e["op"], ", ".join(miss)))
    if e["op"] == "split_street" and not ("at" in e or "dist" in e):
        raise ValueError("split_street needs at or dist")
    if e["op"] == "freeze_area" and not (e.get("shape") or e.get("ids")):
        raise ValueError("freeze_area needs a shape or ids")
    if e["op"] == "freeze_area" and e.get("shape") and len(e["shape"]) < 3:
        raise ValueError("a shape needs at least 3 points (it is a closed outline); it has %d" % len(e["shape"]))


# --- the commands: each takes the network and the entry and returns the set of ids it touched ---------------------------------------

def _gone(net, i, kind):
    other = [k for k, xs in (("street", net["streets"]), ("node", net["nodes"]), ("lot", net.get("lots", []))) if k != kind and any(x["id"] == i for x in xs)]
    _missed("no %s with the id %s%s%s" % (kind, i, "; this id is the id of a %s" % other[0] if other else "",
                                          "; a generated id (g:...) is gone when the seed or an option changed the streets: freeze the part to keep it" if i.startswith("g:") and not other else ""))


def _node(net, i):
    return next((n for n in net["nodes"] if n["id"] == i), None) or _gone(net, i, "node")


def _street(net, i):
    return next((s for s in net["streets"] if s["id"] == i), None) or _gone(net, i, "street")


def nearest_ids(net, kind, p, n=5):
    """The n elements of the kind (street, node or lot) nearest to the point p: [(distance, id, description)]."""
    deg = collections.Counter(k for s in net["streets"] for k in (s["node_a"], s["node_b"]))
    if kind == "street":
        got = [(nearest(s["points"], p)[0], s["id"], "template %s, class %s, %.0f m long%s" % ((s["template"] if isinstance(s["template"], str) else "inline"), s["class"], length(s["points"]), ", locked" if s["locked"] else "")) for s in net["streets"]]
    elif kind == "node":
        got = [(dist(p, (x["x"], x["z"])), x["id"], "%d streets%s" % (deg[x["id"]], ", locked" if x["locked"] else "")) for x in net["nodes"]]
    else:
        got = [(0.0 if inside([tuple(q) for q in x["polygon"]], p) else min(nearest(list(x["polygon"]) + [x["polygon"][0]], p)[0], 1e18), x["id"], "preset %s, street %s, %.0f m front" % (x["preset"], x["street"], x["frontage"])) for x in net.get("lots", [])]
    return sorted(got)[:n]


def _missed(why):
    raise Missed(why)


def _pt(p):
    return (float(p[0]), float(p[1]))


def _dedupe(pts):
    out = [pts[0]]
    for p in pts[1:]:
        if dist(p, out[-1]) > 1e-9:
            out.append(p)
    return out


def _ends(net, i):
    """The streets that end at node i, with the end: [(street, point index)]."""
    return [(s, k) for s in net["streets"] for n, k in ((s["node_a"], 0), (s["node_b"], -1)) if n == i]


def _drop_unused(net):
    used = {s[k] for s in net["streets"] for k in ("node_a", "node_b")}
    net["nodes"] = [n for n in net["nodes"] if n["id"] in used]


def _new_id(net, k, base):
    """The id of the new part when `base` is cut: <edit>:<base>, or <base>+<n> if base is an id of this edit already."""
    ids = {s["id"] for s in net["streets"]}
    root = base.split("+")[0] if base.startswith(k + ":") else k + ":" + base
    out, n = root, 0
    while out in ids:
        n += 1
        out = "%s+%d" % (root, n)
    return out


def _split_at(net, k, s, pos, nid):
    """Cut street s at pos in the node nid (made if there is none). s keeps its id and its node a part; the rest is a new street. Returns the new id."""
    pts = [tuple(p) for p in s["points"]]
    _, j, _, q = nearest(pts, pos)
    q = tuple(pos) if nid in {n["id"] for n in net["nodes"]} else q
    a, b = _dedupe(pts[:j + 1] + [q]), _dedupe([q] + pts[j + 1:])
    if len(a) < 2 or len(b) < 2:
        _missed("the cut is at the end of street %s" % s["id"])
    if nid not in {n["id"] for n in net["nodes"]}:
        net["nodes"].append({"id": nid, "x": q[0], "z": q[1], "level": 0, "locked": s["locked"]})
    new = copy.deepcopy(s)
    new.update(id=_new_id(net, k, s["id"]), node_a=nid, points=[list(p) for p in b], provenance=dict(s["provenance"], edit=k))
    s.update(node_b=nid, points=[list(p) for p in a])
    net["streets"].append(new)
    return new["id"]


def _crossing(sa, sb, nodes):
    """The first point where two streets meet other than in a node that both end in, or None."""
    shared = {sa["node_a"], sa["node_b"]} & {sb["node_a"], sb["node_b"]}
    for p, q in zip(sa["points"], sa["points"][1:]):
        for r, u in zip(sb["points"], sb["points"][1:]):
            h = seg_isect(p, q, r, u)
            if h and not any(dist(h[2], nodes[n]) < 1e-6 for n in shared):
                return h[2]


def _planarize(net, k, sids):
    """Split the streets of sids (and the streets that they cross) where they cross or touch another street without a shared node. A crossing
    makes the node <edit>:x:<street>|<street>|<n>; a street end that lies on another street cuts that street in the end's node."""
    sids = set(sids)
    seen = set(sids)  # every street that the splits touched: the ones asked for, those that they cross, and the parts
    def cut(s, pos, nid):
        new = _split_at(net, k, s, pos, nid)
        sids.add(new)
        seen.update((s["id"], new))
    for _ in range(10000):
        nodes = {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}
        by = {s["id"]: s for s in net["streets"]}
        hit = next(((a, b, pos) for a in sorted(sids & set(by)) for b in sorted(by) if b != a and (pos := _crossing(by[a], by[b], nodes))), None)
        if not hit:
            return seen
        a, b, pos = hit
        sa, sb = by[a], by[b]
        end = next((n for n in (sa["node_a"], sa["node_b"], sb["node_a"], sb["node_b"]) if dist(pos, nodes[n]) < 1e-6), None)
        if end:  # a street end on another street
            for s in (sa, sb):
                if end not in (s["node_a"], s["node_b"]):
                    cut(s, nodes[end], end)
            continue
        nid, n = None, 0
        while nid is None or nid in nodes:
            nid, n = "%s:x:%s|%s|%d" % (k, *sorted((a, b)), n), n + 1
        cut(sa, pos, nid)
        cut(sb, pos, nid)
    raise RuntimeError("planarize does not end")


def move_junction(net, e, k):
    n, to = _node(net, e["target"]), _pt(e["to"])
    ends = _ends(net, n["id"])
    for s, i in ends:  # the street must keep a length
        rest = s["points"][1:] if i == 0 else s["points"][:-1]
        if all(dist(p, to) < 1e-6 for p in rest):
            _missed("street %s would have no length" % s["id"])
    n["x"], n["z"] = to
    for s, i in ends:
        s["points"][i] = list(to)
        s["points"] = [list(p) for p in _dedupe([tuple(p) for p in s["points"]])]
    return {n["id"]} | _planarize(net, k, {s["id"] for s, _ in ends})


def reroute_street(net, e, k):
    s = _street(net, e["target"])
    pts = [tuple(s["points"][0])] + [_pt(p) for p in e["through"]] + [tuple(s["points"][-1])]
    pts = _dedupe(pts)
    if len(pts) < 2 or (s["node_a"] != s["node_b"] and dist(pts[0], pts[-1]) < 1e-6):
        _missed("the new line has no length")
    box = lambda P: (min(p[0] for p in P), min(p[1] for p in P), max(p[0] for p in P), max(p[1] for p in P))
    near = lambda a, b: not (a[0] > b[2] + 1 or b[0] > a[2] + 1 or a[1] > b[3] + 1 or b[1] > a[3] + 1)
    new = {"points": pts}
    folds = sum(network.stacked({"points": [a, b]}, {"points": [c, d]}) for i, (a, b) in enumerate(zip(pts, pts[1:])) for c, d in list(zip(pts, pts[1:]))[i + 1:])
    over = [(t["id"], network.stacked(new, t)) for t in net["streets"] if t is not s and near(box(pts), box([tuple(p) for p in t["points"]]))]
    over = [(i, r) for i, r in over if r > network.STACK_RUN]
    if folds > network.STACK_RUN or over:  # M-3: a through point past the end of the street (for example after a split) sends the line back over itself or over its neighbour
        _missed("the new line folds back over %s for %.1f m: a through point lies past the end of the street (its ends stay)" % (
            "itself" if folds > network.STACK_RUN else "street %s" % over[0][0], folds if folds > network.STACK_RUN else over[0][1]))
    s["points"] = [list(p) for p in pts]
    return _planarize(net, k, {s["id"]})


def _trim(net, ids):
    """The larger trim of the junctions ids as the junction function gives it for the network now (earlier edits are not solved yet)."""
    t = copy.deepcopy(net)
    build.solve_nodes(t, set(ids))
    return max([s["trim_" + k] for s in t["streets"] for k, n in (("a", s["node_a"]), ("b", s["node_b"])) if n in ids] or [0.0])


def merge_junctions(net, e, k):
    ids = [e["target"]] + [i for i in e["with"] if i != e["target"]]
    nodes = [_node(net, i) for i in ids]
    if len(nodes) < 2:
        _missed("merge_junctions needs a second node")
    for n in nodes[1:]:  # a merge of far junctions deletes the streets between them and breaks the blocks (audit N5 S6)
        d, t = dist((n["x"], n["z"]), (nodes[0]["x"], nodes[0]["z"])), _trim(net, [nodes[0]["id"], n["id"]])
        if d > 2 * t:
            _missed("the junctions %s and %s are %.2f m apart; the limit is 2 x the larger junction trim (%.2f m) = %.2f m" % (nodes[0]["id"], n["id"], d, t, 2 * t))
    at = _pt(e["at"]) if e.get("at") else (sum(n["x"] for n in nodes) / len(nodes), sum(n["z"] for n in nodes) / len(nodes))
    group = set(ids)
    gone = {s["id"] for s in net["streets"] if s["node_a"] in group and s["node_b"] in group}
    plan = {}
    for s in net["streets"]:  # the new line of each street that stays; it must keep a length
        if s["id"] not in gone and (s["node_a"] in group or s["node_b"] in group):
            pts = [tuple(p) for p in s["points"]]
            pts[0 if s["node_a"] in group else -1] = at
            if s["node_b"] in group and s["node_a"] in group:
                pts[0] = pts[-1] = at
            plan[s["id"]] = _dedupe(pts)
            if len(plan[s["id"]]) < 2:
                _missed("street %s would have no length" % s["id"])
    net["streets"] = [s for s in net["streets"] if s["id"] not in gone]
    for s in net["streets"]:
        if s["id"] in plan:
            s["points"] = [list(p) for p in plan[s["id"]]]
            s["node_a"], s["node_b"] = (ids[0] if x in group else x for x in (s["node_a"], s["node_b"]))
    nodes[0].update(x=at[0], z=at[1], locked=any(n["locked"] for n in nodes))
    net["nodes"] = [n for n in net["nodes"] if n["id"] == ids[0] or n["id"] not in group]
    build.rename_pieces(net)
    return group | gone | _planarize(net, k, set(plan))


def split_street(net, e, k):
    s = _street(net, e["target"])
    pts = [tuple(p) for p in s["points"]]
    pos = point_at(pts, float(e["dist"])) if "dist" in e else _pt(e["at"])
    if "dist" in e and not 0 < float(e["dist"]) < length(pts):
        _missed("dist must lie between 0 and the street length %.3f" % length(pts))
    d, _, _, q = nearest(pts, pos)
    if dist(q, pts[0]) < 1e-6 or dist(q, pts[-1]) < 1e-6:
        _missed("the cut is at an end of the street")
    nid = k + ":split"
    new = _split_at(net, k, s, q, nid)
    return {s["id"], new, nid}


def delete_street(net, e, k):
    s = _street(net, e["target"])
    net["streets"].remove(s)
    _drop_unused(net)
    return {s["id"], s["node_a"], s["node_b"]}


def set_template(net, e, k):
    s = _street(net, e["target"])
    if templates.errors(e["template"]):
        _missed("bad template: " + "; ".join(templates.errors(e["template"])))
    s["template"] = copy.deepcopy(e["template"])
    return {s["id"]}


def set_class(net, e, k):
    s = _street(net, e["target"])
    s["class"] = str(e["class"])
    return {s["id"]}


def _lock(flag):
    def f(net, e, k):
        x = next((x for x in net["streets"] + net["nodes"] if x["id"] == e["target"]), None) or _missed("no street or node with the id %s" % e["target"])
        x["locked"] = flag
        return {x["id"]}
    return f


def add_street(net, e, k):
    """A new drawn street (locked): its ends join a node or a street within the snap distance, and it is cut where it crosses a street."""
    pts = _dedupe([_pt(p) for p in e["points"]])
    if len(pts) < 2 or templates.errors(e["template"]):
        _missed("add_street needs two distinct points and a good template")
    snap = net["options"].get("snap", build.DEFAULTS["snap"])
    sid = k + ":" + e["target"]
    if any(s["id"] == sid for s in net["streets"]):
        _missed("the id %s exists" % sid)
    ends, touched = [], {sid}
    for i, idx in enumerate((0, -1)):
        p = pts[idx]
        d, nid = min(((dist(p, (n["x"], n["z"])), n["id"]) for n in net["nodes"]), default=(1e18, None))
        if d <= snap:
            p = (_node(net, nid)["x"], _node(net, nid)["z"])
        else:
            near = min(((nearest(s["points"], p), s) for s in net["streets"]), key=lambda x: (x[0][0], x[1]["id"]), default=None)
            nid = "%s:end:%d" % (k, i)
            if near and near[0][0] <= snap:
                p = near[0][3]
                touched |= {_split_at(net, k, near[1], p, nid), near[1]["id"]}
            else:
                net["nodes"].append({"id": nid, "x": p[0], "z": p[1], "level": 0, "locked": True})
        ends.append(nid)
        pts[idx] = p
    if ends[0] == ends[1] or len(_dedupe(pts)) < 2:
        _missed("both ends of the new street join the same node")
    for n in net["nodes"]:
        n["locked"] = n["locked"] or n["id"] in ends
    net["streets"].append({"id": sid, "node_a": ends[0], "node_b": ends[1], "points": [list(p) for p in _dedupe(pts)], "template": copy.deepcopy(e["template"]),
                           "class": e.get("class") or (e["template"] if isinstance(e["template"], str) else "local"), "locked": True,
                           "provenance": {"mode": "edit", "edit": k, "source": e["target"]}})
    return touched | _planarize(net, k, {sid}) | set(ends)


COMMANDS = {"move_junction": move_junction, "reroute_street": reroute_street, "merge_junctions": merge_junctions, "split_street": split_street,
            "delete_street": delete_street, "set_template": set_template, "set_class": set_class, "lock": _lock(True), "unlock": _lock(False), "add_street": add_street}


# --- replay --------------------------------------------------------------------------------------------------------------------------

def mode_of(spec):
    return "area" if isinstance(spec, dict) and ("outline" in spec or "zones" in spec) else "street" if isinstance(spec, dict) and "points" in spec else "drawn"


def _where(net):
    return {**{s["id"]: point_at([tuple(p) for p in s["points"]], length(s["points"]) / 2) for s in net["streets"]}, **{n["id"]: (n["x"], n["z"]) for n in net["nodes"]}}


def _near(net, e):
    """For a missed edit that names a point: the 3 nearest ids of the kind that the op takes."""
    p = next((_pt(x) for x in (e.get("to"), e.get("at"), (e.get("through") or [None])[0]) if x), None)
    kind = "node" if e["op"] in ("move_junction", "merge_junctions") else "street" if e["op"] in ("reroute_street", "split_street") else None
    return "" if not (p and kind) else "; the nearest %ss to (%.1f, %.1f): %s" % (kind, *p, ", ".join("%s (%.1f m)" % (i, d) for d, i, _ in nearest_ids(net, kind, p, 3)))


MAPPED = ("delete_street", "set_template", "set_class", "lock", "unlock")  # ops that can be made on the part of a cut street that lies outside a freeze


def _src(i):
    """The line that a generated street comes from: the part of the id before @, without the .<j> and ~<j> of a cut line."""
    return re.sub(r"(\.\d+|~\d+)+$", "", i.split("@")[0])


def _cut(net, e, fz, notes, index):
    """The target street of e is gone. If an active freeze cut it (it holds a stub of the street, or the street's end node), the part inside follows the freeze (its
    state is in the snapshot) and the edit is made on the part outside: the generated streets of the same line that join the connection point or the frozen node.
    Returns the ids touched, or None if no freeze cut the street. Raises Missed (with the freeze in the reason) for an op that cannot be mapped (audit N5 M4)."""
    t = e["target"]
    if any(x["id"] == t for x in net["streets"] + net["nodes"]) or not fz:
        return None
    stubs = [i for i in fz.streets if i.startswith(fz.fid[i] + ":" + t + ":") and ":" not in i[len(fz.fid[i]) + len(t) + 2:]]
    rest = t.split("@", 1)[1] if "@" in t else ""
    ends = {x for c in re.finditer(r"\.\.", rest) for x in (rest[:c.start()], rest[c.end():])} & set(fz.nodes)
    if not stubs and not ends:
        return None
    fid = fz.fid[stubs[0]] if stubs else fz.fid[sorted(ends)[0]]
    joined = {k for i in stubs for k in (fz.streets[i]["node_a"], fz.streets[i]["node_b"]) if k in fz.open} | ends
    outside = [s for s in net["streets"] if not s.get("frozen") and _src(s["provenance"].get("source", s["id"])) == _src(t) and {s["node_a"], s["node_b"]} & joined]
    if e["op"] not in MAPPED:
        raise Missed("the freeze %s cut this street (frozen parts: %s): the part inside keeps its state and %s cannot be mapped to the part outside; make the edit again on the outside part (find --at X Z gives its id)"
                     % (fid, ", ".join(stubs) or "none, it holds the node " + ", ".join(sorted(ends)), e["op"]))
    touched = set()
    for s in sorted(outside, key=lambda s: s["id"]):
        touched |= COMMANDS[e["op"]](net, dict(e, target=s["id"]), e["id"])
    notes.append({"kind": "edit_mapped", "index": index, "edit": e["id"], "op": e["op"], "target": t, "freeze": fid, "parts": sorted(s["id"] for s in outside),
                  "msg": "the freeze cut this street: the part inside follows the freeze, the edit was made on the part outside" + ("" if outside else " (no street outside joins it)")})
    return touched


def _run(net, edits, skip, absorbed, fz, notes, log):
    """Apply the commands in order. Returns the ids they touched."""
    dirty = {}  # id -> index of the last edit that touched it
    for i, e in enumerate(edits):
        if i in skip:
            continue
        if e["id"] in absorbed:
            notes.append({"kind": "edit_absorbed", "index": i, "edit": e["id"], "op": e["op"], "target": e.get("target"), "freeze": absorbed[e["id"]],
                          "msg": "the freeze after this edit holds its result"})
            continue
        before = _where(net)
        try:
            t = COMMANDS[e["op"]](net, e, e["id"])
        except Missed as m:
            why = str(m)
            try:
                t = _cut(net, e, fz, notes, i) if why.startswith("no street") else None
            except Missed as cut:
                t, why = None, str(cut)
            if t is None:
                notes.append({"kind": "edit_missed", "index": i, "edit": e["id"], "op": e["op"], "target": e.get("target"), "why": why + _near(net, e)})
                continue
        after = _where(net)
        log.append((e["id"], sorted(t), [x for i2 in sorted(t) for x in (before.get(i2), after.get(i2)) if x]))
        hit = sorted(({e["target"]} | t) & set(fz.fid)) if fz else []
        if hit:
            notes.append({"kind": "in_frozen_area", "index": i, "edit": e["id"], "op": e["op"], "target": e["target"], "freeze": fz.fid[hit[0]], "ids": hit,
                          "msg": "the command changed an element of a frozen area"})
        dirty.update({x: i for x in t})
    return dirty


def _key(r):
    return json.dumps({k: v for k, v in r.items() if k not in ("at", "msg", "why", "index")}, sort_keys=True)


def changes(before, after):
    """What a build changed against the build before it: (lines to print, bad). before may be None (nothing to compare). bad is True when the
    edit made a new error, a new invalid junction, a new missed edit or a broken freeze (freeze_split, freeze_block_missing). A new block_skipped only gets a warning line."""
    if before is None:
        return [], False
    kinds = lambda net: (collections.Counter(_key(r) for r in net["report"]), collections.Counter(r["kind"] for r in net["report"]))
    (kb, cb), (ka, ca) = kinds(before), kinds(after)
    fmt = lambda c: ", ".join("%s x%d" % (k, n) for k, n in sorted(c.items()))
    lines = ["changes: lots %d -> %d; new: %s; gone: %s" % (len(before.get("lots", [])), len(after.get("lots", [])), fmt(ca - cb) or "none", fmt(cb - ca) or "none")]
    new = [r for r in after["report"] if ka[_key(r)] > kb[_key(r)]]
    old = set(network.errors(before))
    errs = [e for e in network.errors(after) if e not in old]
    for r in new:
        if r["kind"] in ("junction_invalid", "block_skipped", "edit_missed", "freeze_split", "freeze_block_missing"):
            lines.append("WARNING %s %s %s" % (r["kind"], r.get("node") or r.get("block") or r.get("street") or r.get("edit"), r.get("at") or r.get("why") or r.get("msg", "")))
    n = len(before.get("lots", []))  # a build without lots has nothing to lose (re-check 2 of N5: KeyError on a freeze)
    lost = max(ca["lot_dropped"] - cb["lot_dropped"], n - len(after.get("lots", [])), 0)
    if n and lost * 10 > n:  # more than 10 percent of the lots are gone (audit N5 finding 7)
        lines.append("WARNING lots_dropped %d of %d lots (%.0f %%) are dropped or gone; run undo if you did not want this" % (lost, n, 100.0 * lost / n))
    lines += ["WARNING error: " + e for e in errs]
    return lines, bool(errs or any(r["kind"] in ("junction_invalid", "edit_missed", "freeze_split", "freeze_block_missing") for r in new))


def freeze_problem(spec, doc, net):
    """Why the freeze entry that ends the list would not hold, or None. net is the replay of doc. A seed change (modes with a seed) is replayed too: the frozen streets, nodes
    and lots must be there with the same points, and generation must not have cut or touched a frozen street (that leaves a gap in the street)."""
    e = doc["edits"][-1]
    sn, nets = e["snapshot"], [("", net)]
    if mode_of(spec) == "area":
        other = copy.deepcopy(spec)
        for o in [other.setdefault("options", {})] + [z.setdefault("options", {}) for z in other.get("zones", [])]:
            o["seed"] = o.get("seed", area.DEFAULTS["seed"]) + 1
        nets.append((" after a change of the seed", rebuild(other, doc)))
    for when, n in nets:
        for r in n["report"]:
            if r["kind"] in ("freeze_split", "freeze_block_missing"):
                return "generation cut or touched the frozen %s %s%s (%s), so it would leave a gap or a missing block: %s" % ("street" if "street" in r else "block", r.get("street") or r["block"], when, r["kind"], r["msg"])
        bad = sorted({r["node"] for r in n["report"] if r["kind"] == "junction_invalid"} & (({x["id"] for x in sn["nodes"]}) - set(sn["open"])))
        if bad:  # the area was valid when it was frozen: the freeze made this junction invalid (a stub that is too short)
            return "the freeze makes the junction %s invalid%s" % (", ".join(bad), when)
        for key, ks in (("streets", ("points", "template", "node_a", "node_b", "class")), ("nodes", ("x", "z")), ("lots", ("polygon", "street", "block"))):
            got = {x["id"]: x for x in n.get(key, [])}
            for x in sn[key]:
                if x["id"] not in got or any(got[x["id"]][k] != x[k] for k in ks):
                    return "the frozen %s %s is not the same%s" % (key[:-1], x["id"], when)
    return None


def rebuild(spec, doc, log=None):
    """The network that the input and the edit list give. log (a list) receives (edit id, touched ids, touched points) for each edit that applied."""
    edits, mode, notes, log = doc["edits"], mode_of(spec), [], [] if log is None else log
    spec, skip = copy.deepcopy(spec), set()
    active = [] if mode == "street" else freeze.active(edits)
    fz = freeze.State(active)
    seen = {}
    for i, e in enumerate(edits):
        try:
            check(e)
            if e["op"] in ("freeze_area", "unfreeze_area") and mode == "street":
                raise Missed("a freeze needs blocks, so it works in the modes G1 and G2 only")
            if e["op"] == "freeze_area" and "snapshot" not in e:
                raise Missed("the freeze has no snapshot: make it with the edit command")
            if e["op"] == "unfreeze_area" and e["target"] not in seen:
                raise Missed("no active freeze with the id %s before this edit (it is not in the list before this edit, or an unfreeze took it out already)" % e["target"])
            if e["op"] == "unfreeze_area":
                seen.pop(e["target"])
            if e["op"] in ("show_stubs", "hide_stubs"):
                if mode != "street" or e["target"] != spec.get("name", "street"):
                    raise Missed("stubs belong to the street of mode G3 named %s" % spec.get("name", "street") if mode == "street" else "stubs exist in mode G3 only")
                spec.setdefault("options", {}).update({"side_streets": e["op"] == "show_stubs", **{{"every": "side_every", "length": "side_length"}[k]: e[k] for k in ("every", "length") if k in e}})
        except (ValueError, Missed) as m:
            notes.append({"kind": "edit_missed", "index": i, "edit": e.get("id"), "op": e.get("op"), "target": e.get("target"), "why": str(m)})
            skip.add(i)
            continue
        if e["op"] == "freeze_area":
            seen[e["id"]] = i
        if e["op"] in GENERATION:
            skip.add(i)
    absorbed = {a: e["id"] for e in active for a in e.get("absorbs", []) if seen.get(e["id"], -1) > next((i for i, x in enumerate(edits) if x["id"] == a), 1e9)}
    dirty = {}
    fz.at = {e["id"]: i for i, e in enumerate(edits) if e.get("op") == "freeze_area"}  # a command before a freeze entry is in its snapshot already

    def apply(net):
        dirty.update(_run(net, edits, skip, absorbed, fz, notes, log))
        if dirty:
            build.solve_network(net)
    if mode == "area":
        net = area.generate(spec, frozen=fz or None)
        apply(net)
    elif mode == "drawn":
        streets, opt = (spec, {}) if isinstance(spec, list) else (spec["streets"], spec.get("options", {}))
        net = build.build((fz.cut_drawn(streets) + fz.drawn()) if fz else streets, **opt)
        if fz:
            fz.restore(net)
        apply(net)
    else:
        net = single.street(spec, edit=apply)
    net["edits"] = edits
    net["report"] = sorted(net["report"] + notes, key=json.dumps)
    if doc.get("lots") and mode != "street":
        blocks.fill(net, doc["lots"])
        if fz:
            fz.restore_lots(net, dirty)
    return net
