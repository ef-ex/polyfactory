"""Scene checks of the shipped pf_citygen_buildings HDA, in a fresh hython session that saves nothing (test_houdini.py starts it).

hython tests/building/hython_checks.py [--hda file] [--ceiling s,s,...] <buildings.json> ...
Every file is cooked at the levels structure and shell (and mass for the contract). Prints the measured values per file and exits 1 if any check fails.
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

from polyfactory.citygen.building import houdini
from polyfactory.citygen.building.geom import area, edges, inside, offset_raw, overlap_area, point_seg

TOL = 1e-4
ROOF = 1e-3  # metres, the roof heights: a hip edge against a neighbour has speed 1e-4 in the skeleton (polyexpand2d reads 0 as 1 and fails
#   below 1e-4), so its nodes are off by 1e-4 x the time, under 1 mm for tracts up to 20 m deep
GLASS = 0.1  # the glass pane stands this far behind the outer face (the brief)
D = 0.01  # metres a roof sample point lies inside or outside the outline
KINDS = {"wall", "slab", "opening", "glass", "roof", "volume"}
CONTRACT = {("prim", "pf_building_id", "attribData.String", None), ("prim", "pf_element_id", "attribData.String", None),
            ("prim", "pf_kind", "attribData.String", None), ("prim", "pf_storey", "attribData.Int", "numericData.Int64"),
            ("prim", "pf_style", "attribData.String", None), ("point", "P", "attribData.Float", "numericData.Float64")}


def cook(hda, path, level):
    """A fresh node of the asset: (geometry copy, seconds)."""
    n = hou.node("/obj").createNode("geo").createNode("pf_citygen_buildings")
    n.parm("buildings").set(path)
    n.parm("level").set(level)
    t = time.perf_counter()
    g = n.geometry()
    secs = time.perf_counter() - t
    if n.errors():
        raise RuntimeError("%s %s: %s" % (path, level, n.errors()))
    g = g.freeze()
    n.parent().destroy()
    return g, secs


def read(geo):
    """(points, prims): points as (x, y, z) doubles; a prim is {kind, eid, bid, storey, vs: point numbers, n: Houdini's normal}."""
    P = geo.pointFloatAttribValues("P")
    pts = [tuple(P[i:i + 3]) for i in range(0, len(P), 3)]
    kind, eid, bid = (geo.primStringAttribValues(k) for k in ("pf_kind", "pf_element_id", "pf_building_id"))
    st = geo.primIntAttribValues("pf_storey")
    prims = [{"kind": kind[i], "eid": eid[i], "bid": bid[i], "storey": st[i], "vs": [v.point().number() for v in pr.vertices()], "n": tuple(pr.normal())}
             for i, pr in enumerate(geo.prims())]
    return pts, prims


def contract(geo):
    """(attributes as found, group names, a sorted dump of everything for the identity check)."""
    found = {(c, a.name(), str(a.dataType()), str(a.numericDataType()) if a.dataType() != hou.attribData.String else None)
             for c, attrs in (("point", geo.pointAttribs()), ("prim", geo.primAttribs()), ("vertex", geo.vertexAttribs()), ("detail", geo.globalAttribs()))
             for a in attrs}
    groups = [g.name() for g in geo.pointGroups() + geo.primGroups() + geo.edgeGroups() + geo.vertexGroups()]
    return found, groups


def dump(geo):
    """Everything that makes the geometry: P (exact doubles), vertex lists and the prim attributes of the contract, in order."""
    return (geo.pointFloatAttribValues("P"), [tuple(v.point().number() for v in p.vertices()) for p in geo.prims()],
            [geo.primStringAttribValues(n) for n in ("pf_building_id", "pf_element_id", "pf_kind", "pf_style")], geo.primIntAttribValues("pf_storey"))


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
                if not any(abs(max(math.dist(p, q) for p in on for q in on) - L) <= TOL for on in ons if on):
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


def roof_errors(city, by, pts):
    """Per roof element of the data, its roof faces (pf_kind roof) and its gables (pf_kind wall with the roof id):
    pitch: every roof face is at the data pitch within 0.1 degree, and no face crosses itself;
    closed: at D inside every outline edge (courtyards too) the roof is at the wall top z0 plus D * tan(pitch) (an eave or hip edge), or a gable
      face stands in the plane of the edge from z0 up to the roof (a gable end, a hip edge against a neighbour or a taller part); an edge against a
      taller part of a gable roof needs no gable but the roof must stay below the building top;
    overhang: at eave - D outside an eave edge the roof is at z0 - (eave - D) * tan(pitch), at eave + D outside there is no roof;
    watertight: every edge of the roof and gable faces is shared by two of them, or by a roof face and a gable, or lies on the eave outline
      (the outline moved out by the overhang; a gable foot lies on the outline at z0), and the roof faces seen from above cover the eave outline
      once (the areas agree within 1e-4 relative), so nothing overlaps;
    courtyard: every roof face at a courtyard edge slopes down into the courtyard.
    Cannot see: a roof face below another one that covers exactly the same area twice is caught only by the area; the ridge direction of a hip
    roof (the skeleton has none to choose)."""
    out = []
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
            rect = len(O) == 4 and not r["holes"] and all(abs((c[0] - a[0]) * (d[0] - c[0]) + (c[1] - a[1]) * (d[1] - c[1])) < 1e-6 * math.dist(a, c) * math.dist(c, d)
                                                          for (a, c), (_, d) in zip(edges(O), edges(O)[1:] + edges(O)[:1]))
            gable_roof = r["family"] == "gable" and rect
            fq = [([(pts[v][0], pts[v][2]) for v in f["vs"]], [pts[v] for v in f["vs"]]) for f in faces]
            gq = [[pts[v] for v in f["vs"]] for f in gables]

            def height(p):
                hs = [plane_y(q3, p) for q2, q3 in fq if inside(q2, p)]
                return max(hs) if hs else None

            eaves = []
            for ring, outer in rings:
                ds = []
                for i, (a, c) in enumerate(edges(ring)):
                    L = math.dist(a, c)
                    t = ((c[0] - a[0]) / L, (c[1] - a[1]) / L)
                    n = (t[1], -t[0])  # right of the edge: out of the roof (outline counter-clockwise, courtyards clockwise)
                    ab = outer and i in r["abut"]
                    end = gable_roof and abs(t[0] * r["ridge_dir"][0] + t[1] * r["ridge_dir"][1]) < 1e-6
                    ds.append(0.0 if ab else -e)
                    for s in [0.5] + [k / 4 for k in range(1, 4)]:
                        p = (a[0] + (c[0] - a[0]) * s, a[1] + (c[1] - a[1]) * s)
                        pin = (p[0] - n[0] * D, p[1] - n[1] * D)
                        h = height(pin)
                        if h is None:
                            out.append("%s: no roof over the outline at %s" % (r["id"], tuple(round(x, 3) for x in p)))
                            continue
                        if ab and r["family"] == "gable" and gable_roof:
                            if h > top + ROOF:
                                out.append("%s: the roof rises above the building against the taller part" % r["id"])
                        elif ab or end:
                            mid = (p[0], (z0 + h) / 2, p[1])
                            if not any(abs(sum((mid[k] - g[0][k]) * nn for k, nn in enumerate(_unit(newell(g))))) < TOL and inside(flat(g, newell(g)), flat([mid], newell(g))[0])
                                       for g in gq):
                                out.append("%s: no gable closes the roof over the edge at %s" % (r["id"], tuple(round(x, 3) for x in p)))
                        elif abs(h - (z0 + D * tp)) > ROOF:
                            out.append("%s: the roof is not on the wall top at %s (%.5f, wanted %.5f)" % (r["id"], tuple(round(x, 3) for x in p), h, z0 + D * tp))
                        if not outer and not ab and not any(inside(q2, pin) and _down_into(q3, n) for q2, q3 in fq):
                            out.append("%s: a courtyard face does not slope into the courtyard" % r["id"])
                        if ab:
                            continue
                        po = (p[0] + n[0] * (e + D), p[1] + n[1] * (e + D))
                        if height(po) is not None:
                            out.append("%s: the roof reaches past the overhang at %s" % (r["id"], tuple(round(x, 3) for x in p)))
                        if e > D and not end:
                            pe = (p[0] + n[0] * (e - D), p[1] + n[1] * (e - D))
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
            use = defaultdict(lambda: [0, 0])
            for k, qs in ((0, [q3 for _, q3 in fq]), (1, gq)):
                for q in qs:
                    ks = [key(p) for p in q]
                    for x, y in zip(ks, ks[1:] + ks[:1]):
                        if x != y:
                            use[frozenset((x, y))][k] += 1
            eave_lines = [s for q, _ in eaves for s in edges(q)] + [s for ring, _ in rings for s in edges(ring)]
            for ed, (nr, ng) in use.items():
                if (nr, ng) in ((2, 0), (2, 1), (1, 1)):
                    continue
                x, y = tuple(ed)
                on = (nr, ng) in ((1, 0), (0, 1)) and any(point_seg((x[0], x[2]), *s) <= TOL and point_seg((y[0], y[2]), *s) <= TOL for s in eave_lines)
                if not on:
                    out.append("%s: an edge from %s to %s is open or used %d + %d times" % (r["id"], x, y, nr, ng))
                    break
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
                    (level == "shell" and (k in ("slab", "opening", "roof") or (k == "wall" and e["role"] == "outer"))):
                want.add(e["id"])
    got = {p["eid"] for p in prims}
    kinds = {p["kind"] for p in prims}
    out = ["%d ids of the data are missing, for example %s" % (len(want - got), sorted(want - got)[:3])] if want - got else []
    out += ["%d ids on the output are not in the data" % len(got - want)] if got - want else []
    out += ["pf_kind has %s" % sorted(kinds - KINDS)] if kinds - KINDS else []
    return out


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
    """All checks of one file at the three levels; messages go to errs, measurements to note."""
    for level in ("mass", "structure", "shell"):
        geo, secs = cook(a.hda, path, level)
        again, _ = cook(a.hda, path, level)
        found, groups = contract(geo)
        errs += ["%s: attributes %s, wanted %s" % (level, sorted(found ^ CONTRACT), "the contract")] if found != CONTRACT else []
        errs += ["%s: groups %s leave the asset" % (level, groups)] if groups else []
        errs += ["%s: the same file gives different geometry" % level] if dump(geo) != dump(again) else []
        pts, prims = read(geo)
        errs += ["%s: %s" % (level, m) for m in ids_errors(city, prims, level)]
        by = defaultdict(list)
        for p in prims:
            by[p["eid"]].append(p)
        if level == "shell" and i < len(a.ceiling) and secs > a.ceiling[i]:
            errs.append("shell cook %.2f s is over the ceiling %.2f s" % (secs, a.ceiling[i]))
        note.append("%s %d prims %.2f s" % (level, len(prims), secs))
        if level == "mass":
            errs += [m for k, fs in by.items() for m in solid_errors(k, fs, pts)]
        else:
            errs += walls_errors(city, by, pts, level)
        if level == "shell":
            errs += openings_errors(city, by, pts) + roof_errors(city, by, pts)


if __name__ == "__main__":
    main()
