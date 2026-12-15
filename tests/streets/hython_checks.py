"""Scene checks of the shipped pf_citygen_streets HDA, in a fresh hython session that saves nothing (test_houdini.py starts it).

hython tests/streets/hython_checks.py [--hda file] [--ceiling s] <network.json> ...
Prints the measured values per network and exits 1 if any check fails. The last network is also the timing case.
Each check says what it cannot see. The checks use their own geometry (distances to the network polygons and lines), not the VEX.
"""
import argparse
import sys
import time
from collections import Counter

import hou

from polyfactory.citygen.streets import houdini, network, templates
from polyfactory.citygen.streets.geom import dist, edges, inside, nearest, offset

TOL = 1e-4
RAISED = ("sidewalk", "verge")
ATTRS = {"pf_street_id": str, "pf_element": str, "pf_node_id": str, "pf_lot_id": str, "pf_kind": str, "pf_element_index": int}


def read(geo):
    """(points as (x, y, z) doubles, prims as (attributes, point numbers)), and the attribute contract as found."""
    P = geo.pointFloatAttribValues("P")
    pts = [P[i:i + 3] for i in range(0, len(P), 3)]
    get = {hou.attribData.String: geo.primStringAttribValues, hou.attribData.Int: geo.primIntAttribValues, hou.attribData.Float: geo.primFloatAttribValues}
    vals = {a.name(): get[a.dataType()](a.name()) for a in geo.primAttribs() if not a.isArrayType() and a.size() == 1}
    prims = [({k: v[i] for k, v in vals.items()}, [x.point().number() for x in pr.vertices()]) for i, pr in enumerate(geo.prims())]
    found = {(c, a.name(), str(a.dataType()), a.numericDataType() if a.dataType() != hou.attribData.String else None)
             for c, attrs in (("point", geo.pointAttribs()), ("prim", geo.primAttribs()), ("vertex", geo.vertexAttribs()), ("detail", geo.globalAttribs())) for a in attrs}
    groups = [g.name() for g in geo.pointGroups() + geo.primGroups() + geo.edgeGroups() + geo.vertexGroups()]
    return pts, prims, found, groups


def xz(p):
    return (p[0], p[2])


def ring(poly):
    return [tuple(p) for p in poly] + [tuple(poly[0])]


def check(net, pts, prims, found, groups):
    """Returns ({name: measured value}, [failures])."""
    m, bad = {}, []
    eaten = {r["street"] for r in net["report"] if r["kind"] == "infeasible"}
    by = lambda k: [p for p in prims if p[0]["pf_kind"] == k]
    strips, kerbs, juncs, lots = by("strip"), by("kerb"), by("junction"), by("lot")
    # Contract: exactly the six pf_ prim attributes with their storage, P as 64 bit, no _* anywhere. Cannot see: attribute values (the checks below do).
    want = {("prim", k, "attribData.String" if t is str else "attribData.Int", None if t is str else hou.numericData.Int64) for k, t in ATTRS.items()}
    want.add(("point", "P", "attribData.Float", hou.numericData.Float64))
    if found != want or any(g.startswith("_") for g in groups):
        bad.append("attributes %s, groups %s" % (sorted(map(str, found ^ want)), groups))
    # Ids: every street that is not eaten, every junction and every lot, one prim per junction and lot, on the network's own polygon
    # (junction at 0, lot at the kerb height of its street). Cannot see: eaten streets (none in the fixtures), lot ids of a network with lots off.
    if {p[0]["pf_street_id"] for p in strips} != {s["id"] for s in net["streets"]} - eaten:
        bad.append("street ids differ")
    tpl = {s["id"]: templates.resolve(s["template"]) for s in net["streets"]}
    shapes = {("junction", n["id"]): (n["polygon"], 0.0) for n in net["nodes"] if len(n.get("polygon", [])) >= 3}
    shapes.update({("lot", l["id"]): (l["polygon"], templates.kerb_height(tpl[l["street"]])) for l in net.get("lots", [])})
    got = Counter((p[0]["pf_kind"], p[0]["pf_node_id"] or p[0]["pf_lot_id"]) for p in juncs + lots)
    def shape_err(vs, poly, h):  # the prim against the polygon, as a ring in either direction
        if len(vs) != len(poly):
            return float("inf")
        return min(max(max(abs(pts[v][1] - h), dist(xz(pts[v]), tuple(poly[(k + i) % len(poly)]))) for i, v in enumerate(seq))
                   for seq in (vs, vs[::-1]) for k in range(len(poly)))
    m["shape_err"] = max([0.0] + [shape_err(vs, *shapes.get((a["pf_kind"], a["pf_node_id"] or a["pf_lot_id"]), ([], 0))) for a, vs in juncs + lots])
    if got != Counter(list(shapes)) or m["shape_err"] > 1e-9:
        bad.append("junction or lot prims differ from the network: %d prims, %d polygons, shape error %g" % (sum(got.values()), len(shapes), m["shape_err"]))
    # Heights: raised strips at the kerb height, road strips at 0, kerb faces span 0 to the kerb height. Cannot see: a raised type outside RAISED.
    for a, vs in strips + kerbs:
        h, ys = templates.kerb_height(tpl[a["pf_street_id"]]), {round(pts[v][1], 9) for v in vs}
        if ys != ({round(h, 9)} if a["pf_element"] in RAISED else {0.0} if a["pf_kind"] == "strip" else {0.0, round(h, 9)}):
            bad.append("heights %s on %s %s" % (ys, a["pf_element"], a["pf_street_id"]))
            break
    per = {}
    for a, vs in strips + kerbs:
        per.setdefault(a["pf_street_id"], []).append((a, vs))
    m["width_err"] = m["seam_gap"] = m["seam_dist"] = m["inside"] = 0.0
    m["open_kerb_edges"] = m["seams"] = 0
    nodes = network.node_map(net)
    for s in net["streets"]:
        if s["id"] in eaten:
            continue
        mine, t, c = per.get(s["id"], []), tpl[s["id"]], [tuple(p) for p in s["points"]]
        el = t["elements"]
        # Widths: each strip quad, measured between its two edges that run along the centre line, equals its template element.
        # Cannot see: a strip that is too long or short along the street (the seam check sees its ends).
        for a, vs in mine:
            if a["pf_kind"] != "strip":
                continue
            if el[a["pf_element_index"]]["type"] != a["pf_element"] or len(vs) != 4:
                bad.append("strip %s %s is not a quad of its element" % (s["id"], a["pf_element"]))
                break
            q = [xz(pts[v]) for v in vs]
            _, j, _, _ = nearest(c, ((q[0][0] + q[2][0]) / 2, (q[0][1] + q[2][1]) / 2))
            u = (c[j + 1][0] - c[j][0], c[j + 1][1] - c[j][1])
            sin = lambda a, b, v: abs((b[0] - a[0]) * v[1] - (b[1] - a[1]) * v[0]) / dist(a, b) / dist((0, 0), v)
            tw = [sin(q[i], q[i + 1], (q[(i + 3) % 4][0] - q[i + 2][0], q[(i + 3) % 4][1] - q[i + 2][1])) for i in (0, 1)]  # how far each pair is from parallel
            k = (tw[1] < tw[0]) if abs(tw[0] - tw[1]) > 1e-6 else sin(q[1], q[2], u) < sin(q[0], q[1], u)  # the parallel pair runs along; if both are, the one along the centre line
            a0, a1, b0, b1 = q[k], q[k + 1], q[(k + 2) % 4], q[(k + 3) % 4]
            mid = ((a0[0] + a1[0]) / 2, (a0[1] + a1[1]) / 2)
            w = abs((b1[0] - b0[0]) * (mid[1] - b0[1]) - (b1[1] - b0[1]) * (mid[0] - b0[0])) / dist(b0, b1)
            m["width_err"] = max(m["width_err"], abs(w - el[a["pf_element_index"]]["width"]))
        use = Counter(tuple(sorted(e)) for _, vs in mine for e in zip(vs, vs[1:] + vs[:1]))
        # Kerb: no open edge on a line between a road and a raised element. Cannot see: the kerb at junction corners (the network has none).
        left = templates.half_widths(t)[0]
        lines, d = [], left
        for e0, e1 in zip(el, el[1:]):
            d -= e0["width"]
            if (e0["type"] in RAISED) != (e1["type"] in RAISED):
                lines.append(offset(c, d))
        m["open_kerb_edges"] += sum(1 for e, n in use.items() if n == 1 and any(nearest(l, ((pts[e[0]][0] + pts[e[1]][0]) / 2, (pts[e[0]][2] + pts[e[1]][2]) / 2))[0] < TOL for l in lines))
        # Seam: at each junction end the open strip edges on the junction outline fill its mouth edge exactly, and no strip point lies inside the
        # junction. Cannot see: invalid junctions (fallback hull, reported by the network) and dead ends.
        sedges = Counter(tuple(sorted(e)) for a, vs in mine if a["pf_kind"] == "strip" for e in zip(vs, vs[1:] + vs[:1]))
        for end in ("node_a", "node_b"):
            n = nodes[s[end]]
            if len(n.get("polygon", [])) < 3 or n.get("polygon_valid") is False or (end == "node_b" and s["node_a"] == s["node_b"]):
                continue
            J, on = ring(n["polygon"]), Counter()
            for e, k in sedges.items():
                p, q = xz(pts[e[0]]), xz(pts[e[1]])
                dp, dq = nearest(J, p)[0], nearest(J, q)[0]
                if k == 1 and max(dp, dq) < 10 * TOL:
                    m["seam_dist"] = max(m["seam_dist"], dp, dq)
                    on[nearest(J, ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))[1]] += dist(p, q)
            arms = 1 + (s["node_a"] == s["node_b"])
            if len(on) != arms:
                bad.append("street %s at %s: strip ends on %d outline edges, want %d" % (s["id"], n["id"], len(on), arms))
            for j, length in on.items():
                m["seam_gap"] = max(m["seam_gap"], abs(dist(J[j], J[j + 1]) - length))
            m["seams"] += len(on)
            m["inside"] = max([m["inside"]] + [nearest(J, xz(pts[v]))[0] for _, vs in mine for v in vs if inside(J[:-1], xz(pts[v]))])
    for k, lim in (("width_err", TOL), ("seam_gap", TOL), ("seam_dist", TOL), ("inside", TOL), ("open_kerb_edges", 0)):
        if m[k] > lim:
            bad.append("%s %g > %g" % (k, m[k], lim))
    return m, bad


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--hda", default=str(houdini.HDA))
    ap.add_argument("--ceiling", type=float, default=2.0, help="seconds for the last network")
    ap.add_argument("networks", nargs="+")
    a = ap.parse_args(argv)
    hou.hda.installFile(a.hda)
    fails = 0
    for i, f in enumerate(a.networks):
        geos, secs = [], []
        for _ in range(2):  # Determinism: a second node gives the same points, attributes and prims. Cannot see: other machines.
            node = hou.node("/obj").createNode("geo").createNode("pf_citygen_streets")
            node.parm("network").set(f)
            t = time.perf_counter()
            node.cook()
            secs.append(time.perf_counter() - t)
            geos.append(read(node.geometry()))
        first, same = geos[0], geos[0] == geos[1]
        m, bad = check(network.load(f), *first) if i < len(a.networks) - 1 else ({}, [])
        if i == len(a.networks) - 1 and max(secs) > a.ceiling:  # Timing (the first cook compiles the VEX): cannot see a slowdown under the ceiling.
            bad.append("cook %.2f s > %.2f s" % (max(secs), a.ceiling))
        bad += [] if same else ["a second cook differs"]
        print("%s: %d prims, cook %.3f s and %.3f s, %s %s" % (f, len(first[1]), *secs, " ".join("%s=%.3g" % kv for kv in m.items()), "; ".join(bad) or "ok"))
        fails += bool(bad)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
