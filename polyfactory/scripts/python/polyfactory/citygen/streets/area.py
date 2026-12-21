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
(drawn or outline) at less than `min_cross_angle` degrees is cut back to its last junction ("acute_join"); the junction solve keeps
junctions valid down to 20 degrees, the default. Then every generated piece
that ends in a dead end is cut back to its last junction, until none is left ("gen_deadend"). A street that its pattern marks as a dead end
(organic courtyard lanes, option dead_ends; provenance "dead_end": true) keeps its dead end. With the outline street off, a generated
end on the outline is the open edge and stays. Each report has the street id and the length removed. Locked streets are never cut. When no generated street is left, the report has one "gen_none" with the pattern, the number of candidates and the reason. An organic market square that does not fit is made smaller or left out, with a "gen_market" entry. A flow fan whose roundabout is not in the network, wholly or half, has a "gen_fan" entry with why.

Options (all in `options` of the area): outline_street (true), outline_template ("collector"),
pattern ("grid"), block ([a, b] m, or one number), angle (degrees, default: the longest outline
edge), origin (default: the centroid), template (one, or [a, b]; default "local_residential"),
min_spacing (default 0.6 times the block of the street's direction), min_piece (default 0.5 times
the smaller block), min_cross_angle (degrees, default 20). Grid family "a" runs along the angle and its lines are `block[0]` apart. Family
"b" runs across and its lines are `block[1]` apart. Line k lies k times that distance from the origin.
Ids: g:grid:<family>:<k>:<piece>, with .<j> added when a piece is cut again.
Irregular grids: skew (degrees, under 80) turns family b from 90 degrees to 90 + skew; block_jitter (0 to 1) moves each line by up to
plus or minus half of block_jitter times its spacing, seeded per line by seed; drop (0 to 1, N7) leaves out each stretch of a family b line
between two neighbouring family a lines with that chance (seeded), so the two blocks are one and the crossings are T junctions (not with follow).
Axis from a road (grid only): angle "road" or "road:<x>" takes the axis from a drawn street, the nearest to the zone centroid (x: only
the streets whose name, label or provenance osm_name is x), as the chord direction over one block around the point nearest the centroid.
origin "road" puts that point on a family a line, so one grid line lies on the road. follow (true) makes a grid that follows a curved
road: family a are offsets of the road, family b lines across it, each turning at most follow_turn (10) degrees from its neighbour.
Pattern "none" makes no streets (a park, a square, water): as a zone it keeps the zones below it out.

Zones (N6): {"zones": [{"id", "outline", "pattern", "options", "priority"}], "streets": [...], "options": {...}}. One call makes all zones.
Each zone has its own options (as above). A zone of higher priority cuts the candidates of lower ones (a tie goes to the smaller id, so
the order of the list does not matter). A top-level "outline" with zones is the zone "base" below all others. The ids carry the zone:
g:<zone>:grid:a:3:0. The zone borders are cut into "outer" pieces (no other zone on the far side) and "seam" pieces; a stretch shared by
two zones belongs to the higher one, so it is never made twice. outline_street (default true) makes the outer pieces of a zone streets
(ids outline:<zone>:<j>), seam_street (default false) its seam pieces. The top-level options are the options of the zone "base" and
the build options (snap, merge).
Seam join: a generated end on a seam joins a street of another zone (continue, snap, jog or extend; see _seam_join), within seam_join (default the
larger block). A grid zone without an origin takes the origin near its centroid that puts the most lines onto the streets of higher zones at its
border (_phase), so the streets of two zones face each other and continue across the seam. Each join is a "seam_join" report entry; an end that finds nothing is "seam_open" and the clean-up cuts it back.
One build and one clean-up follow for all zones, with one report. With the outline street off, an end on an outer piece stays open.
Example:
  {"zones": [{"id": "old", "outline": [[0, 0], [400, 0], [400, 300], [0, 300]], "pattern": "grid", "priority": 1,
              "options": {"angle": "road:main", "origin": "road", "block": [90, 70], "outline_street": false}},
             {"id": "new", "outline": [[400, 0], [800, 0], [800, 300], [400, 300]], "pattern": "grid",
              "options": {"angle": 20, "skew": 10, "block_jitter": 0.2, "block": [110, 80], "outline_street": false}}],
   "streets": [{"name": "main", "points": [[0, 150], [800, 190]], "template": "collector"}]}

Patterns "radial" and "natural" (patterns.py) are made directly as geometry. Radial options: centre (default: the centroid), ring_spacing (100 m), spokes (default: the
fewest that give an arc of about ring_spacing between two spokes at the middle ring), spoke_split (true), plaza (radius of the empty centre and of ring 0, default half a
ring_spacing). Ids: g:radial:ring:<k>:<piece> (k is 0 for the plaza ring), g:radial:spoke:<j>:<piece> (j counts the angles of the finest division of the spokes).
The seed (all patterns) changes the generated streets and their ids: an edit whose target is a generated id outside a freeze is then missed (edit_missed). Freeze the part first or make the edit again.
Natural (N6c, Hannes 2026-12-17) is the flow pattern (patterns.flow): long streets side by side along a smooth field, linked by fewer cross
streets. Options: block ([across, along], default [70, 170]; one number B is [0.6 B, 1.7 B]), angle, curvature (10 degrees per 100 m), links (0.8),
four_way (0.25), jitter (0.3), seed (1), fans (points where streets fan out from a small roundabout); see patterns.flow.
Ids: g:natural:flow:<k>, g:natural:link:<n>, g:natural:fan:<n>. Open space inside a flow zone (a lawn, N6d) is the option lawns (a list of
polygons): no street runs into a lawn, and the curving streets that pass it bound it, as the paths round a lawn in the Prater. A zone of pattern
"none" with seam_street true also keeps a place open, but its border street follows the polygon (hard corners).
"cells": true gives the old Voronoi cells instead (Hannes: "not how streets look"; kept because the block and lot checks use its odd corners).
Cells options: block (90 m), seed (1), regularity (0 to 1, default 0.5), bend (0.15). Ids: g:natural:<p>|<q> for the edge between the two points p and q (the lattice cells
they come from), with :<piece> added when the outline cuts the edge in several pieces. For natural, min_piece is a quarter of the smaller block.
"""
import math
import random
import re

from . import build, network, patterns, templates
from .geom import clip_line, dist, inside, length, nearest, offset, seg_isect
from .geom import point_at as _at, sub_line as _sub

DEFAULTS = {"outline_street": True, "outline_template": "collector", "pattern": "grid", "block": [100.0, 70.0], "angle": None, "origin": None,
            "template": "local_residential", "min_spacing": None, "min_piece": None, "min_cross_angle": 20.0,
            "skew": 0.0, "block_jitter": 0.0, "drop": 0.0, "follow": False, "follow_turn": 10.0, "seam_street": False, "seam_join": None,
            "centre": None, "ring_spacing": 100.0, "spokes": None, "spoke_split": True, "plaza": None, "seed": 1, "regularity": 0.5, "bend": 0.15,
            "market": 0.0, "gates": None, "straightness": 0.7, "jitter": 0.3, "four_way": 0.25, "curvature": 10.0, "links": 0.8, "cells": False,
            "squares": None, "seam_dead_ends": True, "dead_ends": 0.0, "fans": None, "lawns": None, "guides": None}
PARALLEL = math.radians(20)
SNAP_SEAM = 0.25  # a seam end snaps to a street of another zone within this many (smaller) blocks
CONTINUE = math.radians(30)  # a seam end goes on into a facing end of another zone through a bend of at most this (N6c; the common real seam)
KEEP_NEAR = 5.0  # a kept seam dead end is the dead end within this distance of its point (the build moves a node by a metre or two)
DEAD_GAP = 6.0  # N8: a seam end nearer than this to the street it would join always joins it (a dead end that close is a street that was left out by mistake)
SEAM_NEAR = 0.25  # B-1: a kept dead end lies within this many (smaller) blocks of a seam, and runs at most one (larger) block to the next junction
BESIDE = 0.4  # an extend may run beside a parallel street of another zone at this many blocks: a narrow block, not a gap where the clean-up cuts the street away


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
    """Candidate streets: both families of lines through the origin, clipped to the outline. Family b runs at 90 + skew degrees to family a.
    block_jitter moves line k by up to +-block_jitter / 2 of its spacing (seeded per family and line)."""
    if o["follow"]:
        return _follow(poly, o)
    th, sk, J = math.radians(o["angle"]), math.radians(o["skew"]), o["block_jitter"]
    u, n = (math.cos(th), math.sin(th)), (-math.sin(th), math.cos(th))
    v = (math.cos(th + math.pi / 2 + sk), math.sin(th + math.pi / 2 + sk)) if sk else n
    out, offs = [], []
    for fam, along, across, step, tpl in (("a", u, n, o["block"][0], o["template"][0]), ("b", v, (v[1], -v[0]) if sk else u, o["block"][1], o["template"][1])):
        proj = [(p[0] - o["origin"][0]) * across[0] + (p[1] - o["origin"][1]) * across[1] for p in poly]
        for k in range(math.ceil(min(proj) / step) - (J > 0), math.floor(max(proj) / step) + 1 + (J > 0)):
            off = k * step + (J * step * (random.Random("%s:%s:%d" % (o["seed"], fam, k)).random() - 0.5) if J else 0)
            offs += [(k, off)] if fam == "a" else []
            base = (o["origin"][0] + off * across[0], o["origin"][1] + off * across[1])
            for i, (a, b) in enumerate(_drop(clip(poly, base, along), offs, o, k, n) if fam == "b" and o["drop"] else clip(poly, base, along)):
                if nearest(poly + poly[:1], ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))[0] > 1e-6:  # a line along an outline edge is the outline
                    out.append({"name": "g:grid:%s:%d:%d" % (fam, k, i), "points": [a, b], "template": tpl, "step": step})
    return out


def _drop(parts, offs, o, k, n):
    """The parts of family b line k without the stretches between two neighbouring family a lines that the seed drops (each with the chance
    drop): a T junction instead of a crossing, as in the staggered Vienna grids (N7). The stretches beyond the first and last a line stay."""
    out = []
    for a, b in parts:
        f = lambda p: (p[0] - o["origin"][0]) * n[0] + (p[1] - o["origin"][1]) * n[1]  # the across coordinate of family a
        fa, fb = f(a), f(b)
        if abs(fb - fa) < 1e-9:
            out.append((a, b))
            continue
        cut = sorted(((x - fa) / (fb - fa), j) for j, x in offs if 0 < (x - fa) / (fb - fa) < 1)
        at = lambda t: a if t == 0 else b if t == 1 else (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        keep, start = [], 0.0
        for (t0, j0), (t1, j1) in zip(cut, cut[1:]):
            if random.Random("%s:drop:%d:%d" % (o["seed"], k, min(j0, j1))).random() < o["drop"]:
                if t0 > start:
                    keep.append((start, t0))
                start = t1
        keep.append((start, 1.0))
        out += [(at(x), at(y)) for x, y in keep if y > x]
    return out


def _follow(poly, o):
    """The grid that follows a curved road: family a are offsets of the road every block[0], family b are lines across the road every block[1]
    from the point of the road nearest the zone. Each b line is square to the road tangent there, but turns at most follow_turn degrees from its
    neighbour, so the grid turns slowly. The road is made longer at both ends along its end segments, so that it spans the zone."""
    R, (sa, sb) = [tuple(p) for p in o["road"]], o["block"]
    big = 2 * max(dist(p, q) for p in poly for q in poly)
    u0, u1 = _unit(R[1], R[0]), _unit(R[-2], R[-1])
    R = [(R[0][0] + big * u0[0], R[0][1] + big * u0[1])] + R + [(R[-1][0] + big * u1[0], R[-1][1] + big * u1[1])]
    s0, L = _along(R, o["origin"]), length(R)
    out = []
    for k in range(-math.ceil(big / sa), math.ceil(big / sa) + 1):
        for i, (_, pts) in enumerate(clip_line(poly, offset(R, k * sa))):
            out.append({"name": "g:grid:a:%d:%d" % (k, i), "points": pts, "template": o["template"][0], "step": sa})
    turn = math.radians(o["follow_turn"])
    first = None
    for side in (1, -1):
        prev = first  # the lines before line 0 turn from line 0
        for j in range(0 if side == 1 else -1, side * (math.ceil(L / sb) + 1), side):
            s = s0 + j * sb
            if not 0 < s < L:
                break
            t = _unit(_at(R, max(s - sb / 2, 0)), _at(R, min(s + sb / 2, L)))
            a = math.atan2(t[1], t[0])
            if prev is not None:
                a = prev + max(-turn, min(turn, (a - prev + math.pi) % (2 * math.pi) - math.pi))
            prev, p, w = a, _at(R, s), (-math.sin(a), math.cos(a))
            first = a if first is None else first
            for i, (_, pts) in enumerate(clip_line(poly, [(p[0] - big * w[0], p[1] - big * w[1]), (p[0] + big * w[0], p[1] + big * w[1])])):
                out.append({"name": "g:grid:b:%d:%d" % (j, i), "points": pts, "template": o["template"][1], "step": sb})
    return out


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _unit(a, b):
    d = dist(a, b)
    return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)


def road(roads, poly, spec, h):
    """The drawn street that a grid takes its axis from: spec "road" is the drawn street nearest the zone centroid, "road:<x>" the nearest of
    those whose id, label or provenance osm_name is x. Returns (points, the point nearest the centroid, the tangent angle in degrees there):
    the direction of the chord between the points h before and h after it along the street."""
    c, want = centroid(poly), spec.split(":", 1)[1] if ":" in spec else None
    got = [pts for names, pts in roads if want is None or want in names]
    if spec.split(":", 1)[0] != "road" or not got:
        raise ValueError("grid axis %r: give \"road\" or \"road:<street id or name>\" of a drawn street; the drawn streets are: %s"
                         % (spec, ", ".join(sorted(n[0] for n, _ in roads)) or "none"))
    pts = min(got, key=lambda pts: (nearest(pts, c)[0], pts))
    q, s = nearest(pts, c)[3], _along(pts, c)
    t = _unit(_at(pts, max(s - h, 0)), _at(pts, min(s + h, length(pts))))
    return pts, q, math.degrees(math.atan2(t[1], t[0])) % 180


PATTERNS = {"grid": grid, "radial": patterns.radial, "natural": lambda poly, o: (patterns.natural if o["cells"] else patterns.flow)(poly, o), "organic": patterns.organic}  # a pattern is f(outline, options) -> [{"name", "points", "template", "step"}]
PATTERNS["none"] = lambda poly, o: []  # a zone without streets: a park, a square, water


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


def _options(poly, opt, roads=()):
    o = dict(DEFAULTS, **{k: v for k, v in opt.items() if k in DEFAULTS})
    if o["pattern"] not in PATTERNS:
        raise ValueError("unknown pattern %r, have: %s" % (o["pattern"], ", ".join(PATTERNS)))
    if o["pattern"] == "radial":
        o["block"] = [o["ring_spacing"]] * 2  # the size that min_piece and the crowded ends are measured in
        o["plaza"] = 0.5 * o["ring_spacing"] if o["plaza"] is None else float(o["plaza"])
        o["centre"] = list(centroid(poly) if o["centre"] is None else (float(o["centre"][0]), float(o["centre"][1])))
    elif o["pattern"] == "natural" and o["cells"] and "block" not in opt:
        o["block"] = 90.0
    elif o["pattern"] == "natural" and not o["cells"]:  # flow: [across, along]; one number is a block size
        b = opt.get("block", [70.0, 170.0])  # N6c [55, 150] was about twice as dense as the OSM park (audit N6)
        o["block"] = b if isinstance(b, (list, tuple)) else [0.6 * b, 1.7 * b]
    elif o["pattern"] == "organic":
        o["block"] = opt.get("block", 80.0)
        o["template"] = opt.get("template", ["local_residential", "alley"])
    o["block"] = [float(b) for b in (o["block"] if isinstance(o["block"], (list, tuple)) else [o["block"]] * 2)]
    if len(o["block"]) != 2 or min(o["block"]) <= 0 or o["ring_spacing"] <= 0:
        raise ValueError("block and ring_spacing need positive numbers")
    if o["pattern"] == "natural" and o["cells"] and not 0 <= o["regularity"] <= 1:
        raise ValueError("regularity goes from 0 to 1")
    if isinstance(o["angle"], str) or o["origin"] == "road" or o["follow"]:
        if o["pattern"] != "grid":
            raise ValueError("an axis from a road (angle road:..., origin road, follow) is for the grid pattern")
        pts, q, ang = road(roads, poly, o["angle"] if isinstance(o["angle"], str) else "road", min(o["block"]) / 2)
        o["road"], o["angle"] = [list(p) for p in pts], ang if isinstance(o["angle"], str) or o["angle"] is None else float(o["angle"])
        o["origin"] = list(q) if o["origin"] == "road" or o["follow"] else o["origin"]
    if not 0 <= o["block_jitter"] <= 1 or not 0 <= o["drop"] <= 1 or abs(o["skew"]) >= 80:
        raise ValueError("block_jitter and drop go from 0 to 1 and skew must stay under 80 degrees")
    if o["angle"] is None and o["pattern"] == "grid":
        i = max(range(len(poly)), key=lambda i: dist(poly[i], poly[(i + 1) % len(poly)]))
        a, b = poly[i], poly[(i + 1) % len(poly)]
        o["angle"] = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]) % math.pi)
    o["origin"] = list(centroid(poly) if o["origin"] is None else (float(o["origin"][0]), float(o["origin"][1])))
    o["template"] = list(o["template"]) if isinstance(o["template"], list) else [o["template"]] * 2
    o["min_piece"] = (0.25 if o["pattern"] in ("natural", "organic") else 0.5) * min(o["block"]) if o["min_piece"] is None else float(o["min_piece"])
    o["seam_join"] = max(o["block"]) if o["seam_join"] is None else float(o["seam_join"])
    if o["fans"]:  # sorted, so the order of the list does not change the network (N6d audit S-2); fan ids and gen_fan entries count in this order
        o["fans"] = sorted([float(p[0]), float(p[1])] for p in o["fans"])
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


def _zones(area):
    """The zones of an area, highest priority first (a tie goes to the smaller id, so the list order does not matter): [(id, outline, options,
    priority)]. A top-level outline is the zone "" (with no other zones, so the ids stay as they were) or "base" (with zones), below all zones."""
    zs = [("base" if area.get("zones") else "", area["outline"], area.get("options", {}), -math.inf)] if "outline" in area else []
    for z in area.get("zones", []):
        if not isinstance(z.get("id"), str) or not re.fullmatch(r"[A-Za-z0-9_-]+", z["id"]) or z["id"] == "base" or "outline" not in z:
            raise ValueError("a zone needs an id of letters, digits, _ and - (not 'base') and an outline: %r" % {k: v for k, v in z.items() if k != "outline"})
        zs.append((z["id"], z["outline"], dict(z.get("options", {}), **({"pattern": z["pattern"]} if "pattern" in z else {})), float(z.get("priority", 0))))
    if len({z[0] for z in zs}) < len(zs) or not zs:
        raise ValueError("an area needs an outline or zones, and zone ids must differ")
    return sorted(zs, key=lambda z: (-z[3], z[0]))


def _on(poly, p, tol=1.0):
    """True if p lies inside the polygon or within tol of its border."""
    return inside(poly, p) or nearest(poly + poly[:1], p)[0] <= tol


def _ring_cut(ring, out):
    """The pieces of a closed ring where out(point) is false; a piece across the start of the ring is one piece."""
    pieces = _cut(ring, [], 12.0, out)
    if len(pieces) > 1 and dist(pieces[0][0], ring[0]) < 1e-9 and dist(pieces[-1][-1], ring[-1]) < 1e-9:
        pieces = [pieces[-1] + pieces[0][1:]] + pieces[1:-1]
    return pieces


def _edges(Z):
    """The zone borders: [(zone, kind, piece)], kind "outer" (no other zone on the far side) or "seam". Each border point is tested 2 m to
    both sides. A border that has a zone of higher priority on either side is that zone's (so a shared border is one piece, of the higher zone)."""
    out = []
    for i, z in enumerate(Z):
        def probe(p, side):
            _, j, _, _ = nearest(z["ring"], p)
            u = _unit(z["ring"][j], z["ring"][j + 1])  # counter-clockwise: the outside is on the right
            return (p[0] + side * 2.0 * u[1], p[1] - side * 2.0 * u[0])
        others = [w["poly"] for w in Z if w is not z]
        for part in _ring_cut(z["ring"], lambda p: any(inside(w["poly"], probe(p, s)) for w in Z[:i] for s in (1, -1))):
            out += [(z, "outer", q) for q in _cut(part, [], 12.0, lambda p: any(inside(w, probe(p, 1)) for w in others))]
            out += [(z, "seam", q) for q in _cut(part, [], 12.0, lambda p: not any(inside(w, probe(p, 1)) for w in others))]
    return out


def _phase(poly, o, streets, higher):
    """The grid origin near the centroid that puts the most grid lines onto the streets of higher zones next to this zone: onto the ends that lie
    on this zone's border and point into it (within 25 degrees of the family), and onto the streets that run beside the border (within a block
    of it, within 25 degrees of the family, with an across spread under 0.2 step: a line turned further would cross the seam stretches). So the
    streets of the two zones face each other across the seam and continue, and no line runs close beside a street of the other zone, where the
    spacing rule would cut it and leave a gap. ponytail: one phase per family from the marks; a zone with seams at several angles gets the best
    fit, not a fit per seam."""
    th, sk = math.radians(o["angle"]), math.radians(o["skew"])
    u, n = (math.cos(th), math.sin(th)), (-math.sin(th), math.cos(th))
    v = (math.cos(th + math.pi / 2 + sk), math.sin(th + math.pi / 2 + sk)) if sk else n
    ends, segs = [], []
    for s in streets:
        P = [tuple(p) for p in s["points"]]
        for p, d in ((P[0], _unit(P[1], P[0])), (P[-1], _unit(P[-2], P[-1]))):
            q = (p[0] + 5 * d[0], p[1] + 5 * d[1])
            if inside(poly, q) and not any(inside(h, q) for h in higher):
                ends.append((p, d))
        segs += [(a, b) for a, b in zip(P, P[1:]) if dist(a, b) > 1.0]
    c, T, N = centroid(poly), [], []
    for along, across, step in ((u, n, o["block"][0]), (v, (v[1], -v[0]) if sk else u, o["block"][1])):
        par = lambda d, deg: abs(d[0] * along[1] - d[1] * along[0]) < math.sin(math.radians(deg))
        marks = [(_dot(p, across), 1.0) for p, d in ends if par(d, 25)]
        for a, b in segs:
            m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if par(_unit(a, b), 25) and abs(_dot(a, across) - _dot(b, across)) < 0.2 * step and _on(poly, m, step):
                marks.append((_dot(m, across), dist(a, b) / step))
        x0 = _dot(c, across)
        off = lambda a, b: (a - b + step / 2) % step - step / 2  # a - b, folded into one step
        score = lambda f: sum(w * max(0.0, 1 - abs(off(x, f)) / (0.2 * step)) for x, w in marks)
        f = max(sorted(x for x, _ in marks), key=score, default=x0)
        m = [(off(x, f), w) for x, w in marks if abs(off(x, f)) < 0.1 * step]
        f += sum(d * w for d, w in m) / sum(w for _, w in m) if m else 0.0
        T.append(x0 + off(f, x0))
        N.append(across)
    det = N[0][0] * N[1][1] - N[0][1] * N[1][0]
    return [(T[0] * N[1][1] - T[1] * N[0][1]) / det, (N[0][0] * T[1] - N[1][0] * T[0]) / det]


def _continue(s, e, zone, near, blk):
    """The continue join of the seam end e of s (see _seam_join): both streets are cut back by 0, a quarter, 3/8 or half a block (not past a junction) and
    joined by a cubic curve along their end directions. The shortest cut back is taken whose join turns by at most CONTINUE at every vertex and whose
    cut stretches and curve no other street meets or crosses. Returns (the other street's name, the gap) or None."""
    P = [tuple(p) for p in s["points"]]
    tail = lambda pts: pts if e == 0 else pts[::-1]  # the street from this end inwards
    for d0, m, T, f in sorted((dist(P[e], tuple(y[2][f])), y[0], y[2], f) for y in near(tuple(P[e]), 0.5 * blk, s["name"], zone(s)) if y[1] is not None for f in (0, -1)):
        if d0 > 0.5 * blk:
            break
        Q = [tuple(q) for q in T]
        A, B = tail(P), (Q if f == 0 else Q[::-1])
        others = [y[2] for x in (P[e], Q[f]) for y in near(x, 0.5 * blk, s["name"]) if y[0] != m]
        for l in sorted({0.0} | {min(k * blk, 0.4 * length(A), 0.4 * length(B)) for k in (0.25, 0.375, 0.5)}):
            p, q = _at(A, l), _at(B, l)
            u, v = _unit(_at(A, l + 1), p), _unit(_at(B, l + 1), q)  # out of each cut end
            g = dist(p, q)
            if g < 1e-6:
                continue
            a, b = (p[0] + u[0] * g / 3, p[1] + u[1] * g / 3), (q[0] + v[0] * g / 3, q[1] + v[1] * g / 3)
            bend = [tuple((1 - k) ** 3 * p[i] + 3 * (1 - k) ** 2 * k * a[i] + 3 * (1 - k) * k * k * b[i] + k ** 3 * q[i] for i in (0, 1)) for k in (0.25, 0.5, 0.75)]
            J = [_at(A, l + 1), p] + bend + [q, _at(B, l + 1)]
            if max(_turn(x, y, z) for x, y, z in zip(J, J[1:], J[2:])) > CONTINUE:
                continue
            gone = [k for k in (_sub(A, 0, l), _sub(B, 0, l)) if l > 0] + [[p] + bend + [q]]  # no other street may meet or cross what goes or the curve
            if any(nearest(k, tuple(y[i]))[0] < 1.0 for k in gone for y in others for i in (0, -1)) or                     any(seg_isect(a0, a1, b0, b1) for k in gone for a0, a1 in zip(k, k[1:]) for y in others for b0, b1 in zip(y, y[1:])):
                continue
            A2 = (_sub(A, l, length(A))[::-1] + bend + [q])
            s["points"][:] = [list(x) for x in (A2[::-1] if e == 0 else A2)]  # in place: the join's line index holds these lists
            B2 = _sub(B, l, length(B))
            T[:] = [list(x) for x in (B2 if f == 0 else B2[::-1])]
            return m, d0
    return None


def _turn(a, b, c):
    """The turn (radians) at b of the path a, b, c."""
    u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
    return abs(math.atan2(u[0] * v[1] - u[1] * v[0], _dot(u, v)))


def _seam_join(streets, Z, fixed, seams, report, keeps=None):
    """An end of a generated street on a seam (within 1 m of a seam piece of the borders) joins a street of another zone, in this order:
    0. continue: an end of a generated street of another zone (on the seam or cut short of it) within half a block; both are cut back by 0 to half a block
       and joined through a smooth bend (a cubic curve along both end directions) that turns at most CONTINUE at every vertex, as most real seams do (Vienna study, N6).
    1. snap: a street of another zone within SNAP_SEAM blocks; the end moves to its nearest point (or gets a short link if its last segment is short).
    2. jog: the end of a street of another zone that faces it (its own end direction turned round, within PARALLEL) within half a block; a link to it.
    3. extend: the street goes on along its end, up to seam_join, to the first street it meets (a T at the angle it meets). Not where that
       street is of its own zone, nor where the new stretch would run parallel and closer than BESIDE blocks to a street of another zone.
    Else the end stays open ("seam_open") and the clean-up cuts it back. fixed: [(name, points)] of the drawn and outline streets; seams: the
    seam pieces of the borders. The ends go in the order of their distance to a street of another zone, then of their names.
    keeps (N8, option seam_dead_ends, default true): a list that gets (point, why) for each end that stays a short dead end. The rule: a snap or jog
    that would bend the street by more than CONTINUE is not made; the end stays where it is and the clean-up keeps it, if it lies at least DEAD_GAP from that street (nearer, the join is made, as a gap that small is no street end)
    and the street runs at most the larger block from the end to the first street that crosses it (B-1; the clean-up checks the real run again)."""
    zone = lambda s: s["provenance"].get("zone", "")
    zo = {z["id"]: z for z in Z}
    lines = [(s["name"], zone(s), s["points"]) for s in streets] + [(n, None, pts) for n, pts in fixed]
    box = lambda pts: (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))

    def near(p, r, skip, other_of=None):
        """The lines within r of p (by their box), without the street `skip` and, with other_of, without the lines of that zone."""
        return [x for x in lines if x[0] != skip and (other_of is None or x[1] != other_of) and (b := box(x[2]))[0] - r <= p[0] <= b[2] + r and b[1] - r <= p[1] <= b[3] + r]

    def head(P, e):
        """The end point and the direction out of the end."""
        return tuple(P[e]), _unit(P[1 if e == 0 else -2], P[e])

    def reach(P, e, name):
        """The length from the end e of P to the first street (of any zone) that crosses or meets it; the whole street if none does. Its end runs to the next junction."""
        Q = [tuple(x) for x in (P if e == 0 else P[::-1])]
        best, at = length(Q), 0.0
        for a, b in zip(Q, Q[1:]):
            for x in near(a, best, name):
                best = min([best] + [at + h[0] * dist(a, b) for c, d in zip(x[2], x[2][1:]) if (h := seg_isect(a, b, c, d)) and at + h[0] * dist(a, b) > 1e-6])
            at += dist(a, b)
        return best

    seam = {}
    for s in streets:
        for e in (0, -1):
            p = tuple(s["points"][e])
            if any(nearest(q, p)[0] <= 1.0 for q in seams):
                seam[s["name"], e] = s
    order = sorted((min((nearest(x[2], tuple(s["points"][e]))[0] for x in near(tuple(s["points"][e]), zo[zone(s)]["o"]["seam_join"], n, zone(s))), default=math.inf), n, e)
                   for (n, e), s in seam.items())
    for _, name, e in order:
        s = seam[name, e]
        P, z = s["points"], zo[zone(s)]
        r, blk = z["o"]["seam_join"], min(z["o"]["block"])
        p, u = head(P, e)
        best = min(((nearest(x[2], p), x[0]) for x in near(p, r, name, zone(s))), default=None, key=lambda x: (x[0][0], x[1]))
        if best and best[0][0] <= 1e-6:
            continue  # it meets a street already (another end snapped onto it)
        face = sorted((dist(p, q), m, q) for (m, f), t in seam.items() if zone(t) != zone(s) for q, v in [head(t["points"], f)]
                      if dist(p, q) <= 0.5 * blk and u[0] * v[0] + u[1] * v[1] < -math.cos(PARALLEL) and (q[0] - p[0]) * u[0] + (q[1] - p[1]) * u[1] > -1.0)
        if (how := _continue(s, e, zone, near, blk)):
            to, d = how
            report.append({"kind": "seam_join", "street": name, "end": e, "how": "continue", "to": to, "distance": d, "at": list(P[e])})
            continue
        want = keeps is not None and z["o"]["seam_dead_ends"] and reach(P, e, name) <= max(z["o"]["block"])  # B-1: a dead end runs at most one block to the next junction
        if best and best[0][0] <= min(SNAP_SEAM * blk, r):
            q, how, to, d = list(best[0][3]), "snap", best[1], best[0][0]
            last = [P[e], P[1 if e == 0 else -2]]
            move = dist(*last) > 3 * d and not any(nearest(last, tuple(x[2][f]))[0] <= 1e-6 for x in near(p, dist(*last), name) for f in (0, -1))
            if want and d >= DEAD_GAP:
                p1 = P[1 if e == 0 else -2]
                w = _unit(p1, q) if move else _unit(p, q)  # the way the street arrives
                bend = math.acos(max(-1.0, min(1.0, _dot(_unit(p1, p), w)))) if move else _turn(p1, p, q)
                if bend > CONTINUE:
                    keeps.append((p, "a snap to %s (%.1f m) would bend the street by %.0f degrees (limit %.0f)" % (to, d, math.degrees(bend), math.degrees(CONTINUE))))
                    continue
            if move:
                P[e] = q  # move the end, unless an end of another street already meets this last segment
                q = None
        elif face:
            d, to, q = face[0]
            q, how = list(q), "jog"
            if want and d >= DEAD_GAP:
                f = next(f for (m, f), t in seam.items() if m == to and dist(head(t["points"], f)[0], q) < 1e-6)
                lk, v = _unit(p, q), head(seam[to, f]["points"], f)[1]
                bend = max(_turn(P[1 if e == 0 else -2], p, q), math.acos(max(-1.0, min(1.0, -_dot(lk, v)))))
                if bend > CONTINUE:
                    keeps.append((p, "a jog to %s (%.1f m) would bend the street by %.0f degrees (limit %.0f)" % (to, d, math.degrees(bend), math.degrees(CONTINUE))))
                    continue
        else:
            far = (p[0] + r * u[0], p[1] + r * u[1])
            hits = sorted((h[0], h[2], x[0], x[1] == zone(s)) for x in near(p, r, name) for a, b in zip(x[2], x[2][1:]) if (h := seg_isect(p, far, a, b)) and h[0] * r > 1e-6)
            refs = [x[2] for x in near(p, r, name, zone(s)) if x[1] is not None]
            if not hits or hits[0][3] or sum(length(x) for x in _cut([p, hits[0][1]], refs, BESIDE * blk)) < hits[0][0] * r - 1e-6:
                report.append({"kind": "seam_open", "street": name, "end": e, "at": list(p),
                               "msg": "no street of another zone that this seam end can reach within seam_join (%.1f m) without running beside one" % r})
                continue
            t, q, to, _ = hits[0]
            q, how, d = list(q), "extend", t * r
        if q is not None:
            if e == 0:
                P.insert(0, q)
            else:
                P.append(q)
        report.append({"kind": "seam_join", "street": name, "end": e, "how": how, "to": to, "distance": d, "at": list(P[e])})


def generate(area, frozen=None):
    """area = {"outline": [[x, z], ...], "streets": [drawn streets], "options": {...}}, or with "zones" (see the module text). Returns the network.
    frozen: a freeze.State. Its streets join the build as locked drawn streets; generation keeps out of its zone and restores it at the end."""
    drawn = [dict(d) for d in area.get("streets", [])]
    if any(d["name"] == "outline" or d["name"].startswith(("g:", "outline:")) for d in drawn):
        raise ValueError("drawn street names 'outline', 'outline:...' and 'g:...' are for the generator")
    lines = [[tuple(p) for p in d["points"]] for d in drawn]
    lines = [r if r <= r[::-1] else r[::-1] for r in lines]  # one direction, so rounding does not depend on how a street was drawn
    roads = [((d["name"], d.get("label"), (d.get("provenance") or {}).get("osm_name")), pts) for d, pts in zip(drawn, lines)]
    Z = []
    for zid, outline, opt, _ in _zones(area):
        poly = canonical_outline(outline)
        Z.append({"id": zid, "poly": poly, "ring": poly + poly[:1], "o": _options(poly, opt, roads), "free": opt.get("origin") is None})
    single = len(Z) == 1 and not Z[0]["id"]
    borders = [] if single else _edges(Z)
    walls = [(z, k, q) for z, k, q in borders if z["o"]["outline_street" if k == "outer" else "seam_street"]]  # the border pieces that are streets
    if single:
        o = Z[0]["o"]
        refs, open_edges = lines + ([Z[0]["ring"]] if o["outline_street"] else []), [] if o["outline_street"] else [Z[0]["ring"]]
    else:
        refs, open_edges = lines + [q for _, _, q in walls], [q for z, k, q in borders if k == "outer" and not z["o"]["outline_street"]]
    streets, report = [], []
    for i, z in enumerate(Z):
        o, short, mine = z["o"], [], []
        higher = [w["poly"] for w in Z[:i]]
        out = lambda p: any(inside(h, p) for h in higher) or (frozen is not None and frozen.zone(p))
        if o["pattern"] == "grid" and not o["follow"] and z["free"] and streets:
            o["origin"] = _phase(z["poly"], o, streets, higher)
        z["cands"] = cands = PATTERNS[o["pattern"]](z["poly"], dict(o, drawn=lines, holes=higher, notes=report))  # flow stops its streets at the higher zones
        for c in cands:
            gap = o["min_spacing"] if o["min_spacing"] is not None else 0.6 * c["step"]
            fz = frozen.refs(gap) if frozen else []
            pieces = _cut(c["points"], refs + fz, gap, out if higher or frozen else None) if refs or fz or higher else [c["points"]]
            name = c["name"] if not z["id"] else "g:%s:%s" % (z["id"], c["name"][2:])
            if sum(length(p) for p in pieces) < length(c["points"]) - 1e-6:
                report.append({"kind": "gen_spacing", "street": name, "left_out": length(c["points"]) - sum(length(p) for p in pieces)})
            for j, p in enumerate(pieces):
                pname = name if len(pieces) == 1 else "%s.%d" % (name, j)
                if length(p) < o["min_piece"]:
                    short.append(pname)
                else:
                    prov = {"mode": "gen", "pattern": o["pattern"]}
                    if c.get("dead_end"):  # an organic courtyard lane: the clean-up keeps its dead end
                        prov["dead_end"] = True
                    if z["id"]:
                        prov["zone"] = z["id"]
                    mine.append({"name": pname, "points": [list(q) for q in p], "template": c["template"], "locked": False, "provenance": prov})
        ends = sorted((e, s["name"]) for s in mine for e in map(tuple, (s["points"][0], s["points"][-1])) if nearest(z["ring"], e)[0] < 1e-6)
        left = {s["name"]: length(s["points"]) for s in mine}
        for k, (e, n) in enumerate(ends):  # two ends on the outline closer than a tenth of a block leave no room for their junctions: the shorter street goes
            for f, m in ends[k + 1:]:
                if n != m and n in left and m in left and dist(e, f) < 0.1 * min(o["block"]):
                    gone = min((left[n], n), (left[m], m))[1]
                    del left[gone]
                    report.append({"kind": "gen_crowded", "street": gone})
        mine = [s for s in mine if s["name"] in left]
        if short:
            report.append({"kind": "gen_short", "count": len(short), "streets": sorted(short)})
        g = 0.6 * min(o["block"])
        for s in mine:  # a lower zone keeps its distance from these streets, but not beyond their ends, where a street of it may go on
            pts = [tuple(p) for p in s["points"]]
            if length(pts) > 2 * g + 1:
                refs.append(_sub(pts, g, length(pts) - g))
        streets += mine
    if single and Z[0]["o"]["outline_street"]:
        drawn.append({"name": "outline", "points": _ring(Z[0]["poly"], [p for d in drawn + streets for p in (d["points"][0], d["points"][-1])] + _crossings(Z[0]["poly"], lines)),
                      "template": Z[0]["o"]["outline_template"], "provenance": {"mode": "outline"}})
    for j, (z, k, q) in enumerate(walls):
        drawn.append({"name": "outline:%s:%d" % (z["id"], j), "points": [list(p) for p in q], "template": z["o"]["outline_template"],
                      "provenance": {"mode": "outline", "zone": z["id"], "edge": k}})
    keeps = []  # N8: (point, why) of the seam dead ends that the clean-up keeps
    seams = [q for _, k, q in borders if k == "seam"]
    if not single:
        _seam_join(streets, Z, [(d["name"], [tuple(p) for p in d["points"]]) for d in drawn], seams, report, keeps)
    opts = {k: v for k, v in area.get("options", {}).items() if k in build.DEFAULTS}
    if frozen:
        drawn = frozen.cut_drawn(drawn) + frozen.drawn()
    cand, acts, zo = {s["name"]: s for s in streets}, [], {z["id"]: z["o"] for z in Z}
    for rnd in range(2):  # with zones, a second round when the first leaves L corners in a grid (N6d): their streets go on straight to the next street
        for _ in range(20):  # a cut leaves nodes that only the cut street made: build again from the lines that are left, until a build needs no cut
            net = build.build(drawn + list(cand.values()), **opts)
            net["report"] += report + acts
            had = {s["id"] for s in gen(net)}
            _prune(net)
            _clean(net, zo, open_edges, keeps, seams)
            if had <= {s["id"] for s in gen(net)}:  # nothing was cut: the network is fresh and clean
                break
            acts = [r for r in net["report"] if r["kind"].startswith(("gen_", "acute_join")) and r not in report]
            cand = _shrink(cand, net)
        fix, ends = ([], []) if single or rnd else _l_corners(net, zo, {z["id"]: (z["poly"], [w["poly"] for w in Z[:i]]) for i, z in enumerate(Z)}, seams)
        if not fix and not ends:
            break
        report += [{"kind": "l_corner", "street": f["name"], "length": length(f["points"]), "at": f["points"][0]} for f in fix]
        keeps += [(p, why) for p, why, _ in ends]
        net["streets"] = [s for s in net["streets"] if s["id"] not in {i for _, _, i in ends}]  # the shorter arm of a dead-end L goes
        cand = _shrink(cand, net) | {f["name"]: f for f in fix}
    net["report"] += _seam_dead_ends(net, keeps, open_edges)
    if frozen:
        frozen.restore(net)
    for z in Z:
        if z["o"]["pattern"] != "none" and not any(s["provenance"].get("zone", "") == z["id"] for s in gen(net)):
            r = {"kind": "gen_none", "pattern": z["o"]["pattern"], "candidates": len(z["cands"]),
                 "why": "the pattern made no street inside the outline: the block or ring_spacing is too large for it" if not z["cands"]
                 else "the pattern made %d candidate streets and the clean-up left none: the outline is too small or too thin for the block or ring_spacing" % len(z["cands"])}
            if z["id"]:
                r["zone"] = z["id"]
            net["report"].append(r)
    net["report"] += _lost_fans(net, Z)
    if single:
        net["options"]["area"] = {"outline": [list(p) for p in Z[0]["poly"]], "options": Z[0]["o"]}
    else:
        net["options"]["area"] = {"zones": [{"id": z["id"], "outline": [list(p) for p in z["poly"]], "options": z["o"]} for z in Z], "open": [[list(p) for p in q] for q in open_edges]}
    net["report"].sort(key=lambda r: str(sorted(r.items())))
    return net


def _seam_dead_ends(net, keeps, open_edges=()):
    """N8: a "seam_dead_end" entry (street id, length, point, why) for each kept point that is a generated dead end in the final network
    (not on an open outline edge, where every end is open: audit S-4)."""
    at = {}
    for s in net["streets"]:
        at.setdefault(s["node_a"], []).append(s)
        at.setdefault(s["node_b"], []).append(s)
    out = []
    for n in net["nodes"]:
        if len(at.get(n["id"], ())) == 1 and at[n["id"]][0]["provenance"]["mode"] == "gen" and not any(nearest(q, (n["x"], n["z"]))[0] <= net["options"].get("merge", build.DEFAULTS["merge"]) for q in open_edges):
            s = at[n["id"]][0]
            hit = [w for p, w in keeps if dist(p, (n["x"], n["z"])) <= KEEP_NEAR]
            if hit:
                out.append({"kind": "seam_dead_end", "street": s["id"], "length": length(s["points"]), "at": [n["x"], n["z"]], "why": hit[0]})
    return out


def _lost_fans(net, Z):
    """A "gen_fan" entry for each fan point of a flow zone whose roundabout is not in the network, with why (N6d audit M-2)."""
    out, half = [], lambda s: int(re.match(r"\d+", s.split(":fan:")[1]).group())  # the half 2 i or 2 i + 1 of fan i
    for z in Z:
        o = z["o"]
        if o["pattern"] != "natural" or o["cells"]:
            continue
        kept = {half(s["provenance"]["source"]) for s in gen(net) if ":fan:" in s["provenance"]["source"] and s["provenance"].get("zone", "") == z["id"]}
        made = {half(c["name"]) for c in z["cands"] if ":fan:" in c["name"]}
        for i, f in enumerate(o["fans"] or []):
            if not {2 * i, 2 * i + 1} <= kept:
                why = ("the fan point lies on a lawn" if any(inside([tuple(p) for p in L], tuple(f)) for L in o["lawns"] or []) else
                       "no room for its roundabout: it leaves the land or comes within a quarter block of a street" if 2 * i not in made else
                       "the clean-up dropped half of its roundabout: other streets crowd it" if {2 * i, 2 * i + 1} & kept else
                       "the clean-up dropped its roundabout: other streets crowd it")
                out.append(dict({"kind": "gen_fan", "fan": i, "at": list(f), "why": why}, **({"zone": z["id"]} if z["id"] else {})))
    return out


def gen(net):
    return [s for s in net["streets"] if s["provenance"]["mode"] == "gen"]


def _shrink(cand, net):
    """The candidate lines without the stretches that the cleaning removed: each line is cut to the pieces of it that are left. A piece that the build merged
    into a node (merge_junctions) is left, not removed: cutting it opened the ring of a fan roundabout, and the clean-up then cut the ring (N6d audit M-2)."""
    out, left = {}, {}
    for s in gen(net) + [r for r in net["report"] if r["kind"] == "merge_junctions"]:
        left.setdefault(s.get("source") or s["provenance"]["source"], []).append(s)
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
    each other ("overlap") drop the shortest generated street of the two owners, and so do two streets that share a node and lie on top of each
    other (network.stacked; N6d audit B-1: two L candidates that join the same two nodes, a seam continue that runs back over a street). Then the junctions are solved again. Locked streets are never touched; their problems stay in the report. A drop for a locked street that is eaten is "gen_crowded_locked"."""
    tried, why = {}, {}
    for _ in range(30):
        by_id = {s["id"]: s for s in net["streets"]}
        drop = {r["street"]: by_id[r["street"]] for r in net["report"] if r["kind"] == "infeasible" and not by_id[r["street"]]["locked"]}
        if not drop:
            groups = [([r["node"]], "gen_dropped") for r in net["report"] if r["kind"] == "junction_invalid"] + [(r["nodes"], "gen_crowded_locked") for r in net["report"] if r["kind"] == "infeasible"]
            groups += [(r["nodes"], "gen_overlap", r["owners"]) for r in net["report"] if r["kind"] == "overlap"]
            groups += [(g, "gen_stacked", ids) for g, ids in _stacked(net)]
            for g, kind, *own in sorted(groups):
                c = [s for s in net["streets"] if not s["locked"] and (s["node_a"] in g or s["node_b"] in g)]
                if own:  # an overlap: one of the two owners goes (a street, or a street of the junction)
                    c = [s for s in c if {s["id"], s["node_a"], s["node_b"]} & set(own[0])]
                if c and all(tried.get(n, 0) < 2 for n in g):
                    s = min(c, key=lambda s: (":fan:" in s["provenance"].get("source", ""), length(s["points"]), s["id"]))  # a fan's roundabout goes last (N6d audit M-2)
                    drop[s["id"]], why[s["id"]] = s, kind
                    tried.update({n: tried.get(n, 0) + 1 for n in g})
        if not drop:
            return
        net["streets"] = [s for s in net["streets"] if s["id"] not in drop]
        used = {k for s in net["streets"] for k in (s["node_a"], s["node_b"])}
        net["nodes"] = [n for n in net["nodes"] if n["id"] in used]
        net["report"] += [{"kind": why.get(i, "gen_dropped"), "street": i, "length": length(s["points"])} for i, s in sorted(drop.items())]
        build.solve_network(net)


def _stacked(net):
    """The pairs of streets that share a node and lie on top of each other (network.STACK_RUN), not both locked: [(their nodes, their ids)]."""
    at, out = {}, set()
    for s in net["streets"]:
        for k in {s["node_a"], s["node_b"]}:
            at.setdefault(k, []).append(s)
    for arms in at.values():
        for i, s in enumerate(arms):
            for t in arms[i + 1:]:
                if not (s["locked"] and t["locked"]) and network.stacked(s, t) > network.STACK_RUN:
                    out.add((tuple(sorted({s["node_a"], s["node_b"], t["node_a"], t["node_b"]})), tuple(sorted((s["id"], t["id"])))))
    return sorted((list(g), list(ids)) for g, ids in out)


def _cuts(net, zo, open_edges, keeps=(), seams=()):
    """The generated streets to cut now, {id: report kind}. Shallow arms first; the dead ends only when there are none. zo: zone id -> options;
    open_edges: the outline pieces that are no street, where a generated end may stay open."""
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

    shallow, dead, merge = {}, {}, net["options"].get("merge", build.DEFAULTS["merge"])
    tol = lambda s: math.radians(zo[s["provenance"].get("zone", "")]["min_cross_angle"])
    for n, arms in at.items():
        for s, e in arms:
            if not s["locked"] and any(t["locked"] and abs((heading(n, s, e) - heading(n, t, f) + math.pi) % (2 * math.pi) - math.pi) < tol(s) for t, f in arms):
                shallow.update({c["id"]: "acute_join" for c in chain(n, s)})
        s = arms[0][0]
        if len(arms) == 1 and not s["locked"] and not s["provenance"].get("dead_end") and not any(nearest(q, pos[n])[0] <= merge for q in open_edges) and not _kept(net, zo, seams, keeps, at, n, s, pos[n]):
            dead.update({c["id"]: "gen_deadend" for c in chain(n, s)})
    return shallow or dead


L_SNAP = math.radians(15)  # it may bend by this much to end on a node near the street it meets
L_TURN = math.radians(45)  # a node of two grid streets that turn by more than this is an L corner (N6d: 15 of the 28 big 50 m turns in Ottakring)


def _l_corners(net, zo, polys, seams=()):
    """N6d. An L corner: a node where only two generated grid streets meet and turn by more than L_TURN. The clean-up leaves one where two zones' streets
    crowd at a seam, and OSM has none there (the streets of a Vienna grid go through). For each L the arm that goes on straight to another street soonest
    gives a new candidate from the node to that street (a T): within the larger block and met at 60 degrees or more. Where a node of that street lies
    within a quarter of the smaller block of the hit, the candidate ends on the node if that bends it by at most L_SNAP and it meets every arm of the node at 60
    degrees or more, and no arm of the node is short enough for the build to merge it away (shorter than twice its trim at its far end; N6d audit M-4; else that arm gives none), and a candidate shorter than a quarter of the
    smaller block or than twice its template width (the trims at its two ends, each under one width, would eat it) is none, so no
    new junction crowds an old one. The candidate keeps the zone contract of a seam join: it leaves its zone's polygon, or enters a zone before it,
    by at most seam_join (polys: zone id -> (polygon, [polygons of the zones before it])). Returns the candidates.
    N8 (option seam_dead_ends of both zones): if there is no such street, or it is longer than half the smaller block, and the L corner lies within SEAM_NEAR (a quarter) of the smaller block
    of a seam (seams: the seam pieces of the borders; B-1: an L inside one zone is no seam), and the longer arm runs at most the larger block to the next junction, the L is not fixed: the shorter arm goes and the longer one stays as a short dead end. Returns (candidates, [(point, why, id of the arm that goes)])."""
    at, pos = {}, {n["id"]: (n["x"], n["z"]) for n in net["nodes"]}
    for s in net["streets"]:
        at.setdefault(s["node_a"], []).append((s, [tuple(p) for p in s["points"]]))
        at.setdefault(s["node_b"], []).append((s, [tuple(p) for p in s["points"]][::-1]))
    segs = [(tuple(a), tuple(b), s["id"]) for s in net["streets"] for a, b in zip(s["points"], s["points"][1:])]
    out, dead = [], []
    for n in sorted(at, key=lambda k: pos[k]):
        arms = at[n]
        if len(arms) != 2 or any(s["provenance"]["mode"] != "gen" or zo[s["provenance"].get("zone", "")]["pattern"] != "grid" for s, _ in arms):
            continue
        p, u = pos[n], [_unit(_at(P, min(20.0, length(P))), P[0]) for _, P in arms]  # straight on out of the node, from each arm
        if math.pi - math.acos(max(-1.0, min(1.0, _dot(u[0], u[1])))) <= L_TURN:
            continue
        best = None
        for (s, _), d in zip(arms, u):
            o = zo[s["provenance"].get("zone", "")]
            far = (p[0] + max(o["block"]) * d[0], p[1] + max(o["block"]) * d[1])
            hit = min(((h[0], h[2], a, b) for a, b, i in segs if i != s["id"] and (h := seg_isect(p, far, a, b)) and h[0] * max(o["block"]) > 1.0), default=None)
            if not hit or abs(math.sin(_turn(p, hit[1], (hit[1][0] + hit[3][0] - hit[2][0], hit[1][1] + hit[3][1] - hit[2][1])))) < math.sin(math.radians(60)):
                continue
            k = min(pos, key=lambda k: (dist(hit[1], pos[k]), k))
            q = pos[k]
            if dist(hit[1], q) < 0.25 * min(o["block"]):  # a node near the hit: end on it if that bends the street by at most L_SNAP and it meets every arm there at 60 degrees or more, else no T here
                if _turn((p[0] - d[0], p[1] - d[1]), p, q) > L_SNAP or q == p or any(_turn(p, q, _at(P, min(20.0, length(P)))) > math.radians(120)
                                                                                     or length(P) < 2 * t["trim_b" if t["node_a"] == k else "trim_a"] for t, P in at.get(k, ())):
                    continue
                hit = (dist(p, q) / max(o["block"]), q)
            if dist(p, hit[1]) < max(0.25 * min(o["block"]), 2 * templates.total(s["template"])):
                continue  # its T would crowd the L corner: the junction trims at both ends eat so short a street, and the build merges it away and moves both nodes (N6d audit M-4)
            poly, higher = polys[s["provenance"].get("zone", "")]
            r = o["seam_join"]
            if any(not _on(poly, x, r) or any(inside(h, x) and nearest(h + h[:1], x)[0] > r for h in higher) for x in (_at([p, hit[1]], k * dist(p, hit[1]) / 8) for k in range(9))):
                continue
            if best is None or hit[0] * max(o["block"]) < best[0]:
                prov = {k: v for k, v in s["provenance"].items() if k in ("mode", "pattern", "zone")}
                best = (hit[0] * max(o["block"]), {"name": "g:%s:grid:l:%d:%d" % (prov.get("zone", ""), round(p[0]), round(p[1])), "points": [list(p), list(hit[1])],
                                                    "template": s["template"], "locked": False, "provenance": prov})
        keep = max(range(2), key=lambda i: (length(arms[i][1]), -i))  # N8: the longer arm stays as a dead end, the shorter goes
        zk, ok = arms[keep][0]["provenance"].get("zone", ""), [zo[s["provenance"].get("zone", "")]["seam_dead_ends"] for s, _ in arms]
        at_seam = min((nearest(q, p)[0] for q in seams), default=math.inf) <= SEAM_NEAR * min(zo[zk]["block"])  # B-1: only a seam gives a dead end, not an L inside one zone
        mine, higher = polys[zk]
        at_seam = at_seam and _on(mine, p, 1.0) and not any(inside(h, p) and nearest(h + h[:1], p)[0] > 1.0 for h in higher)  # S-3: the dead end stays on its own side of the seam
        if all(ok) and at_seam and (best is None or best[0] > 0.5 * min(zo[zk]["block"])) and _run(at, n, arms[keep][0]) <= max(zo[zk]["block"]):
            dead.append((p, "an L corner of %s and %s (%.0f degrees) %s" % (arms[0][0]["id"], arms[1][0]["id"], math.degrees(math.pi - math.acos(max(-1.0, min(1.0, _dot(u[0], u[1]))))),
                         "has no street that goes on straight to another at 60 degrees or more" if best is None else "would need a street of %.0f m (limit %.0f) to go on straight" % (best[0], 0.5 * min(zo[zk]["block"]))),
                         arms[1 - keep][0]["id"]))
        elif best:
            out.append(best[1])
            segs.append((tuple(best[1]["points"][0]), tuple(best[1]["points"][1]), best[1]["name"]))  # a later L meets this one by the same rules, not across it
    return out, dead


def _run(at, n, s):
    """The length of the street s from the node n to the next junction (a node where other than two streets meet). at: node id -> [(street, ...)]."""
    L, seen = 0.0, set()
    while s["id"] not in seen:
        seen.add(s["id"])
        L += length(s["points"])
        n = s["node_b"] if s["node_a"] == n else s["node_a"]
        if len(at[n]) != 2:
            break
        s = next(t for t, *_ in at[n] if t is not s)
    return L


def _kept(net, zo, seams, keeps, at, n, s, p):
    """B-1: the dead end of s at node n (point p) stays if it is a kept dead end (a keep point within KEEP_NEAR), it lies within SEAM_NEAR of the smaller
    block from a seam and its street runs at most the larger block to the next junction. Else the clean-up cuts it."""
    if not any(dist(q, p) <= KEEP_NEAR for q, _ in keeps):
        return False
    b = zo[s["provenance"].get("zone", "")]["block"]
    return _run(at, n, s) <= max(b) and min((nearest(q, p)[0] for q in seams), default=math.inf) <= SEAM_NEAR * min(b)


def _clean(net, zo, open_edges, keeps=(), seams=()):
    """Cut the generated streets that end in a dead end or meet a locked street at a shallow angle. A cut can make a new dead
    end, so look again until none is left (each round removes streets, so it ends). The junctions are solved again after the cuts."""
    while True:
        cut = False
        while ids := _cuts(net, zo, open_edges, keeps, seams):
            by = {s["id"]: s for s in net["streets"]}
            net["report"] += [{"kind": k, "street": i, "length": length(by[i]["points"])} for i, k in sorted(ids.items())]
            net["streets"] = [s for s in net["streets"] if s["id"] not in ids]
            used = {k for s in net["streets"] for k in (s["node_a"], s["node_b"])}
            net["nodes"] = [n for n in net["nodes"] if n["id"] in used]
            cut = True
        if not cut:
            return
        build.solve_network(net)
