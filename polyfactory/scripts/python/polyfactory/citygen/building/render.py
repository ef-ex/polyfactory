"""The review picture of a buildings file. Pillow is allowed here only.

Left: the plan. The lot is a light area with a grey outline, the front edge is drawn thick, the envelope (lot moved in by the
setbacks) is dashed, the footprint is filled in the colour of its style, courtyards stay open, and each volume carries its
number of storeys. Right: the masses in a simple axonometric view from the south east, flat shaded, with a line at every
storey. Both views have a scale bar. The axonometric view sorts the volumes by their centre, so it can show a wrong
overlap between volumes of different height that stand close together.
"""
import math

from PIL import Image, ImageDraw, ImageFont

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


def _scale_bar(dr, x, y, k, font, along=(1.0, 0.0)):
    m = max([m for m in (1, 2, 5, 10, 20, 50, 100, 200) if m * k * SS <= PANEL * SS * 0.3] or [1])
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
