"""Lots along one side of one street (plan 0.7). Works on any street of a network.

A lot preset is one JSON file in library/citygen/lot_presets: {"name", "frontage": [min, max] m, "depth" m, "gap" m (default 0),
"corner_trim" m, "block_mode": skeleton, frontage or perimeter (blocks.py)}, or one inline dict. lay(net, street id, "L" or "R", preset) adds the lots of that side to net["lots"].
The front of a lot lies on the outer edge of the street template. Its two sides are square to the centre line. Lots are laid from the
street start along the kerb line, so every lot step moves on and a corner cannot stop the layout (a hard bound raises if it ever does). The frontage of lot k comes from a hash of its id, so the same street gives the same lots. A frontage is the length of
the front edge, not of the centre line. Lots stop corner_trim before a junction mouth or a street end. On the inner side of a curve the
depth is cut back until the lot overlaps no street surface, junction polygon or earlier lot of the same side. Along each side ray the depth is at most half the way
to the first other street surface (the whole way to a junction polygon). A lot depends on the streets only. Lots of different streets that still overlap
are cut by settle(net), which must be called once after all lay calls. A lot whose mean depth (area over frontage) is less than half the preset depth is dropped (depth is the depth of its side rays).
A lot never wraps a corner of the centre line that turns by more than SHARP: it ends at the corner vertex (cut: ["corner"]) and the next lot starts there.
The last lot of a street is cut short at the end (cut: ["end"]); that lot changes when the street grows. A piece narrower than the minimum frontage
joins the lot before it if the two together are at most the maximum (cut: ["merged"]), else it is dropped. Both are reported (lot_cut, lot_dropped). A side that gets no lot at all gets a lot_none entry with the reason.
"""
import hashlib
import json
import math
import os
from bisect import bisect_right
from pathlib import Path

from . import templates
from .geom import area, bbox, clip_half, dist, edges, length, nearest, offset, overlap, seg_isect, simple, strip_line, unit

DIR = Path(os.environ.get("PF_LOT_PRESETS") or Path(__file__).parents[5] / "library/citygen/lot_presets")
SHARP = math.radians(25)  # a turn of the centre line above this splits the lots at the corner
MARGIN = 1e-3  # a cut lot ends this far from what cut it, so that the two do not overlap by rounding


def names(directory=None):
    return sorted(p.stem for p in Path(directory or DIR).glob("*.json"))


def load(p, directory=None):
    """A preset name or an inline dict becomes the preset dict, with its defaults."""
    if isinstance(p, dict):
        return dict({"gap": 0.0, "name": "inline"}, **p)
    f = Path(directory or DIR) / (p + ".json")
    if not f.is_file():
        raise KeyError("unknown lot preset %r, have: %s" % (p, ", ".join(names(directory))))
    return dict({"gap": 0.0}, **json.loads(f.read_text()))


def preset_errors(p):
    try:
        p = load(p)
    except KeyError as e:
        return [str(e)]
    f, num = p.get("frontage"), lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    if not (isinstance(f, list) and len(f) == 2 and all(num(x) for x in f) and 0 < f[0] <= f[1]):
        return ["frontage must be [min, max] with 0 < min <= max"]
    return ["%s must be a number%s" % (k, " above 0" if k == "depth" else " of at least 0") for k in ("depth", "gap", "corner_trim")
            if not num(p.get(k)) or p[k] < 0 or (k == "depth" and p[k] == 0)]


def obstacles(net):
    """[(box, polygon, street id)] of the street surfaces (in chunks, cut at the trims; the id is None for a junction polygon)."""
    out = []
    for s in net["streets"]:
        line = strip_line(s)
        if line is None:
            continue
        c, ends = line
        left, right = templates.half_widths(s["template"])
        lo, ro = offset(c, left, ends), offset(c, -right, ends)
        out += [(lo[i:i + 7] + ro[i:i + 7][::-1], s["id"]) for i in range(0, len(c) - 1, 6)]  # chunks share their cross cuts, so they tile the surface
    out += [([tuple(p) for p in n["polygon"]], None) for n in net["nodes"] if len(n.get("polygon", [])) >= 3]
    return [(bbox(p), p, who) for p, who in out]


def lay(net, sid, side, preset, surf=None):
    """Add the lots of one side of one street to net["lots"] and the dropped or cut ones to net["report"]. Lots of that side laid before are replaced.
    surf: obstacles(net), if the caller has it already."""
    p = load(preset)
    street = next(s for s in net["streets"] if s["id"] == sid)
    P = [tuple(q) for q in street["points"]]
    left, right = templates.half_widths(street["template"])
    sd, w = (1, left) if side == "L" else (-1, right)
    S = [0.0]
    for a, b in zip(P, P[1:]):
        S.append(S[-1] + dist(a, b))
    gone = lambda x: x.get("street") == sid and x.get("side") == side
    net["lots"] = [l for l in net.get("lots", []) if not gone(l)]
    net["report"] = [r for r in net["report"] if not (r["kind"] in ("lot_dropped", "lot_cut", "lot_none") and gone(r))]
    surf = surf or obstacles(net)
    obs = [(b, o) for b, o, _ in surf]  # what a lot must not overlap: the surfaces and the lots of this side laid before it
    front = offset(P, sd * w)
    U = [0.0]  # distance along the kerb line: lots are laid on this line, so a front is exactly as long as its lot says
    for a, b in zip(front, front[1:]):
        U.append(U[-1] + dist(a, b))
    normal = lambda i: (sd * (P[i + 1][1] - P[i][1]) / (S[i + 1] - S[i]), -sd * (P[i + 1][0] - P[i][0]) / (S[i + 1] - S[i]))

    def ray(u):
        """The side of a lot at kerb distance u: (vertex index or None, kerb point, direction away from the street). Square to the centre line
        inside a segment, along the bisector at a vertex."""
        i = min(max(bisect_right(U, u) - 1, 0), len(P) - 2)
        for j in (i, i + 1):
            if abs(u - U[j]) < 1e-9:
                return (j if 0 < j < len(P) - 1 else None), front[j], unit(P[j], front[j])
        t = (u - U[i]) / (U[i + 1] - U[i])
        return None, (front[i][0] + t * (front[i + 1][0] - front[i][0]), front[i][1] + t * (front[i + 1][1] - front[i][1])), normal(i)

    def s_of(u):
        j, q, _ = ray(u)
        if j is not None:
            return S[j]
        i = min(max(bisect_right(U, u) - 1, 0), len(P) - 2)
        return min(max(S[i] + (q[0] - P[i][0]) * (P[i + 1][0] - P[i][0]) / (S[i + 1] - S[i]) + (q[1] - P[i][1]) * (P[i + 1][1] - P[i][1]) / (S[i + 1] - S[i]), S[i]), S[i + 1])

    def u_of(s):
        """The kerb distance of the foot of the square ray from the centre line at s (clamped to the kerb segment where the kerb is shorter)."""
        j = min(max(bisect_right(S, s) - 1, 0), len(P) - 2)
        a, u = front[j], unit(P[j], P[j + 1])
        return U[j] + min(max(s - S[j] + (P[j][0] - a[0]) * u[0] + (P[j][1] - a[1]) * u[1], 0.0), max((front[j + 1][0] - a[0]) * u[0] + (front[j + 1][1] - a[1]) * u[1], 0.0))

    def front_strip(u0, u1):
        pts = [ray(u0)[1]] + [front[j] for j in range(len(P)) if u0 + 1e-9 < U[j] < u1 - 1e-9] + [ray(u1)[1]]
        return [q for i, q in enumerate(pts) if i == 0 or dist(q, pts[i - 1]) > 1e-9]

    def polygon(depth, u0, u1):
        """The front, then the back from u1 back to u0. The two sides are rays, so lots next to each other share their side whatever their depth.
        A vertex of the back offset line is left out where it would make the back run backwards."""
        back, tip = offset(P, sd * (w + depth)), lambda r: back[r[0]] if r[0] is not None else (r[1][0] + r[2][0] * depth, r[1][1] + r[2][1] * depth)
        b0, b1 = tip(ray(u0)), tip(ray(u1))
        mid, last = [], b0
        for j in range(len(P)):
            if u0 + 1e-9 < U[j] < u1 - 1e-9:
                t = unit(P[max(j - 1, 0)], P[min(j + 1, len(P) - 1)])
                if (back[j][0] - last[0]) * t[0] + (back[j][1] - last[1]) * t[1] > 1e-9 and (b1[0] - back[j][0]) * t[0] + (b1[1] - back[j][1]) * t[1] > 1e-9:
                    mid.append(back[j])
                    last = back[j]
        return front_strip(u0, u1) + [b1] + mid[::-1] + [b0]

    def reach(r, d):
        """How deep a side ray goes: at most d, half the way to the first other street surface it meets, the whole way to a junction polygon."""
        q, n, far = r[1], r[2], 2 * d  # half of 2d is d: a surface farther away does not limit the depth
        tip, hit = (q[0] + n[0] * far, q[1] + n[1] * far), (far, 1.0)
        for b, o, who in surf:
            if who != sid and not (b[0] > max(q[0], tip[0]) or b[2] < min(q[0], tip[0]) or b[1] > max(q[1], tip[1]) or b[3] < min(q[1], tip[1])):
                hit = min([hit] + [(h[0] * far, 1.0 if who else 0.0) for a, c in edges(o) if (h := seg_isect(q, tip, a, c)) and h[0] * far > 1e-6])
        return min(d, hit[0] / (2 if hit[1] else 1))

    def free(poly):
        box = bbox(poly)
        return simple(poly) and not any(not (b[0] >= box[2] or b[2] <= box[0] or b[1] >= box[3] or b[3] <= box[1]) and overlap(poly, o) for b, o in obs)

    u_lo, u_hi = u_of(street.get("trim_a", 0) + p["corner_trim"]), u_of(S[-1] - street.get("trim_b", 0) - p["corner_trim"])
    u, k, fmin, fmax = u_lo, 0, p["frontage"][0], p["frontage"][1]
    bound = int((u_hi - u_lo) / fmin) + len(P) + 10  # every lot is at least fmin long, so this many lots is more than a layout can need
    sharp = [U[j] for j in range(1, len(P) - 1) if math.acos(max(-1.0, min(1.0, unit(P[j - 1], P[j])[0] * unit(P[j], P[j + 1])[0] + unit(P[j - 1], P[j])[1] * unit(P[j], P[j + 1])[1]))) > SHARP]
    runs = []  # the frontages along the kerb: lot k from u0 to u1; a piece that is too narrow joins the lot before it or is dropped
    while u_hi - u > 1e-9:
        if k > bound:
            raise RuntimeError("lot layout of %s side %s does not end after %d lots (frontage %s m, kerb %.3f to %.3f m)" % (sid, side, k, p["frontage"], u_lo, u_hi))
        lid = "%s:%s:%d" % (sid, side, k)
        h = hashlib.sha256(lid.encode()).digest()
        u1, cut = u + fmin + (fmax - fmin) * int.from_bytes(h[:6], "big") / 2 ** 48, set()
        corner = [v for v in sharp if u + 1e-9 < v < min(u1, u_hi) - 1e-9]
        if corner:  # a lot does not wrap a sharp corner: it ends there and the next one starts there
            u1, cut = corner[0], {"corner"}
        elif u1 > u_hi - 1e-9:
            u1, cut = u_hi, {"end"}
        if u1 - u < fmin - 1e-9:
            if runs and abs(runs[-1]["u1"] + p["gap"] - u) < 1e-9 and u1 - runs[-1]["u0"] <= fmax + 1e-9:
                runs[-1]["u1"], runs[-1]["cut"] = u1, runs[-1]["cut"] | cut | {"merged"}
            else:
                net["report"].append({"kind": "lot_dropped", "lot": lid, "street": sid, "side": side, "s0": s_of(u), "s1": s_of(u1), "frontage": u1 - u, "why": "frontage under the minimum"})
        else:
            runs.append({"lid": lid, "h": h, "u0": u, "u1": u1, "cut": cut})
        u, k = u1 + p["gap"], k + 1
    for r in runs:
        lid, h, u, u1, cut = r["lid"], r["h"], r["u0"], r["u1"], sorted(r["cut"])
        depth = min(reach(ray(u), p["depth"]), reach(ray(u1), p["depth"]))
        if not free(polygon(depth, u, u1)):
            lo, hi = 0.0, depth
            for _ in range(30):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if free(polygon(mid, u, u1)) else (lo, mid)
            depth = max(lo - MARGIN, 0.0)
            cut.append("depth")
        s0, s1 = s_of(u), s_of(u1)
        info = {"lot": lid, "street": sid, "side": side, "s0": s0, "s1": s1}
        poly = polygon(depth, u, u1)
        mean = area(poly) / (u1 - u)  # the depth of a wedge lot is its area over its frontage
        if mean < p["depth"] / 2:
            net["report"].append(dict(info, kind="lot_dropped", depth=mean, why="less than half the preset depth"))
        else:
            net.setdefault("lots", []).append({"id": lid, "street": sid, "side": side, "s0": s0, "s1": s1, "frontage": u1 - u, "depth": depth,
                                               "preset": p["name"], "preset_depth": p["depth"], "seed": int.from_bytes(h[6:10], "big"), "cut": cut,
                                               "front": [list(q) for q in front_strip(u, u1)], "polygon": [list(q) for q in poly]})
            obs.append((bbox(poly), poly))
            if cut:
                net["report"].append(dict(info, kind="lot_cut", cut=cut, depth=depth))
    net["lots"] = sorted(net.get("lots", []), key=lambda l: l["id"])
    if not any((l["street"], l["side"]) == (sid, side) for l in net["lots"]):
        n = sum(1 for r in net["report"] if r["kind"] == "lot_dropped" and (r["street"], r["side"]) == (sid, side))
        net["report"].append({"kind": "lot_none", "street": sid, "side": side, "why": "no room: %.1f m between the trims and corner_trim, the minimum frontage is %s m" % (max(u_hi - u_lo, 0), fmin)
                              if u_hi - u_lo < fmin else "every one of the %d lots was dropped (see lot_dropped)" % n})
    net["report"] = sorted(net["report"], key=json.dumps)


def settle(net):
    """Call once after all lay calls. Two lots of different streets or sides that overlap are both cut by the line through the two outermost points where their
    outlines cross (if the outlines do not cross twice or that line does not part the two fronts: by the line half way between the two fronts). Each lot keeps its
    own side of every such line. The cuts use the uncut outlines (kept in "raw" of a cut lot), so the result depends on the streets only and not on the order of
    the lay calls; a call after settle starts from the raw outlines again. A cut lot that has no front left or a mean depth under half the preset is dropped."""
    L = net.get("lots", []) + [r.pop("lot_data") for r in net["report"] if r.get("by") == "settle" and "lot_data" in r]  # a lot dropped before is cut again
    L.sort(key=lambda l: l["id"])
    for l in L:
        if "raw" in l:
            raw = l.pop("raw")
            l["polygon"], l["front"], l["frontage"], l["depth"] = (raw[k] for k in ("polygon", "front", "frontage", "depth"))
            l["cut"] = [c for c in l["cut"] if c != "street"]
    net["report"] = [r for r in net["report"] if r.get("by") != "settle"]
    P = [[tuple(q) for q in l["polygon"]] for l in L]
    boxes, cuts = [bbox(q) for q in P], {l["id"]: [] for l in L}
    mid = lambda f: (sum(q[0] for q in f) / len(f), sum(q[1] for q in f) / len(f))
    for i, a in enumerate(L):
        for j in range(i + 1, len(L)):
            b = L[j]
            if (a["street"], a["side"]) == (b["street"], b["side"]) or boxes[i][0] >= boxes[j][2] or boxes[j][0] >= boxes[i][2] or boxes[i][1] >= boxes[j][3] or boxes[j][1] >= boxes[i][3] or not overlap(P[i], P[j]):
                continue
            ma, mb = mid(a["front"]), mid(b["front"])
            hits = [h[2] for e in edges(P[i]) for g in edges(P[j]) if (h := seg_isect(*e, *g))]
            line = max(((x, y) for x in hits for y in hits), key=lambda xy: dist(*xy), default=None)
            sgn = lambda ln, m: (ln[1][0] - ln[0][0]) * (m[1] - ln[0][1]) - (ln[1][1] - ln[0][1]) * (m[0] - ln[0][0])
            if not line or dist(*line) < 1e-6 or sgn(line, ma) * sgn(line, mb) >= 0:
                c = ((ma[0] + mb[0]) / 2, (ma[1] + mb[1]) / 2)
                line = (c, (c[0] - (mb[1] - ma[1]), c[1] + (mb[0] - ma[0])))
            cuts[a["id"]].append((b["id"], line, 1 if sgn(line, ma) > 0 else -1))
            cuts[b["id"]].append((a["id"], line, 1 if sgn(line, mb) > 0 else -1))
    gone = set()
    for i, l in enumerate(L):
        poly, front = P[i], [tuple(q) for q in l["front"]]
        for _, ln, sg in sorted(cuts[l["id"]], key=lambda c: c[0]):
            poly, front = clip_half(poly, *ln, sg), clip_half(front, *ln, sg, False)
        if not cuts[l["id"]]:
            continue
        raw = {k: l[k] for k in ("polygon", "front", "frontage", "depth")}
        fr = length(front) if len(front) > 1 else 0.0
        l["cut"] = sorted(set(l["cut"]) | {"street"})
        info = {"lot": l["id"], "street": l["street"], "side": l["side"], "s0": l["s0"], "s1": l["s1"], "by": "settle"}
        mean = area(poly) / fr if fr > 1e-6 and len(poly) >= 3 else 0.0
        if mean < l.get("preset_depth", 0) / 2:
            net["report"].append(dict(info, kind="lot_dropped", depth=mean, why="cut by lots of another street: less than half the preset depth", lot_data=l))
            gone.add(l["id"])
            continue
        l["raw"], l["polygon"], l["front"], l["frontage"], l["depth"] = raw, [list(q) for q in poly], [list(q) for q in front], fr, min(raw["depth"], mean)
        net["report"].append(dict(info, kind="lot_cut", cut=l["cut"], depth=mean, why="overlapped a lot of another street"))
    net["lots"] = [l for l in L if l["id"] not in gone]
    net["report"] += [{"kind": "lot_none", "street": a, "side": b, "why": "every lot was cut away by lots of another street", "by": "settle"} for a, b in sorted({(l["street"], l["side"]) for l in L} - {(l["street"], l["side"]) for l in net["lots"]})]
    net["report"] = sorted(net["report"], key=json.dumps)


def errors(net):
    """The lot contract: fields, the front on the template edge, and no overlap with a street surface, a junction polygon or another lot."""
    out, ids, streets, lots = [], set(), {s["id"]: s for s in net["streets"]}, net.get("lots", [])
    for l in lots:
        i, s = l.get("id"), streets.get(l.get("street"))
        if i in ids or i != "%s:%s:%s" % (l.get("street"), l.get("side"), str(i).rsplit(":", 1)[-1]) or not str(i).rsplit(":", 1)[-1].isdigit():
            out.append("lot id %r is repeated or is not <street id>:<L|R>:<k>" % i)
        ids.add(i)
        poly = [tuple(q) for q in l.get("polygon", [])]
        if s is None or l.get("side") not in ("L", "R") or not isinstance(l.get("s0"), (int, float)) or not 0 <= l["s0"] <= l.get("s1", -1) <= length(s["points"]) + 1e-9:  # equal where a lot wraps the outer side of a corner
            out.append("lot %s needs an existing street, a side L or R and 0 <= s0 <= s1 <= the street length" % i)
        elif len(poly) < 3 or not simple(poly):
            out.append("lot %s needs a polygon of at least three points that does not cross itself" % i)
        elif not all(isinstance(l.get(k), (int, float)) and l[k] > 0 for k in ("frontage", "depth")) or not isinstance(l.get("seed"), int) or not isinstance(l.get("preset"), str):
            out.append("lot %s needs a positive frontage and depth, an integer seed and a preset name" % i)
        else:
            left, right = templates.half_widths(s["template"])
            w, line = left if l["side"] == "L" else -right, strip_line(s)
            kerbs = [offset([tuple(q) for q in s["points"]], w)] + ([offset(line[0], w, line[1])] if line else [])  # lay's kerb, the asset's kerb (blocks)
            if any(min(nearest(k, tuple(q))[0] for k in kerbs) > 1e-6 for q in l["front"]):
                out.append("lot %s: the front is not on the template edge of its side" % i)
    rest = [(b, o) for b, o, _ in obstacles(net)]
    for a, l in enumerate(lots):
        poly = [tuple(q) for q in l.get("polygon", [])]
        if len(poly) < 3:
            continue
        box = bbox(poly)
        hit = lambda b: not (b[0] >= box[2] or b[2] <= box[0] or b[1] >= box[3] or b[3] <= box[1])
        if any(hit(b) and overlap(poly, o) for b, o in rest):
            out.append("lot %s overlaps a street surface or a junction polygon" % l.get("id"))
        out += ["lots %s and %s overlap" % (l.get("id"), m.get("id")) for m in lots[a + 1:] if len(m.get("polygon", [])) >= 3 and overlap(poly, [tuple(q) for q in m["polygon"]])]
    return out
