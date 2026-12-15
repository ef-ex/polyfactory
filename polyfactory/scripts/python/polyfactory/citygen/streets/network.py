"""The network data: one JSON-able dict. Load, save, validate, and the lock/unlock edits."""
import json
import math
from pathlib import Path

from . import lots, templates
from .geom import dist, length, seg_isect

KEYS = ("version", "options", "nodes", "streets", "inputs", "edits", "report")


def empty(options=None):
    return {"version": 1, "options": options or {}, "nodes": [], "streets": [], "inputs": [], "edits": [], "report": []}


def load(path):
    return json.loads(Path(path).read_text())


def save(net, path):
    Path(path).write_text(json.dumps(net, indent=1) + "\n")


def node_map(net):
    return {n["id"]: n for n in net["nodes"]}


def apply_edits(net):
    """Replay lock and unlock edits; an edit with no target goes into the report."""
    net["report"] = [r for r in net["report"] if r["kind"] != "edit_no_target"]
    by_id = {s["id"]: s for s in net["streets"]}
    for e in net["edits"]:
        if e["id"] in by_id:
            by_id[e["id"]]["locked"] = e["op"] == "lock"
        else:
            net["report"].append({"kind": "edit_no_target", "edit": e})


def errors(net):
    """The data contract. Returns readable error strings; an empty list means valid."""
    out = []
    miss = [k for k in KEYS if k not in net]
    if miss:
        return ["missing keys: " + ", ".join(miss)]
    nodes = {}
    for n in net["nodes"]:
        if n.get("id") in nodes or not isinstance(n.get("id"), str):
            out.append("node id %r is missing or repeated" % n.get("id"))
        nodes[n.get("id")] = n
        if not all(isinstance(n.get(k), (int, float)) for k in ("x", "z")) or n.get("level") != 0 or not isinstance(n.get("locked"), bool):
            out.append("node %s needs numbers x and z, level 0 and a boolean locked" % n.get("id"))
    ids, deg = set(), {}
    for s in net["streets"]:
        sid = s.get("id")
        if sid in ids or not isinstance(sid, str):
            out.append("street id %r is missing or repeated" % sid)
        ids.add(sid)
        if s.get("node_a") not in nodes or s.get("node_b") not in nodes:
            out.append("street %s uses a node that does not exist" % sid)
            continue
        for k in ("node_a", "node_b"):
            deg[s[k]] = deg.get(s[k], 0) + 1
        pts = s.get("points", [])
        if len(pts) < 2 or any(len(p) != 2 for p in pts):
            out.append("street %s needs at least two [x, z] points" % sid)
            continue
        for p, k in ((pts[0], "node_a"), (pts[-1], "node_b")):
            n = nodes[s[k]]
            if dist(p, (n["x"], n["z"])) > 1e-9:
                out.append("street %s: the %s end is not on its node" % (sid, k))
        if length(pts) <= 0:
            out.append("street %s has zero length" % sid)
        out += ["street %s: %s" % (sid, e) for e in templates.errors(s.get("template"))]
        if not isinstance(s.get("class"), str) or not isinstance(s.get("locked"), bool) or not isinstance(s.get("provenance"), dict):
            out.append("street %s needs a class, a boolean locked and a provenance" % sid)
        if any(not isinstance(s.get(k), (int, float)) or s.get(k) < 0 for k in ("trim_a", "trim_b")):
            out.append("street %s needs trim_a and trim_b of at least 0" % sid)
        elif any(not (isinstance(s.get(k), list) and len(s[k]) == 2 and abs(math.hypot(*s[k]) - 1) < 1e-9) for k in ("mouth_a", "mouth_b")):
            out.append("street %s needs mouth_a and mouth_b, the unit directions of its end lines" % sid)
        elif s["trim_a"] + s["trim_b"] >= length(pts) and not any(r["kind"] == "infeasible" and r["street"] == sid for r in net["report"]):
            out.append("street %s is eaten by its junctions and the report does not say so" % sid)
    for n in net["nodes"]:
        if n.get("polygon_valid") is False:
            if len(n.get("polygon", [])) < 3 or not any(r["kind"] == "junction_invalid" and r["node"] == n["id"] for r in net["report"]):
                out.append("node %s: an invalid junction needs its fallback polygon and a junction_invalid report entry" % n["id"])
        elif (deg.get(n["id"], 0) >= 3) != (len(n.get("polygon", [])) >= 3) and deg.get(n["id"], 0) != 2:
            out.append("node %s: a junction polygon belongs to nodes of degree 3 or more (and bends of degree 2), and only to them" % n["id"])
    for e in net["edits"]:
        if e.get("op") not in ("lock", "unlock") or "id" not in e:
            out.append("edit %r is not a lock or unlock of an id" % e)
    return out + _planarity(net, nodes) + (lots.errors(net) if net.get("lots") else [])


def _planarity(net, nodes):
    """Two centre lines may touch only at a node that both streets end in."""
    out, ss = [], [s for s in net["streets"] if s.get("node_a") in nodes and len(s.get("points", [])) >= 2]
    box = {s["id"]: (min(p[0] for p in s["points"]), min(p[1] for p in s["points"]), max(p[0] for p in s["points"]), max(p[1] for p in s["points"])) for s in ss}
    for i, s in enumerate(ss):
        for t in ss[i + 1:]:
            a, b = box[s["id"]], box[t["id"]]
            if a[0] > b[2] or b[0] > a[2] or a[1] > b[3] or b[1] > a[3]:
                continue
            shared = {s["node_a"], s["node_b"]} & {t["node_a"], t["node_b"]}
            for p, q in zip(s["points"], s["points"][1:]):
                for r, u in zip(t["points"], t["points"][1:]):
                    h = seg_isect(p, q, r, u)
                    if h and not any(dist(h[2], (nodes[k]["x"], nodes[k]["z"])) < 1e-6 for k in shared):
                        out.append("streets %s and %s cross at (%.3f, %.3f) without a shared node" % (s["id"], t["id"], *h[2]))
    return out
