"""Footprints. The envelope is the lot moved inward by the setback of each edge role. Mode lot: the footprint is the envelope.
Mode fit: a library shape is oriented to the front edge and fitted inside the envelope. A drawn footprint is used as it is."""
from . import data
from .geom import area, contains, dist, edges, inset, sarea

GRID = 8  # sizes tried per shape: the library range in GRID steps, then a bisection between the last fit and the first miss
STEP = 0.5  # smallest step of the position search along the front and into the lot, in metres
BIS = 24


def setbacks(style, roles):
    t = style["footprint"]["setbackByRole"]
    return [float(t[r]) for r in roles]


def envelope(lot, style):
    """(setbacks per lot edge, loops of the envelope largest first). Several loops: the lot is pinched, the first one is used."""
    ds = setbacks(style, lot["roles"])
    return ds, inset(lot["polygon"], ds)


def front_frame(lot):
    """(origin, u, v, length) of the longest front edge: u runs along it, v points into the lot (left of u for a counter-clockwise lot)."""
    ed = [(a, b) for (a, b), r in zip(edges(lot["polygon"]), lot["roles"]) if r == "front"] or edges(lot["polygon"])
    a, b = max(ed, key=lambda e: dist(*e))
    d = dist(a, b)
    u = ((b[0] - a[0]) / d, (b[1] - a[1]) / d)
    return a, u, (-u[1], u[0]), d


# --- shapes: local frame, u along the front, v into the lot; polygons counter-clockwise, holes clockwise ---------------------
def ranges(shape, over, wing):
    """{width: (lo, hi), depth: (lo, hi)} for a shape under the style's param overrides (a number fixes, a pair narrows
    inside the library range), or None if the library min plus the gap rule leave no room."""
    out = {}
    for k in ("width", "depth"):
        lo, hi = shape["params"][k]["min"], shape["params"][k]["max"]
        v = over.get(k)
        if v is not None:
            vlo, vhi = (v, v) if isinstance(v, (int, float)) else v
            lo, hi = max(lo, vlo), min(hi, vhi)
        out[k] = [lo, hi]
    g = shape.get("gap", 0)
    # smallest width and depth so that the court, notch or free side stays at least `gap` wide
    need = {"L": (wing + g, wing + g), "U": (2 * wing + g, wing + g), "O": (2 * wing + g, 2 * wing + g),
            "T": (wing + 2 * g, wing + g), "H": (2 * wing + g, wing + g)}.get(shape["kind"])
    if need:
        out["width"][0], out["depth"][0] = max(out["width"][0], need[0]), max(out["depth"][0], need[1])
    return None if any(lo > hi for lo, hi in out.values()) else {k: tuple(v) for k, v in out.items()}


def make(shape, width, depth, wing, flip=False):
    """(outer, holes, parts) in the local frame. A part is {role, polygon[, on]}; parts tile the footprint (the tower of
    podium_tower stands on the podium and overlaps it)."""
    W, D, w, k = width, depth, wing, shape["kind"]
    rect = lambda u0, v0, u1, v1: [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    holes = []
    if k == "rect":
        outer, parts = rect(0, 0, W, D), [("main", rect(0, 0, W, D))]
    elif k == "L":
        outer = [(0, 0), (W, 0), (W, w), (w, w), (w, D), (0, D)]
        parts = [("front", rect(0, 0, W, w)), ("side", rect(0, w, w, D))]
    elif k == "U":
        outer = [(0, 0), (W, 0), (W, D), (W - w, D), (W - w, w), (w, w), (w, D), (0, D)]
        parts = [("front", rect(0, 0, W, w)), ("side", rect(W - w, w, W, D)), ("side", rect(0, w, w, D))]
    elif k == "O":
        outer, h = rect(0, 0, W, D), rect(w, w, W - w, D - w)
        holes, o = [h[::-1]], outer
        parts = [("front", [o[0], o[1], h[1], h[0]]), ("side", [o[1], o[2], h[2], h[1]]),
                 ("rear", [o[2], o[3], h[3], h[2]]), ("side", [o[3], o[0], h[0], h[3]])]
    elif k == "T":
        x0, x1 = (W - w) / 2, (W + w) / 2
        outer = [(0, 0), (W, 0), (W, w), (x1, w), (x1, D), (x0, D), (x0, w), (0, w)]
        parts = [("front", rect(0, 0, W, w)), ("rear", rect(x0, w, x1, D))]
    elif k == "H":
        v0, v1 = (D - w) / 2, (D + w) / 2
        outer = [(0, 0), (w, 0), (w, v0), (W - w, v0), (W - w, 0), (W, 0), (W, D), (W - w, D), (W - w, v1), (w, v1), (w, D), (0, D)]
        parts = [("side", rect(0, 0, w, D)), ("side", rect(W - w, 0, W, D)), ("rear", rect(w, v0, W - w, v1))]
    elif k == "podium_tower":
        tw, td = W * shape["ratios"]["tower_width"][1], D * shape["ratios"]["tower_depth"][1]
        outer = rect(0, 0, W, D)
        parts = [("podium", rect(0, 0, W, D)), ("tower", rect((W - tw) / 2, (D - td) / 2, (W + tw) / 2, (D + td) / 2))]
    else:
        raise ValueError("unknown shape kind %r" % k)
    parts = [{"role": r, "polygon": p, **({"on": "podium"} if r == "tower" else {})} for r, p in parts]
    if flip:  # mirror in u, then reverse each ring to keep the winding
        m = lambda ring: [(W - x, y) for x, y in ring][::-1]
        outer, holes = m(outer), [m(h) for h in holes]
        for p in parts:
            p["polygon"] = m(p["polygon"])
    return outer, holes, parts


def _place(shape, env, bb, width, depth, wing, flip, cover):
    """First position (front first, then centred) where the shape lies inside the local envelope `env`: (outer, holes, parts) or None."""
    outer, holes, parts = make(shape, width, depth, wing, flip)
    if area(outer) - sum(area(h) for h in holes) > cover or width > bb[2] - bb[0] + 1e-9 or depth > bb[3] - bb[1] + 1e-9:
        return None
    ur, vr = bb[2] - bb[0] - width, bb[3] - bb[1] - depth
    stu, stv = max(STEP, ur / 20), max(STEP, vr / 16)
    mid = bb[0] + ur / 2
    us = sorted({mid, bb[0], bb[0] + ur} | {mid + s * k * stu for k in range(1, int(ur / stu / 2) + 1) for s in (-1, 1)}, key=lambda x: abs(x - mid))
    vs = sorted({bb[1] + vr} | {bb[1] + k * stv for k in range(int(vr / stv) + 1)})
    for v in vs:
        for u in us:
            sh = lambda ring: [(x + u, y + v) for x, y in ring]
            if contains(env, sh(outer), 1e-9):  # tight: the validator allows 1e-6, so the two never add up
                return sh(outer), [sh(h) for h in holes], [{**p, "polygon": sh(p["polygon"])} for p in parts]
    return None


def fit(lot, style, env, key):
    """The largest size of an allowed shape that fits the envelope loop `env`: (footprint or None, list of what was tried).
    Shapes come in the order of a weighted draw, then by weight. Sizes: the grid of width and depth steps, largest area first,
    then each side grown to its limit. Cannot see: a shape whose smallest size fits but the fit is not monotone in size."""
    fp = style["footprint"]
    a, u, v, _ = front_frame(lot)
    loc = lambda p: ((p[0] - a[0]) * u[0] + (p[1] - a[1]) * u[1], (p[0] - a[0]) * v[0] + (p[1] - a[1]) * v[1])
    wld = lambda p: (a[0] + p[0] * u[0] + p[1] * v[0], a[1] + p[0] * u[1] + p[1] * v[1])
    lenv = [loc(p) for p in env]
    bb = (min(p[0] for p in lenv), min(p[1] for p in lenv), max(p[0] for p in lenv), max(p[1] for p in lenv))
    cover = fp["maxCover"] * area(lot["polygon"])
    weights = fp["shapes"]
    first = data.pick(weights, data.draw(*key, "shape"))
    order = [first] + sorted((s for s in weights if s != first and weights[s] > 0), key=lambda s: (-weights[s], s))
    tried = []
    for name in order:
        shape = data.load("shape", name)
        wr = shape["params"].get("wing")
        wing = style["volumeTopology"].get("courtyardDepthM") or (wr and (wr["min"] + wr["max"]) / 2) or 0
        if wr:
            wing = min(max(wing, wr["min"]), wr["max"])
        rg = ranges(shape, fp.get("params", {}), wing)
        if not rg:
            tried.append({"shape": name, "why": "no size range"})
            continue
        flips = [False, True] if shape["kind"] == "L" else [False]
        if data.draw(*key, "flip") < 0.5:
            flips.reverse()
        span = lambda k, t: rg[k][0] + t * (rg[k][1] - rg[k][0])
        try_t = lambda tw, td: next(((r, f) for f in flips if (r := _place(shape, lenv, bb, span("width", tw), span("depth", td), wing, f, cover))), None)
        gw = [1 - i / GRID for i in range(GRID + 1)] if rg["width"][0] < rg["width"][1] else [1.0]
        gd = [1 - i / GRID for i in range(GRID + 1)] if rg["depth"][0] < rg["depth"][1] else [1.0]
        if not try_t(0.0, 0.0):  # the smallest size does not fit: no size does
            tried.append({"shape": name, "why": "does not fit"})
            continue
        pairs = sorted(((tw, td) for tw in gw for td in gd), key=lambda p: (-span("width", p[0]) * span("depth", p[1]), -p[0], -p[1]))
        for tw, td in pairs:
            best = try_t(tw, td)
            if best:
                break
        t = [tw, td]
        for k in (0, 1):  # grow one side at a time: the next grid step if it fits, else bisect up to it
            while t[k] < 1:
                hi = min(1.0, t[k] + 1 / GRID)
                g = try_t(*[hi if j == k else t[j] for j in (0, 1)])
                if g:
                    t[k], best = hi, g
                    continue
                lo = t[k]
                for _ in range(BIS):
                    m = (lo + hi) / 2
                    g = try_t(*[m if j == k else t[j] for j in (0, 1)])
                    lo, best, hi = (m, g, hi) if g else (lo, best, m)
                t[k] = lo
                break
        (outer, holes, parts), flip = best
        shp = {"id": name, "params": {"width": span("width", t[0]), "depth": span("depth", t[1]), **({"wing": wing} if wr else {})}, "flip": flip,
               "origin": list(a), "u": list(u)}
        return ({"outer": [wld(p) for p in outer], "holes": [[wld(p) for p in h] for h in holes],
                 "parts": [{**p, "polygon": [wld(q) for q in p["polygon"]]} for p in parts], "shape": shp},
                tried + [{"shape": name, "why": "fits"}])
    return None, tried


def given(lot):
    """A drawn footprint: points of the outer ring, used as it is (counter-clockwise)."""
    p = [tuple(map(float, q)) for q in lot["footprint"]]
    return {"outer": p if sarea(p) > 0 else p[::-1], "holes": [], "shape": None}
