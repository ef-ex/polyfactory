"""Scene checks of the construction level (BV6) of the shipped pf_citygen_buildings HDA, in a fresh hython session that saves nothing.

hython tests/building/hython_construction.py [--hda file] [--alone file] <buildings.json> ...
Every file is cooked at the level construction (and shell, for the roof faces). Prints the measured values per file and exits 1 if a check fails.
The oracle is the buildings file (walls, openings, slabs, the construction elements) and plain geometry: a piece is the box of its packed prim
(its embedded geometry's bounds moved by its full transform); no check reads the VEX. Each check names what it cannot see:

fill       Sampled points of every masonry element (seeded, SAMPLES per wall) inside the wall outline, at most the masonry depth deep, outside its holes
           (openings, parapet niches, joist pockets, lintels, widened by a joint) and under the top EAVE metres of a wall under an eave, lie within
           JOINT of a masonry piece. Cannot see: a gap narrower than 2 * JOINT, walls that meet at other than 90 degrees, the top of an eave wall
           (cut under the rafters) and the gable walls (stepped under the roof).
overlap    No two pieces of a building share more than PEN m in depth (separating axis test on the boxes, every pair whose centres are near).
           Cannot see: the vaults (polygons, not boxes) and an overlap of less than PEN.
openings   Sampled points inside every opening (its width and height, the whole wall depth, 0.01 m in from its edges) lie in no piece.
           Cannot see: anything that is not a sample point (5 x 5 x 3 per opening).
outside    Every masonry piece of a wall lies inside the wall's prism (to TOL), and the wall's outer face is covered by pieces at least COVER
           (joints are the rest) outside its holes and under the eave zone. Cannot see: the eave zone and the back face.
rest       Each joist, beam and ceiling joist is the member of the file (centre and length to TOL) and lies on masonry at both ends: of 5 x 5 points
           of its bottom face over the first REST m of each end, HELD have a masonry unit under them whose top is at most one bed joint below.
           Cannot see: whether that masonry stands on anything.
rafters    The four top corners of every rafter lie on a roof face of the shell level of the same roof (to TOL), inside it in plan.
           Cannot see: purlins, posts, ties and collars (they are placed from the rafters' plane, not checked against it).
masses     Each piece's pf_mass is its box volume times pf_density (1e-6 relative); each member, board strip and vault has the mass of the file (to
           MASSREL, the 0.1 mm rounding of the box); the masonry of a building is within MASONRY of the file's estimate. Cannot see: a wrong density in the data.
report     The detail attribute pf_construction gives each building's pieces and state (built, large, refused) as the file does, and the asset warns
           about each large or refused building. Cannot see: whether the estimate is near the real count (both are printed).
ids        Piece names are unique; two cooks give the same names and boxes; with --alone FILE, the pieces of the buildings in FILE are the same
           (names and boxes) when cooked alone. Cannot see: a name that changes with the seed.
connect    Every connection joins two pieces that touch (no axis parts them by more than CONTACT) and every box piece has a connection.
           Cannot see: whether the strength is right (it is area * the data's MPa, printed).
"""
import argparse
import json
import math
import random
import sys
import time
from collections import Counter, defaultdict

import hou
import numpy as np

from polyfactory.citygen.building import check, houdini
from polyfactory.citygen.building.construction import frame as wall_frame
from polyfactory.citygen.building.geom import inside

TOL = 1e-3  # metres: places measured against the file (the pieces are rounded to 0.1 mm)
JOINT = 0.0101  # metres: a point of a wall is this near to a unit at most (half a joint of 0.01 m is the most a joint needs; slivers under 0.01 m are left out)
PEN = 1e-3  # metres: two pieces may share this much depth (rounding)
CONTACT = 0.013  # metres: a connection's pieces are this near at most (the asset uses 0.012)
SAMPLES = 400
EAVE = 0.6  # metres: the top of a wall under an eave is cut under the rafters and the foot purlin
COVER = 0.70  # share of the outer face covered by units (brick: 0.84 in a stretcher course, 0.81 in a header course, 0.79 measured on 3000 points
# of the Vienna walls; earth lifts 1.0). 400 points per wall: the share is off by 0.02 (one sigma) at most
REST = 0.12  # metres (HPT, the least bearing of a timber beam)
HELD = 0.6  # share of the bearing area (5 x 5 points over the first REST m) that must lie on a unit top: head joints under a beam take up to 0.1
MASSREL = 2e-3
MASONRY = 0.10  # the file's estimate leaves out the pockets, the eave cuts and the cut slivers (measured -6 % on the Streckhof)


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
    out = (g.freeze(), secs, c.freeze() if c else None, csecs, [w for m in (n,) + n.allSubChildren() for w in m.warnings()])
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


def in_holes(e, u, w, z, pad):
    return any(h[0] - pad < u < h[1] + pad and h[2] - pad < z < h[3] + pad and (h[4] if h[4] >= 0 else -1) - pad < w < h[5] + pad for h in e["holes"])


def check_building(b, P, vaults, shell_roofs, errs, note, rnd):
    by = {e["id"]: e for e in b["elements"]}
    mine = np.array([k for k, x in enumerate(P["pf_building_id"]) if x == b["id"]], dtype=int)
    if not len(mine):
        errs.append("%s: no pieces" % b["id"])
        return
    mas = np.array([k for k in mine if P["pf_kind"][k] == "masonry"], dtype=int)
    grid = Grid(P, mine)
    mgrid = Grid(P, mas)
    walls = [e for e in b["elements"] if e["kind"] == "masonry" and "slope" not in e]
    eaved = {e["id"] for e in walls if e.get("eaves")}
    # fill
    missing, tried = [], 0
    for e in walls:
        w = by[e["parent"]]
        pos, fr = wall_local(w)
        poly = [tuple(p) for p in w["polygon"]]
        top = e["z0"] + e["height"] - (EAVE if e["id"] in eaved else 0.0)
        for _ in range(SAMPLES):
            u, ww, z = rnd.uniform(0, fr[3]), rnd.uniform(0, e["depth"]), rnd.uniform(e["z0"], top)
            p = pos(u, ww, z)
            if not inside(poly, (p[0], p[2])) or in_holes(e, u, ww, z, 0.011) or any(s[0] - 0.011 < u < s[1] + 0.011 and s[2] - 0.011 < z < s[3] + 0.011 for s in e["soldiers"]):
                continue
            tried += 1
            idx = mgrid.near(p)
            if not len(idx) or box_dist(P, idx, p)[0].min() > JOINT:
                missing.append("%s at u %.3f w %.3f z %.3f" % (e["id"], u, ww, z))
    note.append("%s fill: %d points, %d not within %.4f m of a unit" % (b["id"], tried, len(missing), JOINT))
    errs += ["fill: a point of the wall is not within a joint of a unit: %s (%d such)" % (missing[0], len(missing))] if missing else []
    # overlap
    I, J = near_pairs(P, mine, -PEN)
    gap = sat_many(P, I, J)
    bad = np.nonzero(gap < -PEN)[0]
    over, pairs = [(P["name"][I[k]], P["name"][J[k]]) for k in bad], len(I)
    note.append("%s overlap: %d pairs tested, %d overlap" % (b["id"], pairs, len(over)))
    errs += ["overlap: %s and %s share more than %.4f m (%d such)" % (over[0] + (PEN, len(over)))] if over else []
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
        w = by[e["parent"]]
        pos, fr = wall_local(w)
        a, u, n, L = fr
        k = np.array([i for i in mas if P["pf_element_id"][i] == e["id"]], dtype=int)
        if not len(k):
            errs.append("outside: %s has no pieces" % e["id"])
            continue
        corners = np.array([[sx, sy, sz] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)])
        W = P["C"][k][:, None, :] + np.einsum("cj,njk->nck", corners * 1.0, P["A"][k] * P["H"][k][:, :, None])
        lu = (W[:, :, 0] - a[0]) * u[0] + (W[:, :, 2] - a[1]) * u[1]
        lw = (W[:, :, 0] - a[0]) * n[0] + (W[:, :, 2] - a[1]) * n[1]
        lz = W[:, :, 1]
        bad = (lw < -TOL) | (lw > w["thickness"] + TOL) | (lu < -TOL) | (lu > L + TOL) | (lz < e["z0"] - TOL) | (lz > e["z0"] + e["height"] + TOL)
        if bad.any():
            errs.append("outside: %d pieces of %s leave the wall, for example %s" % (bad.any(axis=1).sum(), e["id"], P["name"][k[bad.any(axis=1).argmax()]]))
        if w["role"] != "outer":
            continue
        top = e["z0"] + e["height"] - (EAVE if e["id"] in eaved else 0.0)
        hit = n_ = 0
        for _ in range(SAMPLES):
            uu, z = rnd.uniform(0, L), rnd.uniform(e["z0"], top)
            if in_holes(e, uu, 0.0, z, 0.011):
                continue
            p = pos(uu, 0.0005, z)
            n_ += 1
            idx = mgrid.near(p)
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
    worst, outside_n = 0.0, 0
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
                else:
                    worst = max(worst, best)
    note.append("%s %d rafters: worst corner %.2e m off its roof face, %d corners outside the roof" % (b["id"], len(raf), worst, outside_n))
    if worst > TOL or outside_n:
        errs.append("rafters: a rafter corner is %.4f m off the roof face (%d corners outside the roof in plan)" % (worst, outside_n))


def near_edge(q, p):
    from polyfactory.citygen.building.geom import point_seg
    return any(point_seg(p, tuple(a), tuple(b)) < 1e-5 for a, b in zip(q, q[1:] + q[:1]))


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
                    check_building(b, P, vaults, shell, errs, note, rnd)
            if not a.no_connect:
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
