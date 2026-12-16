"""Mode G1: a street network inside a closed outline.

A pattern makes candidate streets (grid lines clipped to the outline). The candidates, the outline
street and the drawn streets go through the N1 build in one call. Drawn streets and the outline are
locked and win. Generated streets are unlocked: the generator leaves out stretches that run parallel
and close to a locked street, and drops a street that a junction eats. It never touches a locked one.

Two street ends on the outline closer than a tenth of a block: the shorter street is left out ("gen_crowded").
Every cut removes a stretch of a grid line. After a round of cuts the network is built again from the lines that are left (named <line>~<j> when
a line is cut in pieces), so a node that only a cut street made is gone, and the round repeats until a build needs no cut. The reports keep
the piece ids of the round in which the cut was made.
After the build the generator cleans up (plan 0.8: no dead end that no command asked for). A generated arm that meets a locked street
(drawn or outline) at less than `min_cross_angle` degrees is cut back to its last junction ("gen_shallow"). Then every generated piece
that ends in a dead end is cut back to its last junction, until none is left ("gen_deadend"). With the outline street off, a generated
end on the outline is the open edge and stays. Each report has the street id and the length removed. Locked streets are never cut. When no generated street is left, the report has one "gen_none" with the pattern, the number of candidates and the reason.

Options (all in `options` of the area): outline_street (true), outline_template ("collector"),
pattern ("grid"), block ([a, b] m, or one number), angle (degrees, default: the longest outline
edge), origin (default: the centroid), template (one, or [a, b]; default "local_residential"),
min_spacing (default 0.6 times the block of the street's direction), min_piece (default 0.5 times
the smaller block), min_cross_angle (degrees, default 30). Grid family "a" runs along the angle and its lines are `block[0]` apart. Family
"b" runs across and its lines are `block[1]` apart. Line k lies k times that distance from the origin.
Ids: g:grid:<family>:<k>:<piece>, with .<j> added when a piece is cut again.

Patterns "radial" and "natural" (patterns.py) are made directly as geometry. Radial options: centre (default: the centroid), ring_spacing (100 m), spokes (default: the
fewest that give an arc of about ring_spacing between two spokes at the middle ring), spoke_split (true), plaza (radius of the empty centre and of ring 0, default half a
ring_spacing). Ids: g:radial:ring:<k>:<piece> (k is 0 for the plaza ring), g:radial:spoke:<j>:<piece> (j counts the angles of the finest division of the spokes).
The seed (all patterns) changes the generated streets and their ids: an edit whose target is a generated id outside a freeze is then missed (edit_missed). Freeze the part first or make the edit again.
Natural options: block (90 m), seed (1), regularity (0 to 1, default 0.5), bend (0.15). Ids: g:natural:<p>|<q> for the edge between the two points p and q (the lattice cells
they come from), with :<piece> added when the outline cuts the edge in several pieces. For natural, min_piece is a quarter of a block and min_spacing is 0.24 of a block.
"""
import math

from . import build, patterns
from .geom import dist, length, nearest, seg_isect
from .geom import point_at as _at, sub_line as _sub

DEFAULTS = {"outline_street": True, "outline_template": "collector", "pattern": "grid", "block": [100.0, 70.0], "angle": None, "origin": None,
            "template": "local_residential", "min_spacing": None, "min_piece": None, "min_cross_angle": 30.0,
            "centre": None, "ring_spacing": 100.0, "spokes": None, "spoke_split": True, "plaza": None, "seed": 1, "regularity": 0.5, "bend": 0.15,
            "market": 0.0, "gates": None, "straightness": 0.7, "jitter": 0.3, "four_way": 0.25}
PARALLEL = math.radians(20)


def canonical_outline(pts):
    """Counter-clockwise, no repeated point, starting at the smallest point: the same shape gives the same list."""
    p = []
    for q in pts:
        q = (float(q[0]), float(q[1]))
        if not p or q != p[-1]:
            p.append(q)
    if len(p) > 1 and p[0] == p[-1]:
        p.pop()
    if len(p) < 3 or abs(_area(p)) < 1e-9:
        raise ValueError("the outline needs three points that enclose an area")
    if _area(p) < 0:
        p.reverse()
    for i in range(len(p)):
        for j in range(i + 2, len(p)):
            if (i, j) != (0, len(p) - 1) and seg_isect(p[i], p[i + 1], p[j], p[(j + 1) % len(p)]):
                raise ValueError("the outline crosses itself")
    i = p.index(min(p))
    return p[i:] + p[:i]


def _area(p):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1])) / 2


def centroid(p):
    a = _area(p) * 6
    pairs = list(zip(p, p[1:] + p[:1]))
    return (sum((u[0] + v[0]) * (u[0] * v[1] - v[0] * u[1]) for u, v in pairs) / a,
            sum((u[1] + v[1]) * (u[0] * v[1] - v[0] * u[1]) for u, v in pairs) / a)


def clip(poly, o, u):
    """The parts of the line o + t*u inside the polygon, in order along the line, as (start, end) points.
    A vertex on the line counts as on its left side, so each crossing is counted once."""
    n = (-u[1], u[0])
    d = [(p[0] - o[0]) * n[0] + (p[1] - o[1]) * n[1] for p in poly]
    hits = []
    for i, p in enumerate(poly):
        q = poly[(i + 1) % len(poly)]
        if (d[i] >= 0) != (d[(i + 1) % len(poly)] >= 0):
            f = d[i] / (d[i] - d[(i + 1) % len(poly)])
            pt = (p[0] + f * (q[0] - p[0]), p[1] + f * (q[1] - p[1]))
            hits.append(((pt[0] - o[0]) * u[0] + (pt[1] - o[1]) * u[1], pt))
    hits.sort()
    return [(a[1], b[1]) for a, b in zip(hits[::2], hits[1::2]) if b[0] - a[0] > 1e-9]


def grid(poly, o):
    """Candidate streets: both families of lines through the origin, clipped to the outline."""
    th = math.radians(o["angle"])
    u, n = (math.cos(th), math.sin(th)), (-math.sin(th), math.cos(th))
    out = []
    for fam, along, across, step, tpl in (("a", u, n, o["block"][0], o["template"][0]), ("b", n, u, o["block"][1], o["template"][1])):
        proj = [(p[0] - o["origin"][0]) * across[0] + (p[1] - o["origin"][1]) * across[1] for p in poly]
        for k in range(math.ceil(min(proj) / step), math.floor(max(proj) / step) + 1):
            base = (o["origin"][0] + k * step * across[0], o["origin"][1] + k * step * across[1])
            for i, (a, b) in enumerate(clip(poly, base, along)):
                if nearest(poly + poly[:1], ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))[0] > 1e-6:  # a line along an outline edge is the outline
                    out.append({"name": "g:grid:%s:%d:%d" % (fam, k, i), "points": [a, b], "template": tpl, "step": step})
    return out


PATTERNS = {"grid": grid, "radial": patterns.radial, "natural": patterns.natural, "organic": patterns.organic}  # a pattern is f(outline, options) -> [{"name", "points", "template", "step"}]


def _too_close(pts, s, refs, gap):
    """True if the point at distance s along pts is closer than `gap` to a reference line that runs parallel to it there.
    The nearest point of a reference line decides. At a vertex both segments are nearest, and either one may be parallel."""
    p, q = _at(pts, max(s - 0.01, 0)), _at(pts, s + 0.01)
    u, x = (q[0] - p[0], q[1] - p[1]), _at(pts, s)
    for ref in refs:
        d = [nearest(ref[j:j + 2], x)[0] for j in range(len(ref) - 1)]
        if min(d) < gap:
            for j, dj in enumerate(d):
                v = (ref[j + 1][0] - ref[j][0], ref[j + 1][1] - ref[j][1])
                if dj <= min(d) + 1e-9 and abs(u[0] * v[1] - u[1] * v[0]) <= math.sin(PARALLEL) * math.hypot(*u) * math.hypot(*v):
                    return True
    return False


def _cut(pts, refs, gap, zone=None):
    """The pieces of pts that remain after the stretches are left out where it runs parallel to a reference line and closer than `gap`, or where
    zone(point) is true (the frozen area)."""
    L = length(pts)
    n = max(2, math.ceil(L / min(gap / 6, max(2.0, L / 400))))  # every 2 m: where two reference segments are almost as near, the parallel one is nearest on a short stretch only
    out = lambda s: _too_close(pts, s, refs, gap) or (zone is not None and zone(_at(pts, s)))
    bad = [out(L * i / n) for i in range(n + 1)]
    keep, start = [], None if bad[0] else 0.0
    for i in range(n):
        if bad[i] != bad[i + 1]:
            a, b = L * i / n, L * (i + 1) / n
            for _ in range(30):  # where between the two samples the state changes
                m = (a + b) / 2
                a, b = (m, b) if out(m) == bad[i] else (a, m)
            if bad[i]:
                start = (a + b) / 2
            else:
                keep.append((start, (a + b) / 2))
                start = None
    if start is not None:
        keep.append((start, L))
    return [_sub(pts, a, b) for a, b in keep if b - a > 1e-6]


def _options(poly, opt):
    o = dict(DEFAULTS, **{k: v for k, v in opt.items() if k in DEFAULTS})
    if o["pattern"] not in PATTERNS:
        raise ValueError("unknown pattern %r, have: %s" % (o["pattern"], ", ".join(PATTERNS)))
    if o["pattern"] == "radial":
        o["block"] = [o["ring_spacing"]] * 2  # the size that min_piece and the crowded ends are measured in
        o["plaza"] = 0.5 * o["ring_spacing"] if o["plaza"] is None else float(o["plaza"])
        o["centre"] = list(centroid(poly) if o["centre"] is None else (float(o["centre"][0]), float(o["centre"][1])))
    elif o["pattern"] == "natural" and "block" not in opt:
        o["block"] = 90.0
    elif o["pattern"] == "organic":
        o["block"] = opt.get("block", 80.0)
        o["template"] = opt.get("template", ["local_residential", "alley"])
    o["block"] = [float(b) for b in (o["block"] if isinstance(o["block"], (list, tuple)) else [o["block"]] * 2)]
    if len(o["block"]) != 2 or min(o["block"]) <= 0 or o["ring_spacing"] <= 0:
        raise ValueError("block and ring_spacing need positive numbers")
    if o["pattern"] == "natural" and not 0 <= o["regularity"] <= 1:
        raise ValueError("regularity goes from 0 to 1")
    if o["angle"] is None and o["pattern"] == "grid":
        i = max(range(len(poly)), key=lambda i: dist(poly[i], poly[(i + 1) % len(poly)]))
        a, b = poly[i], poly[(i + 1) % len(poly)]
        o["angle"] = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]) % math.pi)
    o["origin"] = list(centroid(poly) if o["origin"] is None else (float(o["origin"][0]), float(o["origin"][1])))
    o["template"] = list(o["template"]) if isinstance(o["template"], list) else [o["template"]] * 2
    o["min_piece"] = (0.25 if o["pattern"] in ("natural", "organic") else 0.5) * min(o["block"]) if o["min_piece"] is None else float(o["min_piece"])
    return o


def _crossings(poly, drawn):
    """Where the drawn streets cross the outline."""
    return [h[2] for d in drawn for p, q in zip(d, d[1:]) for a, b in zip(poly, poly[1:] + poly[:1]) if (h := seg_isect(p, q, a, b))]


def _ring(poly, hits):
    """The outline as a closed line. Its two ends meet in the middle of the longest stretch between two meeting points on one edge,
    so they join flush: a degree-2 node at a corner would leave a gap there, and one near a junction would be pulled into it."""
    best = (-1.0,)
    for i, a in enumerate(poly):
        b = poly[(i + 1) % len(poly)]
        L = dist(a, b)
        ts = sorted({0.0, 1.0} | {dist(a, h) / L for h in hits if nearest([a, b], h)[0] < 1e-6})
        gap = max(zip(ts, ts[1:]), key=lambda g: g[1] - g[0])
        if (gap[1] - gap[0]) * L > best[0]:
            best = ((gap[1] - gap[0]) * L, i, (gap[0] + gap[1]) / 2)
    _, i, t = best
    a, b = poly[i], poly[(i + 1) % len(poly)]
    s = [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]
    return [s] + [list(p) for p in poly[i + 1:] + poly[:i + 1]] + [s]


def generate(area, frozen=None):
    """area = {"outline": [[x, z], ...], "streets": [drawn streets], "options": {...}}. Returns the network.
    frozen: a freeze.State. Its streets join the build as locked drawn streets; generation keeps out of its zone and restores it at the end."""
    poly = canonical_outline(area["outline"])
    drawn = [dict(d) for d in area.get("streets", [])]
    if any(d["name"] == "outline" or d["name"].startswith("g:") for d in drawn):
        raise ValueError("drawn street names 'outline' and 'g:...' are for the generator")
    opt = area.get("options", {})
    o = _options(poly, opt)
    lines = [[tuple(p) for p in d["points"]] for d in drawn]
    lines = [r if r <= r[::-1] else r[::-1] for r in lines]  # one direction, so rounding does not depend on how a street was drawn
    refs = lines + ([poly + poly[:1]] if o["outline_street"] else [])  # every locked street: the generator keeps its distance from them
    streets, short, report = [], [], []
    cands = PATTERNS[o["pattern"]](poly, dict(o, drawn=lines))  # organic starts its main lanes where drawn streets end
    for c in cands:
        gap = o["min_spacing"] if o["min_spacing"] is not None else 0.6 * c["step"]
        fz = frozen.refs(gap) if frozen else []
        pieces = _cut(c["points"], refs + fz, gap, frozen.zone if frozen else None) if refs or fz else [c["points"]]
        if sum(length(p) for p in pieces) < length(c["points"]) - 1e-6:
            report.append({"kind": "gen_spacing", "street": c["name"], "left_out": length(c["points"]) - sum(length(p) for p in pieces)})
        for j, p in enumerate(pieces):
            name = c["name"] if len(pieces) == 1 else "%s.%d" % (c["name"], j)
            if length(p) < o["min_piece"]:
                short.append(name)
            else:
                streets.append({"name": name, "points": [list(q) for q in p], "template": c["template"], "locked": False, "provenance": {"mode": "gen", "pattern": o["pattern"]}})
    ring = poly + poly[:1]
    ends = sorted((e, s["name"]) for s in streets for e in map(tuple, (s["points"][0], s["points"][-1])) if nearest(ring, e)[0] < 1e-6)
    left = {s["name"]: length(s["points"]) for s in streets}
    for i, (e, n) in enumerate(ends):  # two ends on the outline closer than a tenth of a block leave no room for their junctions: the shorter street goes
        for f, m in ends[i + 1:]:
            if n != m and n in left and m in left and dist(e, f) < 0.1 * min(o["block"]):
                gone = min((left[n], n), (left[m], m))[1]
                del left[gone]
                report.append({"kind": "gen_crowded", "street": gone})
    streets = [s for s in streets if s["name"] in left]
    if short:
        report.append({"kind": "gen_short", "count": len(short), "streets": sorted(short)})
    if o["outline_street"]:
        drawn.append({"name": "outline", "points": _ring(poly, [p for d in drawn + streets for p in (d["points"][0], d["points"][-1])] + _crossings(poly, lines)),
                      "template": o["outline_template"], "provenance": {"mode": "outline"}})
    opts = {k: v for k, v in opt.items() if k in build.DEFAULTS}
    if frozen:
        drawn = frozen.cut_drawn(drawn) + frozen.drawn()
    cand, acts = {s["name"]: s for s in streets}, []
    for _ in range(20):  # a cut leaves nodes that only the cut street made: build again from the lines that are left, until a build needs no cut
        net = build.build(drawn + list(cand.values()), **opts)
        net["report"] += report + acts
        had = {s["id"] for s in gen(net)}
        _prune(net)
        _clean(net, o, poly + poly[:1])
        if had <= {s["id"] for s in gen(net)}:  # nothing was cut: the network is fresh and clean
            break
        acts = [r for r in net["report"] if r["kind"].startswith("gen_") and r not in report]
        cand = _shrink(cand, net)
    if frozen:
        frozen.restore(net)
    if not gen(net):
        net["report"].append({"kind": "gen_none", "pattern": o["pattern"], "candidates": len(cands), "why": "the pattern made no street inside the outline: the block or ring_spacing is too large for it" if not cands
                              else "the pattern made %d candidate streets and the clean-up left none: the outline is too small or too thin for the block or ring_spacing" % len(cands)})
    net["options"]["area"] = {"outline": [list(p) for p in poly], "options": o}
    net["report"].sort(key=lambda r: str(sorted(r.items())))
    return net


def gen(net):
    return [s for s in net["streets"] if s["provenance"]["mode"] == "gen"]


def _shrink(cand, net):
    """The candidate lines without the stretches that the cleaning removed: each line is cut to the pieces of it that are left."""
    out, left = {}, {}
    for s in gen(net):
        left.setdefault(s["provenance"]["source"], []).append(s)
    for name, c in cand.items():
        pts, keep = [tuple(p) for p in c["points"]], []
        L, at = length(c["points"]), lambda p: _along(pts, p)
        for s in sorted(left.get(name, []), key=lambda s: at(s["points"][0])):
            a, b = sorted((at(s["points"][0]), at(s["points"][-1])))
            a, b = (0.0 if a < 1.0 else a), (L if b > L - 1.0 else b)
            if keep and a - keep[-1][1] < 1.0:
                keep[-1][1] = b
            else:
                keep.append([a, b])
        for j, (a, b) in enumerate(keep):
            n = name if keep == [[0.0, L]] else "%s~%d" % (name, j)
            piece = _sub(pts, a, b)
            if len(piece) > 1:  # a stretch that is only a point after the cut is no street
                out[n] = dict(c, name=n, points=[list(p) for p in piece])
    return out


def _along(pts, p):
    """The distance along a polyline to the point of it nearest to p."""
    _, j, t, _ = nearest(pts, p)
    return length(pts[:j + 1]) + t * dist(pts[j], pts[j + 1])


def _prune(net):
    """Generated streets give way. A generated street that its junctions eat is dropped. If a junction still does not fit, or a locked
    street is eaten, the shortest generated street at that problem is dropped, twice per node (more would eat every street that a locked
    problem touches; generate() builds again and looks again, so a problem that keeps a generated arm is not left). Two surfaces that lie over
    each other ("overlap") drop the shortest generated street of the two owners. Then the junctions are solved again. Locked streets are never touched; their problems stay in the report. A drop for a locked street that is eaten is "gen_crowded_locked"."""
    tried, why = {}, {}
    for _ in range(30):
        by_id = {s["id"]: s for s in net["streets"]}
        drop = {r["street"]: by_id[r["street"]] for r in net["report"] if r["kind"] == "infeasible" and not by_id[r["street"]]["locked"]}
        if not drop:
            groups = [([r["node"]], "gen_dropped") for r in net["report"] if r["kind"] == "junction_invalid"] + [(r["nodes"], "gen_crowded_locked") for r in net["report"] if r["kind"] == "infeasible"]
            groups += [(r["nodes"], "gen_overlap", r["owners"]) for r in net["report"] if r["kind"] == "overlap"]
            for g, kind, *own in sorted(groups):
                c = [s for s in net["streets"] if not s["locked"] and (s["node_a"] in g or s["node_b"] in g)]
                if own:  # an overlap: one of the two owners goes (a street, or a street of the junction)
                    c = [s for s in c if {s["id"], s["node_a"], s["node_b"]} & set(own[0])]
                if c and all(tried.get(n, 0) < 2 for n in g):
                    s = min(c, key=lambda s: (length(s["points"]), s["id"]))
                    drop[s["id"]], why[s["id"]] = s, kind
                    tried.update({n: tried.get(n, 0) + 1 for n in g})
        if not drop:
            return
        net["streets"] = [s for s in net["streets"] if s["id"] not in drop]
        used = {k for s in net["streets"] for k in (s["node_a"], s["node_b"])}
        net["nodes"] = [n for n in net["nodes"] if n["id"] in used]
        net["report"] += [{"kind": why.get(i, "gen_dropped"), "street": i, "length": length(s["points"])} for i, s in sorted(drop.items())]
        build.solve_network(net)


def _cuts(net, o, ring):
    """The generated streets to cut now, {id: report kind}. Shallow arms first; the dead ends only when there are none."""
    at = {}
    for s in sorted(net["streets"], key=lambda s: s["id"]):
        at.setdefault(s["node_a"], []).append((s, 0))
        at.setdefault(s["node_b"], []).append((s, -1))
    pos = {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}

    def heading(n, s, e):
        p, q = s["points"][e], s["points"][1 if e == 0 else -2]
        return math.atan2(q[1] - p[1], q[0] - p[0])

    def chain(n, s):
        """The streets from node n along s, through nodes where only two streets meet, as far as they are generated."""
        out = []
        while s not in out:
            out.append(s)
            n = s["node_b"] if s["node_a"] == n else s["node_a"]
            nxt = [t for t, _ in at[n] if t is not s]
            if len(at[n]) != 2 or len(nxt) != 1 or nxt[0]["locked"]:
                break
            s = nxt[0]
        return out

    shallow, dead, tol = {}, {}, math.radians(o["min_cross_angle"])
    for n, arms in at.items():
        for s, e in arms:
            if not s["locked"] and any(t["locked"] and abs((heading(n, s, e) - heading(n, t, f) + math.pi) % (2 * math.pi) - math.pi) < tol for t, f in arms):
                shallow.update({c["id"]: "gen_shallow" for c in chain(n, s)})
        s = arms[0][0]
        if len(arms) == 1 and not s["locked"] and (o["outline_street"] or nearest(ring, pos[n])[0] > net["options"].get("merge", build.DEFAULTS["merge"])):
            dead.update({c["id"]: "gen_deadend" for c in chain(n, s)})
    return shallow or dead


def _clean(net, o, ring):
    """Cut the generated streets that end in a dead end or meet a locked street at a shallow angle. A cut can make a new dead
    end, so look again until none is left (each round removes streets, so it ends). The junctions are solved again after the cuts."""
    while True:
        cut = False
        while ids := _cuts(net, o, ring):
            by = {s["id"]: s for s in net["streets"]}
            net["report"] += [{"kind": k, "street": i, "length": length(by[i]["points"])} for i, k in sorted(ids.items())]
            net["streets"] = [s for s in net["streets"] if s["id"] not in ids]
            used = {k for s in net["streets"] for k in (s["node_a"], s["node_b"])}
            net["nodes"] = [n for n in net["nodes"] if n["id"] in used]
            cut = True
        if not cut:
            return
        build.solve_network(net)
