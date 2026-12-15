"""Lots along one side of one street (plan 0.7). Works on any street of a network.

A lot preset is one JSON file in library/citygen/lot_presets: {"name", "frontage": [min, max] m, "depth" m, "gap" m (default 0),
"corner_trim" m}, or one inline dict. lay(net, street id, "L" or "R", preset) adds the lots of that side to net["lots"].
The front of a lot lies on the outer edge of the street template. Its two sides are square to the centre line. Lots are laid from the
street start along the kerb line, so every lot step moves on and a corner cannot stop the layout (a hard bound raises if it ever does). The frontage of lot k comes from a hash of its id, so the same street gives the same lots. A frontage is the length of
the front edge, not of the centre line. Lots stop corner_trim before a junction mouth or a street end. On the inner side of a curve the
depth is cut back until the lot overlaps no street surface, junction polygon or earlier lot. A lot whose mean depth (area over frontage) is less than half the preset depth is dropped.
A lot never wraps a corner of the centre line that turns by more than SHARP: it ends at the corner vertex (cut: ["corner"]) and the next lot starts there.
The last lot of a street is cut short at the end (cut: ["end"]); that lot changes when the street grows. A piece narrower than the minimum frontage
joins the lot before it if the two together are at most the maximum (cut: ["merged"]), else it is dropped. Both are reported (lot_cut, lot_dropped).
"""
import hashlib
import json
import math
import os
from bisect import bisect_right
from pathlib import Path

from . import templates
from .geom import area, bbox, dist, length, nearest, offset, overlap, simple, sub_line, unit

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
    """[(box, polygon)] of what a lot must not overlap: street surfaces (in chunks, cut at the trims), junction polygons, lots."""
    out = []
    for s in net["streets"]:
        L = length(s["points"])
        if s.get("trim_a", 0) + s.get("trim_b", 0) >= L:
            continue
        c = sub_line([tuple(p) for p in s["points"]], s.get("trim_a", 0), L - s.get("trim_b", 0))
        left, right = templates.half_widths(s["template"])
        lo, ro = offset(c, left), offset(c, -right)
        out += [lo[i:i + 7] + ro[i:i + 7][::-1] for i in range(0, len(c) - 1, 6)]  # chunks share their cross cuts, so they tile the surface
    out += [[tuple(p) for p in n["polygon"]] for n in net["nodes"] if len(n.get("polygon", [])) >= 3]
    out += [[tuple(p) for p in l["polygon"]] for l in net.get("lots", [])]
    return [(bbox(p), p) for p in out]


def lay(net, sid, side, preset):
    """Add the lots of one side of one street to net["lots"] and the dropped or cut ones to net["report"]. Lots of that side laid before are replaced."""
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
    net["report"] = [r for r in net["report"] if not (r["kind"] in ("lot_dropped", "lot_cut") and gone(r))]
    obs = obstacles(net)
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
        depth = p["depth"]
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
            net.setdefault("lots", []).append({"id": lid, "street": sid, "side": side, "s0": s0, "s1": s1, "frontage": u1 - u, "depth": mean,
                                               "preset": p["name"], "seed": int.from_bytes(h[6:10], "big"), "cut": cut,
                                               "front": [list(q) for q in front_strip(u, u1)], "polygon": [list(q) for q in poly]})
            obs.append((bbox(poly), poly))
            if cut:
                net["report"].append(dict(info, kind="lot_cut", cut=cut, depth=mean))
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
        elif len(poly) < 4 or not simple(poly):
            out.append("lot %s needs a polygon of at least four points that does not cross itself" % i)
        elif not all(isinstance(l.get(k), (int, float)) and l[k] > 0 for k in ("frontage", "depth")) or not isinstance(l.get("seed"), int) or not isinstance(l.get("preset"), str):
            out.append("lot %s needs a positive frontage and depth, an integer seed and a preset name" % i)
        else:
            left, right = templates.half_widths(s["template"])
            kerb = offset([tuple(q) for q in s["points"]], left if l["side"] == "L" else -right)
            if any(nearest(kerb, tuple(q))[0] > 1e-6 for q in l["front"]):
                out.append("lot %s: the front is not on the template edge of its side" % i)
    rest = obstacles({**net, "lots": []})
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
