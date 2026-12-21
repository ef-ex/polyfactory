"""The construction level (plan 0.3, BV6): masonry, floors and the roof frame of a building, made only on request (build --construct, edit op construct).

The level is a description, not geometry: the asset (pf_citygen_buildings, level construction) lays the bricks and builds the roof frame in VEX.
Elements (level "construction"), each under the id of its wall, slab, opening or roof:
  masonry  <wall>/mw         the courses of one wall: its frame (line, in), rows per course parity, holes, lintel soldier courses; the asset lays the units.
                             Unit ids: <wall>/mw/c<course>/r<row>/<k>[.<part>] (a unit cut by a hole has parts), soldiers <wall>/mw/l<i>/<row>/<k>.
                             `joins` names the walls its units may enter: a bonded corner or the tooth of a wall join (joins()).
  masonry  <wall>/base<n>/mw the wall that this building lays under a fire wall above a lower neighbour, in storey n (supports()); it carries its
                             own `polygon` and `thickness`, its parent is the fire wall.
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

from . import data, structure
from .geom import chords, clip_half, dist, edges, inside, overlap_area, ring_dist, sarea, seg_seg

AIR = 0.02  # m: the air round a joist end in its pocket (Tramkasten, Haiden: the pockets must be ventilated)
BRIDGE = 2.5  # m: a joist line that runs this far inside walls lies along a wall: no joist there (as geom.clear_span)
MEM_BYTES = 1100  # bytes per piece in Houdini, its packed prim (635) and its share of the connections (451), measured on 236 326 pieces in BV6 (REPORT.md)
PEAK_BYTES = 22000  # bytes per piece that the hython job holds at its peak while it cooks the level and its connections: 4.4 GB for 236 348 pieces of
# the Vienna house, 5.5 GB for 291 364 of the L lot, 6.6 GB for 350 821 of the pair (BV6 audit fixes, memcap peak job memory)
TURN = 0.71  # |cos| of the angle between two wall lines at a corner: up to it (45 to 135 degrees) the walls take the corner in turns, above it a mitre
SLIVER = 0.05  # m: a wall shorter than this is a sliver between two walls that meet at a corner through it
SLICE = 0.15  # m: the holes that a slanted wall join cuts in the other wall are steps of this length along it (one head)
MIN = 0.01  # m: the asset leaves out a part of a unit thinner than this (BRICKS in pf_citygen_construction_vex.py)


def spec_of(b):
    style = data.styled(b["style"], b.get("override"))
    return data.load("system", style["constructionSystem"]).get("construction")


def system_of(b):
    return data.load("system", data.styled(b["style"], b.get("override"))["constructionSystem"])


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


def masonry(eid, parent, w, m, mats, slope=None):
    """The masonry element of a wall (or of a gable wall when slope is tan(pitch)): its rows run along the wall's own outline; joins() bonds them."""
    fr = frame(w)
    even, odd, depth = row_kinds(m, w["thickness"])
    rows = []
    for par, kinds in ((0, even), (1, odd)):
        for r, (w0, w1, ln, pitch, first) in enumerate(kinds):
            c = chord(w["polygon"], fr, w0, w1) if slope is None else (0.0, fr[3])
            if c is not None:
                rows.append([par, r, w0, w1, c[0], c[1], ln, pitch, first])
    course = m["unitM"][2] + m["bedJointM"]
    mat = m["material"]
    e = {"id": eid, "kind": "masonry", "parent": parent, "level": "construction", "material": mat, "density": mats[mat]["densityKgM3"], "bond": m["bond"],
         "line": [list(fr[0]), [fr[0][0] + fr[1][0] * fr[3], fr[0][1] + fr[1][1] * fr[3]]], "in": list(fr[2]), "z0": w["z0"], "height": w["height"], "course": course, "unit": list(m["unitM"]), "depth": depth,
         "rows": rows, "holes": [], "soldiers": [], "joins": []}
    if slope is not None:
        e["slope"] = slope
    return e


def union_chord(polys, fr, w0, w1, c):
    """The stretch of the row band w0..w1 of frame fr inside the union of the polygons at both edges of the band, round the middle of c (u0, u1)."""
    a, u, n, _ = fr
    lo, hi = -1e18, 1e18
    for w in (w0 + 1e-6, w1 - 1e-6):
        o = world(fr, 0.0, w)
        s = -u[1] * o[0] + u[0] * o[1]
        base = o[0] * u[0] + o[1] * u[1]
        hit = [x for x in merged([(c0 - base, c1 - base) for q in polys for c0, c1 in chords(q, u, s)], 1e-5) if x[0] - 1e-9 <= (c[0] + c[1]) / 2 <= x[1] + 1e-9]
        if not hit:
            return c
        lo, hi = max(lo, hit[0][0]), min(hi, hit[0][1])
    return lo, hi


def quad(fr, u0, u1, w0, w1):
    return [world(fr, u0, w0), world(fr, u1, w0), world(fr, u1, w1), world(fr, u0, w1)]


def band(pts, v0, v1):
    """The part of a polygon (x, y) between the lines y = v0 and y = v1, or []."""
    x = clip_half(pts, (0.0, v0), (1.0, v0), 1)
    x = clip_half(x, (0.0, v1), (1.0, v1), -1) if len(x) >= 3 else []
    return x if len(x) >= 3 and abs(sarea(x)) > 1e-9 else []


def band_range(quads, fr, v0, v1):
    """(lo, hi) of u in frame fr of the parts of the quads (plan points) between the lines w = v0 and w = v1 of fr, or None."""
    xs = [p[0] for q in quads for p in band([local(fr, x) for x in q], v0, v1)]
    return (min(xs), max(xs)) if xs else None


def level(a, b):
    return abs(a["z0"] - b["z0"]) < 1e-6 and abs(a["height"] - b["height"]) < 1e-6


def joins(ms, walls, m):
    """Bond the masonry ms ({wall id: element}) of the walls where they meet.
    Corner: wall A ends where wall B starts and the lines turn by 45 to 135 degrees. A holds the corner in even courses, B in odd ones: the holder's
    rows run on to the end of the two outlines together, the other's rows stop a joint before the holder's units. This is the masons' rule for a
    square corner ("Bei Ecken gilt die Maurerregel, dass die Laeuferschicht durchlaeuft, die Binderschicht dagegen anstoesst", Wikipedia de,
    Mauerwerksverband). At a corner that is not square the units stay boxes, cut square inside the outlines ("Erforderliche Passstuecke werden
    geschnitten und in der geschnittenen Stossfuge vermoertelt", ziegel.at, Verarbeitung von Ziegelmauerwerk): the wedge at the cut is mortar.
    A flatter turn (a curved street front) is a mitre: each wall stays in its own outline and the wedge between them is mortar.
    Wall join: wall J ends on the face of wall T. In odd courses J binds into T by a tooth ("Die Einbindung von Querwaenden in Aussenwaende ...
    betraegt daher in jeder 2. Schar 12,5 cm", ziegel.at; "Eingebunden wird jeweils in der Schicht, deren Stossfugen guenstig liegen", KS
    Maurerfibel Kap. 4): J's rows reach one head and a joint (0.15 m, DERIVED from the 12.5 cm module of today and the Viennese head of 14 cm)
    into T, rammed earth half the depth of T (DERIVED). In even courses J's rows reach T's face over their whole width. A join under 30 degrees
    gets no tooth: both courses reach the face (cut bricks). Every wall that J's new units enter is cut back a joint round them (holes per
    course, in steps of SLICE along it). Beside an opening of that wall (its lintel and a course round it) the courses keep a butt joint."""
    hj = m["headJointM"]
    walls = [w for w in walls if dist(*w["line"]) >= SLIVER]  # a sliver of a wall (the structure level leaves some at a curved front) has no units
    for A in walls:
        for B in walls:
            if A is B or not level(A, B) or dist(A["line"][1], B["line"][0]) > SLIVER:
                continue
            fa, fb = frame(A), frame(B)
            if abs(fa[1][0] * fb[1][0] + fa[1][1] * fb[1][1]) > TURN:
                continue
            ea, eb = ms[A["id"]], ms[B["id"]]
            ea["joins"].append(B["id"])
            eb["joins"].append(A["id"])
            for par, O, N, fo, fn, eo, en, oend in ((0, A, B, fa, fb, ea, eb, 5), (1, B, A, fb, fa, eb, ea, 4)):
                for r in eo["rows"]:
                    if r[0] == par:
                        r[oend] = union_chord([O["polygon"], N["polygon"]], fo, r[2], r[3], (r[4], r[5]))[1 if oend == 5 else 0]
                quads = [quad(fo, r[4], r[5], r[2], r[3]) for r in eo["rows"] if r[0] == par]
                for r in en["rows"]:
                    got = band_range(quads, fn, r[2], r[3]) if r[0] == par else None
                    if got and oend == 5:  # the other wall is B: it starts after the holder's units
                        r[4] = max(r[4], got[1] + hj)
                    elif got:  # the other wall is A: it ends before them
                        r[5] = min(r[5], got[0] - hj)
    for J in walls:
        fj = frame(J)
        for end in (0, 1):
            p = J["line"][end]
            if any(o is not J and level(o, J) and dist(p, o["line"][1 - end]) < SLIVER for o in walls):
                continue  # a corner or a mitre
            out = fj[1] if end else (-fj[1][0], -fj[1][1])
            ej = ms[J["id"]]
            r0 = next((r for r in ej["rows"] if r[0] == 0), None)
            if r0 is None:
                continue
            ends = [world(fj, r0[5] if end else r0[4], w) for w in (r0[2] + 1e-6, r0[3] - 1e-6)]  # the end of J's outline (its line can run on into T)
            for T in walls:
                if T is J or not level(T, J) or not any(ring_dist(pe, [tuple(x) for x in T["polygon"]]) < 0.01 and inside(T["polygon"], (pe[0] + out[0] * 0.02, pe[1] + out[1] * 0.02)) for pe in ends):
                    continue
                ft, et = frame(T), ms[T["id"]]
                rate = out[0] * ft[2][0] + out[1] * ft[2][1]  # how fast the depth in T changes along J
                if abs(rate) < 0.05:
                    break  # J runs along T
                face = T["thickness"] if rate < 0 else 0.0  # J meets T's back face (it comes from inside) or its front face
                # A join under 30 degrees gets no tooth: both courses fill to T's face (the bricks cut to fit, as at a slanted corner).
                tooth = 0.0 if abs(rate) < 0.5 else (m["unitM"][1] + hj if m["unitM"][1] else et["depth"] / 2) * (1 if rate > 0 else -1)
                new, quads = {}, ([], [])
                for k, r in enumerate(ej["rows"]):
                    now = r[5] if end else r[4]
                    ext = [(face + (tooth if r[0] else 0.0) - local(ft, world(fj, now, w))[1]) / rate for w in (r[2], r[3])]
                    ext = min(ext) if r[0] and tooth else max(ext)
                    if ext > 1e-9:
                        new[k] = now + ext if end else now - ext
                        quads[r[0]].append(quad(fj, min(now, new[k]), max(now, new[k]), r[2], r[3]))
                # every wall that J's new units enter is cut back a joint round them
                cut = [(W, ms[W["id"]]) for W in walls if W is not J and level(W, J) and any(overlap_area(q, W["polygon"]) > 1e-6 for q in quads[0] + quads[1])]
                # Courses at an opening of a wall that J's new units enter (with its lintel and a course round it) keep a butt joint: J gets holes there
                # and the wall is not cut.
                lt = m["lintel"]
                pad = (lt.get("bearingM", 0.0) if lt["type"] != "soldier" else 0.0) + hj
                busy = []
                for W, e in cut:
                    us = [local(frame(W), y)[0] for q in quads[0] + quads[1] for y in q]
                    busy += [(h[2] - ej["course"], h[3] + lt["heightM"] + ej["course"]) for h in e["holes"] if h[4] < 0 and h[0] - pad < max(us) and h[1] + pad > min(us)]
                at_opening = lambda z: any(z0 < z + ej["course"] and z1 > z for z0, z1 in busy)
                H = m["unitM"][2]
                for c in range(int(math.ceil(J["height"] / ej["course"] - 1e-6))):
                    z = J["z0"] + c * ej["course"]
                    if at_opening(z):
                        ej["holes"] += [[min(ej["rows"][k][5 if end else 4], v), max(ej["rows"][k][5 if end else 4], v), z - 1e-4, z + H + 1e-4,
                                         ej["rows"][k][2], ej["rows"][k][3]] for k, v in new.items() if ej["rows"][k][0] == c % 2]
                for k, v in new.items():
                    ej["rows"][k][5 if end else 4] = v
                for W, ew in cut:
                    fw = frame(W)
                    back = out[0] * fw[2][0] + out[1] * fw[2][1] < 0.05  # J's units come in from W's back face (the inside of the house)
                    for par in (0, 1):
                        holes = []
                        for q in quads[par]:  # W's units are cut back a joint from J's units, in slices of SLICE along W (a slanted row is a staircase)
                            loc = [local(fw, x) for x in q]
                            u0, u1 = min(x[0] for x in loc), max(x[0] for x in loc)
                            n = max(1, int(math.ceil((u1 - u0) / SLICE)))
                            for i in range(n):
                                a, b = u0 + (u1 - u0) * i / n, u0 + (u1 - u0) * (i + 1) / n
                                ws = [w for w, _ in band([(y, x) for x, y in loc], a, b)]  # the w of the part of the quad over a..b
                                if not ws:
                                    continue
                                hw = [min(ws), 1e9] if back else [-1.0, max(ws) + hj]
                                if (back and hw[0] > ew["depth"] - 1e-9) or (not back and hw[1] < hj + 1e-9):
                                    continue  # J's units stay out of W's masonry here
                                holes.append([a - (hj if i == 0 else 0.0), b + (hj if i == n - 1 else 0.0)] + hw)
                        if holes and W["id"] not in ej["joins"]:
                            ej["joins"].append(W["id"])
                        for c in range(par, int(math.ceil(W["height"] / ew["course"] - 1e-6)), 2):
                            z = W["z0"] + c * ew["course"]
                            if at_opening(z):
                                continue
                            ew["holes"] += [h[:2] + [z - 1e-4, min(z + H, W["z0"] + W["height"]) + 1e-4] + h[2:] for h in holes]
                break


def supports(b, walls, system):
    """(walls, shift): the walls of the building with the walls under its bare fire walls. A party wall that stands above a lower neighbour (the
    structure level builds it on this lot, and the neighbour's party wall below lies on the neighbour's lot) gets a wall under it in every storey
    down to the ground, as thick as the system's party wall there: a fire wall stands on walls in all storeys ("Brandwaende muessen ...
    durchgehend in allen Geschossen uebereinander angeordnet sein", Wikipedia de, Brandwand). Id <fire wall>/base<storey>. A wall of those storeys
    that runs into it is cut back to its inner face, in its place in the list; a wall that meets it at a corner keeps its outline (joins() bonds
    the corner). shift: {wall id: how far the start of a cut wall's frame moved along it}, for the openings of the wall."""
    by = {e["id"]: e for e in b["elements"]}
    out, shift = list(walls), {}
    for W in walls:
        if not W.get("party") or W["z0"] < 1e-6:
            continue
        under = sum(overlap_area(o["polygon"], W["polygon"]) for o in walls if abs(o["z0"] + o["height"] - W["z0"]) < 1e-6)
        if under > 0.9 * abs(sarea(W["polygon"])):
            continue  # it stands on this building's own walls
        st = by[W["parent"]]
        vol = by[st["parent"]]
        _, u, n, _ = frame(W)
        p, q = W["line"]
        for s in sorted((e for e in b["elements"] if e["kind"] == "storey" and e["parent"] == vol["id"] and e["number"] < st["number"]), key=lambda e: e["number"]):
            slab = next(e for e in b["elements"] if e["kind"] == "slab" and e["parent"] == s["id"])
            bearing = abs(u[0] * slab["span_dir"][0] + u[1] * slab["span_dir"][1]) < 0.5  # the joists end on it
            t = structure.party_thickness(system["partyWall"], s["number"], vol["storeys"], bearing, W["thickness"]) if "partyWall" in system else W["thickness"]
            S = {"id": "%s/base%d" % (W["id"], s["number"]), "kind": "wall", "role": "outer", "party": True, "of": W["id"], "parent": W["parent"], "z0": s["z0"],
                 "height": s["height"], "thickness": t, "line": [list(p), list(q)], "polygon": [list(p), list(q), [q[0] + n[0] * t, q[1] + n[1] * t], [p[0] + n[0] * t, p[1] + n[1] * t]]}
            fp, fq = S["polygon"][3], S["polygon"][2]  # its inner face, from p's side to q's side
            keep = 1 if (fq[0] - fp[0]) * n[1] - (fq[1] - fp[1]) * n[0] > 0 else -1  # clip_half keeps the side of n
            for i, o in enumerate(out):
                if abs(o["z0"] - s["z0"]) > 1e-6 or any(dist(x, y) < 1e-6 for x in o["line"] for y in S["line"]) or overlap_area(o["polygon"], S["polygon"]) < 1e-6:
                    continue
                f0 = frame(o)
                line = [list(x) for x in o["line"]]
                for k, x in enumerate(line):
                    depth = (x[0] - p[0]) * n[0] + (x[1] - p[1]) * n[1]
                    if depth < t - 1e-9:  # this end lies in the support: move it along the line to the support's inner face
                        y = line[1 - k]
                        dx, dy = x[0] - y[0], x[1] - y[1]
                        f = (t - ((y[0] - p[0]) * n[0] + (y[1] - p[1]) * n[1])) / (dx * n[0] + dy * n[1])
                        line[k] = [y[0] + dx * f, y[1] + dy * f]
                o2 = dict(o, polygon=[list(x) for x in clip_half([tuple(x) for x in o["polygon"]], fp, fq, keep)], line=line)
                shift[o["id"]] = shift.get(o["id"], 0.0) + local(f0, frame(o2)[0])[0]
                out[i] = o2
            out.append(S)
    return out, shift


def parts(bx, h, hj):
    """The parts of box bx (u0 u1 w0 w1 z0 z1) outside hole h (u0 u1 z0 z1 w0 w1): minus() of the BRICKS VEX, for the piece count."""
    e = 1e-7
    hw0 = -1e9 if h[4] < 0 else h[4]
    if bx[0] >= h[1] - e or bx[1] <= h[0] + e or bx[4] >= h[3] - e or bx[5] <= h[2] + e or bx[3] <= hw0 + e or bx[2] >= h[5] - e:
        return [bx]
    o = []
    if bx[0] < h[0]:
        o.append([bx[0], h[0]] + bx[2:])
    if bx[1] > h[1]:
        o.append([h[1], bx[1]] + bx[2:])
    m0, m1 = max(bx[0], h[0]), min(bx[1], h[1])
    if bx[4] < h[2]:
        o.append([m0, m1, bx[2], bx[3], bx[4], h[2]])
    if bx[5] > h[3]:
        o.append([m0, m1, bx[2], bx[3], h[3], bx[5]])
    n0, n1 = max(bx[4], h[2]), min(bx[5], h[3])
    if h[4] >= 0 and bx[2] < h[4] - hj:
        o.append([m0, m1, bx[2], min(bx[3], h[4] - hj), n0, n1])
    if bx[3] > h[5]:
        o.append([m0, m1, h[5], bx[3], n0, n1])
    return o


def count_units(e):
    """(count, volume) of the units the asset lays for a masonry element, laid as the BRICKS VEX lays them (courses, rows, holes, gable slope,
    soldier courses), without the cut under the eaves (a unit cut away there is still counted, whole)."""
    L = dist(*e["line"])
    crs, H = e["course"], e["unit"][2]
    hj = crs - H
    n, vol = 0, 0.0
    for c in range(int(math.ceil(e["height"] / crs - 1e-6))):
        z0 = e["z0"] + c * crs
        z1 = min(z0 + H, e["z0"] + e["height"])
        if z1 - z0 < MIN:
            continue
        hs = [h for h in e["holes"] if h[2] < z1 and h[3] > z0]
        for par, _, w0, w1, u0, u1, ln, pitch, first in e["rows"]:
            if par != c % 2:
                continue
            lo, hi = u0, u1
            if "slope" in e:
                lo, hi = max(lo, (z1 - e["z0"]) / e["slope"]), min(hi, L - (z1 - e["z0"]) / e["slope"])
            x, i = u0, 0
            while x < u1 - 1e-7:
                x1 = min(x + (first if i == 0 else ln), u1)
                ps = [[max(x, lo), min(x1, hi), w0, w1, z0, z1]] if min(x1, hi) - max(x, lo) >= MIN else []
                for h in hs:
                    if ps and h[0] < x1 and h[1] > x:
                        ps = [q for p in ps for q in parts(p, h, hj)]
                ps = [p for p in ps if p[1] - p[0] >= MIN and p[3] - p[2] >= MIN and p[5] - p[4] >= MIN]
                n += len(ps)
                vol += sum((p[1] - p[0]) * (p[3] - p[2]) * (p[5] - p[4]) for p in ps)
                x, i = x1 + hj, i + 1
    kd = max(1, int(math.floor((e["depth"] + hj) / (e["unit"][1] + hj) + 0.5))) if e["unit"][1] else 1
    for s0, s1, h0, h1 in e["soldiers"]:
        nu = int(math.floor((s1 - s0 + hj) / (H + hj)))
        n += kd * nu
        vol += nu * H * min(e["unit"][0], h1 - h0) * (e["depth"] - (kd - 1) * hj)
    return n, vol


def finish_masonry(e):
    """The estimate of a masonry element: the units the asset lays (count_units), their volume and mass."""
    n, vol = count_units(e)
    e["estimate"] = {"units": n, "volume": vol, "mass": vol * e["density"]}
    return e


def member(eid, parent, role, mat, mats, a, b, sec, up=(0.0, 1.0, 0.0), mass_area=None):
    """A box member from end face centre a to b (3D, y up), section [width, height] with the height along `up`. mass_area: the real section area
    (a steel I profile drawn as its bounding box): the density is then the effective one, so that mass = box volume * density holds."""
    length = math.dist(a, b)
    rho = mats[mat]["densityKgM3"] * (mass_area / (sec[0] * sec[1]) if mass_area else 1.0)
    return {"id": eid, "kind": "member", "parent": parent, "level": "construction", "role": role, "material": mat, "density": rho,
            "a": list(a), "b": list(b), "section": list(sec), "up": list(up), "mass": sec[0] * sec[1] * length * rho}


def merged(cs, tol=1e-9):
    out = []
    for c0, c1 in sorted(cs):
        if out and c0 <= out[-1][1] + tol:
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


def floors(b, spec, mats, walls, holes, m, ceil_z=None):
    """Joists (or steel beams and vaults), ceiling joists over the top storeys and floor boards. holes: {wall id: [hole]} gets the joist pockets. ceil_z: {storey id: the underside of its ceiling joists} is filled for the top storeys."""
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
            if ceil_z is not None:
                ceil_z[st["id"]] = zb
            jobs.append(("c", "ceiling", cs, own, own, zb, cs.get("pitchM") or cs["clearM"] + cs["sectionM"][0]))
        for tag, role, js, sup, pk, z0, pitch in jobs:
            sec = js["sectionM"]
            mat = js["material"]
            ls = lines(sl, d, sup, {"bearingM": fl["joist"]["bearingM"] if tag == "j" else js["bearingM"]}, sec, pitch)
            hp = [[tuple(q) for q in h["polygon"]] for h in b["elements"] if h["kind"] == "hole" and h["parent"] == sl["id"]]  # a stair hole (BV7): a joist that meets it is left out
            if hp and tag == "j":
                n_ = (-d[1], d[0])
                crosses = lambda s_, x0, x1: any(any(seg_seg((d[0] * x0 + n_[0] * s_, d[1] * x0 + n_[1] * s_), (d[0] * x1 + n_[0] * s_, d[1] * x1 + n_[1] * s_), p, q) < sec[0] / 2 + 0.02 for p, q in edges(H)) or inside(H, (d[0] * (x0 + x1) / 2 + n_[0] * s_, d[1] * (x0 + x1) / 2 + n_[1] * s_)) for H in hp)
                ls = [l for l in ls if not crosses(l[1], l[2], l[3])]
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
                        bay_box = [(d[0] * x + n[0] * y, d[1] * x + n[1] * y) for x, y in ((a0, lo_s), (a1, lo_s), (a1, hi_s), (a0, hi_s))]
                        if any(overlap_area(bay_box, H) > 1e-6 for H in hp):
                            continue  # a stair hole (BV7): no vault over it
                        mid = (lo_s + hi_s) / 2
                        area = arc_area(width, min(rise, width / 2), t)
                        out.append({"id": "%s/k%d.%s" % (sl["id"], bay, span), "kind": "vault", "parent": sl["id"], "level": "construction", "material": v["material"],
                                    "density": mats[v["material"]]["densityKgM3"], "a": [d[0] * a0 + n[0] * mid, z0, d[1] * a0 + n[1] * mid],
                                    "b": [d[0] * a1 + n[0] * mid, z0, d[1] * a1 + n[1] * mid], "width": width, "rise": min(rise, width / 2), "shell": t,
                                    "mass": area * (a1 - a0) * mats[v["material"]]["densityKgM3"]})
            if tag == "j" and ls:
                strips = [q for q in (trim_strip(q, d, here) for q in strips) if q[4] >= 0.02 and dist(q[:2], q[2:4]) >= 0.02]  # a sliver is no board
                out.append({"id": sl["id"] + "/boards", "kind": "covering", "parent": sl["id"], "level": "construction", "material": "timber",
                            "density": mats["timber"]["densityKgM3"], "z0": z0 + sec[1], "thickness": fl["boardsM"], "strips": strips,
                            "mass": sum(dist(q[:2], q[2:4]) * q[4] for q in strips) * fl["boardsM"] * mats["timber"]["densityKgM3"]})
    return out, rep


def trim_strip(q, d, walls):
    """A board strip (ax, az, bx, bz, width) cut to the room between the walls `walls` (the walls that stand on the floor): a wall across the joist
    line shortens the strip, a wall beside it narrows the strip (its middle line moves). The strips are made from the walls below the floor, and a
    wall above can be thinner or stand elsewhere (a fire wall of the next storey)."""
    n = (-d[1], d[0])
    to = lambda p: (p[0] * d[0] + p[1] * d[1], p[0] * n[0] + p[1] * n[1])  # (along the joist, across it)
    (c0, s), (c1, _) = to(q[:2]), to(q[2:4])
    lo, hi = s - q[4] / 2, s + q[4] / 2
    polys = [[to(p) for p in w["polygon"]] for w in walls]
    across = lambda poly, a, b: [(y, x) for x, y in band([(y, x) for x, y in poly], a, b)]  # the part between x = a and x = b
    for poly in polys:  # walls across the joist line
        if any(c0 < x0 < c1 or c0 < x1 < c1 for x0, x1 in chords([(y, x) for x, y in poly], (0.0, 1.0), -s)):
            xs = [x for x, _ in band([(x, y) for x, y in poly], lo, hi)]
            if xs and min(xs) < c1 and max(xs) > c0:
                if (min(xs) + max(xs)) / 2 < (c0 + c1) / 2:
                    c0 = max(c0, max(xs))
                else:
                    c1 = min(c1, min(xs))
    for poly in polys:  # walls beside it
        ys = [y for _, y in across(poly, c0, c1)]
        if ys and min(ys) < hi and max(ys) > lo:
            if max(ys) <= s + 1e-9:
                lo = max(lo, max(ys))
            elif min(ys) >= s - 1e-9:
                hi = min(hi, min(ys))
    hits = lambda a, b: any(overlap_area([(c0, a), (c1, a), (c1, b), (c0, b)], poly) > 1e-7 for poly in polys)
    for k, far in ((0, lo), (1, hi)):  # a wall that slants across the strip (the end of a wall cut at an angle): narrow that side until it is clear
        if hits(*sorted((s, far))):
            near = s
            for _ in range(24):
                mid = (near + far) / 2
                near, far = (mid, far) if not hits(*sorted((s, mid))) else (near, mid)
            lo, hi = (near, hi) if k == 0 else (lo, near)
    m = (lo + hi) / 2
    return [d[0] * c0 + n[0] * m, d[1] * c0 + n[1] * m, d[0] * c1 + n[0] * m, d[1] * c1 + n[1] * m, hi - lo]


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
            out.append(masonry(g["id"], r["id"], g, m, mats, slope=tp))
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


def frame_count(r, f):
    """About the number of pieces the asset lays for the roof frame f of roof r (FRAME in pf_citygen_construction_vex.py): per eave edge the
    rafters along it, a foot purlin, and for a Wiener Dachstuhl a middle purlin with a post and a tie every trussSpacing, for a Kehlbalkendach a
    collar per rafter. It counts the rafters of a hip end as long as their edge; they are fewer (shorter rafters end at the hips)."""
    o = r["polygon"]
    n = 0
    for k, (p, q) in enumerate(zip(o, o[1:] + o[:1])):
        L = dist(p, q)
        par = abs(((q[0] - p[0]) * r["ridge_dir"][0] + (q[1] - p[1]) * r["ridge_dir"][1]) / L) > 0.95
        if k in r.get("abut", []) or (r["family"] == "gable" and not par):
            continue
        raf = int(L / f["rafterSpacingM"]) + 1
        n += raf + 1
        if f["type"] == "wiener_dachstuhl":
            n += 1 + 2 * (int(L / f["trussSpacingM"]) + 1)
        elif f["type"] == "kehlbalkendach" and par:
            n += raf
    return n


def make(b, limits_override=None):
    """(elements, report entries, summary) of the construction level of one building (made with the shell level)."""
    spec = spec_of(b)
    if not spec:
        return [], [{"kind": "construction_no_system", "why": "the construction system of style %s has no construction block" % b["style"]}], None
    mats, m = spec["materials"], spec["masonry"]
    by = {e["id"]: e for e in b["elements"]}
    walls, shift = supports(b, [e for e in b["elements"] if e["kind"] == "wall"], system_of(b))
    wb = {w["id"]: w for w in walls}  # the walls as the construction level lays them (cut at the supports)
    depth_of = lambda o: row_kinds(m, o["thickness"])[2] + m["headJointM"]
    holes = {}
    ou = lambda o: (o["u0"] - shift.get(o["parent"], 0.0), o["u1"] - shift.get(o["parent"], 0.0))  # the opening along the wall as laid
    parts = {e["id"]: e for e in b["elements"] if e["kind"] == "partition"}  # the inner walls of the interior level (BV7): laid in bricks, they bear nothing
    doors = [e for e in b["elements"] if e["kind"] == "door" and not e["leaf"] is None and (e["parent"] in wb or e["parent"] in parts)]  # an open passage too: it is a hole
    holes_of = lambda o: wb[o["parent"]] if o["parent"] in wb else parts[o["parent"]]
    for o in [e for e in b["elements"] if e["kind"] == "opening"] + doors:
        w = holes_of(o)
        z1 = o["z0"] + o["height"]
        holes.setdefault(w["id"], []).append([*ou(o), o["z0"], z1, -1.0, 1e9])
        if o["type"] == "window" and m.get("parapetM"):
            holes[w["id"]].append([*ou(o), w["z0"], o["z0"], m["parapetM"], 1e9])
    els, rep = [], []
    ceil_z = {}
    fl, frep = floors(b, spec, mats, walls, holes, m, ceil_z)
    rep += frep
    mw = {}
    for w in walls:
        e = masonry(w["id"] + "/mw", w.get("of", w["id"]), w, m, mats)
        if "of" in w:  # a support: its parent is the fire wall it carries, so it names its own outline
            e.update(polygon=w["polygon"], thickness=w["thickness"])
        e["holes"] = holes.get(w["id"], [])
        mw[w["id"]] = e
    joins({k: v for k, v in mw.items() if k not in parts}, walls, m)
    lt = m["lintel"]
    for w in parts.values():
        e = masonry(w["id"] + "/mw", w["id"], w, m, mats)
        if w["parent"] in ceil_z:  # in the top storey the ceiling joists lie inside the storey: an inner wall stops under them (BV7 audit M3)
            e["height"] = min(e["height"], ceil_z[w["parent"]] - w["z0"])
        e["holes"] = holes.get(w["id"], [])
        mw[w["id"]] = e
    wb = {**wb, **parts}
    for o in [e for e in b["elements"] if e["kind"] == "opening"] + doors:  # the lintels over the openings and doors
        e, w = mw[o["parent"]], wb[o["parent"]]
        u0, u1 = ou(o)
        z1 = o["z0"] + o["height"]
        top = min(z1 + lt["heightM"], w["z0"] + w["height"])
        if lt["type"] == "soldier":
            e["soldiers"].append([u0, u1, z1, top])
            e["holes"].append([u0, u1, z1, top, -1.0, 1e9])
        else:
            fr = frame(w)
            u0, u1 = max(0.0, u0 - lt["bearingM"]), min(fr[3], u1 + lt["bearingM"])
            c = lambda u: world(fr, u, e["depth"] / 2)
            els.append(member(o["id"] + "/lintel", o["id"], "lintel", "timber", mats, (c(u0)[0], (z1 + top) / 2, c(u0)[1]), (c(u1)[0], (z1 + top) / 2, c(u1)[1]),
                              [e["depth"], top - z1]))
            e["holes"].append([u0, u1, z1, top, -1.0, 1e9])
    gw = gables(b, walls, m, mats, depth_of)
    for r in (e for e in b["elements"] if e["kind"] == "roof"):
        fl.append(roof_frame(r, spec, mats, walls, mw, depth_of, gw))
    els = [finish_masonry(mw[w["id"]]) for w in list(walls) + list(parts.values())] + [finish_masonry(g) for g in gw] + els + fl
    pieces = sum(e["estimate"]["units"] if e["kind"] == "masonry" else len(e["strips"]) if e["kind"] == "covering" else frame_count(by[e["parent"]], e) if e["kind"] == "frame" else 1 for e in els)
    mass = sum(e["estimate"]["mass"] for e in els if e["kind"] == "masonry") + sum(e["mass"] for e in els if "mass" in e)
    lim = {**spec["limits"], **(limits_override or {})}
    summary = {"pieces": pieces, "memory_mb": round(pieces * MEM_BYTES / 2 ** 20, 1), "peak_mb": round(pieces * PEAK_BYTES / 2 ** 20), "mass_kg": mass,
               "connections": {k: v for k, v in spec["connections"].items()}, "limits": lim,
               "note": "the masonry units are counted as the asset lays them, the roof frame per rafter spacing; mass of the units without the cuts under the eaves"}
    if pieces > lim["maxPieces"]:
        return [], rep + [{"kind": "construction_refused", "pieces": pieces, "max": lim["maxPieces"], "why": "the construction level of this building would have about %d pieces (%.0f MB in Houdini, about %.0f MB while it cooks), over the limit %d" % (pieces, summary["memory_mb"], summary["peak_mb"], lim["maxPieces"])}], summary
    if pieces > lim["warnPieces"]:
        rep.append({"kind": "construction_large", "pieces": pieces, "warn": lim["warnPieces"], "memory_mb": summary["memory_mb"], "peak_mb": summary["peak_mb"]})
    return els, rep, summary


def total_warning(city):
    """The warning for a file whose built construction levels together pass the warn limit (the limits act per building: 30 houses of 160 000
    pieces pass each limit and need about 100 GB while they cook), or None."""
    built = [b for b in city["buildings"] if "construction" in b and not any(r["kind"] == "construction_refused" for r in b["report"])]
    n = sum(b["construction"]["pieces"] for b in built)
    warn = min([b["construction"]["limits"]["warnPieces"] for b in built], default=0)
    if len(built) < 2 or n <= warn:
        return None
    return "the construction level of %d buildings has about %d pieces together (about %.0f MB while it cooks), over the limit %d" % (
        len(built), n, n * PEAK_BYTES / 2 ** 20, warn)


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
