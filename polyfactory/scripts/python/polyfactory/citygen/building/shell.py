"""The shell level (plan 0.3): the openings of the facade walls, made from the structure level. The Houdini asset makes the holes, the glass and the roofs.

Kinds and their IFC words (ISO 16739):
  opening  IfcOpeningElement, filled by an IfcWindow or an IfcDoor (field `type`: window or door)
One opening per bay per storey on a facade wall: a wall of role outer that is no party wall and whose line no other volume of the building touches. Id
<wall>/o<i>, i is the index of the bay. The opening is centred on its bay. u0 and u1 run along the wall line from its first point (the outer face), z0 is
the bottom of the hole: the storey floor (z0 of the storey plus its slab thickness) plus the sill. Sizes come from the style (`openings`, a storey number
in `byStorey` overrides the values for that storey). The door is one per building: on the ground storey wall nearest a lot edge of role front (the
longest of the nearest), in the bay nearest the middle of that wall that can hold it.
An opening that does not fit is left out, with the report entry opening_dropped: its hole would come nearer than MARGIN to the ends of the inner face
(it would cut the wall corner), to the ends of its bay (to the next opening) or to the wall top, or the wall is not thicker than the glass setback.
"""
import re

from .geom import EPS, dist, point_seg
from .structure import dot, touches, unit

MARGIN = 0.05  # metres of wall a hole keeps to a wall end, a bay end and the wall top. UNSOURCED: only so that no face of the wall gets thinner than this
TOL = 1e-7  # the same answer for the data before and after rounding to 1e-9 (build.clean)
GLASS = 0.1  # the glass pane stands this far behind the outer face (BV3a placeholder until the kit)


def size(style, kind, storey):
    """{widthM, heightM, sillM} of a window or door at storey number `storey`."""
    spec = style["openings"][kind]
    return {"sillM": 0.0, **{k: v for k, v in spec.items() if k != "byStorey"}, **spec.get("byStorey", {}).get(str(storey), {})}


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
    if z0 + spec["heightM"] > s["z0"] + w["height"] - MARGIN + TOL:
        return "top"
    if w["thickness"] <= GLASS:
        return "thin"
    return {"u0": c - half, "u1": c + half, "z0": z0, "width": spec["widthM"], "height": spec["heightM"], "sill": spec["sillM"]}


def make(els, style, fronts):
    """(elements, report) of the shell level for the elements of one building with its structure. fronts: the lot edges of role front."""
    by = {e["id"]: e for e in els}
    polys = {e["id"]: [tuple(p) for p in e["polygon"]] for e in els if e["kind"] == "volume"}
    bays = {}
    for e in els:
        if e["kind"] == "bay":
            bays.setdefault((e["parent"], int(e["id"].rsplit("/w", 1)[1].split("/")[0])), []).append(e)
    walls = []  # (wall, storey, volume id, bays)
    for w in els:
        if w["kind"] != "wall" or w["role"] != "outer":  # a party wall has no bays, so it gets no openings
            continue
        s = by[w["parent"]]
        vid, k = s["parent"], int(re.search(r"/w(\d+)$", w["id"]).group(1))
        if (vid, k) in bays and not touches(*w["line"], [p for i, p in polys.items() if i != vid]):
            walls.append((w, s, vid, sorted(bays[(vid, k)], key=lambda e: e["index"])))
    door = None
    ground = [x for x in walls if x[1]["number"] == 1 and by[x[2]]["z0"] < EPS]
    gap = lambda w: min((max(point_seg(p, *f) for p in w["line"]) for f in fronts), default=0.0)
    if ground:
        near = min(round(gap(x[0]), 6) for x in ground)
        for w, s, vid, bs in sorted((x for x in ground if round(gap(x[0]), 6) == near), key=lambda x: (-round(dist(*x[0]["line"]), 6), x[0]["id"])):
            mid = dist(*w["line"]) / 2
            for bay in sorted(bs, key=lambda e: (round(abs((e["u0"] + e["u1"]) / 2 - mid), 6), e["index"])):
                if isinstance(place(w, bay, s, by[s["id"] + "/slab"], size(style, "door", 1)), dict):
                    door = bay["id"], w["id"]
                    break
            if door:
                break
    out, report, dropped = [], [], {}
    for w, s, vid, bs in walls:
        for bay in bs:
            kind = "door" if door == (bay["id"], w["id"]) else "window"
            got = place(w, bay, s, by[s["id"] + "/slab"], size(style, kind, s["number"]))
            if isinstance(got, str):
                dropped.setdefault((w["id"], got), []).append(bay["index"])
                continue
            out.append({"id": "%s/o%d" % (w["id"], bay["index"]), "kind": "opening", "parent": w["id"], "level": "shell", "type": kind, "bay": bay["id"], **got})
    report += [{"kind": "opening_dropped", "wall": wid, "bays": ix, "why": why} for (wid, why), ix in sorted(dropped.items())]
    if not door:
        report.append({"kind": "door_none", "why": "no bay of a ground storey facade wall nearest the front can hold the door"})
    return out, report
