"""Scene checks of the shipped pf_citygen_buildings HDA, in a fresh hython session that saves nothing (test_houdini.py starts it).

hython tests/building/hython_checks.py [--hda file] [--ceiling s,s,...] <buildings.json> ...
Every file is cooked at the levels mass, structure, shell and facade. Prints the measured values per file and exits 1 if any check fails.
The oracle is the buildings file and plain geometry of the output (positions, vertex order, Houdini's prim normals); no check reads the VEX.
Every check names what it cannot see.
"""
import argparse
import json
import math
import sys
import time
from collections import Counter, defaultdict

import hou

from polyfactory.citygen.building import check, facade as fac, houdini
from polyfactory.citygen.building.geom import area, edges, inside, offset_raw, overlap_area, point_seg, ring_dist

TOL = 1e-4
ROOF = TOL  # metres, the roof heights (the skeleton is made in 64 bit)
GLASS = 0.1  # the glass pane stands this far behind the outer face (the brief)
D = 0.01  # metres a roof sample point lies inside or outside the outline
KINDS = {"wall", "slab", "opening", "glass", "roof", "volume", "facade"}
CONTRACT = {("prim", "pf_building_id", "attribData.String", None), ("prim", "pf_element_id", "attribData.String", None),
            ("prim", "pf_kind", "attribData.String", None), ("prim", "pf_storey", "attribData.Int", "numericData.Int64"),
            ("prim", "pf_style", "attribData.String", None), ("point", "P", "attribData.Float", "numericData.Float64"),
            ("prim", "pf_part", "attribData.String", None), ("prim", "pf_proto", "attribData.String", None), ("prim", "Cd", "attribData.Float", "numericData.Float64")}
UNPACKED = 30000  # pieces: a file with more gets the packed checks only (unpacked, 200 random lots are 3.3 million faces, minutes in Python)
WALL = 1e-3  # metres: a piece's back face on the wall plane and its place against the data (the brief's tolerance)


def cook(hda, path, level, unpacked=False, leaks=None):
    """A fresh node of the asset: (geometry copy, seconds), and with unpacked a third item, the output unpacked (every piece as its faces, with
    its prim attributes)."""
    n = hou.node("/obj").createNode("geo").createNode("pf_citygen_buildings")
    n.parm("buildings").set(path)
    n.parm("level").set(level)
    t = time.perf_counter()
    g = n.geometry()
    secs = time.perf_counter() - t
    if n.errors():
        raise RuntimeError("%s %s: %s" % (path, level, n.errors()))
    if leaks is not None:
        leaks += embedded_leaks(n)
    g = g.freeze()
    if unpacked:
        up = n.parent().createNode("unpack")
        up.setInput(0, n)
        up.parm("transfer_attributes").set("pf_* Cd")
        ug = up.geometry().freeze()
    n.parent().destroy()
    return (g, secs, ug) if unpacked else (g, secs)


def read(geo):
    """(points, prims): points as (x, y, z) doubles; a prim is {kind, eid, bid, storey, vs: point numbers, n: Houdini's normal}."""
    P = geo.pointFloatAttribValues("P")
    pts = [tuple(P[i:i + 3]) for i in range(0, len(P), 3)]
    kind, eid, bid = (geo.primStringAttribValues(k) for k in ("pf_kind", "pf_element_id", "pf_building_id"))
    st = geo.primIntAttribValues("pf_storey")
    prims = [{"kind": kind[i], "eid": eid[i], "bid": bid[i], "storey": st[i], "vs": [v.point().number() for v in pr.vertices()], "n": tuple(pr.normal()) if pr.type() == hou.primType.Polygon else None}
             for i, pr in enumerate(geo.prims())]
    return pts, prims


def contract(geo):
    """(attributes as found, group names, a sorted dump of everything for the identity check)."""
    found = {(c, a.name(), str(a.dataType()), str(a.numericDataType()) if a.dataType() != hou.attribData.String else None)
             for c, attrs in (("point", geo.pointAttribs()), ("prim", geo.primAttribs()), ("vertex", geo.vertexAttribs()), ("detail", geo.globalAttribs()))
             for a in attrs}
    groups = [g.name() for g in geo.pointGroups() + geo.primGroups() + geo.edgeGroups() + geo.vertexGroups()]
    return found, groups


def embedded_leaks(node):
    """Attribute and group names that start with _ inside the packed geometries of the cooked asset node: one packed prim per prototype is unpacked
    (Houdini's PackedPrim.geometry() gives no embedded geometry in a frozen copy). Convention 3: no _* leaves the asset, and whoever unpacks gets
    the embedded ones back. Cannot see a leak that a prototype's first instance does not carry."""
    first = {}
    for pr in node.geometry().prims():
        if pr.type() == hou.primType.PackedGeometry:
            first.setdefault(pr.attribValue("pf_proto"), pr.number())
    if not first:
        return []
    keep = node.parent().createNode("blast")
    keep.setInput(0, node)
    keep.parm("group").set(" ".join(str(i) for i in first.values()))
    keep.parm("negate").set(True)
    up = node.parent().createNode("unpack")
    up.setInput(0, keep)
    g = up.geometry()
    return sorted({a.name() for a in g.pointAttribs() + g.primAttribs() + g.vertexAttribs() + g.globalAttribs() if a.name().startswith("_")}
                  | {x.name() for x in g.pointGroups() + g.primGroups() + g.edgeGroups() + g.vertexGroups() if x.name().startswith("_")})


def dump(geo):
    """Everything that makes the geometry: P (exact doubles), vertex lists and the prim attributes of the contract, in order."""
    return (geo.pointFloatAttribValues("P"), [tuple(v.point().number() for v in p.vertices()) for p in geo.prims()],
            [geo.primStringAttribValues(n) for n in ("pf_building_id", "pf_element_id", "pf_kind", "pf_style", "pf_part", "pf_proto")],
            geo.primIntAttribValues("pf_storey"), geo.primFloatAttribValues("Cd"))


def key(p):
    return tuple(round(c, 5) for c in p)


def newell(q):
    return (sum((a[1] - b[1]) * (a[2] + b[2]) for a, b in zip(q, q[1:] + q[:1])), sum((a[2] - b[2]) * (a[0] + b[0]) for a, b in zip(q, q[1:] + q[:1])),
            sum((a[0] - b[0]) * (a[1] + b[1]) for a, b in zip(q, q[1:] + q[:1])))


def flat(q, n):
    """The polygon in its own plane: the axis of the largest normal component is dropped."""
    k = max(range(3), key=lambda i: abs(n[i]))
    return [tuple(p[i] for i in range(3) if i != k) for p in q]


def cross2(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def crosses(q):
    """True if two edges of the flat polygon cross or two edges in a row fold back onto each other."""
    e = list(zip(q, q[1:] + q[:1]))
    for i, (a, b) in enumerate(e):
        c, d = e[(i + 1) % len(e)]
        if abs(cross2(a, b, d)) < 1e-12 and (b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1]) < -1e-12:
            return True
        for j in range(i + 2, len(e)):
            if (i, j) == (0, len(e) - 1):
                continue
            p, r = e[j]
            d1, d2 = cross2(a, b, p), cross2(a, b, r)
            d3, d4 = cross2(p, r, a), cross2(p, r, b)
            if d1 * d2 < -1e-12 and d3 * d4 < -1e-12:
                return True
    return False


def solid_errors(name, faces, pts):
    """A closed solid with all faces out: every directed edge has exactly one partner running the other way (closed and one orientation), the
    signed volume over Houdini's own normals is positive (out, not in), and no face crosses itself.
    Cannot see: two solids that pass through each other (overlap_errors does that for walls), a face inside the solid that is closed by itself."""
    out, de = [], Counter()
    vol = 0.0
    for f in faces:
        q = [pts[v] for v in f["vs"]]
        n = newell(q)
        a = 0.5 * math.sqrt(sum(c * c for c in n))
        if a < 1e-12:
            out.append("%s: a face has no area" % name)
            continue
        c = [sum(p[i] for p in q) / len(q) for i in range(3)]
        vol += a * sum(c[i] * f["n"][i] for i in range(3)) / 3
        ks = [key(p) for p in q]
        for x, y in zip(ks, ks[1:] + ks[:1]):
            if x != y:
                de[(x, y)] += 1
        if crosses(flat(q, n)):
            out.append("%s: a face crosses itself" % name)
    bad = [e for e, k in de.items() if k != 1 or de.get((e[1], e[0]), 0) != 1]
    if bad:
        out.append("%s: %d edges are open or doubled or turn the wrong way" % (name, len(bad)))
    if vol <= 0:
        out.append("%s: the faces point inward (volume %.4f)" % (name, vol))
    return out


def bottom(faces, pts):
    """The xz polygon of the lowest downward face (the foot of a vertical prism)."""
    lows = [f for f in faces if f["n"][1] < -0.99]
    f = min(lows, key=lambda f: min(pts[v][1] for v in f["vs"]))
    return [(pts[v][0], pts[v][2]) for v in f["vs"]]


def walls_errors(city, by, pts, level):
    """Structure (all walls and slabs) or shell (outer walls; the shell slabs are plates and not checked as solids): closed solids, and per storey
    the wall feet do not overlap (shared area under 1e-6 m2) and the outer face of each outer wall lies on its storey outline within 1e-4 m.
    Cannot see: an overlap between a wall and a slab (the data puts the slab under the walls), an overlap of walls of two storeys."""
    out = []
    for b in city["buildings"]:
        els = {e["id"]: e for e in b["elements"]}
        feet = defaultdict(list)
        for e in els.values():
            if e["kind"] not in ("wall", "slab") or (level == "shell" and (e["kind"] == "slab" or e["role"] != "outer")):
                continue
            faces = by.get(e["id"], []) + [f for k, fs in by.items() if k.startswith(e["id"] + "/o") for f in fs if f["kind"] == "opening"]
            if not faces:
                out.append("%s: not in the output" % e["id"])
                continue
            out += solid_errors(e["id"], faces, pts)
            if e["kind"] != "wall":
                continue
            foot = bottom(faces, pts)
            feet[e["parent"]].append((e["id"], foot))
            if e["role"] == "outer":
                S = [tuple(p) for p in els[e["parent"]]["polygon"]]
                L = math.dist(*e["line"])
                ons = [[p for p in foot if point_seg(p, a, c) <= TOL] for a, c in edges(S)]  # the foot's corners on each outline edge
                if e.get("join"):  # a run of short pieces joined to its neighbour (BV3b): every outer point is a corner of the foot, on the outline
                    if not all(min(math.dist(p, q) for q in foot) <= TOL and min(point_seg(p, a, c) for a, c in edges(S)) <= TOL for p in map(tuple, e["outer"])):
                        out.append("%s: the outer face is not on the storey outline" % e["id"])
                elif not any(abs(max(math.dist(p, q) for p in on for q in on) - L) <= TOL for on in ons if on):
                    out.append("%s: the outer face is not on the storey outline" % e["id"])
                if any(not inside(S, p) and min(point_seg(p, a, c) for a, c in edges(S)) > TOL for p in foot):
                    out.append("%s: a corner lies outside the storey outline" % e["id"])
        for sid, fs in feet.items():
            for i, (x, p) in enumerate(fs):
                for y, q in fs[i + 1:]:
                    if overlap_area(p, q) > 1e-6:
                        out.append("%s and %s overlap" % (x, y))
    return out


def openings_errors(city, by, pts):
    """Every opening of the data has a hole in its wall: four reveal faces that span the opening's u, z and the full wall thickness within 1e-4 m,
    no face of its wall covers the middle of the hole on the outer or the inner face, a window has one glass pane 0.1 m behind the outer face over
    the hole, a door none. No hole reaches the end of the inner or outer face (a corner), the wall top or bottom, or a neighbouring hole.
    Cannot see: a reveal face in the wrong place inside the hole span (the solid check sees the gap it would leave)."""
    out = []
    for b in city["buildings"]:
        els = {e["id"]: e for e in b["elements"]}
        per = defaultdict(list)
        for o in (e for e in b["elements"] if e["kind"] == "opening"):
            w = els[o["parent"]]
            a, c = w["line"]
            L = math.dist(a, c)
            u = ((c[0] - a[0]) / L, (c[1] - a[1]) / L)
            m = (-u[1], u[0])
            uz = lambda p: ((p[0] - a[0]) * u[0] + (p[2] - a[1]) * u[1], p[1], (p[0] - a[0]) * m[0] + (p[2] - a[1]) * m[1])
            rev = [f for f in by.get(o["id"], []) if f["kind"] == "opening"]
            q = [uz(pts[v]) for f in rev for v in f["vs"]]
            want = (o["u0"], o["u1"], o["z0"], o["z0"] + o["height"], 0.0, w["thickness"])
            got = q and (min(x[0] for x in q), max(x[0] for x in q), min(x[1] for x in q), max(x[1] for x in q), min(x[2] for x in q), max(x[2] for x in q))
            if len(rev) != 4 or any(abs(x - y) > TOL for x, y in zip(got, want)):
                out.append("%s: the hole is not the opening (%d reveals, %s, wanted %s)" % (o["id"], len(rev), got and [round(x, 5) for x in got], want))
                continue
            mid = ((o["u0"] + o["u1"]) / 2, o["z0"] + o["height"] / 2)
            for f in by[w["id"]]:
                fq = [uz(pts[v]) for v in f["vs"]]
                for depth in (0.0, w["thickness"]):
                    if all(abs(x[2] - depth) < 1e-6 for x in fq) and inside([(x[0], x[1]) for x in fq], mid):
                        out.append("%s: a wall face covers the hole" % o["id"])
            gl = [f for f in by.get(o["id"], []) if f["kind"] == "glass"]
            if o["type"] == "window":
                gq = [uz(pts[v]) for f in gl for v in f["vs"]]
                if len(gl) != 1 or any(abs(x[2] - GLASS) > TOL for x in gq) or abs(min(x[0] for x in gq) - o["u0"]) > TOL or abs(max(x[1] for x in gq) - want[3]) > TOL:
                    out.append("%s: no glass pane 0.1 m behind the outer face over the hole" % o["id"])
            elif gl:
                out.append("%s: a door has glass" % o["id"])
            inner = [uz(pts[v]) for f in by[w["id"]] for v in f["vs"]]
            iu = [x[0] for x in inner if abs(x[2] - w["thickness"]) < 1e-6]
            ou = [x[0] for x in inner if abs(x[2]) < 1e-6]
            ys = [x[1] for x in inner]
            if not iu or not ou:
                out.append("%s: the wall %s has no outer or inner face" % (o["id"], w["id"]))
            elif o["u0"] < max(min(iu), min(ou)) + TOL or o["u1"] > min(max(iu), max(ou)) - TOL or o["z0"] < min(ys) + TOL or want[3] > max(ys) - TOL:
                out.append("%s: the hole cuts a corner, the wall top or the wall bottom" % o["id"])
            per[w["id"]].append((o["u0"], o["u1"], o["id"]))
        for wid, hs in per.items():
            hs.sort()
            for (x0, x1, i), (y0, y1, j) in zip(hs, hs[1:]):
                if y0 < x1 + TOL:
                    out.append("%s cuts into %s" % (i, j))
    return out


def plane_y(q, p):
    """The height of the plane of polygon q (3D points) above the xz point p."""
    n = newell(q)
    c = q[0]
    return c[1] - (n[0] * (p[0] - c[0]) + n[2] * (p[1] - c[2])) / n[1]


def wave(ring, ds):
    """The mitred wavefront of the ring with edge i moved inward by ds[i] (left of the edge), index for index: per edge (start, end), or None
    where the moved edge or one of its neighbours runs backwards or is shorter than 1 mm (the skeleton has an event there before this distance)."""
    m = len(ring)
    lines = []
    for (a, b), d in zip(edges(ring), ds):
        L = math.dist(a, b)
        u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
        lines.append(((a[0] - d * u[1], a[1] + d * u[0]), (b[0] - d * u[1], b[1] + d * u[0]), u, L))
    def corner(p, q):
        (sp, ep, up, _), (sq, _, uq, _) = p, q
        den = up[0] * uq[1] - up[1] * uq[0]
        if abs(den) < 1e-9:
            return ep, sq
        k = ((sq[0] - sp[0]) * uq[1] - (sq[1] - sp[1]) * uq[0]) / den
        x = (sp[0] + k * up[0], sp[1] + k * up[1])
        return x, x
    cs = [corner(lines[i - 1], lines[i]) for i in range(m)]
    segs = [(cs[i][1], cs[(i + 1) % m][0]) for i in range(m)]
    ok = [(q[0] - p[0]) * lines[i][2][0] + (q[1] - p[1]) * lines[i][2][1] > 1e-3 for i, (p, q) in enumerate(segs)]
    return [segs[i] if ok[i] and ok[i - 1] and ok[(i + 1) % m] else None for i in range(m)]


def at(w, i, s):
    """The point at fraction s along edge i of the wavefront w, or None."""
    return w[i] and (w[i][0][0] + (w[i][1][0] - w[i][0][0]) * s, w[i][0][1] + (w[i][1][1] - w[i][0][1]) * s)


def roof_errors(city, by, pts, skipped=None, raised=None):
    """Per roof element of the data, its roof faces (pf_kind roof) and its gables (pf_kind wall with the roof id):
    pitch: every roof face is at the data pitch within 0.1 degree, and no face crosses itself;
    planes: every point of a roof face lies within 1e-4 m of the pitched plane of one outline edge (so the face is planar to 1e-4 m), or the face
      lies wholly above the wall top and within 1e-4 m of its own plane (a raised face, counted: a part of the outline that no eave reaches, closed
      by fire walls of the outline that rise to it); every point of a gable within 1e-4 m of the vertical plane of one outline edge;
    closed: at D inside every outline edge (courtyards too; the sample points lie on the mitred wavefront at D, where the edge's own face is) the
      roof is at the wall top z0 plus D * tan(pitch) (an eave or hip edge), or a gable
      face stands in the plane of the edge from z0 up to the roof (a gable end, a hip edge against a neighbour or a taller part); an edge against a
      taller part of a gable roof needs no gable but the roof must stay below the building top;
    overhang: at eave - D outside an eave edge (on the mitred eave line, like the asset's mitred eave strips) the roof is at z0 - (eave - D) * tan(pitch), at eave + D outside there is no roof;
    watertight: every edge of the roof and gable faces (by point number) is shared by two of them, or by a roof face and a gable, or lies on the eave outline
      (the outline moved out by the overhang; a gable foot lies on the outline at z0), and the roof faces seen from above cover the eave outline
      once (the areas agree within 1e-4 relative), so nothing overlaps;
    courtyard: every roof face at a courtyard edge slopes down into the courtyard.
    Cannot see: the samples of an edge whose wavefront has an event within D (or within the overhang) are skipped (a short edge at a sharp turn;
    the count is printed), there only the plane, area and edge checks hold; the height at which a raised face starts (only its plane, pitch and
    closure are checked); a roof face below another one that covers exactly the same area twice is caught only by the area; the ridge direction of a hip
    roof (the skeleton has none to choose)."""
    out = []
    skipped = skipped if skipped is not None else [0]
    raised = raised if raised is not None else [0]
    for b in city["buildings"]:
        top = max(e["z0"] + e["height"] for e in b["elements"] if e["kind"] == "volume") if b["footprint"] else 0
        for r in (e for e in b["elements"] if e["kind"] == "roof"):
            faces = [f for f in by.get(r["id"], []) if f["kind"] == "roof"]
            gables = [f for f in by.get(r["id"], []) if f["kind"] == "wall"]
            if not faces:
                out.append("%s: no roof faces" % r["id"])
                continue
            tp, z0, e = math.tan(math.radians(r["pitchDeg"])), r["z0"], r["eaveM"]
            for f in faces:
                q = [pts[v] for v in f["vs"]]
                ang = math.degrees(math.acos(min(1.0, abs(f["n"][1]))))
                if abs(ang - r["pitchDeg"]) > 0.1:
                    out.append("%s: a face is at %.3f degrees" % (r["id"], ang))
                if crosses([(p[0], p[2]) for p in q]):
                    out.append("%s: a roof face crosses itself" % r["id"])
            O = [tuple(p) for p in r["polygon"]]
            rings = [(O, True)] + [([tuple(p) for p in h], False) for h in r["holes"]]
            lines = [(a, ((c[0] - a[0]) / math.dist(a, c), (c[1] - a[1]) / math.dist(a, c))) for ring, _ in rings for a, c in edges(ring)]
            inward = lambda p, a, t: (p[2] - a[1]) * t[0] - (p[0] - a[0]) * t[1]  # distance from the edge line, positive inside (left of it)
            for f in faces:
                q = [pts[v] for v in f["vs"]]
                if not any(all(abs(p[1] - z0 - inward(p, a, t) * tp) <= TOL for p in q) for a, t in lines):
                    nn, c = _unit(newell(q)), [sum(p[k] for p in q) / len(q) for k in range(3)]
                    if min(p[1] for p in q) > z0 + TOL and all(abs(sum((p[k] - c[k]) * nn[k] for k in range(3))) <= TOL for p in q):
                        raised[0] += 1  # a part no eave reaches: the skeleton lets its fire walls move from the time they close a loop
                    else:
                        out.append("%s: a roof face lies in no plane of an outline edge at the pitch (1e-4 m)" % r["id"])
            for g in gables:
                if not any(all(abs(inward(pts[v], a, t)) <= TOL for v in g["vs"]) for a, t in lines):
                    out.append("%s: a gable stands in no plane of an outline edge (1e-4 m)" % r["id"])
            rect = len(O) == 4 and not r["holes"] and all(abs((c[0] - a[0]) * (d[0] - c[0]) + (c[1] - a[1]) * (d[1] - c[1])) < 1e-6 * math.dist(a, c) * math.dist(c, d)
                                                          for (a, c), (_, d) in zip(edges(O), edges(O)[1:] + edges(O)[:1]))
            gable_roof = r["family"] == "gable" and rect
            fq = [([(pts[v][0], pts[v][2]) for v in f["vs"]], [pts[v] for v in f["vs"]]) for f in faces]
            gq = [[pts[v] for v in f["vs"]] for f in gables]

            def height(p):
                hs = [plane_y(q3, p) for q2, q3 in fq if inside(q2, p)] or [plane_y(q3, p) for q2, q3 in fq if ring_dist(p, q2) <= 1e-7]  # on a face border
                return max(hs) if hs else None

            eaves = []
            for ring, outer in rings:
                ds = []
                abs_ = [outer and i in r["abut"] for i in range(len(ring))]
                w_in = wave(ring, [0.0 if x else D for x in abs_])
                w_lo, w_hi = wave(ring, [0.0 if x else -(e - D) for x in abs_]), wave(ring, [0.0 if x else -(e + D) for x in abs_])
                for i, (a, c) in enumerate(edges(ring)):
                    L = math.dist(a, c)
                    t = ((c[0] - a[0]) / L, (c[1] - a[1]) / L)
                    n = (t[1], -t[0])  # right of the edge: out of the roof (outline counter-clockwise, courtyards clockwise)
                    ab = outer and i in r["abut"]
                    end = gable_roof and abs(t[0] * r["ridge_dir"][0] + t[1] * r["ridge_dir"][1]) < 1e-6
                    ds.append(0.0 if ab else -e)
                    for s in [0.5] + [k / 4 for k in range(1, 4)]:
                        p = (a[0] + (c[0] - a[0]) * s, a[1] + (c[1] - a[1]) * s)
                        pin = (p[0] - n[0] * D, p[1] - n[1] * D) if ab or end else at(w_in, i, s)
                        if pin is None or not inside(O, pin) or any(inside(hh, pin) for hh, o in rings if not o):
                            # the wavefront has an event within D of this edge, or the point lies outside (a short edge): no sample, see Cannot see
                            skipped[0] += 1
                            continue
                        h = height(pin)
                        if h is None:
                            out.append("%s: no roof over the outline at %s" % (r["id"], tuple(round(x, 3) for x in p)))
                            continue
                        if ab and r["family"] == "gable" and gable_roof:
                            if h > top + ROOF:
                                out.append("%s: the roof rises above the building against the taller part" % r["id"])
                        elif ab or end:
                            he = height((p[0] - n[0] * 1e-5, p[1] - n[1] * 1e-5))  # the roof at the edge: on a short abut edge D inside is higher than its gable
                            mid = (p[0], (z0 + (h if he is None else he)) / 2, p[1])
                            if not any(abs(sum((mid[k] - g[0][k]) * nn for k, nn in enumerate(_unit(newell(g))))) < TOL and inside(flat(g, newell(g)), flat([mid], newell(g))[0])
                                       for g in gq):
                                out.append("%s: no gable closes the roof over the edge at %s" % (r["id"], tuple(round(x, 3) for x in p)))
                        elif abs(h - (z0 + D * tp)) > ROOF:
                            out.append("%s: the roof is not on the wall top at %s (%.5f, wanted %.5f)" % (r["id"], tuple(round(x, 3) for x in p), h, z0 + D * tp))
                        if not outer and not ab and not any(inside(q2, pin) and _down_into(q3, n) for q2, q3 in fq):
                            out.append("%s: a courtyard face does not slope into the courtyard" % r["id"])
                        if ab:
                            continue
                        po, pe = at(w_hi, i, s), at(w_lo, i, s)
                        if po is None or pe is None:
                            skipped[0] += 1
                            continue
                        if height(po) is not None:
                            out.append("%s: the roof reaches past the overhang at %s" % (r["id"], tuple(round(x, 3) for x in p)))
                        if e > D and not end:
                            h = height(pe)
                            if h is None or abs(h - (z0 - (e - D) * tp)) > ROOF:
                                out.append("%s: the overhang is not %.2f m at %s" % (r["id"], e, tuple(round(x, 3) for x in p)))
                eaves.append((offset_raw(ring, ds) if any(ds) else list(ring), outer))
            if gable_roof:  # a gable end has the verge: the overhang beyond the gable as well (no hip there to move the eave line)
                eaves = [(offset_raw(O, [0.0 if i in r["abut"] else -e for i in range(4)]), True)]
            want = sum(area(q) * (1 if o else -1) for q, o in eaves)
            got = sum(area(q2) for q2, _ in fq)
            if abs(got - want) > 1e-4 * want:
                out.append("%s: the roof seen from above covers %.4f m2, the eave outline %.4f m2" % (r["id"], got, want))
            use = defaultdict(lambda: [0, 0])  # by point number: two points a micrometre apart are two points (rounded positions would join them)
            for k, fs in ((0, faces), (1, gables)):
                for f in fs:
                    for x, y in zip(f["vs"], f["vs"][1:] + f["vs"][:1]):
                        if x != y:
                            use[frozenset((x, y))][k] += 1
            eave_lines = [s for q, _ in eaves for s in edges(q)] + [s for ring, _ in rings for s in edges(ring)]
            for ed, (nr, ng) in use.items():
                if (nr, ng) in ((2, 0), (2, 1), (1, 1), (0, 2)):  # (0, 2): two fire walls meet at a corner
                    continue
                x, y = (pts[v] for v in ed)
                on = (nr, ng) in ((1, 0), (0, 1)) and any(point_seg((x[0], x[2]), *s) <= TOL and point_seg((y[0], y[2]), *s) <= TOL for s in eave_lines)
                if not on:
                    out.append("%s: an edge from %s to %s is open or used %d + %d times" % (r["id"], x, y, nr, ng))
                    break
    return out


def overlap_errors(city, by, pts):
    """The roofs of different buildings do not overlap seen from above (shared area under 1e-6 m2), faces of the same building are left to
    roof_errors' area check. Cannot see: a roof that overlaps a wall of another building."""
    boxes = []
    for b in city["buildings"]:
        fs = [[(pts[v][0], pts[v][2]) for v in f["vs"]] for r in b["elements"] if r["kind"] == "roof" for f in by.get(r["id"], []) if f["kind"] == "roof"]
        fs = [(f, (min(x for x, _ in f), min(z for _, z in f), max(x for x, _ in f), max(z for _, z in f))) for f in fs]
        if fs:
            boxes.append((b["id"], fs, (min(q[1][0] for q in fs), min(q[1][1] for q in fs), max(q[1][2] for q in fs), max(q[1][3] for q in fs))))
    hit = lambda a, c: a[0] < c[2] and c[0] < a[2] and a[1] < c[3] and c[1] < a[3]
    out = []
    boxes.sort(key=lambda x: x[2][0])
    for i, (x, fx, bx) in enumerate(boxes):
        for y, fy, by_ in boxes[i + 1:]:
            if by_[0] >= bx[2]:
                break
            if hit(bx, by_) and sum(overlap_area(f, g) for f, a in fx for g, c in fy if hit(a, c)) > 1e-6:
                out.append("the roofs of %s and %s overlap seen from above" % (x, y))
    return out


def _unit(n):
    s = math.sqrt(sum(c * c for c in n))
    return tuple(c / s for c in n)


def _down_into(q3, n):
    """True if the face tilts down towards n (xz): Houdini's normal of an up-facing face leans to its low side."""
    nn = newell(q3)
    hn = (-nn[0], -nn[1], -nn[2])  # Houdini's front is clockwise: its normal is minus the right-hand one
    return hn[1] > 0 and hn[0] * n[0] + hn[2] * n[1] > 0


def ids_errors(city, prims, level):
    """Every id of the data that the level builds is on the output (mass: storeys; structure: walls and slabs; shell: outer walls, slabs, openings
    and roofs), every face belongs to one of them, and pf_kind is one of the six words. Cannot see: a face carrying the id of the wrong element of the
    same kind (the other checks find its geometry missing)."""
    want = set()
    for b in city["buildings"]:
        for e in b["elements"]:
            k = e["kind"]
            if (level == "mass" and k == "storey") or (level == "structure" and k in ("wall", "slab")) or \
                    (level in ("shell", "facade") and (k in ("slab", "opening", "roof") or (k == "wall" and e["role"] == "outer"))) or \
                    (level == "facade" and k == "facade"):
                want.add(e["id"])
    got = {p["eid"] for p in prims}
    kinds = {p["kind"] for p in prims}
    out = ["%d ids of the data are missing, for example %s" % (len(want - got), sorted(want - got)[:3])] if want - got else []
    out += ["%d ids on the output are not in the data" % len(got - want)] if got - want else []
    out += ["pf_kind has %s" % sorted(kinds - KINDS)] if kinds - KINDS else []
    return out


def frame_of(w):
    """(origin a, along u, out n) of a wall line, in xz."""
    (ax, az), (bx, bz) = w["line"]
    L = math.hypot(bx - ax, bz - az)
    u = ((bx - ax) / L, (bz - az) / L)
    return (ax, az), u, (u[1], -u[0])


def facade_errors(city, gp, ug):
    """The facade level. On the packed output: one packed prim per piece of the data. On the unpacked output, per piece: its back face on the
    wall plane (frame, sashes, leaves and fanlight behind it, inside their hole), its place along the wall and its height as the data says (so
    hoods and sills sit centred on their opening), no face over another opening, no projection past the kit's legal limit unless the module says
    overLimit. Per band: closed solids with faces out, no face over a hole, its depth that of its module and inside the limit, the section points
    shared with its next band (the mitre), a square end on the end of its path where no band continues it (a fire wall, a wall without a facade),
    its height that of its profile above its z0, the main cornice ending at the wall top inside the cornice zone.
    Cannot see: a piece of the right box with the wrong shape inside it (a hood drawn as a box), the colour, a band face over a hole of a curved
    run (holes are measured along the wall line only), a band end that misses the end of its path by less than TOL. Per element: no point inside a
    volume of another building deeper than WALL (a skin of 1 mm is allowed); it cannot see a neighbour that stands inside a piece with no point of the
    piece inside it (a neighbour's corner poking into a hood)."""
    out = []
    gpts, gprims = gp
    upts, uprims = ug
    vols = [(b["id"], [tuple(q) for q in e["polygon"]], e["z0"], e["z0"] + e["height"]) for b in city["buildings"] for e in b["elements"] if e["kind"] == "volume"]
    vols = [(bid, poly, v0, v1, min(q[0] for q in poly), max(q[0] for q in poly), min(q[1] for q in poly), max(q[1] for q in poly)) for bid, poly, v0, v1 in vols]
    packed = Counter(p["eid"] for p in gprims if p["kind"] == "facade" and len(p["vs"]) == 1)
    faces = defaultdict(list)
    for p in uprims:
        if p["kind"] == "facade":
            faces[p["eid"]].append(p)
    for b in city["buildings"]:
        if "facade" not in b.get("levels", []):
            continue
        by = {e["id"]: e for e in b["elements"]}
        style = fac.data.load("style", b["style"])
        K = fac.kit(style["facade"]["kit"])
        holes = defaultdict(list)
        for o in (e for e in b["elements"] if e["kind"] == "opening"):
            holes[o["parent"]].append(o)
        for e in (e for e in b["elements"] if e["kind"] == "facade"):
            m, w, fs = K["modules"][e["module"]], by[e["wall"]], faces.get(e["id"], [])
            if not fs:
                out.append("%s: no faces on the output" % e["id"])
                continue
            (ax, az), u, n = frame_of(w)
            P = {v for f in fs for v in f["vs"]}
            S = {v: (upts[v][0] - ax) * u[0] + (upts[v][2] - az) * u[1] for v in P}
            D = {v: (upts[v][0] - ax) * n[0] + (upts[v][2] - az) * n[1] for v in P}
            Y = {v: upts[v][1] for v in P}
            lim = K["limits"][m["limit"]] if "limit" in m and "overLimit" not in m else None
            for bid, poly, v0, v1, x0, x1, z0, z1 in vols:  # no point of a piece or band lies inside a volume of another building (a point test of the output, not the data's strip test)
                if bid != b["id"] and not (max(upts[v][0] for v in P) < x0 or min(upts[v][0] for v in P) > x1 or max(upts[v][2] for v in P) < z0 or min(upts[v][2] for v in P) > z1):
                    deep = [ring_dist((upts[v][0], upts[v][2]), poly) for v in P if v0 + WALL < upts[v][1] < v1 - WALL and inside(poly, (upts[v][0], upts[v][2]))]
                    if deep and max(deep) > WALL:
                        out.append("%s: a point lies %.4f m inside a volume of %s" % (e["id"], max(deep), bid))
                        break

            def over(f, h):
                s0, s1 = min(S[v] for v in f["vs"]), max(S[v] for v in f["vs"])
                y0, y1 = min(Y[v] for v in f["vs"]), max(Y[v] for v in f["vs"])
                return s0 < h["u1"] - WALL and s1 > h["u0"] + WALL and y0 < h["z0"] + h["height"] - WALL and y1 > h["z0"] + WALL and max(D[v] for v in f["vs"]) > WALL

            if e["part"] == "band":
                out += ["%s: %s" % (e["id"], x) for x in solid_errors(e["id"], fs, upts)]
                out += ["%s: a face lies over the hole %s" % (e["id"], h["id"]) for h in holes[w["id"]] if any(over(f, h) for f in fs)][:1]
                path = [tuple(q) for q in e["path"]]
                xz = {v: (upts[v][0], upts[v][2]) for v in P}
                segs = list(zip(path, path[1:]))
                # the distance to the line of the nearest segment: a mitre point at a corner lies depth from both lines, not from their end points
                perp = lambda q, a, c: abs((c[0] - a[0]) * (q[1] - a[1]) - (c[1] - a[1]) * (q[0] - a[0])) / math.dist(a, c)
                dep = max(perp(xz[v], *min(segs, key=lambda s: point_seg(xz[v], *s))) for v in P)
                if abs(dep - check.depth(m)) > WALL or (lim is not None and dep > lim + WALL):
                    out.append("%s: projects %.4f m, the module %.4f, the limit %s" % (e["id"], dep, check.depth(m), lim))
                if e["next"]:
                    mine = {key(upts[v]) for v in P}
                    theirs = {key(upts[v]) for f in faces.get(e["next"], []) for v in f["vs"]}
                    if len(mine & theirs) < len(m["sweep"]):
                        out.append("%s: shares %d section points with its next band %s, the profile has %d" % (e["id"], len(mine & theirs), e["next"], len(m["sweep"])))
                cum = [0.0]
                for p_, q_ in segs:
                    cum.append(cum[-1] + math.dist(p_, q_))
                g = e["gaps"]
                for side, end, nb in (("start", path[0], path[1]), ("end", path[-1], path[-2])):
                    if e["prev" if side == "start" else "next"]:
                        continue
                    s = g[0][1] if side == "start" and g and g[0][0] <= 1e-9 else g[-1][0] if side == "end" and g and g[-1][1] >= cum[-1] - 1e-9 else cum[0 if side == "start" else -1]
                    if s != cum[0 if side == "start" else -1]:  # a gap (a neighbour's volume) reaches this end of the path: the band ends square where the gap ends
                        k = max(i for i in range(len(segs)) if cum[i] <= s + 1e-9) if side == "start" else min(i for i in range(len(segs)) if cum[i + 1] >= s - 1e-9)
                        (p_, q_), f = segs[k], (s - cum[k]) / math.dist(*segs[k])
                        end, nb = (p_[0] + (q_[0] - p_[0]) * f, p_[1] + (q_[1] - p_[1]) * f), (q_ if side == "start" else p_)
                    d0 = (nb[0] - end[0], nb[1] - end[1])
                    ln = math.hypot(*d0)
                    near = [v for v in P if math.dist(xz[v], end) < check.depth(m) + 0.5]
                    pr = [((xz[v][0] - end[0]) * d0[0] + (xz[v][1] - end[1]) * d0[1]) / ln for v in near]
                    if not pr or min(pr) < -TOL or sum(abs(x) <= TOL for x in pr) < len(m["sweep"]):  # every section point on the end plane
                        out.append("%s: does not end square at the %s of its path, where no band continues it" % (e["id"], side))
                s = by[w["parent"]]
                top, low = max(Y.values()), min(Y.values())
                if abs(low - e["z0"]) > TOL or abs(top - e["z0"] - max(q[1] for q in m["sweep"])) > TOL:
                    out.append("%s: from %.4f to %.4f m high, its profile from %.4f to %.4f" % (e["id"], low, top, e["z0"], e["z0"] + max(q[1] for q in m["sweep"])))
                if e["module"] == "main_cornice" and (abs(top - (s["z0"] + s["height"])) > TOL or top - low > style.get("corniceZoneM", 9.0) + TOL):
                    out.append("%s: the main cornice does not end at the wall top inside the cornice zone" % e["id"])
                continue
            if packed[e["id"]] != 1:
                out.append("%s: %d packed prims" % (e["id"], packed[e["id"]]))
            s0, s1, y0, y1 = min(S.values()), max(S.values()), min(Y.values()), max(Y.values())
            d0, d1 = min(D.values()), max(D.values())
            if e["part"] in fac.INSIDE:
                o = by[e["parent"]]
                if d1 > WALL or s0 < o["u0"] - WALL or s1 > o["u1"] + WALL or y0 < o["z0"] - WALL or y1 > o["z0"] + o["height"] + WALL:
                    out.append("%s: not inside its hole behind the wall plane (out %.4f m)" % (e["id"], d1))
            elif abs(d0) > WALL:
                out.append("%s: its back face is %.4f m off the wall plane" % (e["id"], d0))
            elif lim is not None and d1 > lim + WALL:
                out.append("%s: projects %.4f m past the limit %.2f" % (e["id"], d1, lim))
            if abs((s0 + s1) / 2 - e["u"]) > WALL or abs(y0 - e["z0"]) > WALL or abs(y1 - e["z0"] - e["height"]) > WALL:
                out.append("%s: at u %.4f, z %.4f to %.4f, the data says u %.4f, z %.4f to %.4f" % (e["id"], (s0 + s1) / 2, y0, y1, e["u"], e["z0"], e["z0"] + e["height"]))
            if e["part"] not in fac.INSIDE:
                hit = [h["id"] for h in holes[w["id"]] if any(over(f, h) for f in fs)]
                if hit:
                    out.append("%s: a face lies over the opening %s" % (e["id"], hit[0]))
    return out


def proto_notes(geo):
    """(prototypes, instances, the largest instance count of one prototype, a prototype whose instances do not share one geometry or None)."""
    by = defaultdict(list)
    for pr in geo.prims():
        if pr.type() == hou.primType.PackedGeometry:
            by[pr.attribValue("pf_proto")].append(pr)
    bad = None
    for name, prs in by.items():
        if len({p.intrinsicValue("geometryid") for p in prs}) != 1:
            bad = name
            break
    return len(by), sum(len(v) for v in by.values()), max((len(v) for v in by.values()), default=0), bad

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--hda", default=str(houdini.HDA))
    ap.add_argument("--ceiling", type=lambda s: [float(x) for x in s.split(",")], default=[], help="seconds per file for the shell cook, in file order: 9,0.5")
    a = ap.parse_args()
    hou.hda.installFile(a.hda)
    fails = 0
    for i, path in enumerate(a.files):
        city = json.load(open(path, encoding="utf-8"))
        errs, note = [], []
        try:
            check_file(a, i, path, city, errs, note)
        except Exception as e:  # a broken output must fail with what was found so far, not stop the run
            errs.append("the checks stopped: %s: %s" % (type(e).__name__, e))
        print("%s: %s%s" % (path.replace("\\", "/").rsplit("/", 1)[-1], ", ".join(note), " ok" if not errs else ""))
        for m in errs[:20]:
            print("  FAIL " + m)
        fails += bool(errs)
    sys.exit(1 if fails else 0)


def check_file(a, i, path, city, errs, note):
    """All checks of one file at the four levels; messages go to errs, measurements to note. First the validator of the package (building check):
    the data itself, for example an opening centred on its bay, which the geometry checks take from the data and so cannot see."""
    errs += ["data: " + m for m in check.errors(city)]
    for level in ("mass", "structure", "shell", "facade"):
        npieces = sum(e["kind"] == "facade" and e["part"] != "band" for b in city["buildings"] for e in b["elements"])
        full = level == "facade" and npieces <= UNPACKED
        leaks = []
        geo, secs, ug = cook(a.hda, path, level, True, leaks) if full else cook(a.hda, path, level, leaks=leaks) + (None,)
        again, _ = cook(a.hda, path, level)
        if level == "facade" and i < len(a.ceiling) and secs > a.ceiling[i]:
            # a ceiling that a loaded machine breaks is a flaky check (BV7 audit S7): the time is the best of three cooks (a slow cook is the machine, a slow asset is slow every time)
            for _ in range(2):
                secs = min(secs, (cook(a.hda, path, level, True, []) if full else cook(a.hda, path, level))[1])
        found, groups = contract(geo)
        errs += ["%s: attributes %s, wanted %s" % (level, sorted(found ^ CONTRACT), "the contract")] if found != CONTRACT else []
        errs += ["%s: groups %s leave the asset" % (level, groups)] if groups else []
        errs += ["%s: %d _* attributes or groups inside the packed prims, for example %s" % (level, len(leaks), leaks[:3])] if leaks else []
        errs += ["%s: the same file gives different geometry" % level] if dump(geo) != dump(again) else []
        pts, prims = read(geo)
        errs += ["%s: %s" % (level, m) for m in ids_errors(city, prims, level)]
        by = defaultdict(list)
        for p in prims:
            by[p["eid"]].append(p)
        if level == "facade" and i < len(a.ceiling) and secs > a.ceiling[i]:
            errs.append("facade cook %.2f s is over the ceiling %.2f s" % (secs, a.ceiling[i]))
        note.append("%s %d prims %.2f s" % (level, len(prims), secs))
        if level == "mass":
            errs += [m for k, fs in by.items() for m in solid_errors(k, fs, pts)]
        else:
            errs += walls_errors(city, by, pts, "shell" if level == "facade" else level)
        if level == "facade":
            if full:
                errs += facade_errors(city, (pts, prims), read(ug))
            else:
                note.append("the unpacked facade checks skipped (%d pieces)" % npieces)
            np_, ni, top, bad = proto_notes(geo)
            want = npieces
            errs += ["prototype %s: its instances do not share one geometry" % bad] if bad else []
            errs += ["%d packed prims but %d pieces in the data" % (ni, want)] if ni != want else []
            note.append("%d prototypes, %d instances (at most %d of one), %.1f MB" % (np_, ni, top, geo.intrinsicValue("memoryusage") / 1e6))
        if level in ("shell", "facade"):
            sk, up = [0], [0]
            errs += openings_errors(city, by, pts) + roof_errors(city, by, pts, sk, up) + overlap_errors(city, by, pts)
            note.append("%d roof samples skipped, %d raised roof faces" % (sk[0], up[0]))


if __name__ == "__main__":
    main()
