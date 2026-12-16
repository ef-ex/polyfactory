"""A top-down picture of a network, about 1000 px on the long side. Pillow is allowed here only.

Streets are drawn at their real width, one colour band per template element. Junction footprints sit
on top, kerb lines are dark, dead ends have a red ring. Ids are drawn only with labels=True.
"""
from PIL import Image, ImageDraw, ImageFont

from . import freeze, templates
from .geom import band_inner, length, nearest, offset, strip_line

BACKGROUND = (246, 245, 240)
JUNCTION = (104, 104, 112)
KERB = (30, 30, 34)
COLOURS = {"lane": (84, 84, 90), "bus": (160, 64, 64), "bike": (66, 146, 86), "parking": (122, 118, 120), "median": (118, 156, 104),
           "verge": (150, 186, 126), "sidewalk": (206, 203, 194), "shoulder": (134, 128, 116), "turn": (96, 96, 80)}
UNKNOWN = (150, 150, 150)
LOT, LOT_EDGE = (232, 238, 210), (140, 154, 104)  # a lot is a light area with a thin outline
INTERIOR = (196, 214, 232)  # the rest of a frontage block (courtyard or garden)
FROZEN = (120, 40, 200)  # outline of a frozen area (the blocks of the freeze) and its connection points
WARN = (255, 140, 0)  # outline of a street its junctions eat, ring round a junction that does not fit
SS = 2  # draw at twice the size, then shrink for smooth edges


def _cut(pts, a, b):
    """The part of a polyline between distances a and b from its start."""
    out, acc = [], 0.0
    for p, q in zip(pts, pts[1:]):
        d = ((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2) ** 0.5
        if acc + d > a and acc < b and d > 0:
            t0, t1 = max(a - acc, 0) / d, min(b - acc, d) / d
            for t in (t0, t1):
                pt = (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]))
                if not out or abs(pt[0] - out[-1][0]) + abs(pt[1] - out[-1][1]) > 1e-9:  # a point that rounding moved is the same point
                    out.append(pt)
        acc += d
    return out


def element_colour(t, d):
    """Colour of the element that lies at signed offset d (left positive) from the centre line."""
    t = templates.resolve(t)
    x = templates.half_widths(t)[0] - d  # distance from the left edge
    for e in t["elements"]:
        if x <= e["width"]:
            return COLOURS.get(e["type"], UNKNOWN)
        x -= e["width"]
    return UNKNOWN


def render(net, path=None, labels=False, size=1000):
    """Returns (image, to_pixel) where to_pixel maps a world (x, z) to a pixel of the image."""
    pts = [(n["x"], n["z"]) for n in net["nodes"]] + [tuple(p) for s in net["streets"] for p in s["points"]] + [tuple(p) for n in net["nodes"] for p in n.get("polygon", [])] + [tuple(p) for l in net.get("lots", []) + net.get("interiors", []) for p in l["polygon"]]
    pad = 2 + max([templates.total(s["template"]) for s in net["streets"]] or [0]) / 2
    x0, z0 = min(p[0] for p in pts) - pad, min(p[1] for p in pts) - pad
    x1, z1 = max(p[0] for p in pts) + pad, max(p[1] for p in pts) + pad
    margin = 24
    k = (size - 2 * margin) / max(x1 - x0, z1 - z0)
    W, H = round((x1 - x0) * k) + 2 * margin, round((z1 - z0) * k) + 2 * margin

    def px(p):
        return ((p[0] - x0) * k + margin, (p[1] - z0) * k + margin)
    img = Image.new("RGB", (W * SS, H * SS), BACKGROUND)
    dr = ImageDraw.Draw(img)
    big = lambda ps: [(a * SS, b * SS) for a, b in map(px, ps)]
    line = lambda ps, w=1.2: dr.line(big(ps), fill=KERB, width=round(w * SS), joint="curve")
    for r in net.get("interiors", []):
        dr.polygon(big([tuple(p) for p in r["polygon"]]), fill=INTERIOR)
    for l in net.get("lots", []):  # under the streets, so the kerb line stays on top
        dr.polygon(big([tuple(p) for p in l["polygon"]]), fill=LOT, outline=LOT_EDGE, width=SS)
    deg = {}
    for s in net["streets"]:
        for e in ("node_a", "node_b"):
            deg[s[e]] = deg.get(s[e], 0) + 1
        t = templates.resolve(s["template"])
        left = templates.half_widths(t)[0]
        c, ends = strip_line(s) or ([tuple(p) for p in s["points"]], None)
        x = 0.0
        for e in t["elements"]:
            dr.polygon(big(offset(c, left - x, ends) + offset(c, left - x - e["width"], ends)[::-1]), fill=COLOURS.get(e["type"], UNKNOWN))
            x += e["width"]
        line(offset(c, left, ends)), line(offset(c, left - x, ends))
    for n in net["nodes"]:
        poly = [tuple(p) for p in n.get("polygon", [])]
        if len(poly) < 3:
            continue
        dr.polygon(big(poly), fill=JUNCTION)
        arms = [s["points"] for s in net["streets"] if n["id"] in (s["node_a"], s["node_b"])]
        for p, q in zip(poly, poly[1:] + poly[:1]):  # the mouth edges lie across a street; they are not kerb
            if not any(nearest(a, ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))[0] < 1e-6 for a in arms):
                line([p, q])
        for c in n.get("corners", []):  # the sidewalk corners, with their kerb line
            ch = [tuple(p) for p in c["chain"]]
            inner = band_inner(ch, c["width"], [tuple(m) for m in c["ends"]])
            dr.polygon(big(ch + inner[::-1]), fill=COLOURS["sidewalk"])
            line(inner)
    by_id = {s["id"]: s for s in net["streets"]}
    for r in net["report"]:
        if r["kind"] == "infeasible" and r["street"] in by_id:
            s = by_id[r["street"]]
            left, right = templates.half_widths(s["template"])
            c = [tuple(p) for p in s["points"]]
            o = offset(c, left) + offset(c, -right)[::-1]
            dr.line(big(o + o[:1]), fill=WARN, width=3 * SS, joint="curve")
        if r["kind"] == "junction_invalid":
            m = 2 + max(templates.total(s["template"]) for s in net["streets"] if r["node"] in (s["node_a"], s["node_b"])) / 2
            (cx, cy), (ex, _) = big([r["at"]])[0], big([(r["at"][0] + m, r["at"][1])])[0]
            dr.ellipse((cx - (ex - cx), cy - (ex - cx), ex, cy + (ex - cx)), outline=WARN, width=3 * SS)
    area = net["options"].get("area")
    if area and "zones" in area:  # zone borders are thin lines
        for z in area["zones"]:
            line(z["outline"] + z["outline"][:1], 1.5)
    elif area and not area["options"]["outline_street"]:  # the outline is a thin line when it is not a street
        line(area["outline"] + area["outline"][:1], 1.5)
    for e in freeze.active(net["edits"]):
        for poly in e["snapshot"]["outline"]:
            dr.line(big([tuple(q) for q in poly] + [tuple(poly[0])]), fill=FROZEN, width=3 * SS, joint="curve")
        for n in e["snapshot"]["nodes"]:
            if n["id"] in e["snapshot"]["open"]:
                cx, cy = px((n["x"], n["z"]))
                r = 6 * SS
                dr.polygon([(cx * SS, cy * SS - r), (cx * SS + r, cy * SS), (cx * SS, cy * SS + r), (cx * SS - r, cy * SS)], fill=FROZEN)
    for n in net["nodes"]:
        if deg.get(n["id"]) == 1:
            cx, cy = px((n["x"], n["z"]))
            r = 5 * SS
            dr.ellipse((cx * SS - r, cy * SS - r, cx * SS + r, cy * SS + r), outline=(200, 30, 30), width=2 * SS)
    font = ImageFont.load_default(size=11 * SS)
    if labels:
        for s in net["streets"]:
            m = _cut(s["points"], length(s["points"]) / 2 - 0.01, length(s["points"]) / 2)
            dr.text(big([m[-1]])[0], s["id"], fill=(20, 60, 160), font=font, anchor="mm", stroke_width=SS, stroke_fill=(255, 255, 255))
        for n in net["nodes"]:
            dr.text(big([(n["x"], n["z"])])[0], n["id"], fill=(150, 60, 0), font=font, anchor="mm", stroke_width=SS, stroke_fill=(255, 255, 255))
    metres = max([m for m in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000) if m * k <= W * 0.3] or [1])
    bx, by, bl = 14 * SS, (H - 14) * SS, metres * k * SS
    dr.line((bx, by, bx + bl, by), fill=(0, 0, 0), width=2 * SS)
    for xx in (bx, bx + bl):
        dr.line((xx, by - 4 * SS, xx, by + 4 * SS), fill=(0, 0, 0), width=2 * SS)
    dr.text((bx, by - 7 * SS), "%g m" % metres, fill=(0, 0, 0), font=font, anchor="ls")
    img = img.resize((W, H), Image.LANCZOS)
    if path:
        img.save(path)
    return img, px
