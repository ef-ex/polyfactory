"""The facade level (plan 0.3, milestone BV3b): bands, cornices and the kit pieces of every opening, made from the shell level.

Every element has kind `facade`, level `facade`, `part` (the role of its kit module: band, surround, sill, hood, keystone, bracket, apron, frame, sash,
leaf, fanlight, console) and `module` (the module name in the style's kit, polyfactory/library/citygen/facade_kits/<kit>/kit.json), and `colour` (a
role of the building's colours: trim, plinth or wood). The building gets `colours` (wall, trim, plinth, wood), picked from the style palette by the
lot id and the seed.

A band runs along one facade wall (role outer, no party wall, no other volume of the building touches it) of one storey: id <wall>/<module>, `path`
(the outer face of the wall, its `outer` points for a joined wall), `z0`, `height`, `prev` and `next` (the band of the same module and height whose
path starts where this one ends, so the asset mitres the corner; None at a fire wall, at a wall without a facade and at a turn sharper than SHARP),
`gaps` ([s0, s1] along the path where an opening or its pieces cross the band). The style rule of a storey names its `floorBand` (at the storey's
z0) and, for the top storey, its `topBand` (ending at the wall top) and the `consoles` under it.

A piece has id <opening>/<part> (two of a kind get .l, .r or .t) or <wall>/console<i>: `wall`, `u` (its centre along the wall line from the first
point of the line), `z0`, `width`, `height`. Its back face lies on the wall plane; frame, sashes, leaves and fanlight stand in the hole. Sizes follow
the module's sizeRule in the kit. The crown of a window (hood, brackets, keystone) gets its nominal height or the room up to the next band or the sill
of the window above; the apron of the window above fills what is left down to the band or the floor. A part with less room than its minH is left out
(no report: the rule says so), and so is a surround with less room above its hole than its frame width. A piece that would leave its
wall or cut into another opening is left out with the report entry facade_dropped.
"""
import functools
import json
import re

from . import data
from .geom import dist
from .structure import dot, touches, unit

TOL = 1e-7
SHARP = 0.1  # 1 + cos(turn) under this: the corner turns back on itself (over about 154 degrees), the mitre would be longer than 3 profile depths
INSIDE = ("frame", "sash", "leaf", "fanlight")  # parts that stand in the hole


@functools.lru_cache(maxsize=None)
def kit(name):
    """The kit as stored (shared, do not change it)."""
    return json.loads((data.DIR / "facade_kits" / name / "kit.json").read_text(encoding="utf-8"))


def rule(style, n, top):
    """The facade rule of storey n: default, then the storey number, then top (the top storey of its volume) win in turn."""
    st = style["facade"]["storeys"]
    return {**st.get("default", {}), **st.get(str(n), {}), **(st.get("top", {}) if top else {})}


def colours(style, lot_id, seed):
    """The building's colours from the style palette: one wall entry and one plinth entry, drawn by lot id and seed."""
    pal = style["facade"]["palette"]
    w = pal["walls"][int(data.draw(lot_id, seed, "wall colour") * len(pal["walls"]))]
    p = pal["plinths"][int(data.draw(lot_id, seed, "plinth colour") * len(pal["plinths"]))]
    return {"name": w["name"], "wall": w["wall"], "trim": w["trim"], "plinth": p["rgb"], "wood": pal["wood"]["rgb"]}


def path_of(w):
    return [tuple(p) for p in (w.get("outer") or w["line"])]


def band_walls(els):
    """(wall, storey, volume id, path) of the walls that carry bands: role outer, not a party wall, no other volume touches its path."""
    by = {e["id"]: e for e in els}
    vols = {e["id"]: [tuple(p) for p in e["polygon"]] for e in els if e["kind"] == "volume"}
    out = []
    for w in els:
        if w["kind"] != "wall" or w["role"] != "outer" or w.get("party"):
            continue
        s = by[w["parent"]]
        path = path_of(w)
        others = [P for i, P in vols.items() if i != s["parent"]]
        if not any(touches(a, b, others) for a, b in zip(path, path[1:])):
            out.append((w, s, s["parent"], path))
    return out


def normal(a, b):
    """The outward normal (right of the direction a to b: the volume lies on the left of its counter-clockwise outline)."""
    u = unit(a, b)
    return u[1], -u[0]


def joint_ok(p, q, r):
    """True if the corner at q between the segments pq and qr can be mitred (not turned back onto itself)."""
    return 1 + dot(normal(p, q), normal(q, r)) >= SHARP


def link(bands):
    """Set prev and next: the band of the same module and z0 whose path starts where this one ends, at a corner that can be mitred."""
    start = {}
    for b in bands:
        start.setdefault((b["module"], round(b["z0"], 6)), []).append(b)
    for b in bands:
        p = b["path"]
        nxt = [c for c in start[(b["module"], round(b["z0"], 6))] if c is not b and dist(c["path"][0], p[-1]) <= 1e-6 and joint_ok(p[-2], p[-1], c["path"][1])]
        if nxt:
            c = min(nxt, key=lambda c: c["id"])
            b["next"], c["prev"] = c["id"], b["id"]


def overlap(a0, a1, b0, b1):
    return min(a1, b1) - max(a0, b0) > 1e-6


def make(els, style, lot_id, seed):
    """(elements, report) of the facade level of one building made with the shell level."""
    fa = style["facade"]
    K = kit(fa["kit"])["modules"]
    by = {e["id"]: e for e in els}
    ops = {}
    for o in (e for e in els if e["kind"] == "opening"):
        ops.setdefault(o["parent"], []).append(o)
    walls = band_walls(els)
    out, bands, dropped = [], [], {}
    col = {}  # (volume, wall index) -> list of (z0, z1) of its bands, for the room of the pieces
    for w, s, vid, path in walls:
        r = rule(style, s["number"], s["number"] == by[vid]["storeys"])
        k = wall_index(w["id"])
        for key, at in (("floorBand", "floor"), ("topBand", "top")):
            m = r.get(key)
            if not m:
                continue
            h = K[m]["pc_size"][1]
            z0 = s["z0"] if at == "floor" else s["z0"] + s["height"] - h
            bands.append({"id": "%s/%s" % (w["id"], m), "kind": "facade", "parent": w["id"], "level": "facade", "part": "band", "module": m, "wall": w["id"],
                          "path": [list(p) for p in path], "z0": z0, "height": h, "prev": None, "next": None, "gaps": [],
                          "colour": "plinth" if m == "plinth" else "trim"})
            col.setdefault((vid, k), []).append((z0, z0 + h))
    link(bands)
    pieces = {}  # wall id -> pieces
    crown = {}  # (volume, wall index, bay index, storey) -> top of the crown
    holes = {wid: [(o["id"], (o["u0"], o["u1"], o["z0"], o["z0"] + o["height"])) for o in os_] for wid, os_ in ops.items()}  # wall id -> [(opening, rect)]
    for w, s, vid, path in sorted(walls, key=lambda x: x[1]["number"]):  # bottom up: the crown below is known before the apron above
        r = rule(style, s["number"], s["number"] == by[vid]["storeys"])
        k = wall_index(w["id"])
        bz = col.get((vid, k), [])
        for o in sorted(ops.get(w["id"], []), key=lambda o: o["u0"]):
            i = int(o["id"].rsplit("/o", 1)[1])
            ps = parts(o, r.get(o["type"], []), K, s, by[s["id"] + "/slab"]["thickness"], bz, crown.get((vid, k, i, s["number"] - 1)),
                       above_sill(els, by, o, vid, k, i, s, r, K, style))
            crown[(vid, k, i, s["number"])] = max([p["z0"] + p["height"] for p in ps if p["part"] in ("hood", "keystone", "bracket", "surround")] or [o["z0"] + o["height"]])
            pieces.setdefault(w["id"], []).extend(ps)
        if r.get("consoles") and r.get("topBand"):
            m, top = r["consoles"], s["z0"] + s["height"]
            cw, ch = K[m]["pc_size"][:2]
            bays = sorted((e for e in els if e["kind"] == "bay" and e["parent"] == vid and e["id"].startswith("%s/w%d/b" % (vid, k))), key=lambda e: e["index"])
            us = [b["u0"] + f * (b["u1"] - b["u0"]) for b in bays for f in (0.25, 0.75)]
            pieces.setdefault(w["id"], []).extend(piece("%s/console%d" % (w["id"], j), w["id"], "console", m, u, top - K[m]["underTopM"] - ch, cw, ch, "trim")
                                                  for j, u in enumerate(us, 1))
    L = {w["id"]: sum(dist(a, b) for a, b in zip(path, path[1:])) for w, _, _, path in walls}
    for wid, ps in pieces.items():
        for p in ps:
            u0, u1, z1 = p["u"] - p["width"] / 2, p["u"] + p["width"] / 2, p["z0"] + p["height"]
            mine = p["parent"] if p["part"] != "console" else None
            if u0 < -TOL or u1 > L[wid] + TOL:
                dropped.setdefault((wid, "the piece leaves its wall"), []).append(p["id"])
            elif any(overlap(u0, u1, a0, a1) and overlap(p["z0"], z1, b0, b1) for oid, (a0, a1, b0, b1) in holes.get(wid, []) if oid != mine):
                dropped.setdefault((wid, "the piece cuts into another opening"), []).append(p["id"])
            else:
                out.append(p)
    kept = {}
    for p in out:
        kept.setdefault(p["wall"], []).append(p)
    for b in bands:  # gaps: where a hole or a piece (not a console of the cornice) crosses the band
        z0, z1 = b["z0"], b["z0"] + b["height"]
        cuts = [(u0, u1) for _, (u0, u1, h0, h1) in holes.get(b["wall"], []) if overlap(h0, h1, z0, z1)]
        cuts += [(p["u"] - p["width"] / 2, p["u"] + p["width"] / 2) for p in kept.get(b["wall"], []) if p["part"] != "console" and overlap(p["z0"], p["z0"] + p["height"], z0, z1)]
        gaps = []
        for a, c in sorted(cuts):
            if gaps and a <= gaps[-1][1] + 1e-9:
                gaps[-1][1] = max(gaps[-1][1], c)
            else:
                gaps.append([a, c])
        b["gaps"] = gaps
    report = [{"kind": "facade_dropped", "wall": wid, "pieces": ids, "why": why} for (wid, why), ids in sorted(dropped.items())]
    return bands + out, report


def wall_index(wid):
    return int(re.search(r"/w(\d+)$", wid).group(1))


def piece(pid, wid, part, module, u, z0, w, h, colour):
    return {"id": pid, "kind": "facade", "parent": pid.rsplit("/", 1)[0], "level": "facade", "part": part, "module": module, "wall": wid,
            "u": u, "z0": z0, "width": w, "height": h, "colour": colour}


def above_sill(els, by, o, vid, k, i, s, r, K, style):
    """The bottom of the sill (or the hole) of the window above this opening in the same column, or None."""
    up = by.get("%s/s%d/w%d/o%d" % (vid, s["number"] + 1, k, i))
    if not up:
        return None
    s2 = by[by[up["parent"]]["parent"]]
    r2 = rule(style, s2["number"], s2["number"] == by[vid]["storeys"])
    m = next((p for p in r2.get(up["type"], []) if K.get(p, {}).get("pc_role") == "sill"), None)
    return up["z0"] - (K[m]["pc_size"][1] if m else 0.0)


def parts(o, names, K, s, slab, bands, below, above):
    """The pieces of opening o for the part names of its rule. bands: (z0, z1) of the bands of its wall column; below: the crown top of the window
    below (or None); above: the sill bottom of the window above (or None)."""
    c, W, H, z0 = (o["u0"] + o["u1"]) / 2, o["width"], o["height"], o["z0"]
    top = z0 + H
    ceil = min([b0 for b0, _ in bands if b0 >= top - 1e-6] + [above if above is not None else s["z0"] + s["height"]])
    role = lambda n: K[n]["pc_role"]
    pick = lambda want: next((n for n in names if role(n) == want), None)
    mk = lambda part, m, u, zb, w, h, colour, suffix="": piece("%s/%s%s" % (o["id"], part, suffix), o["parent"], part, m, u, zb, w, h, colour)
    out = []
    fr = pick("frame")
    bar = K[fr]["barM"] if fr else 0.0
    if fr:
        out.append(mk("frame", fr, c, z0, W, H, "wood"))
    sa = pick("sash")
    if sa:
        iw, ih = W - 2 * bar, H - 2 * bar
        if K[sa]["layout"] == "T":
            t = K[sa]["transomShare"]
            out += [mk("sash", sa, c + f * iw / 4, z0 + bar, iw / 2, ih * t, "wood", x) for f, x in ((-1, ".l"), (1, ".r"))]
            out.append(mk("sash", sa, c, z0 + bar + ih * t, iw, ih * (1 - t), "wood", ".t"))
        else:
            out += [mk("sash", sa, c + f * iw / 4, z0 + bar, iw / 2, ih, "wood", x) for f, x in ((-1, ".l"), (1, ".r"))]
    lf = pick("leaf")
    if lf:
        lh = H * K[lf]["share"]
        out += [mk("leaf", lf, c + f * W / 4, z0, W / 2, lh, "wood", x) for f, x in ((-1, ".l"), (1, ".r"))]
        fl = pick("fanlight")
        if fl and H - lh > 1e-6:
            out.append(mk("fanlight", fl, c, z0 + lh, W, H - lh, "wood"))
    su = pick("surround")
    sw = W + 2 * K[su]["frameM"] if su else W
    stop = top
    if su and ceil - top >= K[su]["frameM"] - 1e-9:  # with less room above the hole the head bar would cover it: no surround (the band above is its head)
        out.append(mk("surround", su, c, z0, sw, H + K[su]["frameM"], "trim"))
        stop = top + K[su]["frameM"]
    si = pick("sill")
    floor = max([b1 for b0, b1 in bands if b1 <= z0 + 1e-6 and b0 >= s["z0"] - 1e-6] + [s["z0"] + slab] + ([below] if below is not None else []))
    sill_z = z0
    if si:
        h = K[si]["pc_size"][1]
        out.append(mk("sill", si, c, z0 - h, sw + 2 * K[si]["sideM"], h, "trim"))
        sill_z = z0 - h
    hd = pick("hood")
    hood = None
    if hd:
        h = min(K[hd]["pc_size"][1], ceil - stop)
        if h >= K[hd]["minH"] - 1e-9:
            hood = mk("hood", hd, c, stop, sw + 2 * K[hd]["sideM"], h, "trim")
            out.append(hood)
            br = pick("bracket")
            if br:
                bw = K[br]["pc_size"][0]
                bh = min(K[br]["pc_size"][1], stop - z0)
                if bh >= K[br]["minH"] - 1e-9:
                    out += [mk("bracket", br, c + f * (sw + bw) / 2, stop - bh, bw, bh, "trim", x) for f, x in ((-1, ".l"), (1, ".r"))]
    ks = pick("keystone")
    if ks:
        h = min(K[ks]["pc_size"][1], (hood["z0"] if hood else ceil) - top)
        if h >= K[ks]["minH"] - 1e-9:
            out.append(mk("keystone", ks, c, top, K[ks]["pc_size"][0], h, "trim"))
    ap = pick("apron")
    if ap and sill_z - floor >= K[ap]["minH"] - 1e-9:
        out.append(mk("apron", ap, c, floor, sw, sill_z - floor, "trim"))
    return out
