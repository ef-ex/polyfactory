"""The review picture of a buildings file. Pillow is allowed here only.

Left: the plan. The lot is a light area with a grey outline, the front edge is drawn thick, the envelope (lot moved in by the
setbacks) is dashed, the footprint is filled in the colour of its style, courtyards stay open, and each volume carries its
number of storeys. Right: the masses in a simple axonometric view from the south east, flat shaded, with a line at every
storey. Both views have a scale bar. The axonometric view sorts the volumes by their centre, so it can show a wrong
overlap between volumes of different height that stand close together.
"""
import math
import re

from PIL import Image, ImageDraw, ImageFont

from . import data
from .geom import dist, edges, inside, sarea

BACKGROUND, LOT, LOT_EDGE, ENVELOPE, INK = (246, 245, 240), (232, 232, 222), (150, 150, 140), (60, 90, 160), (30, 30, 34)
PALETTE = [(214, 170, 95), (192, 118, 112), (112, 150, 192), (128, 170, 108), (172, 132, 190)]
SS, PANEL, PAD = 2, 520, 18
C30, S30 = math.cos(math.radians(30)), 0.5


def _label_point(poly):
    """A point inside the polygon, near its centre: the area centroid, or the middle of the longest scan line if that lies outside."""
    a = sarea(poly)
    cx = sum((p[0] + q[0]) * (p[0] * q[1] - q[0] * p[1]) for p, q in edges(poly)) / (6 * a)
    cz = sum((p[1] + q[1]) * (p[0] * q[1] - q[0] * p[1]) for p, q in edges(poly)) / (6 * a)
    if inside(poly, (cx, cz)):
        return cx, cz
    xs = sorted(p[0] + (cz - p[1]) / (q[1] - p[1]) * (q[0] - p[0]) for p, q in edges(poly) if (p[1] > cz) != (q[1] > cz))
    x0, x1 = max(zip(xs[::2], xs[1::2]), key=lambda s: s[1] - s[0])
    return (x0 + x1) / 2, cz


def _dashed(dr, pts, fill, width, dash=6, gap=4):
    for a, b in edges(pts):
        d = dist(a, b)
        t = 0.0
        while t < d:
            e = min(t + dash * SS, d)
            dr.line([(a[0] + (b[0] - a[0]) * t / d, a[1] + (b[1] - a[1]) * t / d), (a[0] + (b[0] - a[0]) * e / d, a[1] + (b[1] - a[1]) * e / d)], fill=fill, width=width)
            t = e + gap * SS


def _scale_bar(dr, x, y, k, font, along=(1.0, 0.0), room=PANEL):
    m = max([m for m in (1, 2, 5, 10, 20, 50, 100, 200) if m * k * SS <= room * SS * 0.3] or [1])
    ex, ey = x + m * k * SS * along[0], y + m * k * SS * along[1]
    dr.line((x, y, ex, ey), fill=(0, 0, 0), width=2 * SS)
    for px, py in ((x, y), (ex, ey)):
        dr.line((px, py - 4 * SS, px, py + 4 * SS), fill=(0, 0, 0), width=2 * SS)
    dr.text((x, y - 7 * SS), "%g m" % m, fill=(0, 0, 0), font=font, anchor="ls")


def _shade(c, f):
    return tuple(min(255, round(v * f)) for v in c)


def render(city, path=None):
    """Returns the image (also saved to `path`)."""
    lots = {l["id"]: l for l in city["lots"]}
    styles = sorted({b["style"] for b in city["buildings"]})
    colour = {s: PALETTE[i % len(PALETTE)] for i, s in enumerate(styles)}
    font = ImageFont.load_default(size=11 * SS)
    big = ImageFont.load_default(size=13 * SS)
    vols = [(b, v) for b in city["buildings"] for v in b["elements"] if v["kind"] == "volume"]
    pts = [tuple(p) for l in city["lots"] for p in l["polygon"]] or [(0.0, 0.0)]
    x0, z0 = min(p[0] for p in pts), min(p[1] for p in pts)
    x1, z1 = max(p[0] for p in pts), max(p[1] for p in pts)
    top = max([v["z0"] + v["height"] for _, v in vols] or [0])
    proj = lambda x, z, h=0.0: ((x - z) * C30, (x + z) * S30 - h)
    cor = [proj(x, z, h) for x in (x0, x1) for z in (z0, z1) for h in (0, top)]
    ax0, ay0 = min(c[0] for c in cor), min(c[1] for c in cor)
    ax1, ay1 = max(c[0] for c in cor), max(c[1] for c in cor)
    inner = PANEL - 2 * PAD
    kp = min(inner / max(x1 - x0, 1e-9), 640 / max(z1 - z0, 1e-9))
    ka = min(inner / max(ax1 - ax0, 1e-9), 640 / max(ay1 - ay0, 1e-9))
    H = max(round((z1 - z0) * kp), round((ay1 - ay0) * ka)) + 2 * PAD + 44
    img = Image.new("RGB", (2 * PANEL * SS, H * SS), BACKGROUND)
    dr = ImageDraw.Draw(img)
    plan = lambda p: (((p[0] - x0) * kp + PAD) * SS, ((p[1] - z0) * kp + PAD + 18) * SS)

    def axo(x, z, h=0.0):
        sx, sy = proj(x, z, h)
        return (((sx - ax0) * ka + PANEL + PAD) * SS, ((sy - ay0) * ka + PAD + 18) * SS)
    dr.line((PANEL * SS, 0, PANEL * SS, H * SS), fill=(200, 200, 194), width=SS)
    dr.text((PAD * SS, 6 * SS), "plan: lot, setback line (dashed), footprint, storeys", fill=INK, font=big)
    dr.text(((PANEL + PAD) * SS, 6 * SS), "masses seen from the south east", fill=INK, font=big)
    for l in city["lots"]:  # lots, both views
        P = [tuple(p) for p in l["polygon"]]
        if len(P) < 3:  # a lot that failed to load: nothing to draw
            continue
        dr.polygon([plan(p) for p in P], fill=LOT, outline=LOT_EDGE, width=SS)
        dr.polygon([axo(*p) for p in P], fill=LOT, outline=LOT_EDGE, width=SS)
        for (a, b), r in zip(edges(P), l["roles"]):
            if r == "front":
                dr.line([plan(a), plan(b)], fill=INK, width=3 * SS)
    for b in city["buildings"]:
        if b["envelope"]["polygon"]:
            _dashed(dr, [plan(p) for p in b["envelope"]["polygon"]], ENVELOPE, SS)
        if b["footprint"] is None and lots[b["lot"]]["polygon"]:  # a red cross over a lot that got no building
            c = [tuple(p) for p in lots[b["lot"]]["polygon"]]
            (lx0, lz0), (lx1, lz1) = (min(p[0] for p in c), min(p[1] for p in c)), (max(p[0] for p in c), max(p[1] for p in c))
            for p, q in (((lx0, lz0), (lx1, lz1)), ((lx0, lz1), (lx1, lz0))):
                dr.line([plan(p), plan(q)], fill=(200, 30, 30), width=2 * SS)
    for b, v in vols:  # plan: volumes; courtyards stay open because no volume covers them
        dr.polygon([plan(p) for p in v["polygon"]], fill=colour[b["style"]], outline=INK, width=SS)
    for b, v in vols:
        poly = [tuple(p) for p in v["polygon"]]
        if v["z0"] == 0 and abs(sarea(poly)) * kp * kp > 160:
            dr.text(plan(_label_point(poly)), str(v["storeys"]), fill=INK, font=font, anchor="mm", stroke_width=SS, stroke_fill=(255, 255, 255))
    centre = lambda bv: sum(_label_point([tuple(p) for p in bv[1]["polygon"]]))
    for b, v in sorted(vols, key=centre):  # axonometric, far volumes first
        poly = [tuple(p) for p in v["polygon"]]
        z_lo, z_hi = v["z0"], v["z0"] + v["height"]
        lines = [s["z0"] for s in b["elements"] if s["kind"] == "storey" and s["parent"] == v["id"]][1:]
        for p, q in edges(poly):
            d = dist(p, q)
            n = ((q[1] - p[1]) / d, -(q[0] - p[0]) / d)  # outward: the polygon is counter-clockwise
            if n[0] + n[1] <= 1e-9:  # faces away from the camera
                continue
            c = _shade(colour[b["style"]], 0.55 + 0.35 * max(0.0, n[0] * 0.8 + n[1] * 0.6))
            dr.polygon([axo(*p, z_lo), axo(*q, z_lo), axo(*q, z_hi), axo(*p, z_hi)], fill=c, outline=_shade(c, 0.7))
            for h in lines:
                dr.line([axo(*p, h), axo(*q, h)], fill=_shade(c, 0.7), width=SS)
        dr.polygon([axo(*p, z_hi) for p in poly], fill=_shade(colour[b["style"]], 1.12), outline=_shade(colour[b["style"]], 0.7))
    y1, y2 = (H - 30) * SS, (H - 10) * SS
    _scale_bar(dr, PAD * SS, y1, kp, font)
    m_ax = max([m for m in (1, 2, 5, 10, 20, 50, 100, 200) if m * ka * SS <= PANEL * SS * 0.3] or [1])
    _scale_bar(dr, (PANEL + PAD) * SS, y1 - m_ax * ka * SS * S30 + 4 * SS, ka, font, along=(C30, S30))  # along the x axis: down and to the right
    dr.text((PAD * SS, y2), "thick line = front, dashed line = setback line, number = storeys", fill=INK, font=font, anchor="ls")
    for i, s in enumerate(styles):  # legend
        x = (PANEL + PAD + i * 190) * SS
        dr.rectangle((x, y2 - 9 * SS, x + 14 * SS, y2 + 1 * SS), fill=colour[s])
        dr.text((x + 20 * SS, y2), s, fill=INK, font=font, anchor="ls")
    img = img.resize((2 * PANEL, H), Image.LANCZOS)
    if path:
        img.save(path)
    return img


# --- the structure level: floor plans and a section, like an architect's drawing -------------------------------------------------
WALL, WALLN, SLAB, BAYC, ROOF, OKC = (20, 20, 22), (128, 128, 138), (150, 150, 156), (30, 110, 200), (196, 60, 40), (40, 130, 80)
MAX_K = 36  # px per m at most: a step of 0.15 m in a wall is then 5 px in the section
SHEET = 2400  # the widest sheet of one building (px)


def _chord(poly, c, d):
    """The pieces (s0, s1) of the line c + s * d inside the polygon."""
    cross = lambda a, b: a[0] * b[1] - a[1] * b[0]
    ss = []
    for p, q in edges([tuple(x) for x in poly]):
        e, w = (q[0] - p[0], q[1] - p[1]), (p[0] - c[0], p[1] - c[1])
        den = cross(d, e)
        if den and 0 <= cross(w, d) / den < 1:
            ss.append(cross(w, e) / den)
    ss.sort()
    return list(zip(ss[::2], ss[1::2]))


def _arrow(dr, a, b, fill, w):
    dr.line([a, b], fill=fill, width=w)
    L = dist(a, b) or 1.0
    u, n = ((b[0] - a[0]) / L, (b[1] - a[1]) / L), (-(b[1] - a[1]) / L, (b[0] - a[0]) / L)
    h = min(7 * SS, L / 3)
    for tip, sg in ((b, -1), (a, 1)):
        dr.polygon([tip, (tip[0] + sg * u[0] * h + n[0] * h / 2, tip[1] + sg * u[1] * h + n[1] * h / 2), (tip[0] + sg * u[0] * h - n[0] * h / 2, tip[1] + sg * u[1] * h - n[1] * h / 2)], fill=fill)


def _fields(slab, walls):
    """The room fields of a slab: the gaps (lo, hi) along its span direction between the bearing walls."""
    d = slab["span_dir"]
    pr = lambda poly: [q[0] * d[0] + q[1] * d[1] for q in poly]
    cur, gaps = min(pr(slab["polygon"])), []
    for a, b in sorted((min(pr(w["polygon"])), max(pr(w["polygon"]))) for w in walls if w["bearing"]) + [(max(pr(slab["polygon"])), 0)]:
        if a - cur > 0.3:
            gaps.append((cur, a))
        cur = max(cur, b)
    return gaps


def _limit(b):
    """The span limit (m) of the construction system of a building, 0 for none."""
    return data.load("system", data.load("style", b["style"])["constructionSystem"])["maxSpanM"]


def _storey_plan(dr, els, n, to, font, arrows, limit):
    """One floor plan: bearing walls black and the others grey, with their thickness; bay axes as thin blue marks outside the facade; one arrow per
    room field for the slab span, green when it is within the limit and red with a mark ('!' and the limit) when it is over.
    n is the storey number, None for the top storey of each volume. limit: {volume id: limit}."""
    by = {e["id"]: e for e in els}
    top = {}
    for e in els:
        if e["kind"] == "storey":
            top[e["parent"]] = max(top.get(e["parent"], 0), e["number"])
    pick = lambda sid: by[sid]["number"] == (n or top[by[sid]["parent"]])
    for e in els:
        if e["kind"] == "storey" and pick(e["id"]):
            dr.polygon([to(p) for p in e["polygon"]], fill=(238, 236, 228))
    for e in els:
        if e["kind"] == "wall" and pick(e["parent"]):
            dr.polygon([to(p) for p in e["polygon"]], fill=WALL if e["bearing"] else WALLN)
    for e in els:
        if e["kind"] == "bay":
            m = by[e["wall"]]
            w = by.get(re.sub(r"/s\d+/", "/s%d/" % (n or top[by[m["parent"]]["parent"]]), e["wall"]))
            if w:
                (ax, az), (bx, bz) = w["line"]
                L = dist((ax, az), (bx, bz))
                u, out = ((bx - ax) / L, (bz - az) / L), ((bz - az) / L, -(bx - ax) / L)  # outward: the volume is on the left of its wall line
                mid = (e["u0"] + e["u1"]) / 2
                p = (ax + u[0] * mid, az + u[1] * mid)
                dr.line([to(p), to((p[0] + out[0] * 0.9, p[1] + out[1] * 0.9))], fill=BAYC, width=SS)
    for e in (els if arrows else []):
        if e["kind"] == "slab" and pick(e["parent"]):
            d, c = e["span_dir"], _label_point([tuple(p) for p in e["polygon"]])
            cc = c[0] * d[0] + c[1] * d[1]
            lim = limit.get(by[e["parent"]]["parent"], 0)
            for a, b in _fields(e, [w for w in els if w["kind"] == "wall" and w["parent"] == e["parent"]]):
                over = lim > 0 and b - a > lim + 1e-6
                col = ROOF if over else OKC
                pt = lambda s: to((c[0] + d[0] * (s - cc), c[1] + d[1] * (s - cc)))
                _arrow(dr, pt((a + b) / 2 - (b - a) * 0.4), pt((a + b) / 2 + (b - a) * 0.4), col, SS * (2 if over else 1))
                al, mid = (d[1], -d[0]), pt((a + b) / 2)
                dr.text((mid[0] + al[0] * 10 * SS, mid[1] + al[1] * 10 * SS), "! %.1f > %g" % (b - a, lim) if over else "%.1f" % (b - a), fill=col, font=font, anchor="mm", stroke_width=SS, stroke_fill=(255, 255, 255))


def render_structure(city, path=None, only=None):
    """The picture of the structure level. One building (the only one, or `only`, a building id): the ground plan, the top plan and the section
    across the tract side by side, all at one scale (at most MAX_K px per m, on a sheet of at most SHEET px), so that the steps of the wall
    thickness can be seen in the section. Several buildings: one plan of all ground storeys. Returns the image (also saved to `path`)."""
    bs = [b for b in city["buildings"] if b["footprint"] and "structure" in b.get("levels", [])]
    bs = [b for b in bs if b["id"] == only] if only else bs
    font, big = ImageFont.load_default(size=11 * SS), ImageFont.load_default(size=13 * SS)
    one = len(bs) == 1
    els = [e for b in bs for e in b["elements"]]
    limit = {e["id"]: _limit(b) for b in bs for e in b["elements"] if e["kind"] == "volume"}
    pts = [tuple(p) for e in els if e["kind"] == "building" for p in e["polygon"]] or [(0.0, 0.0)]
    x0, z0, x1, z1 = min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)
    xe, ze = max(x1 - x0, 1e-9), max(z1 - z0, 1e-9)
    top = {}
    for e in els:
        if e["kind"] == "storey":
            top[e["parent"]] = max(top.get(e["parent"], 0), e["number"])
    f = _section_frame(els) if one else None
    lab = 200  # px left of the section for the storey labels
    if one:  # a plan is (xe + 1.8) * k + 28 px wide (the bay marks take 0.9 m and 14 px on each side)
        k = min(MAX_K, (SHEET - 2 * PAD - lab - 60 - 56) / (2 * (xe + 1.8) + f["width"]), (1500 - 100) / max(ze + 1.8, f["height"] + 2))
    else:
        k = min((1000 - 2 * PAD - 28) / (xe + 1.8), 520 / (ze + 1.8))
    mg = round(0.9 * k) + 14
    pw, ph = round(xe * k) + 2 * mg, round(ze * k) + 2 * mg
    head, foot = 28, 70
    sh = round(f["height"] * k) + 70 if one else 0
    Wd = 2 * pw + round(f["width"] * k) + lab + 2 * PAD + 20 if one else 1000
    H = head + max(ph, sh) + foot
    img = Image.new("RGB", (Wd * SS, H * SS), BACKGROUND)
    dr = ImageDraw.Draw(img)
    for i, (title, n) in enumerate([("Ground floor plan", 1), ("Top floor plan", None)] if one else [("Ground floor plan of %d buildings" % len(bs), 1)]):
        ox = PAD + i * pw
        to = lambda p, ox=ox: ((ox + mg + (p[0] - x0) * k) * SS, (head + mg + (p[1] - z0) * k) * SS)
        dr.text((ox * SS, 6 * SS), title, fill=INK, font=big)
        _storey_plan(dr, els, n, to, font, one, limit)
        at = lambda e: e["number"] == (n or top[e["parent"]])
        sid = {e["id"] for e in els if e["kind"] == "storey" and at(e)}
        ts = lambda role: sorted({e["thickness"] for e in els if e["kind"] == "wall" and e["parent"] in sid and (e["role"] == "spine") == (role == "spine")}, reverse=True)
        note = "outer walls " + " / ".join("%g" % t for t in ts("outer")) + " m" + (", spine wall %g m" % ts("spine")[0] if ts("spine") else "")
        dr.text((ox * SS, (head + ph + 6) * SS), note, fill=INK, font=font, anchor="ls")
        _scale_bar(dr, ox * SS, (head + ph + 30) * SS, k, font, room=pw)
    dr.text((PAD * SS, (H - 8) * SS), "black = bearing walls, grey = walls that carry no joists, blue marks = window axes (bays), arrow = span of the floor joists, number = clear span in m: green within the limit, red over it (!)", fill=INK, font=font, anchor="ls")
    if one:
        _section(dr, els, f, PAD + 2 * pw + lab, head + 24, k, font, big)
    img = img.resize((Wd, H), Image.LANCZOS)
    if path:
        img.save(path)
    return img


def _section_frame(els):
    """What the section shows: the first volume on the ground, the cut along its joists, the range of the cut, the roof and the height."""
    v = next(e for e in els if e["kind"] == "volume" and e["z0"] == 0)
    sts = sorted((e for e in els if e["kind"] == "storey" and e["parent"] == v["id"]), key=lambda e: e["number"])
    d = next(e for e in els if e["kind"] == "slab" and e["parent"] == sts[0]["id"])["span_dir"]
    c = _label_point([tuple(p) for p in v["polygon"]])
    cut = lambda poly: _chord(poly, c, d)
    lo, hi = min(a for s in sts for a, _ in cut(s["polygon"])), max(b for s in sts for _, b in cut(s["polygon"]))
    roof = next((e for e in els if e["kind"] == "roof"), None)
    eave = roof["eaveM"] if roof else 0
    rise = (hi - lo) / 2 * math.tan(math.radians(roof["pitchDeg"])) if roof else 0
    ztop = v["z0"] + v["height"]
    return {"sts": sts, "cut": cut, "lo": lo, "hi": hi, "roof": roof, "eave": eave, "rise": rise, "ztop": ztop, "width": hi - lo + 2 * eave, "height": ztop + rise}


def _section(dr, els, f, ox, top, k, font, big):
    """A cut across the tract of the first ground volume at the scale k of the plans: bearing walls black, the others grey, slabs grey, the roof as a line
    from its parameters. Every storey is labelled on the left with its outer wall and its spine wall, clear of the drawing."""
    sts, cut, lo, hi, roof, eave, ztop, rise = f["sts"], f["cut"], f["lo"], f["hi"], f["roof"], f["eave"], f["ztop"], f["rise"]
    t = math.tan(math.radians(roof["pitchDeg"])) if roof else 0
    base = top + 20 + round(f["height"] * k)
    X = lambda s: (ox + (s - lo + eave) * k) * SS
    Y = lambda z: (base - z * k) * SS
    dr.text(((ox - 200) * SS, (top - 18) * SS), "Section across the tract of the first volume, same scale as the plans", fill=INK, font=big)
    dr.line(((ox - 200) * SS, Y(0), X(hi + eave) + 12 * SS, Y(0)), fill=(110, 90, 60), width=2 * SS)
    for s in sts:
        ws = [w for w in els if w["kind"] == "wall" and w["parent"] == s["id"]]
        for w in ws:
            for a, b in cut(w["polygon"]):
                dr.rectangle((X(a), Y(s["z0"] + s["height"]), X(b), Y(s["z0"])), fill=WALL if w["bearing"] else WALLN)
        sl = next(e for e in els if e["kind"] == "slab" and e["parent"] == s["id"])
        for a, b in cut(sl["polygon"]):
            dr.rectangle((X(a), Y(s["z0"] + sl["thickness"]), X(b), Y(s["z0"])), fill=SLAB)
        outer = max((w["thickness"] for w in ws if w["role"] == "outer"), default=0)
        spine = max((w["thickness"] for w in ws if w["role"] == "spine"), default=0)
        dr.text(((ox - 10) * SS, Y(s["z0"] + s["height"] / 2)), "storey %d: outer %g m%s" % (s["number"], outer, ", spine %g m" % spine if spine else ""), fill=INK, font=font, anchor="rm")
    if roof:
        dr.line([(X(lo - eave), Y(ztop - eave * t)), (X((lo + hi) / 2), Y(ztop + rise)), (X(hi + eave), Y(ztop - eave * t))], fill=ROOF, width=2 * SS)
        dr.text((X((lo + hi) / 2), Y(ztop + rise) - 8 * SS), "%s roof, %g deg" % (roof["family"], roof["pitchDeg"]), fill=ROOF, font=font, anchor="ms")
    _scale_bar(dr, ox * SS, (base + 30) * SS, k, font, room=f["width"] * k)
