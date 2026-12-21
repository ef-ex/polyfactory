"""Scene checks of the construction level (BV6) of the shipped pf_citygen_buildings HDA, in a fresh hython session that saves nothing.

hython tests/building/hython_construction.py [--hda file] [--alone file] <buildings.json> ...
Every file is cooked at the level construction (and shell, for the roof faces). Prints the measured values per file and exits 1 if a check fails.
The oracle is the buildings file (walls, openings, slabs, the construction elements) and plain geometry: a piece is the box of its packed prim
(its embedded geometry's bounds moved by its full transform); no check reads the VEX. Each check names what it cannot see:

fill       Sampled points of every masonry element (seeded, SAMPLES per wall) inside the wall outline, at most the masonry depth deep, outside its holes
           (openings, parapet niches, joist pockets, lintels, widened by a joint) and under the top EAVE metres of a wall under an eave, lie within
           FILL of a masonry piece. Cannot see: a gap narrower than 2 * FILL, the ends of the walls at a corner that is not square, where box
           units leave mortar wedges (wedges(): 0.5 m of a 0.365 m wall at 18 degrees off square), the top of an eave wall (cut under the rafters)
           and the gable walls.
overlap    No two pieces of a building share more than PEN m in depth (separating axis test on the boxes, every pair whose centres are near).
           Cannot see: the vaults (polygons, not boxes) and an overlap of less than PEN.
openings   Sampled points inside every opening (its width and height, the whole wall depth, 0.01 m in from its edges) lie in no piece.
           Cannot see: anything that is not a sample point (5 x 5 x 3 per opening).
outside    Every masonry piece of a wall lies inside the wall's outline in plan or the outline of a wall its element joins (a corner or a tooth),
           between its bottom and top (to TOL), and the wall's outer face is covered by pieces at least COVER
           (joints are the rest) outside its holes, the wedges of the fill check and under the eave zone. Cannot see: the eave zone and the back face.
rest       Each joist, beam and ceiling joist is the member of the file (centre and length to TOL) and lies on masonry at both ends: of 5 x 5 points
           of its bottom face over the first REST m of each end, HELD have a masonry unit under them whose top is at most one bed joint below.
           Cannot see: whether that masonry stands on anything.
rafters    The four top corners of every rafter lie on a roof face of the shell level of the same roof (to TOL), inside it in plan (to TOL).
           Cannot see: purlins, posts, ties and collars (they are placed from the rafters' plane, not checked against it).
masses     Each piece's pf_mass is its box volume times pf_density (1e-6 relative); each member, board strip and vault has the mass of the file (to
           MASSREL, the 0.1 mm rounding of the box); the masonry of a building is within MASONRY of the file's estimate. Cannot see: a wrong density in the data.
report     The detail attribute pf_construction gives each building's pieces and state (built, large, refused) as the file does, and the asset warns
           about each large or refused building. Cannot see: whether the estimate is near the real count (both are printed).
ids        Piece names are unique; two cooks give the same names and boxes; with --alone FILE, the pieces of the buildings in FILE are the same
           (names and boxes) when cooked alone. Cannot see: a name that changes with the seed.
connect    Every connection joins two pieces that touch (no axis parts them by more than CONTACT) and every box piece has a connection
           (the asset leaves out a masonry sliver under 0.03 m that touches nothing: this check cannot see such a sliver). The area of
           AREAS sampled connections (seeded) against an independent measure: on the face of the separating axis with the largest gap, a grid of
           AREAGRID x AREAGRID points over the other box's shadow on it; a point counts when a step of up to TOUCH along the face normal enters the
           other box. Each area is within AREATOL of it (the grid cell) and the sums within AREASUM. Cannot see: the strength per MPa (area *
           the data's MPa, printed).
bond       On the face row (r0) of every wall in Blockverband or lifts, the joints of two courses one above the other lie at least a quarter unit
           apart (BOND), away from the wall ends and the holes. Cannot see: the rows behind the face.
tooth      Where a wall ends on the face of another wall of the same storey (from the file's walls, not from the element's joins), its masonry
           reaches TOOTHMIN into the other wall's outline in at least TOOTHSHARE of its courses, away from the other wall's openings (LINTEL and a
           course round them: a butt joint there). Cannot see: how deep the other wall is cut, a join under 30 degrees (no tooth there), a join with
           fewer than 4 courses away from openings.
stand      Every masonry element above the ground stands on pieces: of SAMPLES points of its base (inside its outline, outside holes) STAND have a
           piece within FILL in plan (a mortar joint between units holds) whose top is at most a joint and TOL below. Cannot see: whether that
           piece stands, a gap under the wall narrower than 2 * FILL.
count      The real piece count of each building is within COUNT of the file's estimate (the limits act on the estimate).
"""
import argparse
import json
import math
import random
import re
import sys
import time
from collections import Counter, defaultdict

import hou
import numpy as np

from polyfactory.citygen.building import check, houdini
from polyfactory.citygen.building.construction import frame as wall_frame
from polyfactory.citygen.building.geom import inside

TOL = 1e-3  # metres: places measured against the file (the pieces are rounded to 0.1 mm)
JOINT = 0.0101  # metres: half a joint of 0.01 m and the rounding
FILL = 0.0151  # metres: a point of a wall is this near to a unit at most. The asset leaves out a sliver of a unit under 0.01 m at a row end,
# so a gap there is two joints and the sliver (0.03 m), and its middle is 0.015 m from a unit
PEN = 1e-3  # metres: two pieces may share this much depth (rounding)
CONTACT = 0.013  # metres: a connection's pieces are this near at most (the asset uses 0.012)
TOUCH = 0.012  # metres: the gap up to which two faces count as in contact (the asset's tolerance, the definition of pf_area)
SAMPLES = 400
EAVE = 0.6  # metres: the top of a wall under an eave is cut under the rafters and the foot purlin
COVER = 0.70  # share of the outer face covered by units (brick: 0.84 in a stretcher course, 0.81 in a header course, 0.79 measured on 3000 points
# of the Vienna walls; earth lifts 1.0). 400 points per wall: the share is off by 0.02 (one sigma) at most
REST = 0.12  # metres (HPT, the least bearing of a timber beam)
HELD = 0.6  # share of the bearing area (5 x 5 points over the first REST m) that must lie on a unit top: head joints under a beam take up to 0.1
MASSREL = 2e-3
MASONRY = 0.10  # the file's estimate leaves out the pockets, the eave cuts and the cut slivers (measured -6 % on the Streckhof)
AREAS = 3000
AREAGRID = 48
AREATOL = 0.12  # relative, or two rows of grid cells (the edge of the measured part), whichever is larger
AREASUM = 0.03
BOND = 0.2  # of the unit length: Blockverband offsets the joints by half a head (0.075 m = 0.26 of 0.29), lifts by half a lift; next to a corner
# the rows start after the other wall's units, which moves a lift joint (0.366 m = 0.24 of a lift measured on the curved Streckhof lot)
TOOTHMIN = 0.10  # metres: one head (0.14) and a joint, less the rounding at a slanted join
TOOTHSHARE = 0.4  # every second course binds in; the top course of a storey can be cut
STAND = 0.9
SLIVER = 0.05  # metres: a wall shorter than this is a sliver between two walls that meet through it (construction.SLIVER)
LINTEL = 0.4  # metres: an opening's lintel, its bearing and soldier course are within this of the opening
COUNT = 0.20


def cook(hda, path, level):
    n = hou.node("/obj").createNode("geo").createNode("pf_citygen_buildings")
    n.parm("buildings").set(path)
    n.parm("level").set(level)
    t = time.perf_counter()
    g = n.geometry()
    secs = time.perf_counter() - t
    if n.errors():
        raise RuntimeError("%s %s: %s" % (path, level, n.errors()))
    t = time.perf_counter()
    c = n.node("OUT_connections").geometry() if level == "construction" else None
    csecs = time.perf_counter() - t
    bad = [m.path() + ": " + m.errors()[0][:300] for m in n.allSubChildren() if m.errors()]
    if bad:  # a node inside that does not cook (the connections are an output of their own: the asset's own errors do not show it)
        raise RuntimeError("%s %s: %s" % (path, level, bad[0]))
    out = (g.freeze(), secs, c.freeze() if c is not None else None, csecs, [w for m in (n,) + n.allSubChildren() for w in m.warnings()])
    n.parent().destroy()
    return out


def pieces(geo):
    """The box pieces as arrays: C centres (n, 3), A axes (n, 3, 3) rows x y z, H half sizes (n, 3), and lists of their attributes; and the vault prims."""
    bounds, C, A, H, rows = {}, [], [], [], []
    names = ("name", "pf_kind", "pf_part", "pf_element_id", "pf_building_id", "pf_material")
    vals = {k: geo.primStringAttribValues(k) for k in names}
    mass, dens = geo.primFloatAttribValues("pf_mass"), geo.primFloatAttribValues("pf_density")
    vaults = defaultdict(float)
    for i, pr in enumerate(geo.prims()):
        if pr.type() != hou.primType.PackedGeometry:
            if vals["pf_kind"][i] == "vault":
                vaults[vals["pf_element_id"][i]] = mass[i]
            continue
        gid = pr.intrinsicValue("geometryid")
        if gid not in bounds:
            bb = pr.getEmbeddedGeometry().boundingBox()
            bounds[gid] = (np.array(bb.center()), np.array(bb.sizevec()) / 2)
        c0, h = bounds[gid]
        m = np.array(pr.fullTransform().asTupleOfTuples())
        R, t = m[:3, :3], m[3, :3]
        C.append(c0 @ R + t)
        n = np.linalg.norm(R, axis=1)
        A.append(R / n[:, None])
        H.append(h * n)
        rows.append(i)
    P = {k: [vals[k][i] for i in rows] for k in names}
    P.update(C=np.array(C), A=np.array(A), H=np.array(H), mass=np.array([mass[i] for i in rows]), dens=np.array([dens[i] for i in rows]))
    return P, vaults


class Grid:
    """Piece indexes by the cells their boxes touch (cell CELL m), for point and pair queries."""
    CELL = 0.5

    def __init__(self, P, idx):
        self.cells = defaultdict(list)
        ext = np.abs(P["A"][idx]).transpose(0, 2, 1) @ P["H"][idx][:, :, None]  # half extents of the boxes along x, y, z
        lo = np.floor((P["C"][idx] - ext[:, :, 0]) / self.CELL).astype(int)
        hi = np.floor((P["C"][idx] + ext[:, :, 0]) / self.CELL).astype(int)
        for k, i in enumerate(idx):
            for x in range(lo[k, 0], hi[k, 0] + 1):
                for y in range(lo[k, 1], hi[k, 1] + 1):
                    for z in range(lo[k, 2], hi[k, 2] + 1):
                        self.cells[(x, y, z)].append(i)

    def near(self, p, r=0.0):
        lo, hi = np.floor((np.array(p) - r) / self.CELL).astype(int), np.floor((np.array(p) + r) / self.CELL).astype(int)
        out = set()
        for x in range(lo[0], hi[0] + 1):
            for y in range(lo[1], hi[1] + 1):
                for z in range(lo[2], hi[2] + 1):
                    out.update(self.cells.get((x, y, z), ()))
        return np.array(sorted(out), dtype=int)


def box_dist(P, idx, p):
    """Distances from point p to the boxes idx (0 inside) and the depth of p inside each box (negative outside)."""
    loc = np.einsum("nij,nj->ni", P["A"][idx], np.array(p) - P["C"][idx])
    d = np.abs(loc) - P["H"][idx]
    return np.linalg.norm(np.maximum(d, 0), axis=1), -d.max(axis=1)


def sat(P, i, j, tol):
    """The largest gap between boxes i and j over the 15 axes (negative: they overlap that deep on every axis)."""
    a, b = P["A"][i], P["A"][j]
    axes = list(a) + list(b) + [np.cross(x, y) for x in a for y in b]
    d = P["C"][j] - P["C"][i]
    gap = -1e9
    for L in axes:
        n = np.linalg.norm(L)
        if n < 1e-6:
            continue
        L = L / n
        gap = max(gap, abs(d @ L) - np.abs(a @ L) @ P["H"][i] - np.abs(b @ L) @ P["H"][j])
        if gap > tol:
            return gap
    return gap


def sat_many(P, I, J, chunk=200000):
    """sat() for the pairs I[k], J[k] at once: the largest gap over the 15 axes per pair (negative: they overlap that deep on every axis)."""
    out = np.empty(len(I))
    for s0 in range(0, len(I), chunk):
        i, j = I[s0:s0 + chunk], J[s0:s0 + chunk]
        a, b = P["A"][i], P["A"][j]
        cr = np.cross(a[:, :, None, :], b[:, None, :, :]).reshape(len(i), 9, 3)
        L = np.concatenate([a, b, cr], axis=1)
        n = np.linalg.norm(L, axis=2)
        ok = n > 1e-6
        L = L / np.where(ok, n, 1.0)[:, :, None]
        d = np.abs(np.einsum("nkc,nc->nk", L, P["C"][j] - P["C"][i]))
        ra = np.einsum("nkm,nm->nk", np.abs(np.einsum("nkc,nmc->nkm", L, a)), P["H"][i])
        rb = np.einsum("nkm,nm->nk", np.abs(np.einsum("nkc,nmc->nkm", L, b)), P["H"][j])
        out[s0:s0 + chunk] = np.where(ok, d - ra - rb, -1e9).max(axis=1)
    return out


def near_pairs(P, idx, slack):
    """The pairs (I, J), I < J, of the pieces idx whose boxes come within `slack` of each other by their bounding spheres, found on a grid."""
    g = Grid(P, idx)
    parts = []
    for members in g.cells.values():
        if len(members) > 1:
            m = np.array(members)
            a, b = np.triu_indices(len(m), 1)
            parts.append(np.stack([np.minimum(m[a], m[b]), np.maximum(m[a], m[b])], axis=1))
    if not parts:
        return np.zeros(0, int), np.zeros(0, int)
    pr = np.unique(np.concatenate(parts), axis=0)
    I, J = pr[:, 0], pr[:, 1]
    r = np.linalg.norm(P["H"], axis=1)
    keep = np.linalg.norm(P["C"][I] - P["C"][J], axis=1) < r[I] + r[J] + slack
    return I[keep], J[keep]


def wall_local(w):
    fr = wall_frame(w)
    a, u, n, L = fr
    return lambda uu, ww, z: (a[0] + u[0] * uu + n[0] * ww, z, a[1] + u[1] * uu + n[1] * ww), fr


def wall_of(e, by):
    """The wall a masonry element lays: its parent wall in the frame of the element's line (a wall cut back at a support starts later), or for a
    support under a fire wall (construction.supports) its own outline."""
    return {**by[e["parent"]], **{k: e[k] for k in ("polygon", "thickness") if k in e}, "z0": e["z0"], "height": e["height"], "line": e["line"]}


def wedges(w, walls, depth):
    """Per end (start, end) of wall w the mortar wedges [(length along the wall, slope)] that box units leave where it meets a wall of its storey
    at a corner that is not square: at a mitre (a turn under 45 degrees) the whole depth over depth * tan(turn / 2); at a corner of 45 to 135
    degrees (dev off square) the whole depth over the other wall's thickness / cos(dev) + depth * tan(dev): the tip of an acute corner and the
    slanted end of the other wall's units lie there."""
    out = []
    u = np.subtract(w["line"][1], w["line"][0])
    u = u / np.linalg.norm(u)
    for end in (0, 1):
        pads = []
        for o in walls:
            if o is w or abs(o["z0"] - w["z0"]) > 1e-6 or math.dist(w["line"][end], o["line"][1 - end]) > SLIVER or math.dist(*o["line"]) < SLIVER:
                continue
            v = np.subtract(o["line"][1], o["line"][0])
            c = abs(float(u @ v / np.linalg.norm(v)))
            if c > 0.71:
                pads.append((depth * math.tan(math.acos(min(1.0, c)) / 2) + JOINT, 1e9))
            elif c > 1e-3:
                pads.append((o["thickness"] / math.sqrt(1 - c * c) + depth * c / math.sqrt(1 - c * c) + 2 * JOINT, 1e9))
        out.append(pads)
    return out


def in_wedge(pads, u, w, L, depth):
    return any(x < pu and (w < x * sl + JOINT or w > depth - x * sl - JOINT) for ps, x in zip(pads, (u, L - u)) for pu, sl in ps)


def in_plan(x, z, poly, tol):
    """True where the plan point (x, z) lies inside the polygon or within tol of its border (arrays of any shape)."""
    odd = np.zeros(x.shape, bool)
    near = np.full(x.shape, np.inf)
    for (ax, az), (bx, bz) in zip(poly, poly[1:] + poly[:1]):
        c = (az > z) != (bz > z)
        xi = ax + (z - az) / ((bz - az) if bz != az else 1.0) * (bx - ax)
        odd ^= c & (x < xi)
        dx, dz = bx - ax, bz - az
        t = np.clip(((x - ax) * dx + (z - az) * dz) / max(dx * dx + dz * dz, 1e-18), 0.0, 1.0)
        near = np.minimum(near, np.hypot(x - ax - t * dx, z - az - t * dz))
    return odd | (near <= tol)


def in_holes(e, u, w, z, pad):
    return any(h[0] - pad < u < h[1] + pad and h[2] - pad < z < h[3] + pad and (h[4] if h[4] >= 0 else -1) - pad < w < h[5] + pad for h in e["holes"])


def check_building(b, P, vaults, shell_roofs, errs, note, rnd, only=None):
    by = {e["id"]: e for e in b["elements"]}
    mine = np.array([k for k, x in enumerate(P["pf_building_id"]) if x == b["id"]], dtype=int)
    if not len(mine):
        errs.append("%s: no pieces" % b["id"])
        return
    mas = np.array([k for k in mine if P["pf_kind"][k] == "masonry"], dtype=int)
    grid = Grid(P, mine)
    mgrid = Grid(P, mas)
    walls = [e for e in b["elements"] if e["kind"] == "masonry" and "slope" not in e]
    fwalls = [e for e in b["elements"] if e["kind"] == "wall"]
    eaved = {e["id"] for e in walls if e.get("eaves")}
    # fill
    missing, tried = [], 0
    for e in (walls if only is None else []):
        w = wall_of(e, by)
        pos, fr = wall_local(w)
        poly = [tuple(p) for p in w["polygon"]]
        top = e["z0"] + e["height"] - (EAVE if e["id"] in eaved else 0.0)
        pads = wedges(by[e["parent"]], fwalls, e["depth"]) if "of" not in w else [[], []]
        for _ in range(SAMPLES):
            u, ww, z = rnd.uniform(0, fr[3]), rnd.uniform(0, e["depth"]), rnd.uniform(e["z0"], top)
            p = pos(u, ww, z)
            if in_wedge(pads, u, ww, fr[3], e["depth"]) or not inside(poly, (p[0], p[2])) or in_holes(e, u, ww, z, 0.011) or any(s[0] - 0.011 < u < s[1] + 0.011 and s[2] - 0.011 < z < s[3] + 0.011 for s in e["soldiers"]):
                continue
            tried += 1
            idx = mgrid.near(p, FILL)  # the boxes within FILL, also across a cell border
            if not len(idx) or box_dist(P, idx, p)[0].min() > FILL:
                missing.append("%s at u %.3f w %.3f z %.3f" % (e["id"], u, ww, z))
    note.append("%s fill: %d points, %d not within %.4f m of a unit" % (b["id"], tried, len(missing), FILL))
    errs += ["fill: a point of the wall is not within a joint of a unit: %s (%d such)" % (missing[0], len(missing))] if missing else []
    # overlap
    I, J = near_pairs(P, mine, -PEN)
    gap = sat_many(P, I, J)
    bad = np.nonzero(gap < -PEN)[0]
    over, pairs = [(P["name"][I[k]], P["name"][J[k]]) for k in bad], len(I)
    note.append("%s overlap: %d pairs tested, %d overlap" % (b["id"], pairs, len(over)))
    errs += ["overlap: %s and %s share more than %.4f m (%d such)" % (over[0] + (PEN, len(over)))] if over else []
    if only == "overlap":  # BV7 audit M3: the interior walls and the joists of a building with an interior (the other checks are made for the outer walls)
        return
    # openings
    shut = []
    for o in (e for e in b["elements"] if e["kind"] == "opening"):
        w = by[o["parent"]]
        pos, fr = wall_local(w)
        e = by[w["id"] + "/mw"]
        for uu in np.linspace(o["u0"] + 0.01, o["u1"] - 0.01, 5):
            for z in np.linspace(o["z0"] + 0.01, o["z0"] + o["height"] - 0.01, 5):
                for ww in np.linspace(0.01, e["depth"] - 0.01, 3):
                    p = pos(uu, ww, z)
                    idx = grid.near(p)
                    if len(idx) and (box_dist(P, idx, p)[1] > 1e-4).any():
                        shut.append(o["id"])
    errs += ["openings: %d points of %s lie in a piece" % (len(shut), shut[0])] if shut else []
    # outside
    for e in walls:
        w = wall_of(e, by)
        pos, fr = wall_local(w)
        a, u, n, L = fr
        k = np.array([i for i in mas if P["pf_element_id"][i] == e["id"]], dtype=int)
        if not len(k):
            errs += ["outside: %s has no pieces" % e["id"]] if e["rows"] else []
            continue
        corners = np.array([[sx, sy, sz] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)])
        W = P["C"][k][:, None, :] + np.einsum("cj,njk->nck", corners * 1.0, P["A"][k] * P["H"][k][:, :, None])
        lz = W[:, :, 1]
        polys = [w["polygon"]] + [(wall_of(by[j + "/mw"], by) if j + "/mw" in by else by[j])["polygon"] for j in e.get("joins", [])]  # a corner or a tooth
        bad = ~np.any([in_plan(W[:, :, 0], W[:, :, 2], q, TOL) for q in polys], axis=0) | (lz < e["z0"] - TOL) | (lz > e["z0"] + e["height"] + TOL)
        if bad.any():
            errs.append("outside: %d pieces of %s leave the wall, for example %s" % (bad.any(axis=1).sum(), e["id"], P["name"][k[bad.any(axis=1).argmax()]]))
        if w["role"] != "outer":
            continue
        top = e["z0"] + e["height"] - (EAVE if e["id"] in eaved else 0.0)
        hit = n_ = 0
        pads = wedges(by[e["parent"]], fwalls, e["depth"]) if "of" not in w else [[], []]
        for _ in range(SAMPLES):
            uu, z = rnd.uniform(0, L), rnd.uniform(e["z0"], top)
            if in_holes(e, uu, 0.0, z, 0.011) or in_wedge(pads, uu, 0.0005, L, e["depth"]):
                continue
            p = pos(uu, 0.0005, z)
            n_ += 1
            idx = mgrid.near(p, JOINT)  # the boxes within a joint, also across a cell border
            hit += bool(len(idx) and (box_dist(P, idx, p)[1] > 0).any())
        if n_ and hit / n_ < COVER:
            errs.append("outside: the outer face of %s is covered %.2f, under %.2f" % (e["id"], hit / n_, COVER))
    # rest, and the members against the file
    mem = {P["name"][i]: i for i in mine if P["pf_kind"][i] in ("member", "covering")}
    lame = []
    for e in (x for x in b["elements"] if x["kind"] == "member"):
        i = mem.get(e["id"])
        if i is None:
            errs.append("rest: member %s has no piece" % e["id"])
            continue
        a3, b3 = np.array(e["a"]), np.array(e["b"])
        if np.linalg.norm(P["C"][i] - (a3 + b3) / 2) > TOL or abs(2 * P["H"][i][0] - np.linalg.norm(b3 - a3)) > TOL:
            errs.append("rest: the piece of %s is not where the file puts it" % e["id"])
        if abs(P["mass"][i] - e["mass"]) > MASSREL * e["mass"]:
            errs.append("masses: %s has %.3f kg, the file %.3f" % (e["id"], P["mass"][i], e["mass"]))
        if e["role"] not in ("joist", "beam", "ceiling"):
            continue
        x, y, z = P["A"][i]
        for sg in (-1, 1):
            held = n_ = 0
            for t in np.linspace(0.005, REST - 0.005, 5):
                for s in np.linspace(-0.9, 0.9, 5):
                    p = P["C"][i] + x * sg * (P["H"][i][0] - t) + z * s * P["H"][i][2] - y * P["H"][i][1]
                    idx = mgrid.near(p, 0.02)
                    n_ += 1
                    if len(idx):
                        loc = np.einsum("nij,nj->ni", P["A"][idx], p - P["C"][idx])
                        topgap = loc[:, 1] - P["H"][idx][:, 1]  # how far the point is above the top of the unit, in the unit's frame (y is up)
                        inplan = (np.abs(loc[:, 0]) <= P["H"][idx][:, 0] + TOL) & (np.abs(loc[:, 2]) <= P["H"][idx][:, 2] + TOL)
                        held += bool((inplan & (topgap <= JOINT + TOL) & (topgap >= -TOL)).any())
            if held < HELD * n_:
                lame.append("%s (end %+d: %d of %d points held)" % (e["id"], sg, held, n_))
    errs += ["rest: %s does not lie on masonry over %.2f m (%d such ends)" % (lame[0], REST, len(lame))] if lame else []
    for e in (x for x in b["elements"] if x["kind"] == "covering"):
        got = sum(P["mass"][mem[n]] for n in mem if n.startswith(e["id"] + "/"))
        if abs(got - e["mass"]) > MASSREL * e["mass"]:
            errs.append("masses: the boards %s have %.2f kg, the file %.2f" % (e["id"], got, e["mass"]))
    for e in (x for x in b["elements"] if x["kind"] == "vault"):
        if abs(vaults.get(e["id"], 0.0) - e["mass"]) > MASSREL * e["mass"]:
            errs.append("masses: vault %s has %.2f kg, the file %.2f" % (e["id"], vaults.get(e["id"], 0.0), e["mass"]))
    # masses of the pieces
    vol = 8 * P["H"][mine].prod(axis=1)
    off = np.abs(P["mass"][mine] - vol * P["dens"][mine]) > 1e-6 * np.maximum(1.0, P["mass"][mine])
    errs += ["masses: %d pieces do not weigh volume * density, for example %s" % (off.sum(), P["name"][mine[off.argmax()]])] if off.any() else []
    est = sum(e["estimate"]["mass"] for e in b["elements"] if e["kind"] == "masonry")
    got = P["mass"][mas].sum()
    note.append("%s masonry %.0f kg against the estimate %.0f (%+.1f%%), all pieces %.0f kg, vaults %.0f kg" % (b["id"], got, est, 100 * (got / est - 1), P["mass"][mine].sum(), sum(vaults[k] for k in vaults if k.startswith(b["id"] + "/"))))
    if abs(got / est - 1) > MASONRY:
        errs.append("masses: the masonry of %s weighs %.0f kg, the estimate %.0f" % (b["id"], got, est))
    # rafters on the roof planes
    raf = [i for i in mine if P["pf_part"][i] == "rafter"]
    worst, outside_n, first_out = 0.0, 0, None
    for i in raf:
        rid = P["pf_element_id"][i].rsplit("/frame", 1)[0]
        faces = shell_roofs.get(rid, [])
        x, y, z = P["A"][i]
        for sx in (-1, 1):
            for sz in (-1, 1):
                p = P["C"][i] + x * sx * P["H"][i][0] + y * P["H"][i][1] + z * sz * P["H"][i][2]
                best = None
                for q, nrm, d0 in faces:
                    if inside(q, (p[0] + 1e-4 * (q[0][0] - p[0]), p[2])) or min(math.dist((p[0], p[2]), v) for v in q) < 1e-6 or near_edge(q, (p[0], p[2])):
                        h = (d0 - nrm[0] * p[0] - nrm[2] * p[2]) / nrm[1]
                        best = abs(p[1] - h) if best is None else min(best, abs(p[1] - h))
                if best is None:
                    outside_n += 1
                    first_out = first_out or "%s at %s, %.4f m from the roof outline" % (P["name"][i], np.round(p, 3).tolist(), min(min(near_d(q, (p[0], p[2]))) for q, _, _ in faces) if faces else -1)
                else:
                    worst = max(worst, best)
    note.append("%s %d rafters: worst corner %.2e m off its roof face, %d corners outside the roof" % (b["id"], len(raf), worst, outside_n))
    if worst > TOL or outside_n:
        errs.append("rafters: a rafter corner is %.4f m off the roof face (%d corners outside the roof in plan, for example %s)" % (worst, outside_n, first_out))
    # bond: the joints of the face row in two courses one above the other
    pat = re.compile(r"^(.*)/c(\d+)/r0/(\d+)$")
    face = defaultdict(list)  # (element id, course) -> piece indexes of whole units of row 0
    for i in mas:
        mm = pat.match(P["name"][i])
        if mm:
            face[(mm.group(1), int(mm.group(2)))].append(i)
    worst_bond = []
    for e in walls:
        if e["bond"] not in ("block", "lift"):
            continue
        a, u = np.array(e["line"][0]), np.subtract(e["line"][1], e["line"][0])
        L = float(np.linalg.norm(u))
        u = u / L
        js = {}
        for c in range(int(math.ceil(e["height"] / e["course"]))):
            idx = face.get((e["id"], c), [])
            z0 = e["z0"] + c * e["course"]
            ends = sorted(float((P["C"][i][[0, 2]] - a) @ u + np.abs(P["A"][i][:, [0, 2]] @ u) @ P["H"][i]) for i in idx)[:-1]
            js[c] = [j for j in ends if 0.6 < j < L - 0.6 and not any(h[0] - 0.4 < j < h[1] + 0.4 and h[2] < z0 + e["course"] and h[3] > z0 for h in e["holes"])]
        offs = [min(abs(x - y) for x in js[c] for y in js[c + 1]) for c in js if c + 1 in js and js[c] and js[c + 1]]
        if offs and min(offs) < BOND * e["unit"][0]:
            worst_bond.append("%s: two courses have joints %.4f m apart" % (e["id"], min(offs)))
        if offs:
            worst_bond.append(min(offs))
    bmin = min([x for x in worst_bond if isinstance(x, float)], default=None)
    note.append("%s bond: smallest joint offset between courses %s m" % (b["id"], "%.4f" % bmin if bmin is not None else "-"))
    bad = [x for x in worst_bond if isinstance(x, str)]
    errs += ["bond: %s, under %.2f of a unit (%d walls)" % (bad[0], BOND, len(bad))] if bad else []
    # tooth: a wall that ends on the face of another binds into it
    teeth = []
    for J in fwalls:
        if J["id"] + "/mw" not in by:
            continue
        ej = by[J["id"] + "/mw"]
        uj = np.subtract(J["line"][1], J["line"][0])
        uj = uj / np.linalg.norm(uj)
        k = np.array([i for i in mas if P["pf_element_id"][i] == ej["id"]], dtype=int)
        for end in (0, 1):
            p = J["line"][end]
            if any(o is not J and abs(o["z0"] - J["z0"]) < 1e-6 and math.dist(p, o["line"][1 - end]) < SLIVER for o in fwalls):
                continue
            out = uj if end else -uj
            for T in fwalls:
                if T is J or abs(T["z0"] - J["z0"]) > 1e-6 or abs(T["height"] - J["height"]) > 1e-6:
                    continue
                q = [tuple(x) for x in T["polygon"]]
                if (min(near_d(q, p)) > 1e-4 and not inside(q, tuple(p))) or not inside(q, (p[0] + out[0] * 0.02, p[1] + out[1] * 0.02)):
                    continue
                ft = wall_frame(T)
                n_t = np.array(ft[2])
                if abs(out @ n_t) < 0.5 or not len(k):
                    break
                ut = (np.subtract(p, ft[0]) @ np.array(ft[1]))
                near_o = [(o["z0"] - ej["course"], o["z0"] + o["height"] + LINTEL + ej["course"]) for o in b["elements"] if o["kind"] == "opening" and o["parent"] == T["id"] and o["u0"] - LINTEL < ut + J["thickness"] and o["u1"] + LINTEL > ut - J["thickness"]]
                corners = P["C"][k][:, None, :] + np.einsum("cj,njk->nck", np.array([[sx, sy, sz] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)], float), P["A"][k] * P["H"][k][:, :, None])
                dd = ((corners[:, :, [0, 2]] - np.array(p)) @ out) > TOOTHMIN
                courses = set()
                for r in np.nonzero(dd.any(axis=1))[0]:
                    if any(dd[r, c] and inside(q, (corners[r, c, 0], corners[r, c, 2])) for c in range(8)):
                        courses.add(int((P["C"][k[r]][1] - J["z0"]) // ej["course"]))
                n_c = sum(1 for c in range(int(math.ceil(J["height"] / ej["course"]))) if not any(z0 < J["z0"] + (c + 1) * ej["course"] and z1 > J["z0"] + c * ej["course"] for z0, z1 in near_o))
                courses = {c for c in courses if not any(z0 < J["z0"] + (c + 1) * ej["course"] and z1 > J["z0"] + c * ej["course"] for z0, z1 in near_o)}
                if n_c < 4:
                    break  # too few courses away from openings to judge
                teeth.append((len(courses) / n_c, J["id"], T["id"]))
                break
    low = [t for t in teeth if t[0] < TOOTHSHARE]
    note.append("%s tooth: %d wall joins, least share of courses that bind in %.2f" % (b["id"], len(teeth), min([t[0] for t in teeth], default=1.0)))
    errs += ["tooth: %s binds into %s in %.2f of its courses (%d such)" % (low[0][1], low[0][2], low[0][0], len(low))] if low else []
    # stand: every masonry element above the ground stands on pieces
    lame = []
    for e in walls:
        if e["z0"] < 1e-6:
            continue
        w = wall_of(e, by)
        pos, fr = wall_local(w)
        poly = [tuple(p) for p in w["polygon"]]
        held = n_ = 0
        miss = None
        for _ in range(SAMPLES):
            u, ww = rnd.uniform(0, fr[3]), rnd.uniform(0.005, e["depth"] - 0.005)
            p = np.array(pos(u, ww, e["z0"]))
            if not inside(poly, (p[0], p[2])) or in_holes(e, u, ww, e["z0"] + 0.005, 0.011):
                continue
            n_ += 1
            idx = grid.near(p, 0.05)
            if len(idx):
                loc = np.einsum("nij,nj->ni", P["A"][idx], p - P["C"][idx])
                topgap = loc[:, 1] - P["H"][idx][:, 1]
                inplan = (np.abs(loc[:, 0]) <= P["H"][idx][:, 0] + FILL) & (np.abs(loc[:, 2]) <= P["H"][idx][:, 2] + FILL)  # a joint holds too
                ok_ = bool((inplan & (topgap <= JOINT + TOL) & (topgap >= -TOL)).any())
                held += ok_
                miss = miss or (None if ok_ else (round(u, 3), round(ww, 3)))
        if n_ and held < STAND * n_:
            lame.append("%s (%d of %d points, for example u %s w %s)" % ((e["id"], held, n_) + (miss or ("-", "-"))))
    note.append("%s stand: %d walls above the ground, %d stand on less than %.2f of their base" % (b["id"], sum(1 for e in walls if e["z0"] > 1e-6), len(lame), STAND))
    errs += ["stand: %s stands on pieces at too few points (%d such)" % (lame[0], len(lame))] if lame else []
    # count: the estimate the limits act on
    est = b["construction"]["pieces"]
    note.append("%s pieces %d, estimate %d (%+.1f%%)" % (b["id"], len(mine), est, 100 * (len(mine) / est - 1)))
    if abs(len(mine) / est - 1) > COUNT:
        errs.append("count: %s has %d pieces, the estimate %d" % (b["id"], len(mine), est))


def near_d(q, p):
    from polyfactory.citygen.building.geom import point_seg
    return [point_seg(tuple(p), tuple(a), tuple(b)) for a, b in zip(q, q[1:] + q[:1])]


def near_edge(q, p):
    from polyfactory.citygen.building.geom import point_seg
    return any(point_seg(p, tuple(a), tuple(b)) < TOL for a, b in zip(q, q[1:] + q[:1]))


def roof_faces(geo):
    """{roof id: [(plan polygon, normal, n . p)]} of the roof faces of a shell cook."""
    out = defaultdict(list)
    P = geo.pointFloatAttribValues("P")
    for pr in geo.prims():
        if pr.attribValue("pf_kind") != "roof":
            continue
        vs = [v.point().number() for v in pr.vertices()]
        pts = [np.array(P[3 * k:3 * k + 3]) for k in vs]
        n = np.zeros(3)
        for a, b in zip(pts, pts[1:] + pts[:1]):
            n += np.array([(a[1] - b[1]) * (a[2] + b[2]), (a[2] - b[2]) * (a[0] + b[0]), (a[0] - b[0]) * (a[1] + b[1])])
        n /= np.linalg.norm(n)
        if abs(n[1]) < 0.2:
            continue
        out[pr.attribValue("pf_element_id")].append(([(p[0], p[2]) for p in pts], n, float(n @ pts[0])))
    return out


def connect_errors(P, cg, errs, note):
    if cg is None:
        return
    names = cg.pointStringAttribValues("name")
    ix = {n: k for k, n in enumerate(P["name"])}
    pi = [ix.get(n, -1) for n in names]
    V = np.array([[v.point().number() for v in pr.vertices()] for pr in cg.prims()], dtype=int).reshape(-1, 2)
    I, J = np.array(pi)[V[:, 0]], np.array(pi)[V[:, 1]]
    conn = cg.primStringAttribValues("pf_conn")
    st = np.array(cg.primFloatAttribValues("pf_strength"))
    kinds, strength = Counter(conn), Counter()
    for c, x in zip(conn, st):
        strength[c] += x
    miss = (I < 0) | (J < 0)
    far = [(names[V[k, 0]], names[V[k, 1]]) for k in np.nonzero(miss)[0]]
    ok = ~miss
    gap = sat_many(P, I[ok], J[ok])
    far += [(P["name"][I[ok][k]], P["name"][J[ok][k]]) for k in np.nonzero(gap > CONTACT)[0]]
    used = set(I[ok].tolist()) | set(J[ok].tolist())
    alone = [P["name"][k] for k in range(len(P["name"])) if k not in used]
    note.append("connections %s, mean strength %s N" % (dict(kinds), {k: round(strength[k] / kinds[k]) for k in kinds}))
    errs += ["connect: %s and %s are joined but do not touch (%d such)" % (far[0] + (len(far),))] if far else []
    # the contact areas against a grid measure: on the face of the separating axis with the largest gap (a face axis of either box), the share
    # of AREAGRID x AREAGRID points over the part of the face under the other box's shadow from which a step of up to CONTACT along the face normal
    # enters the other box
    area = np.array(cg.primFloatAttribValues("pf_area"))
    rng = np.random.default_rng(5)
    ks = np.nonzero(ok)[0]
    ks = rng.choice(ks, min(AREAS, len(ks)), replace=False) if len(ks) else ks
    g = (np.arange(AREAGRID) + 0.5) / AREAGRID
    G1, G2 = [x.ravel() for x in np.meshgrid(g, g)]
    corners = np.array([[sx, sy, sz] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)], float)
    wrong, got_sum, true_sum = [], 0.0, 0.0
    for k in ks:
        i, j = I[k], J[k]
        d = P["C"][j] - P["C"][i]
        best = None
        for F, O in ((i, j), (j, i)):
            for ax in range(3):
                L = P["A"][F][ax]
                gap = abs(d @ L) - np.abs(P["A"][i] @ L) @ P["H"][i] - np.abs(P["A"][j] @ L) @ P["H"][j]
                if best is None or gap > best[0] + 1e-9:
                    best = (gap, F, O, ax)
        _, F, O, ax = best
        a1, a2 = (ax + 1) % 3, (ax + 2) % 3
        N = P["A"][F][ax] * (1 if (P["C"][O] - P["C"][F]) @ P["A"][F][ax] >= 0 else -1)
        oc = P["C"][O] + (corners * P["H"][O]) @ P["A"][O] - P["C"][F]  # the other box's corners, from F's centre
        lo = np.maximum(-P["H"][F][[a1, a2]], [(oc @ P["A"][F][a1]).min(), (oc @ P["A"][F][a2]).min()])
        hi = np.minimum(P["H"][F][[a1, a2]], [(oc @ P["A"][F][a1]).max(), (oc @ P["A"][F][a2]).max()])
        true = cell = 0.0
        if (hi > lo).all():
            x1, x2 = lo[0] + G1 * (hi[0] - lo[0]), lo[1] + G2 * (hi[1] - lo[1])
            pts = P["C"][F] + N * P["H"][F][ax] + np.outer(x1, P["A"][F][a1]) + np.outer(x2, P["A"][F][a2])
            hit = np.zeros(len(pts), bool)
            for step in np.linspace(0.0, 1.0, 9):
                loc = (pts + N * TOUCH * step - P["C"][O]) @ P["A"][O].T
                hit |= (np.abs(loc) <= P["H"][O] + 1e-7).all(axis=1)
            cell = (hi - lo).prod() / AREAGRID ** 2
            true = hit.mean() * (hi - lo).prod()
        got_sum += area[k]
        true_sum += true
        if abs(area[k] - true) > max(AREATOL * true, 2 * cell * AREAGRID):
            wrong.append((P["name"][i], P["name"][j], area[k], true))
    note.append("contact areas: %d sampled, %d off the grid measure, sum %.3f against %.3f m2" % (len(ks), len(wrong), got_sum, true_sum))
    if len(wrong) > 0.01 * max(1, len(ks)) or (true_sum and abs(got_sum / true_sum - 1) > AREASUM):
        errs.append("connect: the area of %s and %s is %.5f m2, the grid measure %.5f (%d of %d sampled off, sums %.3f against %.3f)" % (
            wrong[0] + (len(wrong), len(ks), got_sum, true_sum) if wrong else ("-", "-", 0.0, 0.0, 0, len(ks), got_sum, true_sum)))
    errs += ["connect: %d pieces have no connection, for example %s" % (len(alone), alone[0])] if alone else []


def report_errors(city, geo, warns, errs):
    """The asset's report: pf_construction holds every building's summary of the file, and each building over a limit has a warning."""
    got = geo.attribValue("pf_construction") if geo.findGlobalAttrib("pf_construction") else None
    want = {}
    for b in city["buildings"]:
        if "construction" in b:
            kinds = {r["kind"] for r in b["report"]}
            st = "refused" if "construction_refused" in kinds else "large" if "construction_large" in kinds else "built"
            want[b["id"]] = (b["construction"]["pieces"], st)
            if st != "built" and not any(w.startswith(b["id"] + ": the construction level") for w in warns):
                errs.append("report: %s is %s and the asset gives no warning" % (b["id"], st))
    if not got or {k: (v["pieces"], v["state"]) for k, v in got.items()} != want:
        errs.append("report: pf_construction is %r, the file says %r" % (got, want))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--hda", default=str(houdini.HDA))
    ap.add_argument("--alone", action="append", default=[], help="a file with some of the buildings of the first file: their pieces must be the same")
    ap.add_argument("--no-connect", action="store_true")
    ap.add_argument("--only", choices=["overlap"], help="make only this check (and not the connections)")
    a = ap.parse_args()
    hou.hda.installFile(a.hda)
    fails = 0
    first = None
    for path in a.files:
        city = json.load(open(path, encoding="utf-8"))
        errs, note = ["data: " + m for m in check.errors(city)], []
        try:
            geo, secs, cg, csecs, warns = cook(a.hda, path, "construction")
            report_errors(city, geo, warns, errs)
            again = cook(a.hda, path, "construction")[0]
            P, vaults = pieces(geo)
            note.append("cook %.2f s, %d pieces (%d prototypes), %.1f MB; connections %.2f s, %d, %.1f MB" % (
                secs, len(P["name"]), len({tuple(np.round(h, 5)) for h in P["H"]}), geo.intrinsicValue("memoryusage") / 2 ** 20, csecs,
                len(cg.prims()) if cg else 0, (cg.intrinsicValue("memoryusage") / 2 ** 20) if cg else 0))
            dup = [n for n, c in Counter(P["name"]).items() if c > 1]
            errs += ["ids: %d piece names repeat, for example %s" % (len(dup), dup[0])] if dup else []
            Q, _ = pieces(again)
            if Q["name"] != P["name"] or not np.allclose(Q["C"], P["C"], atol=1e-9):
                errs.append("ids: the same file gives other pieces")
            if first is None:
                first = P
            shell = roof_faces(cook(a.hda, path, "shell")[0])
            rnd = random.Random(7)
            for b in city["buildings"]:
                if "construction" in b.get("levels", []):
                    check_building(b, P, vaults, shell, errs, note, rnd, a.only)
            if not a.no_connect and not a.only:
                connect_errors(P, cg, errs, note)
        except Exception as e:  # a broken output must fail with what was found so far
            import traceback
            errs.append("the checks stopped: %s: %s %s" % (type(e).__name__, e, traceback.format_exc()[-600:]))
        print("%s: %s%s" % (path.replace("\\", "/").rsplit("/", 1)[-1], "; ".join(note), " ok" if not errs else ""))
        for m in errs[:20]:
            print("  FAIL " + m)
        fails += bool(errs)
    for path in a.alone:
        geo = cook(a.hda, path, "construction")[0]
        A, _ = pieces(geo)
        ix = {n: k for k, n in enumerate(first["name"])}
        bad = [n for k, n in enumerate(A["name"]) if n not in ix or np.abs(first["C"][ix[n]] - A["C"][k]).max() > 1e-9 or np.abs(first["H"][ix[n]] - A["H"][k]).max() > 1e-9]
        print("%s alone: %d pieces, %d differ from the first file%s" % (path.replace("\\", "/").rsplit("/", 1)[-1], len(A["name"]), len(bad), " ok" if not bad else ""))
        if bad:
            print("  FAIL ids: %s differs when its building is cooked alone" % bad[0])
            fails += 1
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
