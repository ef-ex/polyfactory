"""Mode G3: one drawn street with lots on both sides, for shots that show one street.

Spec: {"name", "points": [[x, z], ...], "template", "class"?, "left": preset, "right": preset, "options": {...}}.
left and right are lot preset names (or inline presets, or "none") for the sides of the drawn line; the default is "urban" on both.
Options: side_streets (false), side_every (120 m), side_length (40 m, measured from the outer edge of the street), side_template ("alley"),
and the build options snap, merge, miter_limit, cluster. The street is drawn, so it is locked. Side streets are generated: unlocked dead
ends, square to the street on both sides, every side_every metres from the start of the drawn line.
Lot ids use the side of the stored street. If the build stored the line the other way round, the presets swap sides.
"""
from . import build, lots, network, templates
from .geom import dist, length, point_at, unit

DEFAULTS = {"side_streets": False, "side_every": 120.0, "side_length": 40.0, "side_template": "alley"}


def _stubs(pts, tpl, o):
    left, right = templates.half_widths(tpl)
    out, L = [], length(pts)
    k = 1
    while k * o["side_every"] <= L - o["side_every"] / 4:
        s = k * o["side_every"]
        c, a = point_at(pts, s), point_at(pts, s + 0.01)
        n = unit(point_at(pts, s - 0.01), a)
        n = (n[1], -n[0])  # left of the heading
        for side, w, sd in (("L", left, 1), ("R", right, -1)):
            e = w + o["side_length"]
            out.append({"name": "side:%d:%s" % (k, side), "points": [list(c), [c[0] + sd * n[0] * e, c[1] + sd * n[1] * e]], "template": o["side_template"],
                        "class": "side", "locked": False, "provenance": {"mode": "G3", "role": "side_street"}})
        k += 1
    return out


def street(spec, edit=None):
    """edit: a function of the network that runs after the build and before the lots (the edit list of edits.py)."""
    o = dict(DEFAULTS, **spec.get("options", {}))
    name, pts = spec.get("name", "street"), [tuple(map(float, p)) for p in spec["points"]]
    drawn = {"name": name, "points": [list(p) for p in pts], "template": spec["template"], "locked": True}
    if spec.get("class"):
        drawn["class"] = spec["class"]
    presets = {"L": spec.get("left", "urban"), "R": spec.get("right", "urban")}
    for side, p in presets.items():
        if p != "none" and lots.preset_errors(p):
            raise ValueError("%s preset: %s" % (side, "; ".join(lots.preset_errors(p))))
    net = build.build([drawn] + (_stubs(pts, spec["template"], o) if o["side_streets"] else []), **{k: v for k, v in o.items() if k in build.DEFAULTS})
    net["options"]["street"] = dict(spec)
    if edit:
        edit(net)
    parts = sorted((s for s in net["streets"] if s["provenance"].get("source") == name), key=lambda s: s["provenance"]["part"])
    if parts and dist(parts[0]["points"][0], pts[0]) > dist(parts[0]["points"][0], pts[-1]):
        presets = {"L": presets["R"], "R": presets["L"]}  # the street is stored from the other end
    for s in parts:
        for side, p in presets.items():
            if p != "none":
                lots.lay(net, s["id"], side, p)
    lots.settle(net)
    return net
