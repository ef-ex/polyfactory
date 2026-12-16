"""Freeze area (plan 0.6b): a part of the city that generation and later commands leave as it is.

A freeze entry in the edit list holds a snapshot: the streets, nodes, blocks, lots and interiors inside the area, as they were when the
agent froze them. The snapshot makes the freeze independent of the generation options.
By default the area grows to whole blocks: the frozen streets are the streets around the picked blocks. A street that leaves a frozen node
and bounds no frozen block is cut at a connection point (a stub: the trim of the junction, at least the cluster distance, plus MARGIN long); the part beyond it belongs to
generation. With `exact` the area is the shape itself: every street is cut where it crosses the shape edge, and only blocks wholly inside
the shape are frozen.

At a replay the frozen streets go into the generator as locked drawn streets named fz:<id>. Generation keeps out of the area (zone), and
what it made outside joins a connection point as it joins the end of a drawn street. restore() then puts the stored streets back with
their ids. No other mechanism is added: a frozen street is a locked street.
"""
import copy

from . import area as _area
from . import blocks, build, templates
from .geom import bbox, clip_line, dist, inside, length, nearest, offset, overlap, strip_line, sub_line

MARGIN = 2.0  # a stub reaches this far past the trim of its junction
CLEAR = 1.0  # generation keeps this far from the kerb of a frozen street
KEYS = ("id", "node_a", "node_b", "points", "template", "class", "locked", "provenance")


def active(edits):
    """The freeze entries that are in force at the end of the list: an unfreeze entry takes its freeze out again."""
    out = {}
    for e in edits:
        if e.get("op") == "freeze_area" and "snapshot" in e:
            out[e["id"]] = e
        elif e.get("op") == "unfreeze_area":
            out.pop(e.get("target"), None)
    return list(out.values())


def _street(s, **kw):
    return dict(copy.deepcopy({k: s[k] for k in KEYS}), **kw)


def _pick(net, faces, shape, ids, exact):
    """The ids of the blocks to freeze."""
    got = set()
    for b in faces:
        if shape and (all(inside(shape, q) for q in b["polygon"]) if exact else overlap(b["polygon"], shape)):
            got.add(b["id"])
    lots = {l["id"]: l["block"] for l in net.get("lots", [])}
    for i in ids or []:
        got |= {b["id"] for b in faces if i == b["id"] or i in b["streets"] or any(o[0] == "c" and o[1] == i for o in b["owner"])}
        if i in lots:
            got.add(lots[i])
    return sorted(got)


def _stubs(net, S, grow):
    """Grow the set S of whole streets by the streets too short for a stub. Returns (S, [(street, end, cut distance)]). grow: node id -> metres more, for the stubs that end at the node."""
    inc = {}
    for s in net["streets"]:
        for e in "ab":
            inc.setdefault(s["node_" + e], []).append((s, e))
    by = {s["id"]: s for s in net["streets"]}
    cluster = net["options"].get("cluster", build.DEFAULTS["cluster"])  # a locked stub of at most this length is merged away when generation joins its end: it must be longer
    while True:
        nodes = {by[i][k] for i in S for k in ("node_a", "node_b")}
        cuts = {}
        for n in sorted(nodes):
            for s, e in inc[n]:
                if s["id"] not in S and s["node_a"] != s["node_b"]:
                    cuts.setdefault(s["id"], {})[e] = max(s["trim_" + e], cluster) + MARGIN + grow.get(n, 0)
        short = [i for i, c in cuts.items() if length(by[i]["points"]) - sum(c.values()) < (MARGIN if len(c) == 2 else by[i]["trim_" + ("b" if "a" in c else "a")] + MARGIN)]
        if not short:
            return S, [(by[i], e, d) for i, c in sorted(cuts.items()) for e, d in sorted(c.items())]
        S |= set(short)


def _blocks_mode(net, fid, picked, faces, grow):
    by = {s["id"]: s for s in net["streets"]}
    S, stubs = _stubs(net, {i for b in faces if b["id"] in picked for i in b["streets"]}, grow)
    streets, opens = [_street(by[i]) for i in sorted(S)], {}
    for s, e, d in stubs:
        pts, L = [tuple(p) for p in s["points"]], length(s["points"])
        c = "%s:c:%s:%s" % (fid, s["id"], e)
        part, a, b = (sub_line(pts, 0, d), s["node_a"], c) if e == "a" else (sub_line(pts, L - d, L), c, s["node_b"])
        streets.append(_street(s, id="%s:%s:%s" % (fid, s["id"], e), node_a=a, node_b=b, points=[list(p) for p in part], provenance=dict(s["provenance"], freeze=fid)))
        opens[c] = list(part[-1] if e == "a" else part[0])
    return streets, opens


def _arc(pts, p):
    """The distance along pts to the point p, which lies on it."""
    _, j, u, _ = nearest(pts, p)
    return length(pts[:j + 1]) + u * dist(pts[j], pts[j + 1])


def _spans(s, shape, nodes, grow):
    """The stretches [from, to] (distances along the street) of a street inside the shape. A stretch at an end node that lies inside reaches at
    least the trim of that junction plus MARGIN, so that the junction keeps the room that it had."""
    pts, L = [tuple(p) for p in s["points"]], length(s["points"])
    out = []
    for _, part in clip_line(shape, pts):
        a, b = _arc(pts, part[0]), _arc(pts, part[-1])
        if a < 1e-6 and inside(shape, (nodes[s["node_a"]]["x"], nodes[s["node_a"]]["z"])):
            b = max(b, min(L, s["trim_a"] + MARGIN + grow.get(s["node_a"], 0)))
        if b > L - 1e-6 and inside(shape, (nodes[s["node_b"]]["x"], nodes[s["node_b"]]["z"])):
            a = min(a, max(0.0, L - s["trim_b"] - MARGIN - grow.get(s["node_b"], 0)))
        out.append([a, b])
    out.sort()
    for x, y in zip(out, out[1:]):
        if y[0] <= x[1]:
            x[1], y[0] = max(x[1], y[1]), 1e18  # overlapping stretches are one
    return [x for x in out if x[0] < 1e17]


def _exact_mode(net, fid, shape, grow):
    streets, opens = [], {}
    nodes = {n["id"]: n for n in net["nodes"]}
    for s in sorted(net["streets"], key=lambda s: s["id"]):
        pts, L = [tuple(p) for p in s["points"]], length(s["points"])
        spans = _spans(s, shape, nodes, grow)
        keep = max(range(len(spans)), key=lambda j: spans[j][1] - spans[j][0], default=None)  # a cut street keeps its id on its longest part (plan 0.5)
        for j, (a, b) in enumerate(spans):
            part = sub_line(pts, a, b) if (a > 1e-6 or b < L - 1e-6) else pts
            ends = []
            for end, p, own, at_node in ((0, part[0], s["node_a"], a <= 1e-6), (1, part[-1], s["node_b"], b >= L - 1e-6)):
                if at_node and inside(shape, p):
                    ends.append(own)
                else:
                    ends.append("%s:c:%s:%d:%d" % (fid, s["id"], j, end))
                    opens[ends[-1]] = list(p)
            streets.append(_street(s, id=s["id"] if j == keep else "%s:%s:%d" % (fid, s["id"], j), node_a=ends[0], node_b=ends[1], points=[list(p) for p in part],
                                   provenance=s["provenance"] if ends == [s["node_a"], s["node_b"]] else dict(s["provenance"], freeze=fid)))
    return streets, opens


def _unfit(net, ids):
    """The nodes of ids whose junction is invalid, eats a street, or does not meet the kerbs of its arms (a block corner would not close: block_skipped)."""
    kerb = {}
    for s in net["streets"]:
        line = strip_line(s)
        if line:
            left, right = templates.half_widths(s["template"])
            kerb[s["id"]] = (offset(line[0], left, line[1]), offset(line[0], -right, line[1]))
    out = set()
    for n in net["nodes"]:
        arms = [(s["id"], i) for s in net["streets"] for k, i in (("node_a", 0), ("node_b", -1)) if s[k] == n["id"]]
        pts = [k[i] for sid, i in arms if sid in kerb for k in kerb[sid]]
        if n["id"] in ids and (n["polygon_valid"] is False or len(pts) < 2 * len(arms) or any(min((dist(p, q) for q in n["polygon"]), default=1) > 1e-6 for p in pts)):
            out.add(n["id"])
    return out


def _bent(net, streets, opens):
    """The nodes of the frozen streets that the stubs make invalid, or whose kerbs no longer meet the junction (a stub that ends before the corners of its junction, or just after a bend), and that were fine in the network."""
    ids = {s[k] for s in streets for k in ("node_a", "node_b")} - set(opens)
    node = {n["id"]: n for n in net["nodes"]}
    t = {"nodes": [dict(x=node[i]["x"], z=node[i]["z"], id=i) for i in sorted(ids)], "streets": copy.deepcopy(streets), "options": net["options"], "report": []}
    build.solve_nodes(t, ids)
    return _unfit(t, ids) - _unfit(net, ids)


def make(net, fid, shape=None, ids=None, exact=False, log=()):
    """The fields of the freeze entry `fid`: absorbs and snapshot. net is the rebuilt network (solved, with lots if there are any).
    shape: closed outline [[x, z], ...]; ids: street, node, block or lot ids. log: [(edit id, touched ids, points the edit touched)] of the replay, to find the
    edits that the snapshot already contains."""
    shape = [tuple(map(float, p)) for p in shape] if shape else None
    faces = blocks.faces(net)
    picked = _pick(net, faces, shape, ids, exact and bool(shape))
    if not (exact and shape or picked):
        raise ValueError("no block lies in the area: give a shape that touches a block, or ids of blocks, lots or streets")
    grow = {}
    for _ in range(40):
        streets, opens = _exact_mode(net, fid, shape, grow) if exact and shape else _blocks_mode(net, fid, picked, faces, grow)
        bent = _bent(net, streets, opens)
        if not bent:
            break
        for n in bent:
            grow[n] = grow.get(n, 0) + 4.0
    else:
        raise ValueError("the junction %s does not keep its form inside the area: freeze a bigger area" % ", ".join(sorted(bent)))
    if not streets:
        raise ValueError("no street lies in the area")
    bad = sorted({r["node"] for r in net["report"] if r["kind"] == "junction_invalid"} & {s[k] for s in streets for k in ("node_a", "node_b")})
    if bad:  # a freeze keeps what it holds: it must not keep damage (audit N5 M3)
        raise ValueError("the area holds an invalid junction (node %s): the junction does not fit inside its arms. Fix it first: undo the edit that made it, or move the junction" % ", ".join(bad))
    skipped = sorted(r["block"] for r in net["report"] if r["kind"] == "block_skipped" and r["block"] in picked)
    if skipped:
        raise ValueError("the area holds a block without lots (block %s, next to an eaten street or an invalid junction). Fix the network first" % ", ".join(skipped))
    node = {n["id"]: n for n in net["nodes"]}
    nodes = {}
    for s in streets:
        for k in ("node_a", "node_b"):
            i = s[k]
            nodes[i] = {"id": i, "x": opens[i][0], "z": opens[i][1], "level": 0, "locked": True} if i in opens else {"id": i, "x": node[i]["x"], "z": node[i]["z"], "level": 0, "locked": True}
    face = {b["id"]: b for b in faces}
    ring = lambda p: [list(q) for q in p]
    cover = [ring(face[i]["polygon"]) for i in picked]
    junctions = [ring(node[i]["polygon"]) for i in sorted(nodes) if i in node and len(node[i].get("polygon", [])) >= 3]
    mode = {b["id"]: b["mode"] for b in net.get("blocks", [])}
    snap = {"streets": sorted(streets, key=lambda s: s["id"]), "nodes": sorted(nodes.values(), key=lambda n: n["id"]), "open": sorted(opens),
            "polygons": cover + junctions + ([ring(shape)] if exact and shape else []), "outline": cover + ([ring(shape)] if shape else []),
            "blocks": [{"id": i, "polygon": ring(face[i]["polygon"]), "streets": face[i]["streets"], "mode": mode.get(i, "none")} for i in picked],
            "lots": [copy.deepcopy(l) for l in net.get("lots", []) if l["block"] in picked], "interiors": [copy.deepcopy(r) for r in net.get("interiors", []) if r["block"] in picked]}
    st = State([{"id": fid, "snapshot": snap}])
    kept = {x["id"] for x in snap["streets"]} | {x["id"] for x in snap["nodes"]}
    made = {s["id"] for s in net["streets"] if s["provenance"].get("mode") == "edit"}  # a street that an edit made must be in the snapshot, or the edit is not absorbed and runs again (audit N5: a street inside a block was lost)
    return {"absorbs": [e for e, ids, pts in log if pts and all(st.zone(p) for p in pts) and all(i in kept or fid + ":" + i + ":a" in kept or fid + ":" + i + ":b" in kept for i in ids if i in made)], "snapshot": snap}


class State:
    """The active freezes of a replay: what generation must keep out of, and how to put the stored state back."""

    def __init__(self, entries):
        self.entries, self.at = entries, {}  # at: freeze id -> index of its entry in the edit list (set by the replay)
        self.streets, self.nodes, self.open, self.blocks, self.lots, self.interiors, self.fid = {}, {}, {}, {}, {}, {}, {}
        polys = []
        for e in entries:
            sn = e["snapshot"]
            for s in sn["streets"]:
                self.streets[s["id"]], self.fid[s["id"]] = s, e["id"]
            for n in sn["nodes"]:
                self.nodes[n["id"]], self.fid[n["id"]] = n, e["id"]
            self.open.update({i: e["id"] for i in sn["open"]})
            for b in sn["blocks"]:
                self.blocks[b["id"]], self.fid[b["id"]] = dict(b, freeze=e["id"]), e["id"]
            for l in sn["lots"]:
                self.lots[l["id"]], self.fid[l["id"]] = l, e["id"]
            self.interiors.update({r["id"]: r for r in sn["interiors"]})
            polys += [[tuple(q) for q in p] for p in sn["polygons"]]
        self.polys = [(bbox(p), p) for p in polys]
        self.lines = []
        for s in self.streets.values():
            pts = [tuple(p) for p in s["points"]]
            ends = [(self.nodes[s[k]]["x"], self.nodes[s[k]]["z"]) for k in ("node_a", "node_b") if s[k] in self.open]
            hw = max(templates.half_widths(s["template"])) + CLEAR
            b = bbox(pts)
            self.lines.append(((b[0] - hw, b[1] - hw, b[2] + hw, b[3] + hw), pts, hw, ends))

    def __bool__(self):
        return bool(self.entries)

    def zone(self, p):
        """True if generation must not put anything at p: inside a frozen block or junction, or within the kerb distance of a frozen street.
        A connection point is open: near its end, only the street itself keeps generation out."""
        for b, poly in self.polys:
            if b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3] and inside(poly, p):
                return True
        for b, pts, hw, ends in self.lines:
            if b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3]:
                d, _, _, q = nearest(pts, p)
                if d < hw and not any(dist(q, o) < 1e-9 for o in ends):
                    return True
        return False

    def refs(self, gap):
        """The frozen streets as lines for the spacing rule of generation, without their last `gap` metres (a street goes on beyond a frozen end)."""
        return [sub_line(pts, gap, length(pts) - gap) for _, pts, _, _ in self.lines if length(pts) > 2 * gap + 1]

    def drawn(self):
        return [{"name": "fz:" + i, "points": s["points"], "template": s["template"], "class": s["class"], "locked": True, "provenance": {"mode": "freeze"}}
                for i, s in sorted(self.streets.items())]

    def cut_drawn(self, drawn):
        """The drawn streets without the stretches inside the area; a cut street gives pieces named <name>~<j>."""
        out = []
        for d in drawn:
            pts = [tuple(map(float, p)) for p in d["points"]]
            pieces = _area._cut(pts, [], 12.0, self.zone)
            if len(pieces) > 1 and pts[0] == pts[-1] and dist(pieces[0][0], pts[0]) < 1e-9 and dist(pieces[-1][-1], pts[-1]) < 1e-9:
                pieces = [pieces[-1] + pieces[0][1:]] + pieces[1:-1]  # a ring that was cut across its start is one piece
            if len(pieces) == 1 and len(pieces[0]) == len(pts) and dist(pieces[0][0], pts[0]) < 1e-9 and dist(pieces[0][-1], pts[-1]) < 1e-9:
                out.append(d)
            else:
                out += [dict(d, name="%s~%d" % (d["name"], j), points=[list(q) for q in p]) for j, p in enumerate(pieces)]
        return out

    def restore(self, net):
        """Put the stored streets and nodes into the network that generation built with the fz: streets, and solve it again."""
        net["inputs"] = [d for d in net["inputs"] if not d["name"].startswith("fz:")]
        src = {}
        for s in net["streets"]:
            src.setdefault(s["provenance"].get("source"), []).append(s)
        ren, done = {}, {}
        for i, snap in sorted(self.streets.items()):
            got = src.get("fz:" + i, [])
            if len(got) != 1:
                net["report"].append({"kind": "freeze_split", "street": i, "parts": len(got), "msg": "generation touched a frozen street, so it is left as built"})
                continue
            p = got[0]
            fwd = dist(p["points"][0], snap["points"][0]) <= dist(p["points"][0], snap["points"][-1])
            pair = ((p["node_a"], snap["node_a"]), (p["node_b"], snap["node_b"])) if fwd else ((p["node_b"], snap["node_a"]), (p["node_a"], snap["node_b"]))
            if any(ren.get(a, b) != b for a, b in pair):
                net["report"].append({"kind": "freeze_split", "street": i, "parts": 1, "msg": "two frozen nodes were built as one node, so the street is left as built"})
                continue
            ren.update(pair)
            done[id(p)] = snap
        taken = set(self.nodes)
        for n in net["nodes"]:  # an outside node whose id a frozen node owns gets a prime
            if n["id"] not in ren:
                i = n["id"]
                while i in taken or i in ren.values():
                    i += "'"
                ren[n["id"]] = i
                taken.add(i)
        for n in net["nodes"]:
            n["id"] = ren[n["id"]]
            if n["id"] in self.nodes:
                f = self.nodes[n["id"]]
                n.update(x=f["x"], z=f["z"], locked=True, frozen=self.fid[n["id"]])
        out = []
        for s in net["streets"]:
            s["node_a"], s["node_b"] = ren[s["node_a"]], ren[s["node_b"]]
            if id(s) in done:
                snap = done[id(s)]
                out.append(dict(copy.deepcopy(snap), locked=True, frozen=self.fid[snap["id"]]))
                continue
            while s["id"] in self.streets:
                s["id"] += "'"
            out.append(s)
        net["streets"] = sorted(out, key=lambda s: s["id"])
        pos = {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}
        for s in net["streets"]:  # a node that moved onto its stored place takes the ends of the generated streets along (a stored street keeps its own points)
            if not s.get("frozen"):
                s["points"][0], s["points"][-1] = list(pos[s["node_a"]]), list(pos[s["node_b"]])
        net["nodes"].sort(key=lambda n: n["id"])
        build.solve_network(net)
        deg = {}
        for s in net["streets"]:
            for k in ("node_a", "node_b"):
                deg[s[k]] = deg.get(s[k], 0) + 1
        net["report"] += [{"kind": "freeze_open", "node": i, "freeze": f, "at": list(pos[i]), "msg": "the frozen street ends here and generation made no street that joins it"}
                          for i, f in sorted(self.open.items()) if deg.get(i) == 1]
        net["report"].sort(key=lambda r: str(sorted(r.items())))

    def restore_lots(self, net, dirty):
        """After blocks.fill: a frozen block whose streets no command after the freeze entry touched gets its stored lots and interiors back. If fill made other lots
        there than the stored ones, freeze_drift says so: the stored state and the network disagree."""
        gone = set()
        for i, b in sorted(self.blocks.items()):
            now = next((x for x in net["blocks"] if x["id"] == i), None)
            if now is None:
                net["report"].append({"kind": "freeze_block_missing", "block": i, "freeze": b["freeze"], "msg": "the frozen block is no block of the network now"})
            elif not any(dirty.get(x, -1) > self.at.get(b["freeze"], -1) for x in set(b["streets"]) | {self.streets[s][k] for s in b["streets"] if s in self.streets for k in ("node_a", "node_b")}):
                gone.add(i)
                now.update(mode=b["mode"])
        old = {l["id"]: l for l in net["lots"] if l["block"] in gone}
        mine = {i: l for i, l in self.lots.items() if l["block"] in gone}
        if set(old) != set(mine) or any(len(old[i]["polygon"]) != len(mine[i]["polygon"]) or max(dist(p, q) for p, q in zip(old[i]["polygon"], mine[i]["polygon"])) > 1e-6 for i in mine):
            net["report"].append({"kind": "freeze_drift", "blocks": sorted(gone), "msg": "fill made other lots in a frozen block than the stored ones; the stored lots are used"})
        net["lots"] = sorted([l for l in net["lots"] if l["block"] not in gone] + [copy.deepcopy(l) for l in mine.values()], key=lambda l: l["id"])
        net["interiors"] = [r for r in net["interiors"] if r["block"] not in gone] + [copy.deepcopy(r) for r in self.interiors.values() if r["block"] in gone]
        net["report"].sort(key=lambda r: str(sorted(r.items())))
