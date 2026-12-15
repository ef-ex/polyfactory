"""Lots: a closed polygon in metres, an id and one role per edge. Edge i runs from polygon[i] to polygon[i+1].
Roles are front, side_street, side, rear and alley. Lots from a streets network file (lots with a `front` polyline) load too."""
import math

from .geom import dist, edges, sarea, seg_isect, simple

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


def roles_problem(poly, roles):
    if roles and (len(roles) != len(poly) or any(r not in ROLES for r in roles)):
        return "roles needs one of %s per edge (%d edges, %d roles)" % (", ".join(ROLES), len(poly), len(roles))


def problem(poly, roles=None):
    """Why a lot or a drawn footprint cannot be used, or None: bad roles, fewer than 3 points, no area, or edges that cross."""
    if why := roles_problem(poly, roles):
        return why
    if len(poly) >= 3 and not simple(poly):  # first: a bowtie has no area, but "crosses itself" is the better message
        return "the polygon crosses itself"
    if len(poly) < 3 or abs(sarea(poly)) < 1e-9:
        return "needs 3 or more different points that enclose an area"


def dedupe(poly, roles=None):
    """The points without a point that equals the next one (the zero-length edge goes, with its role). Roles go with the edges."""
    keep = [i for i in range(len(poly)) if poly[(i + 1) % len(poly)] != poly[i]]
    return [poly[i] for i in keep], roles and [roles[i] for i in keep]


def normalise(raw):
    """One lot dict from input: points as tuples, closing point dropped, equal points in a row dropped, counter-clockwise, roles
    filled in. A lot that cannot be built is returned with `invalid` (the reason) and its points as they are, never raised.
    A drawn footprint that cannot be used gets `fp_invalid` the same way."""
    lid = raw.get("id")
    if not isinstance(lid, str) or not lid:
        raise ValueError("a lot needs a text id")
    poly = [tuple(map(float, p)) for p in raw["polygon"]]
    if len(poly) > 1 and poly[0] == poly[-1]:
        poly.pop()
    roles = raw.get("roles")
    if roles is None:
        roles = network_roles(poly, raw["front"]) if raw.get("front") else None
    why = roles_problem(poly, roles)
    if not why:
        poly, roles = dedupe(poly, roles)
        why = problem(poly)
    if why:
        return {"id": lid, "polygon": poly, "roles": list(roles or []), "invalid": why}
    if sarea(poly) < 0:  # reverse: new edge k is old edge n-2-k, walked backwards
        n = len(poly)
        poly = poly[::-1]
        roles = roles and [roles[(n - 2 - k) % n] for k in range(n)]
    out = {"id": lid, "polygon": poly, "roles": roles or guess_roles(poly)}
    if raw.get("style") is not None:
        out["style"] = raw["style"]
    if raw.get("footprint") is not None:  # a drawn footprint: closing and repeated points dropped, a bad one is reported, not raised
        fp = [tuple(map(float, p)) for p in raw["footprint"]]
        out["footprint"] = dedupe(fp[:-1] if len(fp) > 1 and fp[0] == fp[-1] else fp)[0]
        if why := problem(out["footprint"]):
            out["fp_invalid"] = why
    return out


def load_lots(data):
    """A lot dict, a list of lots, or a dict with a `lots` list (a network file). Lots come back sorted by id."""
    lots = data if isinstance(data, list) else data["lots"] if "lots" in data else [data]
    out = sorted((normalise(l) for l in lots), key=lambda l: l["id"])
    ids = [l["id"] for l in out]
    if len(set(ids)) != len(ids):
        raise ValueError("lot ids repeat")
    return out
