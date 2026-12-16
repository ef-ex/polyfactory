"""The construction level (plan 0.3, BV6): masonry, floors and the roof frame of a building, made only on request (build --construct, edit op construct).

The level is a description, not geometry: the asset (pf_citygen_buildings, level construction) lays the bricks and builds the roof frame in VEX.
Elements (level "construction"), each under the id of its wall, slab, opening or roof:
  masonry  <wall>/mw         the courses of one wall: its frame (line, in), rows per course parity, holes, lintel soldier courses; the asset lays the units.
                             Unit ids: <wall>/mw/c<course>/r<row>/<k>[.<part>] (a unit cut by a hole has parts), soldiers <wall>/mw/l<i>/<row>/<k>.
  masonry  <roof>/g<k>       a gable wall (Giebelmauer) on outline edge k of a gable roof, its top under the two roof planes (key slope).
  member   <slab>/j<k>       a joist (or a steel beam) of the floor at the bottom of the storey: a box from a to b (end face centres), section [width, height].
  member   <slab>/c<k>       a joist or Dippelbaum of the ceiling over the top storey (the slab is the top storey's floor).
  member   <opening>/lintel  a timber lintel (earth walls).
  vault    <slab>/k<k>       a brick vault between two steel beams (Platzldecke).
  covering <slab>/boards     the floor boards on the joists: one strip per joist over its clear span (strips: ax, az, bx, bz, width), as wide as the
                             joist pitch, only the joist's width where a wall runs beside it.
  frame    <roof>/frame      the roof frame rule (type, sections, spacings); the asset lays rafters, purlins, posts, ties or collars on the shell's roof faces.
Every element carries material and density (kg/m3) from the system's `construction` block; members, vaults and masonry carry mass (kg, the masonry its estimate).
Connections (mortar between units, joints between timber and what it rests on) are made by the asset from the system's `connections`, so that a solver adapter
can read them; the description does not name a solver.
"""
import math
from fnmatch import fnmatchcase

from . import data
from .geom import chords, dist, inside, sarea

AIR = 0.02  # m: the air round a joist end in its pocket (Tramkasten, Haiden: the pockets must be ventilated)
BRIDGE = 2.5  # m: a joist line that runs this far inside walls lies along a wall: no joist there (as geom.clear_span)
MEM_BYTES = 1100  # bytes per piece in Houdini, its packed prim (635) and its share of the connections (451), measured on 236 326 pieces in BV6 (REPORT.md)


def spec_of(b):
    style = data.styled(b["style"], b.get("override"))
    return data.load("system", style["constructionSystem"]).get("construction")


def selected(b, patterns, shapes=(), lot=None):
    """True if a pattern names the building id or the building's lot overlaps one of the shapes."""
    from .geom import overlap
    return any(fnmatchcase(b["id"], p) for p in patterns) or bool(lot and any(overlap(lot["polygon"], s) for s in shapes))


def frame(w):
    """(a, u, in, L): the start of the wall's face line, its unit direction, the unit direction into the wall, its length. The face line is the
    outer line of an outer wall; a spine's line runs in its middle, so its frame starts on the face at the left of the line."""
    (ax, az), (bx, bz) = w["line"]
    L = dist((ax, az), (bx, bz))
    u = ((bx - ax) / L, (bz - az) / L)
    n = (-u[1], u[0])
    ws = [(p[0] - ax) * n[0] + (p[1] - az) * n[1] for p in w["polygon"]]
    if max(ws) <= 1e-6:
        return (ax, az), u, (-n[0], -n[1]), L
    lo = min(0.0, min(ws))
    return (ax + n[0] * lo, az + n[1] * lo), u, n, L


def local(fr, p):
    a, u, n, _ = fr
    d = (p[0] - a[0], p[1] - a[1])
    return d[0] * u[0] + d[1] * u[1], d[0] * n[0] + d[1] * n[1]


def world(fr, u, w):
    a, ud, n, _ = fr
    return (a[0] + ud[0] * u + n[0] * w, a[1] + ud[1] * u + n[1] * w)


def row_kinds(m, t):
    """The rows across the wall per course parity: [(w0, w1, unit length, pitch, first length)], even then odd courses, and the masonry depth."""
    L, W, _ = m["unitM"]
    hj = m["headJointM"]
    if m["bond"] == "lift":  # rammed earth: one lift across the wall, half a lift offset every other course
        return [(0.0, t, L, L, L)], [(0.0, t, L, L, L / 2)], t
    k = max(1, int(math.floor((t + hj) / (W + hj) + 0.5)))  # heads across the wall (0.45 m: 3, 1 1/2 Steine)
    s_course = ["S"] + ["H"] * ((k - 1) // 2) + (["S"] if (k - 1) % 2 else [])  # Blockverband: Laeuferschar outside a Laeufer, then Binder
    h_course = ["H"] * (k // 2) + (["S"] if k % 2 else [])  # Binderschar: Binder outside
    unit = {"S": (W, L, L + hj, (L + hj) * 0.75 - hj), "H": (L, W, W + hj, W)}  # (depth, length, pitch, first): a Laeufer row starts with a 3/4 brick

    def rows(kinds):
        out, w = [], 0.0
        for x in kinds:
            d, ln, p, f = unit[x]
            out.append((w, w + d, ln, p, f))
            w += d + hj
        return out
    return rows(s_course), rows(h_course), k * (W + hj) - hj


def ends(w, walls, depth):
    """Per end (a, b) of a wall: the neighbour wall that meets it square at its outer corner and that neighbour's masonry depth + joint, or None."""
    fr = frame(w)
    out = []
    for i, p in enumerate(w["line"]):
        hit = None
        for o in walls:
            if o is w or abs(o["z0"] - w["z0"]) > 1e-6 or abs(o["height"] - w["height"]) > 1e-6:
                continue
            q = o["line"][1 - i]  # the wall before ends at a, the wall after starts at b
            fo = frame(o)
            if dist(p, q) < 1e-6 and abs(fr[1][0] * fo[1][0] + fr[1][1] * fo[1][1]) < 0.05:
                hit = depth(o)
        out.append(hit)
    return out


def chord(poly, fr, w0, w1):
    """[u0, u1] of the wall polygon along the rows between w0 and w1 (the part inside at both edges of the row)."""
    a, u, n, _ = fr
    lo, hi = -1e18, 1e18
    for w in (w0 + 1e-6, w1 - 1e-6):
        o = world(fr, 0.0, w)
        s = -u[1] * o[0] + u[0] * o[1]  # chords() takes the line {p : p . left(u) = s}
        cs = chords(poly, u, s)
        if not cs:
            return None
        base = o[0] * u[0] + o[1] * u[1]
        c0, c1 = max(cs, key=lambda c: c[1] - c[0])
        lo, hi = max(lo, c0 - base), min(hi, c1 - base)
    return (lo, hi) if hi > lo else None


def masonry(eid, parent, w, walls, m, mats, hj_depth, slope=None):
    """The masonry element of a wall (or of a gable wall when slope is tan(pitch)). hj_depth(o): the depth of the neighbour's masonry plus a joint."""
    fr = frame(w)
    even, odd, depth = row_kinds(m, w["thickness"])
    nb = ends(w, walls, hj_depth) if slope is None else [None, None]
    rows = []
    for par, kinds in ((0, even), (1, odd)):
        for r, (w0, w1, ln, pitch, first) in enumerate(kinds):
            c = chord(w["polygon"], fr, w0, w1) if slope is None else (0.0, fr[3])
            if c is None:
                continue
            u0, u1 = c
            if nb[0] is not None:  # a square corner at a: this wall owns it in odd courses, the wall before in even ones
                u0 = 0.0 if par == 1 else nb[0]
            if nb[1] is not None:  # at b: this wall owns it in even courses
                u1 = fr[3] if par == 0 else fr[3] - nb[1]
            rows.append([par, r, w0, w1, u0, u1, ln, pitch, first])
    course = m["unitM"][2] + m["bedJointM"]
    mat = m["material"]
    e = {"id": eid, "kind": "masonry", "parent": parent, "level": "construction", "material": mat, "density": mats[mat]["densityKgM3"], "bond": m["bond"],
         "line": [list(fr[0]), [fr[0][0] + fr[1][0] * fr[3], fr[0][1] + fr[1][1] * fr[3]]], "in": list(fr[2]), "z0": w["z0"], "height": w["height"], "course": course, "unit": list(m["unitM"]), "depth": depth,
         "rows": rows, "holes": [], "soldiers": []}
    if slope is not None:
        e["slope"] = slope
    return e


def finish_masonry(e):
    """The estimate of a masonry element: units, unit volume and mass from its outline area, its holes and the share of the units in a course cell."""
    L, W, H = e["unit"]
    hj = e["course"] - H if e["bond"] != "lift" else 0.0
    cell = (L + hj) * (W + hj if W else 1.0) * (H + hj)
    share = L * (W or 1.0) * H / cell if e["bond"] != "lift" else 1.0
    length = dist(*e["line"])
    face = length * e["height"] / (2.0 if "slope" in e else 1.0)
    face -= sum((h[1] - h[0]) * (h[3] - h[2]) * min(1.0, (min(h[5], e["depth"]) - max(h[4], 0.0)) / e["depth"]) for h in e["holes"])
    vol = max(0.0, face * e["depth"] * share)
    e["estimate"] = {"units": int(vol / (L * (W or e["depth"]) * H)) + 1, "volume": vol, "mass": vol * e["density"]}
    return e


def member(eid, parent, role, mat, mats, a, b, sec, up=(0.0, 1.0, 0.0), mass_area=None):
    """A box member from end face centre a to b (3D, y up), section [width, height] with the height along `up`. mass_area: the real section area
    (a steel I profile drawn as its bounding box): the density is then the effective one, so that mass = box volume * density holds."""
    length = math.dist(a, b)
    rho = mats[mat]["densityKgM3"] * (mass_area / (sec[0] * sec[1]) if mass_area else 1.0)
    return {"id": eid, "kind": "member", "parent": parent, "level": "construction", "role": role, "material": mat, "density": rho,
            "a": list(a), "b": list(b), "section": list(sec), "up": list(up), "mass": sec[0] * sec[1] * length * rho}


def merged(cs):
    out = []
    for c0, c1 in sorted(cs):
        if out and c0 <= out[-1][1] + 1e-9:
            out[-1][1] = max(out[-1][1], c1)
        else:
            out.append([c0, c1])
    return out


def lines(slab, d, below, spec, sec, pitch):
    """The joist lines of a slab: [(k, s, x0, x1)] with the joist from x0 to x1 along d on the line {p . left(d) = s}; each end rests `bearing`
    deep in a wall of `below` (a wall polygon holds the end face's corners)."""
    n = (-d[1], d[0])
    ss = [p[0] * n[0] + p[1] * n[1] for p in slab["polygon"]]
    lo, hi = min(ss), max(ss)
    count = int((hi - lo - sec[0]) / pitch) + 1
    start = lo + (hi - lo - (count - 1) * pitch) / 2
    polys = [w["polygon"] for w in below]
    out = []
    along = lambda s: any(c1 - c0 > BRIDGE for c0, c1 in merged([c for q in polys for c in chords(q, d, s)]))  # the line runs along a wall
    for k in range(count):
        s = start + k * pitch
        sol = merged([c for q in polys for c in chords(q, d, s)])
        if along(s - sec[0] / 2 + 1e-4) or along(s) or along(s + sec[0] / 2 - 1e-4):
            continue  # the joist would lie in a wall along it
        width = pitch if not (along(s - pitch / 2) or along(s + pitch / 2)) else sec[0]  # its strip of floor boards: no board in a wall
        for a, b in chords(slab["polygon"], d, s):
            inner = [c for c in sol if c[1] > a - 1e-9 and c[0] < b + 1e-9]
            for i, ((l0, l1), (r0, r1)) in enumerate(zip(inner, inner[1:]), 1):  # a span from one wall to the next
                bl, br = min(spec["bearingM"], l1 - l0), min(spec["bearingM"], r1 - r0)
                x0, x1 = l1 - bl, r0 + br
                ok = True
                for x, sg in ((x0, 1.0), (x1, -1.0)):  # the end rests in one wall of below: its corners there and 0.12 m in (the least bearing)
                    pts = [(d[0] * (x + sg * t) + n[0] * (s + e), d[1] * (x + sg * t) + n[1] * (s + e)) for t in (2e-4, 0.12) for e in (-sec[0] / 2 + 2e-4, sec[0] / 2 - 2e-4)]
                    ok &= any(all(inside(q, p) for p in pts) for q in polys)
                if ok and x1 - x0 > 2 * spec["bearingM"]:
                    out.append(("%d.%d" % (k, i), s, x0, x1, width, l1, r0))
    return out


def pockets(j, here, sec, z0, z1):
    """Holes [wall id, hole] for the end of joist j (3D a, b) in the walls `here`: the wall's masonry leaves out the end and the air round it."""
    out = []
    a, b = (j["a"][0], j["a"][2]), (j["b"][0], j["b"][2])
    L = dist(a, b)
    d = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
    n = (-d[1], d[0])
    for end, sgn in ((a, 1.0), (b, -1.0)):
        for w in here:
            reach = 1.2  # m: the end and the part of the joist in the wall
            pts = [(end[0] + d[0] * sgn * t + n[0] * e, end[1] + d[1] * sgn * t + n[1] * e) for t in (0.0, reach) for e in (-sec / 2, sec / 2)]
            if not any(inside(w["polygon"], p) for p in pts[:2]):
                continue
            fr = frame(w)
            loc = [local(fr, p) for p in pts]
            we, wb = min(p[1] for p in loc[:2]), min(p[1] for p in loc[2:])
            ws = [we - AIR, 1e9] if wb > we else [-1.0, max(p[1] for p in loc[:2]) + AIR]  # the joist comes in from the back face or from the front face
            out.append((w["id"], [min(p[0] for p in loc) - AIR, max(p[0] for p in loc) + AIR, z0, z1 + AIR] + ws))
    return out


def floors(b, spec, mats, walls, holes, m):
    """Joists (or steel beams and vaults), ceiling joists over the top storeys and floor boards. holes: {wall id: [hole]} gets the joist pockets."""
    by = {e["id"]: e for e in b["elements"]}
    fl, out, rep = spec["floor"], [], []
    for sl in (e for e in b["elements"] if e["kind"] == "slab"):
        st = by[sl["parent"]]
        vol = by[st["parent"]]
        here = [w for w in walls if abs(w["z0"] - sl["z0"]) < 1e-6]
        below = [w for w in walls if abs(w["z0"] + w["height"] - sl["z0"]) < 1e-6]
        d = tuple(sl["span_dir"])
        jobs = []
        vault = fl.get("vault") and st["number"] in fl["vault"]["storeys"]
        if st["number"] > 1:
            js = fl["vault"]["beam"] if vault else fl["joist"]
            pitch = fl["vault"]["spacingM"] if vault else js.get("pitchM") or js["clearM"] + js["sectionM"][0]
            jobs.append(("j", "beam" if vault else "joist", js, below, here, sl["z0"], pitch))
        if st["number"] == vol["storeys"]:
            top = st["z0"] + st["height"]
            cs = fl["ceiling"]
            own = [w for w in walls if abs(w["z0"] - st["z0"]) < 1e-6]
            # The ceiling joists stay under the foot purlin of a roof on these walls. Brick: they lie on a bed joint over a whole course (their bottom
            # on a course line); a rammed lift is cut to their bottom.
            depth_of = lambda o: row_kinds(m, o["thickness"])[2] + m["headJointM"]
            cap = min([purlin_bottom(r, spec, walls, depth_of) for r in b["elements"] if r["kind"] == "roof" and abs(r["z0"] - top) < 1e-6], default=top)
            zb = min(top, cap) - cs["sectionM"][1]
            if m["bond"] != "lift":
                crs = m["unitM"][2] + m["bedJointM"]
                zb = st["z0"] + math.floor((zb - st["z0"]) / crs + 1e-9) * crs
            jobs.append(("c", "ceiling", cs, own, own, zb, cs.get("pitchM") or cs["clearM"] + cs["sectionM"][0]))
        for tag, role, js, sup, pk, z0, pitch in jobs:
            sec = js["sectionM"]
            mat = js["material"]
            ls = lines(sl, d, sup, {"bearingM": fl["joist"]["bearingM"] if tag == "j" else js["bearingM"]}, sec, pitch)
            if not ls:
                rep.append({"kind": "construction_no_joists", "slab": sl["id"], "which": role})
            n = (-d[1], d[0])
            ms = []
            strips = []
            for k, s, x0, x1, width, c0, c1 in ls:  # k: line.span, both counted from the slab's own outline, so the id stays while the slab stays
                p = lambda x: (d[0] * x + n[0] * s, z0 + sec[1] / 2, d[1] * x + n[1] * s)
                j = member("%s/%s%s" % (sl["id"], tag, k), sl["id"], role, mat, mats, p(x0), p(x1), sec, mass_area=js.get("areaM2"))
                ms.append((k, s, x0, x1, j))
                strips.append([d[0] * c0 + n[0] * s, d[1] * c0 + n[1] * s, d[0] * c1 + n[0] * s, d[1] * c1 + n[1] * s, width])
                out.append(j)
                for wid, h in pockets(j, pk, sec[0], z0, z0 + sec[1]):
                    holes.setdefault(wid, []).append(h)
            if tag == "j" and vault:  # a brick vault in every bay: between two beams, and from the wall to the first and the last beam
                v = fl["vault"]
                rise, t = v["riseM"], v["shellM"]
                walls_here = [w["polygon"] for w in here]
                groups = {}
                for k, s, x0, x1, width, c0, c1 in ls:
                    groups.setdefault(k.split(".")[1], []).append((int(k.split(".")[0]), s, c0, c1))
                for span, g in sorted(groups.items()):
                    g.sort()
                    xm = (max(c0 for _, _, c0, _ in g) + min(c1 for _, _, _, c1 in g)) / 2
                    sm = g[0][1]

                    solid = merged([c for q in walls_here for c in chords(q, n, -xm)])
                    f0 = max([c1 for c0, c1 in solid if c1 <= sm + 1e-9] or [None]) if solid else None
                    f1 = min([c0 for c0, c1 in solid if c0 >= g[-1][1] - 1e-9] or [None]) if solid else None
                    edges_s = ([(g[0][0], f0, g[0][1] - sec[0] / 2)] if f0 is not None else []) +                               [(k2, s + sec[0] / 2, s2 - sec[0] / 2) for (k, s, _, _), (k2, s2, _, _) in zip(g, g[1:]) if k2 == k + 1] +                               ([(g[-1][0] + 1, g[-1][1] + sec[0] / 2, f1)] if f1 is not None else [])
                    a0, a1 = max(c0 for _, _, c0, _ in g), min(c1 for _, _, _, c1 in g)  # the clear room shared by the beams of this span
                    for bay, lo_s, hi_s in edges_s:
                        width = hi_s - lo_s
                        if width < 0.2 or a1 - a0 < 0.5:
                            continue
                        mid = (lo_s + hi_s) / 2
                        area = arc_area(width, min(rise, width / 2), t)
                        out.append({"id": "%s/k%d.%s" % (sl["id"], bay, span), "kind": "vault", "parent": sl["id"], "level": "construction", "material": v["material"],
                                    "density": mats[v["material"]]["densityKgM3"], "a": [d[0] * a0 + n[0] * mid, z0, d[1] * a0 + n[1] * mid],
                                    "b": [d[0] * a1 + n[0] * mid, z0, d[1] * a1 + n[1] * mid], "width": width, "rise": min(rise, width / 2), "shell": t,
                                    "mass": area * (a1 - a0) * mats[v["material"]]["densityKgM3"]})
            if tag == "j" and ls:
                out.append({"id": sl["id"] + "/boards", "kind": "covering", "parent": sl["id"], "level": "construction", "material": "timber",
                            "density": mats["timber"]["densityKgM3"], "z0": z0 + sec[1], "thickness": fl["boardsM"], "strips": strips,
                            "mass": sum(dist(q[:2], q[2:4]) * q[4] for q in strips) * fl["boardsM"] * mats["timber"]["densityKgM3"]})
    return out, rep


def arc_area(width, rise, t):
    """The cross-section area of a vault: a circular segment band of span `width`, rise `rise` (inner arc) and thickness t."""
    r = (width ** 2 / 4 + rise ** 2) / (2 * rise)
    th = 2 * math.asin(width / 2 / r)
    return th / 2 * ((r + t) ** 2 - r ** 2)


def gables(b, walls, m, mats, depth_of):
    """A masonry gable (Giebelmauer) on each outline edge of a gable roof that runs across the ridge, on the wall under it."""
    out = []
    for r in (e for e in b["elements"] if e["kind"] == "roof" and e["family"] == "gable"):
        o = r["polygon"]
        tp = math.tan(math.radians(r["pitchDeg"]))
        for k, (p, q) in enumerate(zip(o, o[1:] + o[:1])):
            L = dist(p, q)
            u = ((q[0] - p[0]) / L, (q[1] - p[1]) / L)
            if abs(u[0] * r["ridge_dir"][0] + u[1] * r["ridge_dir"][1]) > 0.05:
                continue  # an eave edge
            under = [w for w in walls if abs(w["z0"] + w["height"] - r["z0"]) < 1e-6 and dist(w["line"][0], p) < 1e-6 and dist(w["line"][1], q) < 1e-6]
            if not under:
                continue
            w = under[0]
            g = {"id": "%s/g%d" % (r["id"], k), "line": [p, q], "polygon": w["polygon"], "thickness": w["thickness"], "z0": r["z0"], "height": L / 2 * tp}
            out.append(masonry(g["id"], r["id"], g, [], m, mats, depth_of, slope=tp))
    return out


def on_edge(line, p, q):
    """True if the wall line lies on the outline edge p q (both ends on its line, parallel, inside its span)."""
    L = dist(p, q)
    u = ((q[0] - p[0]) / L, (q[1] - p[1]) / L)
    off = lambda x: abs((x[0] - p[0]) * u[1] - (x[1] - p[1]) * u[0])
    t = lambda x: (x[0] - p[0]) * u[0] + (x[1] - p[1]) * u[1]
    return all(off(x) < 1e-6 and -1e-6 <= t(x) <= L + 1e-6 for x in line)


def foot(r, spec, walls, depth_of):
    """(eave edges, footM, tan pitch, the rafter depth measured upright, the walls under the roof): the eave edges are the outline edges with an
    overhang (not a gable end, not abutting); the foot purlin lies footM from the eave line, centred over the inner part of the thinnest eave wall."""
    f = spec["roof"]
    o = r["polygon"]
    tp = math.tan(math.radians(r["pitchDeg"]))
    rhc = f["rafterM"][1] / math.cos(math.radians(r["pitchDeg"]))
    tops = [w for w in walls if abs(w["z0"] + w["height"] - r["z0"]) < 1e-6]
    eaves, depth = [], []
    for k, (p, q) in enumerate(zip(o, o[1:] + o[:1])):
        par = abs(((q[0] - p[0]) * r["ridge_dir"][0] + (q[1] - p[1]) * r["ridge_dir"][1]) / dist(p, q)) > 0.95
        if (r["family"] != "gable" or par) and k not in r.get("abut", []):
            eaves.append((p, q))
            depth += [depth_of(w) - spec["masonry"]["headJointM"] for w in tops if on_edge(w["line"], p, q)]
    footM = (min(depth) if depth else 0.3) - f["purlinM"][0] / 2  # ponytail: one foot purlin line for all eaves of a roof (the thinnest eave wall), enough while a roof's eave walls have one thickness
    return eaves, footM, tp, rhc, tops


def purlin_bottom(r, spec, walls, depth_of):
    """The height of the foot purlin's underside: the ceiling joists under the roof stay below it."""
    _, footM, tp, rhc, _ = foot(r, spec, walls, depth_of)
    return r["z0"] + tp * (footM - spec["roof"]["purlinM"][0] / 2) - rhc - spec["roof"]["purlinM"][1]


def roof_frame(r, spec, mats, walls, mw, depth_of, gable_walls):
    """The frame element of a roof and, on every wall whose top carries the roof, its `eaves`: per eave edge of the roof the numbers that keep the bricks
    under the rafters and the foot purlin (ax, az, bx, bz, roof z0, tan pitch, the rafter depth measured upright, d1 and d2: the foot purlin band
    from the eave line, the purlin height). A brick near an eave line stays under the rafters' underside plane, and under the foot purlin's bottom
    in its band. gables: the ridge coordinates (along ridge_dir) of the inner faces of the masonry gables; the rafters and purlins stay between them."""
    f = spec["roof"]
    o = r["polygon"]
    eaves, footM, tp, rhc, tops = foot(r, spec, walls, depth_of)
    gable_t = []
    rd = r["ridge_dir"]
    for k, (p, q) in enumerate(zip(o, o[1:] + o[:1])):
        if any(e["id"] == "%s/g%d" % (r["id"], k) for e in gable_walls):  # a masonry gable: the frame stays inside its inner face
            on = [w for w in tops if on_edge(w["line"], p, q)]
            s_edge = p[0] * rd[0] + p[1] * rd[1]
            s_mid = sum(x[0] * rd[0] + x[1] * rd[1] for x in o) / len(o)
            d = depth_of(on[0]) - spec["masonry"]["headJointM"] if on else 0.0
            gable_t.append((s_edge + d, None) if s_edge < s_mid else (None, s_edge - d))
    pw, ph = f["purlinM"]
    d1, d2 = footM - pw / 2, footM + pw / 2
    for w in tops:
        if w["id"] in mw:
            mw[w["id"]]["eaves"] = [[p[0], p[1], q[0], q[1], r["z0"], tp, rhc, d1, d2, ph] for p, q in eaves]
    return {"id": r["id"] + "/frame", "kind": "frame", "parent": r["id"], "level": "construction", "material": f["material"],
            "density": mats[f["material"]]["densityKgM3"], **{k: v for k, v in f.items() if k != "material"}, "footM": footM,
            "gables": [max([g[0] for g in gable_t if g[0] is not None], default=-1e9), min([g[1] for g in gable_t if g[1] is not None], default=1e9)]}


def make(b, limits_override=None):
    """(elements, report entries, summary) of the construction level of one building (made with the shell level)."""
    spec = spec_of(b)
    if not spec:
        return [], [{"kind": "construction_no_system", "why": "the construction system of style %s has no construction block" % b["style"]}], None
    mats, m = spec["materials"], spec["masonry"]
    by = {e["id"]: e for e in b["elements"]}
    walls = [e for e in b["elements"] if e["kind"] == "wall"]
    depth_of = lambda o: row_kinds(m, o["thickness"])[2] + m["headJointM"]
    holes = {}
    for o in (e for e in b["elements"] if e["kind"] == "opening"):
        w = by[o["parent"]]
        z1 = o["z0"] + o["height"]
        holes.setdefault(w["id"], []).append([o["u0"], o["u1"], o["z0"], z1, -1.0, 1e9])
        if o["type"] == "window" and m.get("parapetM"):
            holes[w["id"]].append([o["u0"], o["u1"], w["z0"], o["z0"], m["parapetM"], 1e9])
    els, rep = [], []
    fl, frep = floors(b, spec, mats, walls, holes, m)
    rep += frep
    mw = {}
    for w in walls:
        e = masonry(w["id"] + "/mw", w["id"], w, walls, m, mats, depth_of)
        e["holes"] = holes.get(w["id"], [])
        mw[w["id"]] = e
    lt = m["lintel"]
    for o in (e for e in b["elements"] if e["kind"] == "opening"):  # the lintels over the openings
        e, w = mw[o["parent"]], by[o["parent"]]
        z1 = o["z0"] + o["height"]
        top = min(z1 + lt["heightM"], w["z0"] + w["height"])
        if lt["type"] == "soldier":
            e["soldiers"].append([o["u0"], o["u1"], z1, top])
            e["holes"].append([o["u0"], o["u1"], z1, top, -1.0, 1e9])
        else:
            fr = frame(w)
            u0, u1 = max(0.0, o["u0"] - lt["bearingM"]), min(fr[3], o["u1"] + lt["bearingM"])
            c = lambda u: world(fr, u, e["depth"] / 2)
            els.append(member(o["id"] + "/lintel", o["id"], "lintel", "timber", mats, (c(u0)[0], (z1 + top) / 2, c(u0)[1]), (c(u1)[0], (z1 + top) / 2, c(u1)[1]),
                              [e["depth"], top - z1]))
            e["holes"].append([u0, u1, z1, top, -1.0, 1e9])
    gw = gables(b, walls, m, mats, depth_of)
    for r in (e for e in b["elements"] if e["kind"] == "roof"):
        fl.append(roof_frame(r, spec, mats, walls, mw, depth_of, gw))
    els = [finish_masonry(mw[w["id"]]) for w in walls] + [finish_masonry(g) for g in gw] + els + fl
    pieces = sum(e["estimate"]["units"] for e in els if e["kind"] == "masonry") + sum(len(e["strips"]) if e["kind"] == "covering" else 1 for e in els if e["kind"] in ("member", "vault", "covering"))
    mass = sum(e["estimate"]["mass"] for e in els if e["kind"] == "masonry") + sum(e["mass"] for e in els if "mass" in e)
    lim = {**spec["limits"], **(limits_override or {})}
    summary = {"pieces": pieces, "memory_mb": round(pieces * MEM_BYTES / 2 ** 20, 1), "mass_kg": mass, "connections": {k: v for k, v in spec["connections"].items()},
               "limits": lim, "note": "pieces and mass of the masonry are estimates from the wall volume; the asset counts the units it lays"}
    if pieces > lim["maxPieces"]:
        return [], rep + [{"kind": "construction_refused", "pieces": pieces, "max": lim["maxPieces"], "why": "the construction level of this building would have about %d pieces (%.0f MB in Houdini), over the limit %d" % (pieces, summary["memory_mb"], lim["maxPieces"])}], summary
    if pieces > lim["warnPieces"]:
        rep.append({"kind": "construction_large", "pieces": pieces, "warn": lim["warnPieces"], "memory_mb": summary["memory_mb"]})
    return els, rep, summary


def add(b, limits=None):
    """Add the construction level to a building made with the shell level."""
    if not b.get("footprint"):
        return
    if "shell" not in b.get("levels", []):
        b["report"].append({"kind": "construct_needs_shell", "why": "the construction level needs the openings of the shell level (--levels with shell)"})
        return
    els, rep, summary = make(b, limits)
    b["report"] += rep
    if els:
        b["elements"] += els
        b["levels"].append("construction")
    if summary:
        b["construction"] = summary
