"""Build the network from drawn streets (G2), then solve every junction.

Everything runs on canonical data (sorted names, canonical line direction), so the result does not
depend on input order or on the direction of a drawn line. Ids come from provenance only.
"""
import hashlib
import json
import math
import pickle
import re

from . import network, templates
from .geom import bbox, dist, length, nearest, offset, overlap, seg_isect, strip_line
from .junction import solve

MAX_CELLS = 10 ** 5  # the 50 m cells that one surface of _overlaps may fill: a box of 250 km2, far past any street chunk or junction
EPS = 1e-6  # points of a street closer than this are one point: junction._at looks 1e-6 m ahead, and a shorter segment has no direction
DEFAULTS = {"snap": 3.0, "merge": 1.0, "miter_limit": 4.0, "cluster": 15.0}
SOLVE_KINDS = ("junction", "junction_invalid", "corner_flat", "infeasible", "merge_refused", "overlap", "overlap_unchecked", "tight_curve")  # states; a merge or cluster is an action and stays in the report


def _canon(drawn):
    """name -> {pts, template, class}. A line runs from its smaller end; a reversed line gets its template mirrored."""
    out = {}
    for d in drawn:
        name, pts, tpl = d["name"], [], d["template"]
        for p in d["points"]:
            p = (float(p[0]), float(p[1]))
            if not pts or p != pts[-1]:
                pts.append(p)
        if name in out or len(pts) < 2 or templates.errors(tpl):
            raise ValueError("drawn street %r: name repeated, fewer than two distinct points, or bad template %s" % (name, templates.errors(tpl)))
        if (_turn(pts) < 0) if pts[0] == pts[-1] else (_key6(pts[::-1]) < _key6(pts)):  # a ring has no smaller end: it runs counter-clockwise
            pts, tpl = pts[::-1], templates.mirrored(tpl)
        out[name] = {"pts": pts, "template": tpl, "class": d.get("class") or (tpl if isinstance(tpl, str) else "local"),
                     "locked": d.get("locked", True), "prov": d.get("provenance") or {"mode": "G2"}}
    return dict(sorted(out.items()))


def _key6(pts):
    """The points rounded to 1 micrometre, so that rounding noise in the ends of an upright line does not choose its direction."""
    return [(round(p[0], 6), round(p[1], 6)) for p in pts]


def _turn(ring):
    """Twice the signed area of a closed line: positive when it runs counter-clockwise."""
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))


def _grid(M, cell, pad):
    """{cell: {street}}: each street in the cells that the bounding box of each of its segments, grown by `pad`, covers. It lets the loops over
    all streets look at the streets near a point only (the cells of a point and the lines within `pad` of it)."""
    g = {}
    for n, line in M.items():
        for p, q in zip(line, line[1:]):
            for u in range(math.floor((min(p[0], q[0]) - pad) / cell), math.floor((max(p[0], q[0]) + pad) / cell) + 1):
                for v in range(math.floor((min(p[1], q[1]) - pad) / cell), math.floor((max(p[1], q[1]) + pad) / cell) + 1):
                    g.setdefault((u, v), set()).add(n)
    return g


def _at(grid, cell, p):
    return grid.get((math.floor(p[0] / cell), math.floor(p[1] / cell)), ())


def _contacts(S, snap, report):
    """Cut the overshoots, then snap the ends one by one in sorted order (each onto the lines as they are then), then find every
    meeting of two streets. Returns the moved lines and the contacts {pair, pos, sides}; a side is
    ("end", i) or ("ins", param) with param = segment index + t."""
    M, out = {n: list(s["pts"]) for n, s in S.items()}, []
    cell = 8 * snap  # an end moves by at most `snap` and a line by the same, so the lines within `snap` of an end are within 4 `snap` of where they were
    grid = _grid(M, cell, 4 * snap)
    _overshoots(M, snap, report, grid, cell)
    for n in S:
        for i, idx in ((0, 0), (1, -1)):
            e = M[n][idx]
            c = [(nearest(M[m], e), m) for m in S if m != n and m in _at(grid, cell, e)]
            c = [x for x in c if x[0][0] <= snap]
            if not c:
                continue
            (d, j, t, p), m = min(c, key=lambda x: (x[0][0], x[1]))
            last = len(M[m]) - 2
            tend = 0 if (j, t) == (0, 0.0) else 1 if (j, t) == (last, 1.0) else None
            if tend is not None:
                p = M[m][-tend]
            if d > 1e-9:
                report.append({"kind": "snap", "street": n, "end": i, "to": m, "from": list(e), "at": list(p), "distance": d})
            M[n][idx] = p
            if tend is None and dist(p, M[m][j]) > 1e-9 and dist(p, M[m][j + 1]) > 1e-9:
                M[m].insert(j + 1, p)  # the point stays a vertex of m when a later snap moves m's end
            out.append({"pair": tuple(sorted((n, m))), "pos": p, "sides": {n: ("end", i), m: ("end", tend) if tend is not None else ("ins", p)}})
    for c in out:  # where each point lies on the street it joined, counted on the lines as they are now
        for n, (kind, v) in c["sides"].items():
            if kind == "ins":
                _, j, t, _ = nearest(M[n], v)
                c["sides"][n] = ("ins", j + t)
    for n, line in M.items():  # a snap can move an end onto the point before it: drop the repeat and renumber the contacts on this street
        keep = [i for i, p in enumerate(line) if i == 0 or p != line[i - 1]]
        if len(keep) < len(line) and len(keep) > 1:
            at = {i: len([k for k in keep if k <= i]) - 1 for i in range(len(line))}
            for c in out:
                if n in c["sides"] and c["sides"][n][0] == "ins":
                    j = int(c["sides"][n][1])
                    c["sides"][n] = ("ins", min(at[j] + (c["sides"][n][1] - j if keep.count(j + 1) else 0.0), len(keep) - 1))
            M[n] = [line[i] for i in keep]
    rank = {n: i for i, n in enumerate(S)}
    grid = _grid(M, cell, 1e-6)
    found = []
    for a in S:
        for j, (p, q) in enumerate(zip(M[a], M[a][1:])):
            near = set()
            for u in range(math.floor(min(p[0], q[0]) / cell), math.floor(max(p[0], q[0]) / cell) + 1):
                for v in range(math.floor(min(p[1], q[1]) / cell), math.floor(max(p[1], q[1]) / cell) + 1):
                    near |= grid.get((u, v), set())
            for b in near:
                if rank[b] > rank[a]:
                    for k, (r, w) in enumerate(zip(M[b], M[b][1:])):
                        h = seg_isect(p, q, r, w)
                        if h:
                            found.append((rank[a], rank[b], j, k, {"pair": (a, b), "pos": h[2], "sides": {a: ("ins", j + h[0]), b: ("ins", k + h[1])}}))
    out += [f[4] for f in sorted(found, key=lambda f: f[:4])]  # the order of the loops over street pairs and segments
    for n, line in M.items():
        if any(seg_isect(line[j], line[j + 1], line[k], line[k + 1]) for j in range(len(line) - 1) for k in range(j + 2, len(line) - 1) if not (line[0] == line[-1] and j == 0 and k == len(line) - 2)):  # the ends of a ring touch
            report.append({"kind": "self_crossing", "street": n})  # a street that crosses itself is not split
    return M, out


def _overshoots(M, snap, report, grid, cell):
    """An end that runs past its last crossing by less than `snap` is cut back to the crossing. All cuts are found on
    the lines as they are, then applied together, so the order does not matter."""
    cuts = []
    for n in M:
        for i in (0, 1):
            pts = M[n] if i == 0 else M[n][::-1]  # walk from the end inwards
            best = None
            for m in M:
                if m == n or m not in _at(grid, cell, pts[0]):
                    continue
                for j, (p, q) in enumerate(zip(pts, pts[1:])):
                    run = length(pts[:j + 1])
                    if run >= snap:  # a crossing from here on is `snap` or more from the end
                        break
                    for r, u in zip(M[m], M[m][1:]):
                        h = seg_isect(p, q, r, u)
                        if h and (best is None or run + h[0] * dist(p, q) < best[0]):
                            best = (run + h[0] * dist(p, q), j, h[2], m)
            if best and 1e-9 < best[0] < snap and length(pts) - best[0] > 1e-9:
                cuts.append((n, i, best))
    for n, i, (d, j, p, m) in cuts:
        pts = M[n] if i == 0 else M[n][::-1]
        report.append({"kind": "snap", "street": n, "end": i, "to": m, "from": list(pts[0]), "at": list(p), "distance": d, "cut": d})
        pts = [p] + pts[j + 1:]
        M[n] = pts if i == 0 else pts[::-1]


def _duplicates(M, merge, report):
    """Report two streets that lie within `merge` of each other along a stretch of more than 10 `merge` (drawn twice).
    ponytail: a crossing under 6 degrees looks the same; a stretch check on both lines if that matters."""
    rank, cell = {n: i for i, n in enumerate(M)}, 10 * merge
    grid = _grid(M, cell, merge)
    for a in M:
        run, done = {}, set()  # run: the samples of `a` in a row that lie within `merge` of each later street
        for p, q in zip(M[a], M[a][1:]):
            n = max(1, math.ceil(dist(p, q) / (merge / 2)))
            for i in range(n + 1):
                pt = (p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n)
                near = {b for b in _at(grid, cell, pt) if rank[b] > rank[a] and b not in done and nearest(M[b], pt)[0] <= merge}
                run = {b: r for b, r in run.items() if b in near}
                for b in sorted(near, key=rank.get):
                    run.setdefault(b, []).append(pt)
                    if dist(run[b][0], run[b][-1]) > 10 * merge:
                        report.append({"kind": "duplicate", "streets": [a, b], "at": list(run[b][0])})
                        done.add(b)
                        del run[b]


def _key(contacts, S):
    """Name each contact from its pair and its index along the first street; drop the same point found twice."""
    def along(c):  # counted along the first street of the pair, but never along a ring: a ring has no start
        n = c["pair"][0] if S[c["pair"][0]]["pts"][0] != S[c["pair"][0]]["pts"][-1] else c["pair"][1]
        side = c["sides"][n]
        return (side[1] if side[0] == "ins" else 0.0 if side[1] == 0 else float(len(S[n]["pts"]) - 1), c["pos"])
    by_pair, keyed = {}, {}
    for c in contacts:
        by_pair.setdefault(c["pair"], []).append(c)
    for pair, lst in by_pair.items():
        kept = []
        for c in sorted(lst, key=along):
            twin = next((o for o in kept if dist(c["pos"], o["pos"]) <= 1e-9), None)
            if twin is None:
                kept.append(c)
            else:  # an end that sits on a street is found as a snap and as a crossing: the end wins, whichever came first
                twin["sides"].update({n: v for n, v in c["sides"].items() if v[0] == "end"})
        for k, c in enumerate(kept):
            keyed["x:%s|%s|%d" % (*pair, k)] = c
    return keyed


def _vertices(S, M, keyed):
    """Per street: [x, z, keys, param] vertices, with the contacts inserted along the line."""
    V = {n: [[p[0], p[1], [], float(i)] for i, p in enumerate(M[n])] for n in S}
    cand = {}
    for n in S:
        for i, idx in ((0, 0), (1, -1)):
            if not any(c["sides"].get(n) == ("end", i) for c in keyed.values()):
                V[n][idx][2].append("e:%s:%d" % (n, i))
                cand["e:%s:%d" % (n, i)] = tuple(V[n][idx][:2])
    for key, c in sorted(keyed.items()):
        cand[key] = c["pos"]
        for n, (kind, v) in c["sides"].items():
            if kind == "end":
                w = V[n][0 if v == 0 else len(M[n]) - 1]
                w[:2], w[2] = list(c["pos"]), w[2] + [key]
            elif abs(v - round(v)) < 1e-12 or dist(c["pos"], M[n][round(v)]) < EPS:  # a crossing at a vertex, also when the crossing test is off by 1e-10
                V[n][round(v)][2].append(key)
            else:
                V[n].append([*c["pos"], [key], v])
    for n in V:
        V[n].sort(key=lambda w: w[3])
    return V, cand


def _distinct(pts):
    """No point twice in a row (a node that sits on the vertex next to it, within EPS); the last point stays, as it is the node."""
    out = [pts[0]]
    for p in pts[1:]:
        if dist(p, out[-1]) > EPS:
            out.append(p)
        else:
            out[-1] = p if p is pts[-1] else out[-1]
    return out


def build(drawn, **opt):
    o = dict(DEFAULTS, **opt)
    S, report = _canon(drawn), []
    M, contacts = _contacts(S, o["snap"], report)
    _duplicates(M, o["merge"], report)
    V, cand = _vertices(S, M, _key(contacts, S))
    parent = {k: k for k in cand}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k
    ks = sorted(cand, key=lambda k: cand[k])
    for i, a in enumerate(ks):  # candidates closer than `merge` are one node
        for b in ks[i + 1:]:
            if cand[b][0] - cand[a][0] >= o["merge"]:
                break
            if dist(cand[a], cand[b]) < o["merge"]:
                parent[find(a)] = find(b)
    for n in V:  # keys on one vertex are one point
        for w in V[n]:
            for k in w[2][1:]:
                parent[find(k)] = find(w[2][0])
    members = {}
    for k in cand:
        members.setdefault(find(k), []).append(k)
    node_of, nodes = {}, {}
    for m in members.values():
        m.sort()
        nodes[m[0]] = cand[min(m, key=lambda k: (k[0] != "x", k))]
        node_of.update({k: m[0] for k in m})
        if any(dist(cand[k], nodes[m[0]]) > 1e-9 for k in m):
            report.append({"kind": "merge", "node": m[0], "members": m, "at": list(nodes[m[0]])})
    pieces, deg = {}, {}
    for n in S:
        parts, cur, mid = [], None, []
        for w in V[n]:
            if not w[2]:
                mid.append((w[0], w[1]))
            else:
                nid = node_of[w[2][0]]
                if cur is not None and not (nid == cur and not mid):
                    parts.append((cur, nid, mid))
                    deg[cur], deg[nid] = deg.get(cur, 0) + 1, deg.get(nid, 0) + 1
                cur, mid = nid, []
        if not parts:
            report.append({"kind": "street_dropped", "street": n, "why": "shorter than the merge distance"})
        pieces[n] = parts
    streets = []
    for n, parts in pieces.items():
        folded = []
        for a, b, mid in parts:  # two parts of one street need a node only where something else meets
            if folded and folded[-1][1] == a and deg[a] == 2:
                pa, _, pm = folded.pop()
                a, mid = pa, pm + [nodes[a]] + mid
            folded.append((a, b, mid))
        if len(folded) > 1 and folded[0][0] == folded[-1][1] and deg[folded[0][0]] == 2:  # a ring: its start is no node, so pieces are named by their end junctions only
            (pa, _, pm), (st, b, m) = folded.pop(), folded.pop(0)
            folded = [(pa, b, pm + [nodes[st]] + m)] + folded
            i = folded.index(min(folded, key=lambda f: f[:2]))
            folded = folded[i:] + folded[:i]
        for k, (a, b, mid) in enumerate(folded):
            pts = _distinct([list(nodes[a])] + [list(p) for p in mid if S[n]["locked"] or min(dist(p, nodes[a]), dist(p, nodes[b])) >= o["merge"]] + [list(nodes[b])])  # an unlocked street loses a vertex that lies within `merge` of its end node: the node moved, the vertex stayed, and the two made a hook
            if len(pts) < 2:  # a loop on one node that is only that hook stays as it is
                pts = _distinct([list(nodes[a])] + [list(p) for p in mid] + [list(nodes[b])])
            streets.append({"id": n if len(folded) == 1 else "%s@%s..%s" % (n, a, b), "node_a": a, "node_b": b,
                            "points": pts,
                                                        "template": S[n]["template"], "class": S[n]["class"], "locked": S[n]["locked"],
                            "provenance": dict(S[n]["prov"], source=n, part=k, parts=len(folded))})
    net = network.empty(o)
    net["nodes"] = [{"id": i, "x": nodes[i][0], "z": nodes[i][1], "level": 0, "locked": any(s["locked"] for s in streets if i in (s["node_a"], s["node_b"]))}
                    for i in sorted({s[k] for s in streets for k in ("node_a", "node_b")})]
    net["streets"] = sorted(streets, key=lambda s: s["id"])
    net["inputs"] = sorted(({k: d[k] for k in ("name", "points", "template", "class") if k in d} for d in drawn), key=lambda d: d["name"])
    net["report"] = sorted(report, key=json.dumps)
    return solve_network(net)


def _arms(net):
    arms = {}
    for s in net["streets"]:
        left, right = templates.half_widths(s["template"])
        r = templates.resolve(s["template"])["corner_radius"]
        up, sl, sr = templates.raised(s["template"])
        pts = [tuple(p) for p in s["points"]]
        arms.setdefault(s["node_a"], []).append((s, "a", {"id": s["id"], "pts": pts, "wl": left, "wr": right, "r": r, "sl": sl, "sr": sr, "raised": up}))
        arms.setdefault(s["node_b"], []).append((s, "b", {"id": s["id"], "pts": pts[::-1], "wl": right, "wr": left, "r": r, "sl": sr, "sr": sl,
                                                         "raised": [[-hi, -lo] for lo, hi in up]}))
    return arms


_SOLVED = {}  # junction solves by the hash of their exact input (the streets v2 audit, S-3: area.generate solved each junction about 17 times)


def _solve(arms, miter):
    """junction.solve, or a copy of its result for the same arms and miter limit (solve is a pure function of them)."""
    key = hashlib.sha1(json.dumps([arms, miter]).encode()).digest()
    if key not in _SOLVED:
        if len(_SOLVED) >= 5000:  # ponytail: a bound on memory, an LRU if the hit rate drops on large areas
            _SOLVED.clear()
        _SOLVED[key] = pickle.dumps(solve(arms, miter))  # a new copy per use (pickle.loads: 5 times faster than deepcopy on grid4x4)
    return pickle.loads(_SOLVED[key])


def solve_nodes(net, ids=None):
    """Solve the junction of each node (or of `ids`): the polygon on the node, the trims on the street ends."""
    arms = _arms(net)
    live = {n["id"] for n in net["nodes"]}  # drop the old entries of the junctions solved again and of nodes that are gone
    net["report"] = [r for r in net["report"] if not (r["kind"] in ("junction", "junction_invalid", "corner_flat") and (ids is None or r["node"] in ids or r["node"] not in live))]
    for n in net["nodes"]:
        if ids is None or n["id"] in ids:
            a = arms.get(n["id"], [])
            res = _solve([x[2] for x in a], net["options"].get("miter_limit", DEFAULTS["miter_limit"]))
            for (s, e, _), t, m, c in zip(a, res["trims"], res["ends"], res["cover"]):  # the arm frame of a b end is the street frame turned round
                s["trim_" + e], s["mouth_" + e] = t, list(m) if e == "a" else [-m[0], -m[1]]
                s["cover_" + e] = sorted(c if e == "a" else [[-hi, -lo] for lo, hi in c])
            n["polygon_valid"] = res["valid"]
            n["polygon"] = [list(p) for p in res["polygon"]]  # an invalid junction gets its fallback hull
            kh = lambda i: templates.kerb_height(a[i][0]["template"])
            n["corners"] = [{"streets": [a[i][0]["id"] for i in b["arms"]], "chain": [list(p) for p in b["chain"]], "width": b["width"],
                             "ends": [list(m) for m in b["ends"]], "kerb": max(kh(i) for i in b["arms"])} for b in res["bands"]]
            net["report"] += [{"kind": "corner_flat", "node": n["id"], "streets": [a[i][0]["id"] for i in f], "at": [n["x"], n["z"]],
                               "msg": "the sidewalks of the two streets cannot meet here: the corner stays at road level"} for f in res["flat"]]
            if not res["valid"]:
                net["report"].append({"kind": "junction_invalid", "node": n["id"], "at": [n["x"], n["z"]], "msg": "the junction does not fit inside its arms"})
            net["report"] += [{"kind": "junction", "node": n["id"], "msg": m} for m in res["warnings"]]


def _cluster(net, eaten, miter, gap):
    """Crossings that lie within `cluster` of each other are one junction, locked or not. A locked piece that its two
    junctions eat, at most `cluster` long, with no interior point, joins its end nodes; each group becomes one node at the mean
    position. Streets between nodes of one group collapse. A group is refused if a move is longer than `cluster`, if a street
    would be a loop that is not such a piece, or if two arms would be closer than the miter angle.
    ponytail: a piece with an interior point is not merged (the point is locked), a rule for it if drawn corners need it."""
    deg = {}
    for s in net["streets"]:
        for k in ("node_a", "node_b"):
            deg[s[k]] = deg.get(s[k], 0) + 1
    near = [s for s in net["streets"] if s["locked"] and len(s["points"]) == 2 and eaten(s) and length(s["points"]) <= gap and min(deg[s["node_a"]], deg[s["node_b"]]) > 1 and max(deg[s["node_a"]], deg[s["node_b"]]) > 2 and s["node_a"] != s["node_b"]]
    parent = {}

    def find(k):
        parent.setdefault(k, k)
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k
    for s in near:
        a, b = sorted((find(s["node_a"]), find(s["node_b"])))
        parent[b] = a
    groups = {}
    for k in sorted(parent):
        groups.setdefault(find(k), []).append(k)
    nodes, gone, moved = network.node_map(net), set(), set()
    plans = []
    for keep, ids in sorted(groups.items()):
        pts = [(nodes[i]["x"], nodes[i]["z"]) for i in ids]
        x, z = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        loops = [s for s in net["streets"] if s["node_a"] in ids and s["node_b"] in ids]
        far = max(dist(p, (x, z)) for p in pts)
        heads = [math.atan2(t["points"][i][1] - z, t["points"][i][0] - x) for t in net["streets"] if t not in loops
                 for k, i in (("node_a", 1), ("node_b", -2)) if t[k] in ids]
        angle = lambda p, q: abs((p - q + math.pi) % (2 * math.pi) - math.pi)
        why = ("a move longer than the cluster distance" if far > gap else "a street between the nodes that is not a short eaten piece" if any(s not in near for s in loops)
               else "two arms would be closer than the miter angle" if any(angle(p, q) < miter for i, p in enumerate(heads) for q in heads[i + 1:]) else None)
        if why:
            net["report"].append({"kind": "merge_refused", "nodes": ids, "at": [x, z], "msg": why})
        else:
            plans.append((keep, ids, x, z, far, {s["id"] for s in loops}))
    for keep, ids, x, z, far, collapsed in plans:  # apply after all decisions, so the groups do not depend on each other's order
        net["streets"] = [s for s in net["streets"] if s["id"] not in collapsed]
        net["nodes"] = [n for n in net["nodes"] if n["id"] == keep or n["id"] not in ids]
        nodes[keep].update(x=x, z=z, locked=any(nodes[i]["locked"] for i in ids))
        for t in net["streets"]:
            for k, end in (("node_a", 0), ("node_b", -1)):
                if t[k] in ids:
                    t[k], t["points"][end] = keep, [x, z]
                    moved |= {t["node_a"], t["node_b"]}
        gone |= set(ids) - {keep}
        net["report"].append({"kind": "cluster", "nodes": ids, "into": keep, "at": [x, z], "streets": sorted(collapsed), "move": far})
    return moved - gone


def solve_network(net):
    """Solve all junctions. Close crossings are one junction. A street that its two junctions eat is merged away if free, else reported."""
    net["report"] = [r for r in net["report"] if r["kind"] not in SOLVE_KINDS]
    solve_nodes(net)
    eaten = lambda s: s["trim_a"] + s["trim_b"] >= length(s["points"])
    miter = 2 * math.asin(1 / net["options"].get("miter_limit", DEFAULTS["miter_limit"]))  # arms closer than this make a gore, not a corner
    while again := _cluster(net, eaten, miter, net["options"].get("cluster", DEFAULTS["cluster"])):  # a merge moves arms and changes trims nearby: look again until nothing merges
        rename_pieces(net)
        solve_nodes(net, again)
    for s in [s for s in sorted(net["streets"], key=lambda s: s["id"]) if eaten(s)]:  # one pass: only the streets eaten before any merge
        nodes = network.node_map(net)
        a, b = nodes[s["node_a"]], nodes[s["node_b"]]
        if a is b or s["locked"] or a["locked"] or b["locked"]:
            continue
        if any({t["node_a"], t["node_b"]} == {a["id"], b["id"]} for t in net["streets"] if t is not s):  # it would become a loop of length 0
            net["report"].append({"kind": "merge_refused", "street": s["id"], "nodes": [a["id"], b["id"]], "at": [(a["x"] + b["x"]) / 2, (a["z"] + b["z"]) / 2],
                                  "msg": "a second street joins the two nodes"})
            continue
        deg = lambda n: sum(n["id"] in (t["node_a"], t["node_b"]) for t in net["streets"])
        x, z = (b["x"], b["z"]) if deg(a) == 1 < deg(b) else (a["x"], a["z"]) if deg(b) == 1 < deg(a) else ((a["x"] + b["x"]) / 2, (a["z"] + b["z"]) / 2)  # a dead-end stub goes without moving its junction
        heads = []  # heading of every other arm at the merged node
        for t in net["streets"]:
            for k, i in (("node_a", 1), ("node_b", -2)):
                if t is not s and t[k] in (a["id"], b["id"]):
                    heads.append(math.atan2(t["points"][i][1] - z, t["points"][i][0] - x))
        gap = lambda p, q: abs((p - q + math.pi) % (2 * math.pi) - math.pi)
        if any(gap(p, q) < miter for i, p in enumerate(heads) for q in heads[i + 1:]):
            net["report"].append({"kind": "merge_refused", "street": s["id"], "nodes": [a["id"], b["id"]], "at": [x, z], "msg": "two arms would be closer than the miter angle"})
            continue
        if any(len(t["points"]) == 2 and dist((x, z), t["points"][-1 if t["node_a"] in (a["id"], b["id"]) else 0]) <= EPS for t in net["streets"] if t is not s and {t["node_a"], t["node_b"]} & {a["id"], b["id"]}):
            net["report"].append({"kind": "merge_refused", "street": s["id"], "nodes": [a["id"], b["id"]], "at": [x, z], "msg": "a street of the two nodes would have no length"})
            continue
        a["x"], a["z"] = x, z
        net["nodes"].remove(b)
        net["streets"].remove(s)
        near = {a["id"]}
        for t in net["streets"]:
            for k, end in (("node_a", 0), ("node_b", -1)):
                t[k] = a["id"] if t[k] == b["id"] else t[k]
                if t[k] == a["id"]:
                    t["points"][end] = [x, z]
                    near |= {t["node_a"], t["node_b"]}
        net["report"].append({"kind": "merge_junctions", "street": s["id"], "nodes": [a["id"], b["id"]], "into": a["id"], "at": [x, z],
                              "source": s["provenance"].get("source", s["id"]), "points": s["points"]})  # area._shrink keeps the stretch: it is a node now, not a cut
        rename_pieces(net)
        solve_nodes(net, near)
    nodes = network.node_map(net)
    for s in net["streets"]:  # what is still eaten after the merges (the merges change trims, so this is a second look)
        if eaten(s):
            a, b = nodes[s["node_a"]], nodes[s["node_b"]]
            net["report"].append({"kind": "infeasible", "street": s["id"], "length": length(s["points"]), "trim_a": s["trim_a"], "trim_b": s["trim_b"],
                                  "nodes": [a["id"], b["id"]], "at": [[a["x"], a["z"]], [b["x"], b["z"]]]})
    net["report"] += _overlaps(net)
    net["report"] = [json.loads(x) for x in sorted({json.dumps(r) for r in net["report"]})]  # a re-solve can say the same twice
    return net


def rename_pieces(net):
    """A piece id is <source>@<node a>..<node b>. After a merge it can name a node that is gone: such a piece gets the id of its nodes now.
    A piece that only lost or gained a neighbour keeps its id (a split keeps the id on one part). Two pieces that end with the same id keep
    the smaller old id as it is and get #<n> on the others."""
    nodes = {n["id"] for n in net["nodes"]}

    def stale(s):
        rest = re.sub(r"(#\d+)?'*$", "", s["id"].split("@", 1)[1])
        cuts = [m.start() for m in re.finditer(r"\.\.", rest)]
        return not any(rest[:c] in nodes and rest[c + 2:] in nodes for c in cuts)
    old = [s for s in net["streets"] if s["provenance"].get("source") and s["id"].startswith(s["provenance"]["source"] + "@") and stale(s)]  # ids made by a build; an edit or a freeze names its own
    taken = {s["id"] for s in net["streets"]} - {s["id"] for s in old}
    want = {}
    for s in old:
        want.setdefault("%s@%s..%s" % (s["provenance"]["source"], s["node_a"], s["node_b"]), []).append(s)
    for new, group in sorted(want.items()):
        for k, s in enumerate(sorted(group, key=lambda s: s["id"])):
            s["id"] = new if k == 0 else "%s#%d" % (new, k)
            while s["id"] in taken:
                s["id"] += "'"
            taken.add(s["id"])


def _overlaps(net):
    """Street surfaces (in chunks) and junction polygons that share area but no node: two streets laid over each other. One "overlap" entry per
    pair of owners. Owners that meet at a node are N4's seams, not this. Also a "tight_curve" entry per street whose outer edge folds (a curve
    tighter than its half width: the strips there are triangles)."""
    surf, out, join = [], {}, {}
    for s in net["streets"]:  # nodes that an eaten street joins count as one ("infeasible" reports them)
        if strip_line(s) is None:
            g = join.get(s["node_a"], {s["node_a"]}) | join.get(s["node_b"], {s["node_b"]})
            join.update({k: g for k in g})
    near = lambda ids: set().union(*(join.get(k, {k}) for k in ids))
    for s in net["streets"]:
        line = strip_line(s)
        if line is None:
            continue
        left, right = templates.half_widths(s["template"])
        lo, ro = offset(line[0], left, line[1]), offset(line[0], -right, line[1])
        if any(dist(p, q) < 1e-9 for o in (lo, ro) for p, q in zip(o, o[1:])):
            out[s["id"]] = {"kind": "tight_curve", "street": s["id"], "msg": "the street curves tighter than its half width: its edge folds"}
        surf += [(lo[i:i + 7] + ro[i:i + 7][::-1], s["id"], near((s["node_a"], s["node_b"]))) for i in range(0, len(lo) - 1, 6)]
    surf += [([tuple(p) for p in n["polygon"]], n["id"], near((n["id"],))) for n in net["nodes"] if len(n.get("polygon", [])) >= 3]
    boxes, cell, grid = [bbox(p) for p, _, _ in surf], 50.0, {}
    for i, b in enumerate(boxes):
        n = (int(b[2] // cell) - int(b[0] // cell) + 1) * (int(b[3] // cell) - int(b[1] // cell) + 1)
        if n > MAX_CELLS:  # one malformed surface must not fill memory (the streets v2 audit, S-6: 1e10 cells, 135 GB)
            out["unchecked", surf[i][1]] = {"kind": "overlap_unchecked", "owner": surf[i][1], "cells": n, "at": list(surf[i][0][0]),
                                            "msg": "a surface of %.0f m by %.0f m is not checked for overlaps" % (b[2] - b[0], b[3] - b[1])}
            continue
        for u in range(int(b[0] // cell), int(b[2] // cell) + 1):
            for v in range(int(b[1] // cell), int(b[3] // cell) + 1):
                grid.setdefault((u, v), []).append(i)
    for c in grid.values():
        for x, i in enumerate(c):
            for j in c[x + 1:]:
                (P, a, na), (Q, b, nb) = surf[i], surf[j]
                if a != b and not na & nb and (min(a, b), max(a, b)) not in out and overlap(P, Q):
                    out[min(a, b), max(a, b)] = {"kind": "overlap", "owners": sorted((a, b)), "nodes": sorted(na | nb), "at": list(P[0]),
                                                 "msg": "two street surfaces lie over each other"}
    return list(out.values())
