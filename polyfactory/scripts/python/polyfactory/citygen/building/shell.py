"""The shell level (plan 0.3): the openings of the facade walls, made from the structure level. The Houdini asset makes the holes, the glass and the roofs.

Kinds and their IFC words (ISO 16739):
  opening  IfcOpeningElement, filled by an IfcWindow or an IfcDoor (field `type`: window or door)
One opening per bay per storey on a facade wall: a wall of role outer that is no party wall and whose line no other volume of the building touches. Id
<wall>/o<i>, i is the index of the bay. The opening is centred on its bay. u0 and u1 run along the wall line from its first point (the outer face), z0 is
the bottom of the hole: the storey floor (z0 of the storey plus its slab thickness) plus the sill. Sizes come from the style (`openings`, a storey number
in `byStorey` overrides the values for that storey). A window on a street wall (a facade wall nearest a lot edge of role front) has the size of
`streetWindow` if the style has one. The door is one per building: on the ground storey wall nearest a lot edge of role front (the longest of the
nearest), in the bay nearest the middle of that wall that can hold it. With `door.wall` yard the door is on the yard side instead: the longest ground
storey facade wall of a street volume that is not a street wall (of two equal ones the one farther from the lot edges).
An opening that does not fit is left out, with the report entry opening_dropped: its hole would come nearer than MARGIN to the ends of the inner face
(it would cut the wall corner), to the ends of its bay (to the next opening) or to the wall top (on the top storey nearer than the style's
corniceZoneM, the zone of the main cornice), or the wall is not thicker than the glass setback.
"""
import functools
import re

from .geom import EPS, dist, point_seg
from .structure import dot, touches, unit

MARGIN = 0.05  # metres of wall a hole keeps to a wall end, a bay end and the wall top. UNSOURCED: only so that no face of the wall gets thinner than this
TOL = 1e-7  # the same answer for the data before and after rounding to 1e-9 (build.clean)
TIE = 1e-6  # metres: two lengths or distances this close are a tie
GLASS = 0.1  # the glass pane stands this far behind the outer face (BV3a placeholder until the kit)


def size(style, kind, storey, street=False, top=False):
    """{widthM, heightM, sillM, zoneM} of a window or door at storey number `storey`; street: the window is on a street wall; top: the storey is the
    top storey of its volume (byStorey "top" wins over its number, and the hole stays zoneM = the style's corniceZoneM under the wall top)."""
    spec = style["openings"]["streetWindow" if street and kind == "window" and "streetWindow" in style["openings"] else kind]
    by = spec.get("byStorey", {})
    return {"sillM": 0.0, **{k: v for k, v in spec.items() if k not in ("byStorey", "wall")}, **by.get(str(storey), {}), **(by.get("top", {}) if top else {}),
            "zoneM": max(MARGIN, style.get("corniceZoneM", 0.0) if top else 0.0)}


def place(w, bay, s, sl, spec):
    """The opening of spec centred on the bay of wall w (storey s, slab sl), or the reason it does not fit."""
    (a, b), poly = w["line"], w["polygon"]
    if len(poly) != 4 or dist(poly[0], a) > EPS or dist(poly[1], b) > EPS:
        return "the wall is not a quad that starts on its line"
    u = unit(a, b)
    ends = [dot(u, (p[0] - a[0], p[1] - a[1])) for p in (poly[3], poly[2])]  # where the inner face starts and ends along the line
    c, half = (bay["u0"] + bay["u1"]) / 2, spec["widthM"] / 2
    z0 = s["z0"] + sl["thickness"] + spec["sillM"]
    if c - half < max(0.0, ends[0]) + MARGIN - TOL or c + half > min(dist(a, b), ends[1]) - MARGIN + TOL:
        return "corner"
    if c - half < bay["u0"] + MARGIN / 2 - TOL or c + half > bay["u1"] - MARGIN / 2 + TOL:
        return "bay"
    if z0 + spec["heightM"] > s["z0"] + w["height"] - spec.get("zoneM", MARGIN) + TOL:
        return "top"
    if w["thickness"] <= GLASS:
        return "thin"
    return {"u0": c - half, "u1": c + half, "z0": z0, "width": spec["widthM"], "height": spec["heightM"], "sill": spec["sillM"]}


def street_walls(walls, fronts):
    """The ids of the walls (of `walls`, (wall, ...) tuples) nearest a lot edge of role front, and that distance per wall id."""
    gap = {w["id"]: min((max(point_seg(p, *f) for p in w["line"]) for f in fronts), default=0.0) for w, *_ in walls}
    near = min(gap.values(), default=0.0)
    return {k for k, g in gap.items() if g <= near + TIE}, gap


def ranked(xs, *keys):
    """xs sorted by the keys in turn; two numbers within TIE are equal. Rounding would split a tie that lies on a rounding step, so the data before
    and after build.clean could choose differently. The last key (an id) decides exactly."""
    def cmp(a, b):
        for k in keys:
            x, y = k(a), k(b)
            if isinstance(x, str) or abs(x - y) > TIE:
                return (x > y) - (x < y)
        return 0
    return sorted(xs, key=functools.cmp_to_key(cmp))


def facade_walls(els):
    """(wall, storey, volume id, bays) of every facade wall: role outer, with bays (a party wall has none), and no other volume touches its line."""
    by = {e["id"]: e for e in els}
    polys = {e["id"]: [tuple(p) for p in e["polygon"]] for e in els if e["kind"] == "volume"}
    bays = {}
    for e in els:
        if e["kind"] == "bay":
            bays.setdefault((e["parent"], int(e["id"].rsplit("/w", 1)[1].split("/")[0])), []).append(e)
    walls = []
    for w in els:
        if w["kind"] != "wall" or w["role"] != "outer":
            continue
        s = by[w["parent"]]
        vid, k = s["parent"], int(re.search(r"/w(\d+)$", w["id"]).group(1))
        if (vid, k) in bays and not touches(*w["line"], [p for i, p in polys.items() if i != vid]):
            walls.append((w, s, vid, sorted(bays[(vid, k)], key=lambda e: e["index"])))
    return walls


def make(els, style, fronts, lot_edges=()):
    """(elements, report) of the shell level for the elements of one building with its structure. fronts: the lot edges of role front; lot_edges:
    all lot edges (the yard door takes the side farther from them)."""
    by = {e["id"]: e for e in els}
    walls = facade_walls(els)
    door = None
    street, gap = street_walls(walls, fronts)
    ground = [x for x in walls if x[1]["number"] == 1 and by[x[2]]["z0"] < EPS]
    if style["openings"]["door"].get("wall") == "yard":
        mid = lambda w: ((w["line"][0][0] + w["line"][1][0]) / 2, (w["line"][0][1] + w["line"][1][1]) / 2)
        room = lambda w: min((point_seg(mid(w), *e) for e in lot_edges), default=0.0)
        fv = {x[2] for x in walls if x[0]["id"] in street}
        order = ranked([x for x in ground if x[2] in fv and x[0]["id"] not in street], lambda x: -dist(*x[0]["line"]), lambda x: -room(x[0]), lambda x: x[0]["id"])
    else:
        near = min((gap[x[0]["id"]] for x in ground), default=0.0)
        order = ranked([x for x in ground if gap[x[0]["id"]] <= near + TIE], lambda x: -dist(*x[0]["line"]), lambda x: x[0]["id"])
    for w, s, vid, bs in order:
        for bay in sorted(bs, key=lambda e: (abs(2 * e["index"] - 1 - len(bs)), e["index"])):  # the bays are equal, so the index says how far from the middle
            if isinstance(place(w, bay, s, by[s["id"] + "/slab"], size(style, "door", 1, top=by[vid]["storeys"] == 1)), dict):
                door = bay["id"], w["id"]
                break
        if door:
            break
    out, report, dropped = [], [], {}
    for w, s, vid, bs in walls:
        for bay in bs:
            kind = "door" if door == (bay["id"], w["id"]) else "window"
            got = place(w, bay, s, by[s["id"] + "/slab"], size(style, kind, s["number"], w["id"] in street, s["number"] == by[vid]["storeys"]))
            if isinstance(got, str):
                dropped.setdefault((w["id"], got), []).append(bay["index"])
                continue
            out.append({"id": "%s/o%d" % (w["id"], bay["index"]), "kind": "opening", "parent": w["id"], "level": "shell", "type": kind, "bay": bay["id"], **got})
    report += [{"kind": "opening_dropped", "wall": wid, "bays": ix, "why": why} for (wid, why), ix in sorted(dropped.items())]
    if not door:
        report.append({"kind": "door_none", "why": "no bay of a ground storey facade wall %s can hold the door" % ("on the yard side" if style["openings"]["door"].get("wall") == "yard" else "nearest the front")})
    return out, report
