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
        if not isinstance(e, dict) or not isinstance(e.get("op"), str) or not isinstance(e.get("id"), str):
            out.append("edit %r needs an id and an op" % (e,))
    return out + _planarity(net, nodes) + (lots.errors(net) if net.get("lots") else [])


def _planarity(net, nodes):
    """Two centre lines may touch only at a node that both streets end in, and may not lie on top of each other (N6d audit B-1) unless both are
    drawn and a "duplicate" report entry names both (a street drawn twice)."""
    out, ss = [], [s for s in net["streets"] if s.get("node_a") in nodes and len(s.get("points", [])) >= 2]
    box = {s["id"]: (min(p[0] for p in s["points"]), min(p[1] for p in s["points"]), max(p[0] for p in s["points"]), max(p[1] for p in s["points"])) for s in ss}
    for i, s in enumerate(ss):
        for t in ss[i + 1:]:
            a, b = box[s["id"]], box[t["id"]]
            if a[0] > b[2] + STACK_TOL or b[0] > a[2] + STACK_TOL or a[1] > b[3] + STACK_TOL or b[1] > a[3] + STACK_TOL:
                continue
            shared = {s["node_a"], s["node_b"]} & {t["node_a"], t["node_b"]}
            for p, q in zip(s["points"], s["points"][1:]):
                for r, u in zip(t["points"], t["points"][1:]):
                    h = seg_isect(p, q, r, u)
                    # two segments that both end in a shared node meet there only (nearly straight on, the crossing point is ill-conditioned)
                    if h and not any(dist(h[2], c) < 1e-6 or (min(dist(p, c), dist(q, c)) < 1e-9 and min(dist(r, c), dist(u, c)) < 1e-9)
                                     for c in ((nodes[k]["x"], nodes[k]["z"]) for k in shared)):
                        out.append("streets %s and %s cross at (%.3f, %.3f) without a shared node" % (s["id"], t["id"], *h[2]))
            run, src = stacked(s, t), {x["provenance"].get("source", x["id"]) for x in (s, t)}
            if run > STACK_RUN and not ("gen" not in (s["provenance"].get("mode"), t["provenance"].get("mode"))
                                        and any(r["kind"] == "duplicate" and src <= set(r["streets"]) for r in net["report"])):
                out.append("streets %s and %s lie on top of each other for %.1f m" % (s["id"], t["id"], run))
    return out


def stacked(s, t):
    """How many metres of the centre lines of streets s and t lie on top of each other (within STACK_TOL; over STACK_RUN is an error)."""
    return sum(max(_along(p, q, r, u), _along(r, u, p, q)) for p, q in zip(s["points"], s["points"][1:]) for r, u in zip(t["points"], t["points"][1:]))


STACK_TOL, STACK_RUN = 0.25, 5.0  # two centre lines within 0.25 m of each other for more than 5 m lie on top of each other (two arms closer than about 3 degrees)


def _along(p, q, r, u):
    """The length of segment pq that segment ru covers within STACK_TOL, when both ends of ru lie within STACK_TOL of the line through pq.
    ponytail: a long ru at a slight angle whose ends leave the band is missed; sample both lines if that matters."""
    L = dist(p, q)
    if L < 1e-9:
        return 0.0
    d = ((q[0] - p[0]) / L, (q[1] - p[1]) / L)
    if any(abs((x[0] - p[0]) * d[1] - (x[1] - p[1]) * d[0]) > STACK_TOL for x in (r, u)):
        return 0.0
    t = sorted((x[0] - p[0]) * d[0] + (x[1] - p[1]) * d[1] for x in (r, u))
    return max(0.0, min(L, t[1]) - max(0.0, t[0]))
