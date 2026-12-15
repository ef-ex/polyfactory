"""Lots: a closed polygon in metres, an id and one role per edge. Edge i runs from polygon[i] to polygon[i+1].
Roles are front, side_street, side, rear and alley. Lots from a streets network file (lots with a `front` polyline) load too."""
import math

from .geom import dist, edges, sarea, seg_isect

ROLES = ("front", "side_street", "side", "rear", "alley")


def guess_roles(poly):
    """The longest edge is the front. The edge that points most against the front (and is at least 45 degrees close to
    parallel with it) is the rear, the longest such edge when two tie. All others are side."""
    ed = edges(poly)
    f = max(range(len(ed)), key=lambda i: dist(*ed[i]))
    nrm = lambda a, b: ((b[1] - a[1]) / dist(a, b), -(b[0] - a[0]) / dist(a, b))  # outward normal of a counter-clockwise polygon
    nf = nrm(*ed[f])
    score = lambda i: -(nrm(*ed[i])[0] * nf[0] + nrm(*ed[i])[1] * nf[1])
    rest = [i for i in range(len(ed)) if i != f and score(i) > math.cos(math.pi / 4)]
    roles = ["side"] * len(ed)
    roles[f] = "front"
    if rest:
        roles[max(rest, key=lambda i: (round(score(i), 6), dist(*ed[i])))] = "rear"
    return roles


def network_roles(poly, front):
    """Roles for a network lot: edges on the front polyline are front, edges that touch one are side, the others rear."""
    same = lambda p, q: dist(p, q) < 1e-6
    on_front = lambda a, b: any((same(a, p) and same(b, q)) or (same(a, q) and same(b, p)) for p, q in zip(front, front[1:]))
    fp = [tuple(p) for p in front]
    roles = ["front" if on_front(a, b) else None for a, b in edges(poly)]
    return [r or ("side" if any(same(p, q) for p in e for q in fp) else "rear") for r, e in zip(roles, edges(poly))]


def normalise(raw):
    """One lot dict from input: points as tuples, closing point dropped, counter-clockwise, roles filled in."""
    lid = raw.get("id")
    if not isinstance(lid, str) or not lid:
        raise ValueError("a lot needs a text id")
    poly = [tuple(map(float, p)) for p in raw["polygon"]]
    if len(poly) > 1 and poly[0] == poly[-1]:
        poly.pop()
    if len(poly) < 3 or abs(sarea(poly)) < 1e-9:
        raise ValueError("lot %s: needs 3 or more points that enclose an area" % lid)
    roles = raw.get("roles")
    if roles is None:
        roles = network_roles(poly, raw["front"]) if raw.get("front") else None
    if roles is not None and (len(roles) != len(poly) or any(r not in ROLES for r in roles)):
        raise ValueError("lot %s: roles needs one of %s per edge (%d edges)" % (lid, ", ".join(ROLES), len(poly)))
    if sarea(poly) < 0:  # reverse: new edge k is old edge n-2-k, walked backwards
        n = len(poly)
        poly = poly[::-1]
        roles = roles and [roles[(n - 2 - k) % n] for k in range(n)]
    out = {"id": lid, "polygon": poly, "roles": roles or guess_roles(poly)}
    for k in ("style", "footprint"):
        if raw.get(k) is not None:
            out[k] = raw[k]
    return out


def load_lots(data):
    """A lot dict, a list of lots, or a dict with a `lots` list (a network file). Lots come back sorted by id."""
    lots = data if isinstance(data, list) else data["lots"] if "lots" in data else [data]
    out = sorted((normalise(l) for l in lots), key=lambda l: l["id"])
    ids = [l["id"] for l in out]
    if len(set(ids)) != len(ids):
        raise ValueError("lot ids repeat")
    return out
