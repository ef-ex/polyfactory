"""Scene checks of the shipped pf_citygen_streets HDA, in a fresh hython session that saves nothing (test_houdini.py starts it).

hython tests/streets/hython_checks.py [--hda file] [--ceiling s] <network.json> ...
Prints the measured values per network and exits 1 if any check fails. The last network is also the timing case.
Each check says what it cannot see. The checks use their own geometry (distances to the network polygons and lines, Houdini's own prim normals),
not the VEX. The corner bands are compared with geom.band_inner, the Python twin of the VEX (a differential check).
"""
import argparse
import sys
import time
from collections import Counter

import hou

from polyfactory.citygen.streets import houdini, network, templates
from polyfactory.citygen.streets.geom import band_inner, dist, inside, nearest, offset, seg_isect

TOL = 1e-4
RAISED = ("sidewalk", "verge")
FLAT = ("strip", "junction", "lot", "corner", "block_interior")
ATTRS = {"pf_street_id": str, "pf_element": str, "pf_node_id": str, "pf_lot_id": str, "pf_block_id": str, "pf_kind": str, "pf_element_index": int}


def read(geo):
    """(points as (x, y, z) doubles, prims as (attributes, point numbers, Houdini's normal)), and the attribute contract as found."""
    P = geo.pointFloatAttribValues("P")
    pts = [P[i:i + 3] for i in range(0, len(P), 3)]
    get = {hou.attribData.String: geo.primStringAttribValues, hou.attribData.Int: geo.primIntAttribValues, hou.attribData.Float: geo.primFloatAttribValues}
    vals = {a.name(): get[a.dataType()](a.name()) for a in geo.primAttribs() if not a.isArrayType() and a.size() == 1}
    prims = [({k: v[i] for k, v in vals.items()}, [x.point().number() for x in pr.vertices()], tuple(pr.normal())) for i, pr in enumerate(geo.prims())]
    found = {(c, a.name(), str(a.dataType()), a.numericDataType() if a.dataType() != hou.attribData.String else None)
             for c, attrs in (("point", geo.pointAttribs()), ("prim", geo.primAttribs()), ("vertex", geo.vertexAttribs()), ("detail", geo.globalAttribs())) for a in attrs}
    groups = [g.name() for g in geo.pointGroups() + geo.primGroups() + geo.edgeGroups() + geo.vertexGroups()]
    return pts, prims, found, groups


def xz(p):
    return (p[0], p[2])


def ring(poly):
    return [tuple(p) for p in poly] + [tuple(poly[0])]


def cross2(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def flat(vs, pts, n):
    """The polygon in its own plane: drop the axis of the largest normal component."""
    k = max(range(3), key=lambda i: abs(n[i]))
    return [tuple(pts[v][i] for i in range(3) if i != k) for v in vs]


def crosses(q):
    """True if two edges of the polygon cross, or two edges in a row fold back onto each other (a spike)."""
    e = list(zip(q, q[1:] + q[:1]))
    for i, (a, b) in enumerate(e):
        c, d = e[(i + 1) % len(e)]
        if abs(cross2(a, b, d)) < 1e-12 * (1 + dist(a, b) * dist(c, d)) and (b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1]) < -1e-12:
            return True
        for j in range(i + 2, len(e)):
            if (i, j) != (0, len(e) - 1) and (h := seg_isect(a, b, *e[j])) and 1e-9 < h[0] < 1 - 1e-9 and 1e-9 < h[1] < 1 - 1e-9:
                return True
    return False


def triangles(q):
    """Ear clipping of a simple polygon: triangles, counter-clockwise."""
    q = [p for i, p in enumerate(q) if dist(p, q[i - 1]) > 1e-12]
    if sum(cross2((0, 0), a, b) for a, b in zip(q, q[1:] + q[:1])) < 0:
        q = q[::-1]
    out = []
    while len(q) > 3:
        for i in range(len(q)):
            a, b, c = q[i - 1], q[i], q[(i + 1) % len(q)]
            k = cross2(a, b, c)
            if k <= 0 and abs(k) > 1e-12:
                continue
            if k > 0 and any(p not in (a, b, c) and cross2(a, b, p) >= 0 and cross2(b, c, p) >= 0 and cross2(c, a, p) >= 0 for p in q):
                continue
            if k > 0:
                out.append((a, b, c))
            del q[i]
            break
        else:
            return out  # no ear: the polygon crosses itself (crosses() counts it)
    return out + [tuple(q)] if len(q) == 3 and cross2(*q) > 0 else out


def clip_area(t, u):
    """Area of the part of triangle t inside triangle u (both counter-clockwise)."""
    poly = list(t)
    for a, b in zip(u, u[1:] + u[:1]):
        res = []
        for p, q in zip(poly, poly[1:] + poly[:1]):
            sp, sq = cross2(a, b, p), cross2(a, b, q)
            if sp >= 0:
                res.append(p)
            if sp * sq < 0:
                res.append((p[0] + sp / (sp - sq) * (q[0] - p[0]), p[1] + sp / (sp - sq) * (q[1] - p[1])))
        poly = res
        if len(poly) < 3:
            return 0.0
    return abs(sum(cross2((0, 0), p, q) for p, q in zip(poly, poly[1:] + poly[:1]))) / 2


def grid_index(boxes, cell=10.0):
    g = {}
    for i, (x0, z0, x1, z1) in enumerate(boxes):
        for u in range(int(x0 // cell), int(x1 // cell) + 1):
            for v in range(int(z0 // cell), int(z1 // cell) + 1):
                g.setdefault((u, v), []).append(i)
    return g


def faces(pts, prims):
    """Face checks over all prims. Returns counts: down (a strip, junction, lot or corner face whose Houdini normal has y <= 0), kerb (a kerb or end face
    whose front is raised or whose back is not: 5 cm in front of the middle of its top edge there must be no raised face, 5 cm behind it one), crossing
    (a face with two crossing edges or a spike), overlap (two faces at one height that share more than 1e-4 m2).
    Cannot see: faces that touch only along an edge or overlap by less than 1e-4 m2; a kerb face whose top edge is right and whose bottom is not."""
    m = Counter(down=0, kerb=0, crossing=0, overlap=0)
    hor = []
    for a, vs, n in prims:
        q = flat(vs, pts, n)
        if crosses(q):
            m["crossing"] += 1
        if a["pf_kind"] in FLAT:
            m["down"] += n[1] <= 0
            hor.append((round(pts[vs[0]][1], 6), [xz(pts[v]) for v in vs]))  # the level is the bucket of faces that may not overlap, not a measured value
    boxes = [(min(p[0] for p in q), min(p[1] for p in q), max(p[0] for p in q), max(p[1] for p in q)) for _, q in hor]
    g = grid_index(boxes)
    tri = [triangles(q) for _, q in hor]
    pairs = {(i, j) for c in g.values() for i in c for j in c if i < j and hor[i][0] == hor[j][0]}
    for i, j in pairs:
        a, b = boxes[i], boxes[j]
        if a[0] < b[2] - 1e-9 and b[0] < a[2] - 1e-9 and a[1] < b[3] - 1e-9 and b[1] < a[3] - 1e-9:
            m["overlap"] += sum(clip_area(t, u) for t in tri[i] for u in tri[j]) > 1e-4
    up = [k for k, (h, _) in enumerate(hor) if h > 0]
    gu = grid_index([boxes[k] for k in up])
    raised = lambda p: any(inside(hor[up[k]][1], p) for k in gu.get((int(p[0] // 10.0), int(p[1] // 10.0)), ()))
    for a, vs, n in prims:
        if a["pf_kind"] == "kerb":
            top = sorted(vs, key=lambda v: -pts[v][1])[:2]
            c = ((pts[top[0]][0] + pts[top[1]][0]) / 2, (pts[top[0]][2] + pts[top[1]][2]) / 2)
            m["kerb"] += raised((c[0] + 0.05 * n[0], c[1] + 0.05 * n[2])) or not raised((c[0] - 0.05 * n[0], c[1] - 0.05 * n[2]))
    return m


def check(net, pts, prims, found, groups):
    """Returns ({name: measured value}, [failures])."""
    from polyfactory.citygen.streets.geom import strip_line
    m, bad = {}, []
    eaten = {r["street"] for r in net["report"] if r["kind"] == "infeasible"} | {s["id"] for s in net["streets"] if strip_line(s) is None}
    by = lambda k: [p for p in prims if p[0]["pf_kind"] == k]
    strips, kerbs, juncs, lots, corners = by("strip"), by("kerb"), by("junction"), by("lot") + by("block_interior"), by("corner")
    # Contract: exactly the seven pf_ prim attributes with their storage, P as 64 bit, no _* anywhere. Cannot see: attribute values (the checks below do).
    want = {("prim", k, "attribData.String" if t is str else "attribData.Int", None if t is str else hou.numericData.Int64) for k, t in ATTRS.items()}
    want.add(("point", "P", "attribData.Float", hou.numericData.Float64))
    if found != want or any(g.startswith("_") for g in groups):
        bad.append("attributes %s, groups %s" % (sorted(map(str, found ^ want)), groups))
    # Ids: every street that is not eaten, every junction, lot and block interior, one prim each, on the network's own polygon (junction at 0,
    # lot and interior at the kerb height of its street, with the block id); every sidewalk corner of the network, on the band of its chain and width.
    # Cannot see: eaten streets (none in the fixtures), lot ids of a network with lots off.
    if {p[0]["pf_street_id"] for p in strips} != {s["id"] for s in net["streets"]} - eaten:
        bad.append("street ids differ")
    tpl = {s["id"]: templates.resolve(s["template"]) for s in net["streets"]}
    shapes = {("junction", n["id"], 0): (n["polygon"], 0.0) for n in net["nodes"] if len(n.get("polygon", [])) >= 3}
    shapes.update({("lot", "%s|%s" % (l["id"], l.get("block", "")), 0): (l["polygon"], templates.kerb_height(tpl[l["street"]])) for l in net.get("lots", [])})
    nth = Counter()
    for r in net.get("interiors", []):  # the interiors of a block come in the order of their records
        shapes[("block_interior", r["block"], nth[r["block"]])] = (r["polygon"], templates.kerb_height(tpl[r["block"].rsplit(":", 1)[0]]))
        nth[r["block"]] += 1
    for n in net["nodes"]:
        for k, c in enumerate(n.get("corners", [])):
            band = [tuple(p) for p in c["chain"]] + band_inner([tuple(p) for p in c["chain"]], c["width"], tuple(map(tuple, c["ends"])))[::-1]
            shapes[("corner", n["id"], k)] = ([p for i, p in enumerate(band) if dist(p, band[i - 1]) > 1e-9], c["kerb"])
    seen = Counter()
    def shape_err(vs, poly, h):  # the prim against the polygon, as a ring in either direction
        if len(vs) != len(poly):
            return float("inf")
        return min(max(max(abs(pts[v][1] - h), dist(xz(pts[v]), tuple(poly[(k + i) % len(poly)]))) for i, v in enumerate(seq))
                   for seq in (vs, vs[::-1]) for k in range(len(poly)))
    m["shape_err"] = 0.0
    ident = lambda a: a["pf_node_id"] or ("%s|%s" % (a["pf_lot_id"], a["pf_block_id"]) if a["pf_kind"] == "lot" else a["pf_block_id"])
    for a, vs, _ in juncs + lots + corners:
        key = (a["pf_kind"], ident(a))
        if a["pf_kind"] in ("corner", "block_interior"):  # the corner prims of a node come in the order of its records
            key += (seen[key],)
            seen[key[:2]] += 1
        else:
            key += (0,)
        m["shape_err"] = max(m["shape_err"], shape_err(vs, *shapes.get(key, ([], 0))))
    got = Counter((a["pf_kind"], ident(a)) for a, _, _ in juncs + lots + corners)
    if got != Counter(k[:2] for k in shapes) or m["shape_err"] > 1e-9:
        bad.append("junction, lot or corner prims differ from the network: %d prims, %d shapes, shape error %g" % (sum(got.values()), len(shapes), m["shape_err"]))
    # Heights: raised strips at the kerb height, road strips at 0, kerb faces span 0 to the kerb height. Cannot see: a raised type outside RAISED.
    for a, vs, _ in strips + kerbs:
        if not a["pf_street_id"]:
            continue  # the kerb of a corner band (the shape check sees its band)
        h, ys = templates.kerb_height(tpl[a["pf_street_id"]]), {round(pts[v][1], 9) for v in vs}
        if ys != ({round(h, 9)} if a["pf_element"] in RAISED else {0.0} if a["pf_kind"] == "strip" else {0.0, round(h, 9)}):
            bad.append("heights %s on %s %s" % (ys, a["pf_element"], a["pf_street_id"]))
            break
    per = {}
    for a, vs, _ in strips + kerbs:
        per.setdefault(a["pf_street_id"], []).append((a, vs))
    m["width_err"] = m["seam_gap"] = m["seam_dist"] = m["inside"] = m["shared_gap"] = 0.0
    m["open_kerb_edges"] = m["seams"] = m["folded"] = 0
    nodes = network.node_map(net)
    deg = Counter(s[k] for s in net["streets"] for k in ("node_a", "node_b"))
    for s in net["streets"]:
        if s["id"] in eaten:
            continue
        mine, t, c = per.get(s["id"], []), tpl[s["id"]], [tuple(p) for p in s["points"]]
        el = t["elements"]
        # Widths: each strip quad, measured between its two edges that run along the centre line, equals its template element. A strip whose edge
        # folded away (a triangle, on the inner side of a sharp bend) is counted as folded. Cannot see: a strip that is too long or short along the street.
        for a, vs in mine:
            if a["pf_kind"] != "strip":
                continue
            if el[a["pf_element_index"]]["type"] != a["pf_element"] or len(vs) not in (3, 4):
                bad.append("strip %s %s is not a quad or triangle of its element" % (s["id"], a["pf_element"]))
                break
            if len(vs) == 3:
                m["folded"] += 1
                continue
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
        # Kerb: no open edge along a line between a road and a raised element (edges at one height). Cannot see: the kerb of the corner bands (the face checks see its direction).
        line, ends = strip_line(s)
        left = templates.half_widths(t)[0]
        lines, d = [], left
        for e0, e1 in zip(el, el[1:]):
            d -= e0["width"]
            if (e0["type"] in RAISED) != (e1["type"] in RAISED):
                lines.append(offset(line, d, ends))
        m["open_kerb_edges"] += sum(1 for e, n in use.items() if n == 1 and pts[e[0]][1] == pts[e[1]][1]
                                    and any(nearest(l, ((pts[e[0]][0] + pts[e[1]][0]) / 2, (pts[e[0]][2] + pts[e[1]][2]) / 2))[0] < TOL for l in lines))
        # Seam: at each junction end the open strip edges on the junction outline fill its mouth edge exactly, and no strip point lies inside the
        # junction. At a node of two streets without a junction, the open strip edges of both lie on the shared end line and the narrower end lies
        # inside the wider one without a hole. Cannot see: invalid junctions (fallback hull, reported by the network) and dead ends.
        sedges = Counter(tuple(sorted(e)) for a, vs in mine if a["pf_kind"] == "strip" for e in zip(vs, vs[1:] + vs[:1]))
        for end in ("node_a", "node_b"):
            n = nodes[s[end]]
            if end == "node_b" and s["node_a"] == s["node_b"]:
                continue
            if len(n.get("polygon", [])) < 3 and deg[n["id"]] == 2:
                o, mv = (n["x"], n["z"]), s["mouth_a" if end == "node_a" else "mouth_b"]
                on = [e for e, k in sedges.items() if k == 1 and all(abs((pts[v][0] - o[0]) * mv[1] - (pts[v][2] - o[1]) * mv[0]) < TOL for v in e)]
                proj = sorted((pts[v][0] - o[0]) * mv[0] + (pts[v][2] - o[1]) * mv[1] for e in on for v in e)
                n.setdefault("_ends", []).append((proj[0], proj[-1], sum(dist(xz(pts[e[0]]), xz(pts[e[1]])) for e in on)) if proj else None)
                continue
            if len(n.get("polygon", [])) < 3 or n.get("polygon_valid") is False:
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
    for n in net["nodes"]:
        e = n.pop("_ends", [])
        if len(e) == 2:
            if None in e:
                bad.append("node %s: a strip end is not on the shared end line" % n["id"])
                continue
            (a0, a1, la), (b0, b1, lb) = sorted(e, key=lambda x: x[1] - x[0])  # the narrower end first
            m["shared_gap"] = max(m["shared_gap"], abs(a1 - a0 - la), abs(b1 - b0 - lb), b0 - a0, a1 - b1)
            m["seams"] += 1
    # The face checks skip the faces of what the network reports as broken: eaten streets and their junctions, invalid junctions, surfaces laid
    # over each other. Cannot see: a fault inside those faces (the network report owns them).
    rep = eaten | {k for s in net["streets"] if s["id"] in eaten for k in (s["node_a"], s["node_b"])}
    rep |= {x.get("node") for x in net["report"] if x["kind"] == "junction_invalid"}
    rep |= {o for x in net["report"] if x["kind"] == "overlap" for o in x["owners"]}
    m.update(faces(pts, [p for p in prims if (p[0]["pf_street_id"] or p[0]["pf_node_id"]) not in rep]))
    for k, lim in (("width_err", TOL), ("seam_gap", TOL), ("seam_dist", TOL), ("inside", TOL), ("shared_gap", TOL), ("open_kerb_edges", 0),
                   ("down", 0), ("kerb", 0), ("crossing", 0), ("overlap", 0)):
        if m[k] > lim:
            bad.append("%s %g > %g" % (k, m[k], lim))
    return m, bad


def review(node, net):
    """The review picture's geometry (houdini.review): one open line in the lot edge colour per lot that ends where it starts, on the lot's
    own points as a ring (x and z within TOL), and each block interior in the interior colour. Cannot see: how the picture looks (line width,
    light); a lot matched to the wrong line when two lots share a centre (the ring match then fails, so it reads as a fault)."""
    from polyfactory.citygen.streets.render import INTERIOR, LOT_EDGE
    geo, bad = houdini.review(node).geometry(), []
    col = lambda pr, c: max(abs(x - y / 255.0) for x, y in zip(pr.attribValue("Cd"), c)) < 1e-3
    full = [[xz(v.point().position()) for v in pr.vertices()] for pr in geo.prims()
            if pr.type() == hou.primType.Polygon and not pr.isClosed() and col(pr, LOT_EDGE)]
    lines = [r[:-1] for r in full if dist(r[0], r[-1]) < TOL]  # an outline that does not close is not counted
    lots = [[tuple(q) for q in l["polygon"]] for l in net.get("lots", [])]
    mid = lambda r: (sum(q[0] for q in r) / len(r), sum(q[1] for q in r) / len(r))
    hit = {min(range(len(lots)), key=lambda k: dist(mid(lots[k]), mid(r))): r for r in lines} if lots else {}

    def gap(r, P):  # the ring r against the polygon P, from any start and in either direction
        if len(r) != len(P):
            return 1e9
        k0 = min(range(len(P)), key=lambda k: dist(P[k], r[0]))
        return min(max(dist(r[i], P[(k0 + d * i) % len(P)]) for i in range(len(r))) for d in (1, -1))
    off = max((gap(r, lots[k]) for k, r in hit.items()), default=0.0)
    if len(lines) != len(lots) or len(hit) != len(lots) or off > TOL:
        bad.append("review: %d lot outlines, %d lots, %d matched, worst point %g m" % (len(lines), len(lots), len(hit), off))
    inner = [pr for pr in geo.prims() if pr.attribValue("pf_kind") == "block_interior"]
    if len(inner) != len(net.get("interiors", [])) or not all(col(pr, INTERIOR) for pr in inner):
        bad.append("review: interiors not in the interior colour")
    return bad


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
        bad += review(node, network.load(f)) if i < len(a.networks) - 1 else []
        print("%s: %d prims, cook %.3f s and %.3f s, %s %s" % (f, len(first[1]), *secs, " ".join("%s=%.3g" % kv for kv in m.items()), "; ".join(bad) or "ok"))
        fails += bool(bad)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
