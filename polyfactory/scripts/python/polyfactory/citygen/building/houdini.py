"""Houdini side of the building description: the Python step of the pf_citygen_buildings HDA and a headless command.

hython -m polyfactory.citygen.building.houdini <buildings.json> -o <out.bgeo.sc> [--level mass|structure|shell|facade|construction] [--png file] [--frame x z r] [--cut] [--az deg]

The one Python step is marshal(): VEX cannot read JSON, so the buildings file becomes prims with attributes, all at y = 0, and it decides no geometry.
Each prim is one thing to build: an outline with its heights (_z0, _h), a wall with the holes of its openings, a roof outline with its parameters,
a band (its path and profile), a piece (one point: its wall line, place and prototype) or one solid of a prototype (a kit module at one size).
Everything else (solids, holes, reveals, glass, gable and hip roofs, winding) is VEX and native nodes in the HDA (devScripts/create_pf_citygen_buildings_hda.py).
An element with a `replace` (BV5, replace.py) and everything under its id make no rows: marshal() loads the .obj file of the replacement, moves it with the stored matrix and
adds its faces with the element's id (pf_kind hand). The asset's Edit List parameter names the edit list: if it is not the one that made the buildings file, the node warns.
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

from .structure import unit

HDA = Path(__file__).parents[5] / "otls" / "pf_citygen_buildings.hda"
LEVELS = ("mass", "structure", "shell", "facade", "construction", "interior")
SCALARS = {"pf_building_id": "", "pf_element_id": "", "pf_kind": "", "pf_style": "", "pf_part": "", "pf_proto": "", "_kind": "", "_family": "", "_solid": "",
           "pf_storey": 0, "_rid": -1, "_nholes": 0, "_np": 0, "_z0": 0.0, "_h": 0.0, "_pitch": 0.0, "_eave": 0.0, "_u": 0.0, "_w": 0.0,
           "_course": 0.0, "_mt": 0.0, "_jt": 0.0, "_slope": -1.0, "_depth": 0.0, "_dens": 0.0, "_mat": "", "_role": "", "_ftype": ""}
VECTORS = ("_cw", "_cd", "_a", "_b", "_in", "_unit", "_sec", "_up")  # 3 floats: the building's wall colour, the colour of a band or piece, the wall line of a piece;
# construction: the direction into the wall, the unit size (length, depth, height), a member's section (width, height, 0) and its up
ARRAYS = ("_holes", "_oids", "_glass", "_ridge", "_abut", "_prof", "_pd", "_nd", "_gaps", "_c", "_rows", "_sold", "_eaves", "_strips", "_fp")
FRAME = ("rafterM", "rafterSpacingM", "purlinM", "postM", "tieM", "trussSpacingM", "midPurlinAt", "collarM", "collarAt", "footM", "gables")  # _fp: 2 numbers each


def pair(v):
    """A kit coordinate as (f, o): f * size + o; a number is (0, v)."""
    return (float(v[0]), float(v[1])) if isinstance(v, list) else (0.0, float(v))


def solid_coords(s):
    """(kind, flat list of (f, o) pairs) of a kit solid: box x0 x1 y0 y1 z0 z1; prism z0 z1 then x y per point; extrude x0 x1 then z y per point."""
    if "box" in s:
        return "box", [c for v in s["box"] for c in pair(v)]
    if "prism" in s:
        return "prism", [c for v in s["z"] + [x for p in s["prism"] for x in p] for c in pair(v)]
    return "extrude", [c for v in s["x"] + [x for p in s["extrude"] for x in p] for c in pair(v)]


def proto_name(kit, module, w, h):
    return "%s/%s/%.4fx%.4f" % (kit, module, w, h)


def rows(city, asked):
    """(what to build, outline, attributes) per prim. what: solid (a closed prism), wall (a prism with holes), plate (top and bottom face only),
    roof or hole (a roof outline and its courtyards), band (a facade band along its path), piece (one point on its wall line) or proto (one solid
    of a prototype, after all buildings). Every row of a building carries its wall colour _cw. At the level construction a building made without
    it shows its shell."""
    from . import data, facade
    out, rid, protos = [], 0, {}
    for b in city["buildings"]:
        if not b["footprint"]:
            continue
        level = asked if asked not in ("construction", "interior") or asked in b.get("levels", []) else "shell"
        shell = level in ("shell", "facade", "interior")
        cons = level == "construction"
        inter = level == "interior"
        by = {e["id"]: e for e in b["elements"]}
        rep = tuple(i + "/" for i in by if "replace" in by[i])  # the replaced elements: nothing under them is built
        ops = {}
        for o in (e for e in b["elements"] if e["kind"] == "opening"):
            ops.setdefault(o["parent"], []).append(o)
        cols = b.get("colours") or {"wall": (0.86, 0.84, 0.8)}
        kit = facade.kit(data.styled(b["style"], b.get("override"))["facade"]["kit"]) if level == "facade" and "facade" in b.get("levels", []) else None
        tag = lambda e, kind, storey: {"pf_building_id": b["id"], "pf_style": b["style"], "pf_element_id": e["id"], "pf_kind": kind, "pf_storey": storey,
                                        "_cw": tuple(cols["wall"])}
        if inter:
            out += interior_rows(b, by, tag)
        for e in b["elements"]:
            k = e["kind"]
            if e["id"].startswith(rep) or "replace" in e:
                continue
            if level == "mass" and k == "storey":
                out.append(("solid", e["polygon"], {**tag(e, "volume", e["number"]), "_z0": e["z0"], "_h": e["height"]}))
            elif inter and e["level"] == "interior":
                continue  # made by interior_rows
            elif level not in ("mass", "construction") and k == "wall" and (level == "structure" or inter or e["role"] == "outer"):
                a = {**tag(e, "wall", by[e["parent"]]["number"]), "_z0": e["z0"], "_h": e["height"]}
                hs = sorted(ops.get(e["id"], []), key=lambda o: o["u0"]) if shell else []
                ds = sorted((d for d in b["elements"] if d["kind"] == "door" and d["parent"] == e["id"]), key=lambda d: d["u0"]) if inter else []
                if hs or ds:  # the doors of the interior level are holes of the wall too (their u runs along the wall line, the hole from the start of the polygon)
                    from .interior import shift_of
                    sh = shift_of(e)
                    hl = sorted([(o["u0"], o["u1"], o["z0"], o["z0"] + o["height"], o["id"], 2 if "replace" in o else int(o["type"] == "window")) for o in hs]
                                + [(d["u0"] - sh, d["u1"] - sh, d["z0"], d["z0"] + d["height"], d["id"], 0) for d in ds])
                    a.update(_holes=[x for h in hl for x in h[:4]], _oids=[h[4] for h in hl], _glass=[h[5] for h in hl])  # 2: replaced, no reveals or glass; 0: reveals only (doors)
                out.append(("wall" if hs or ds else "solid", e["polygon"], a))
            elif level not in ("mass", "construction") and k == "slab":
                holes = [h for h in b["elements"] if h["kind"] == "hole" and h["parent"] == e["id"]] if inter else []
                if holes:  # a slab with a stair hole: its plate is the convex pieces around the hole
                    out += [("plate", q, {**tag(e, "slab", by[e["parent"]]["number"]), "_z0": e["z0"], "_h": e["thickness"]}) for h in holes for q in h["pieces"]]
                    continue
                out.append(("solid" if level == "structure" else "plate", e["polygon"], {**tag(e, "slab", by[e["parent"]]["number"]), "_z0": e["z0"], "_h": e["thickness"]}))
            elif cons and e["level"] == "construction":
                out.append(construction_row(e, by, tag, b["construction"]["connections"]))
            elif (shell or cons) and k == "roof" and not inter:
                a = {**tag(e, "roof", 0), "_rid": rid, "_family": e["family"], "_z0": e["z0"], "_pitch": e["pitchDeg"], "_eave": e["eaveM"], "_ridge": e["ridge_dir"],
                     "_abut": e.get("abut", []), "_nholes": len(e["holes"])}
                out += [("roof", e["polygon"], a)] + [("hole", h, a) for h in e["holes"]]
                rid += 1
            elif kit and k == "facade":
                w = by[e["wall"]]
                a = {**tag(e, "facade", by[w["parent"]]["number"]), "pf_part": e["part"], "_cd": tuple(cols[e["colour"]]), "_z0": e["z0"]}
                m = kit["modules"][e["module"]]
                if e["part"] == "band":
                    seg = lambda p, q: [q[0] - p[0], q[1] - p[1]]
                    pv, nx = by.get(e["prev"]), by.get(e["next"])  # the direction of the neighbour's segment at the joint, for the mitre
                    a.update(_h=e["height"], _prof=[x for p in m["sweep"] for x in p], _pd=seg(*pv["path"][-2:]) if pv else [], _nd=seg(*nx["path"][:2]) if nx else [],
                             _gaps=[x for g in e["gaps"] for x in g])
                    out.append(("band", e["path"], a))
                else:
                    name = proto_name(kit["kitId"], e["module"], e["width"], e["height"])
                    if name not in protos:
                        protos[name] = (m, round(e["width"], 4), round(e["height"], 4))
                    (ax, az), (bx, bz) = w["line"]
                    a.update(pf_proto=name, _a=(ax, 0.0, az), _b=(bx, 0.0, bz), _u=e["u"])
                    out.append(("piece", [w["line"][0]], a))
    for name in sorted(protos):
        m, w, h = protos[name]
        for s in m["solids"]:
            kind, c = solid_coords(s)
            out.append(("proto", [[0.0, 0.0]], {"pf_proto": name, "_solid": kind, "_c": c, "_w": w, "_h": h}))
    return out


def box(tag, e, kind, st, a, b, sec):
    """The row of a box from end face centre a to b (3D) with section [width, height] (a member row: the asset builds the box)."""
    return ("member", [[a[0], a[2]]], {**tag(e, kind, st), "_a": tuple(a), "_b": tuple(b), "_sec": (sec[0], sec[1], 0.0), "_up": (0.0, 1.0, 0.0), "_role": kind})


def interior_rows(b, by, tag):
    """The rows of the interior level (BV7): floors and landings as solids, inner walls as walls with the holes of their doors (the structure walls get theirs in
    rows()), door leaves, treads and rungs as boxes. Marshalling only: every size is a number of the description."""
    from .interior import faces, shift_of
    out = []
    num = lambda e: by[e["parent"]]["number"] if by[e["parent"]]["kind"] == "storey" else 0
    for e in b["elements"]:
        k = e["kind"]
        if k == "floor":
            out.append(("solid", e["polygon"], {**tag(e, "floor", num(by[e["room"]])), "_z0": e["z0"], "_h": e["thickness"], "_role": e["material"]}))
        elif k == "partition":
            a = {**tag(e, "partition", num(e)), "_z0": e["z0"], "_h": e["height"]}
            ds = sorted((d for d in b["elements"] if d["kind"] == "door" and d["parent"] == e["id"]), key=lambda d: d["u0"])
            if ds:
                a.update(_holes=[x for d in ds for x in (d["u0"], d["u1"], d["z0"], d["z0"] + d["height"])], _oids=[d["id"] for d in ds], _glass=[0] * len(ds))  # 0: reveals, no glass
            out.append(("wall" if ds else "solid", e["polygon"], a))
        elif k == "landing":
            out.append(("solid", e["polygon"], {**tag(e, "landing", num(by[e["parent"]])), "_z0": e["z0"], "_h": e["thickness"]}))
        elif k == "door" and e["leaf"]:
            w = by[e["parent"]]
            a0, u, m, t, L = faces(w)
            s0 = e["u0"] - shift_of(w)
            c = lambda s: (a0[0] + u[0] * s + m[0] * t / 2, e["z0"] + e["height"] / 2, a0[1] + u[1] * s + m[1] * t / 2)
            out.append(box(tag, e, "door", num(w), c(s0), c(s0 + e["u1"] - e["u0"]), (0.04, e["height"])))
        elif k == "flight":
            a, d = e["a"], e["dir"]
            for i in range(1, e["risers"]):
                x0, x1, z = e["tread"] * (i - 1), e["tread"] * i, e["z0"] + i * e["riser"] - 0.03
                out.append(box(tag, e, "tread", num(by[e["parent"]]), (a[0] + d[0] * x0, z, a[1] + d[1] * x0), (a[0] + d[0] * x1, z, a[1] + d[1] * x1), (e["width"], 0.06)))
        elif k == "stair" and e["type"] == "ladder":
            u = unit(*by[e["wall"]]["line"])
            for i in range(1, e["rungs"] + 1):
                c = [e["a"][j] + (e["b"][j] - e["a"][j]) * i / (e["rungs"] + 1) for j in range(3)]
                h = e["width"] / 2
                out.append(box(tag, e, "rung", num(e), (c[0] - u[0] * h, c[1], c[2] - u[1] * h), (c[0] + u[0] * h, c[1], c[2] + u[1] * h), (0.04, 0.04)))
    return out


def construction_row(e, by, tag, conn):
    """The row of one element of the construction level (construction.py). Marshalling only: the asset lays the units and builds the frame."""
    k = e["kind"]
    owner = by.get(e["parent"], {})
    wall = owner if owner.get("kind") == "wall" else None
    st = by[wall["parent"]]["number"] if wall else by[owner["parent"]]["number"] if owner.get("kind") == "slab" else 0
    a = {**tag(e, k, st), "_mat": e["material"], "_dens": e["density"], "_mt": conn["mortar"]["tensileMPa"], "_jt": conn["joint"]["tensileMPa"]}
    xyz = lambda p: (float(p[0]), float(p[1]), float(p[2]))
    if k == "masonry":
        (ax, az), (bx, bz) = e["line"]
        a.update(_a=(ax, 0.0, az), _b=(bx, 0.0, bz), _in=(e["in"][0], 0.0, e["in"][1]), _z0=e["z0"], _h=e["height"], _course=e["course"], _depth=e["depth"],
                 _unit=tuple(e["unit"]), _slope=e.get("slope", -1.0), _rows=[x for r in e["rows"] for x in r], _holes=[x for h in e["holes"] for x in h],
                 _sold=[x for h in e["soldiers"] for x in h], _eaves=[x for v in e.get("eaves", []) for x in v], _role=e["bond"])
        return ("masonry", e["line"], a)
    if k == "member":
        a.update(_a=xyz(e["a"]), _b=xyz(e["b"]), _sec=(e["section"][0], e["section"][1], 0.0), _up=xyz(e["up"]), _role=e["role"])
        return ("member", [[e["a"][0], e["a"][2]]], a)
    if k == "vault":
        a.update(_a=xyz(e["a"]), _b=xyz(e["b"]), _w=e["width"], _h=e["rise"], _depth=e["shell"], _role="vault")
        return ("vault", [[e["a"][0], e["a"][2]]], a)
    if k == "covering":
        a.update(_z0=e["z0"], _h=e["thickness"], _strips=[x for q in e["strips"] for x in q], _role="boards")
        return ("covering", [[0.0, 0.0]], a)
    a.update(_ftype=e["type"], _fp=[float(x) for n in FRAME for x in (e.get(n) if isinstance(e.get(n), list) else [e.get(n, 0.0), 0.0])])
    return ("frame", [[0.0, 0.0]], a)


def hands(city, level):
    """[(element id, building id, file, matrix)] of the replaced elements that the level builds (the element's own level is not above it)."""
    return [(e["id"], b["id"], e["replace"]["file"], e["replace"]["matrix"]) for b in city["buildings"] for e in b["elements"]
            if "replace" in e and LEVELS.index(e["level"]) <= LEVELS.index(level)]


def add_hands(geo, city, level):
    """Load the .obj file of each replacement, move it with its matrix and add it to geo as prims with the id of its element. Marshalling only: no geometry rule."""
    import hou
    for eid, bid, file, m in hands(city, level):
        g = hou.Geometry()
        g.loadFromFile(file)
        g.transform(hou.Matrix4(m))
        n = len(geo.prims())
        geo.merge(g)
        for pr in geo.prims()[n:]:
            for k, v in (("pf_element_id", eid), ("pf_building_id", bid), ("pf_kind", "hand"), ("_kind", "hand")):
                pr.setAttribValue(k, v)


def marshal(geo, city, level):
    """Add the buildings to a hou.Geometry that has P and the prim attributes as 64 bit (the HDA's p64 and schema nodes); in 32 bit they round to
    float32, 6e-5 m at 1 km."""
    rs = rows(city, level)
    pad = [list(poly) + [poly[-1]] * (3 - len(poly)) for _, poly, _ in rs]  # a polygon needs 3 points: _np of them are real
    pts = geo.createPoints([(float(x), 0.0, float(z)) for poly in pad for x, z in poly])
    i, lists = 0, []
    for poly in pad:
        lists.append(pts[i:i + len(poly)])
        i += len(poly)
    prims = geo.createPolygons(lists) if lists else []
    vals = {k: [a.get(k, d) for _, _, a in rs] for k, d in SCALARS.items()}
    vals["_kind"] = [w for w, _, _ in rs]
    vals["_np"] = [len(poly) for _, poly, _ in rs]
    for k, v in vals.items():  # declared upstream, 64 bit (the HDA's schema node)
        (geo.setPrimStringAttribValues if isinstance(SCALARS[k], str) else geo.setPrimIntAttribValues if isinstance(SCALARS[k], int) else geo.setPrimFloatAttribValues)(k, v)
    for k in VECTORS:
        geo.setPrimFloatAttribValues(k, [float(x) for _, _, a in rs for x in a.get(k, (0.0, 0.0, 0.0))])
    for pr, (w, _, a) in zip(prims, rs):
        if w != "piece":  # a piece has no array
            for k in ARRAYS:
                if k in a:
                    pr.setAttribValue(k, a[k])
    add_hands(geo, city, level)


def sop(node):
    """Body of the HDA's Python SOP: read the buildings file named on the asset."""
    import hou
    path = node.parent().evalParm("buildings")
    if not Path(path).is_file():
        raise hou.NodeError("buildings file not found: %r" % path)
    city = json.loads(Path(path).read_text(encoding="utf-8"))
    from . import edits as editlist
    edits = node.parent().evalParm("edits") or (path[:-len(".buildings.json")] + ".buildings_edits.json" if path.endswith(".buildings.json") else "")
    if edits and not Path(edits).is_file():
        if node.parent().evalParm("edits"):
            node.addWarning("the edit list %s does not exist" % edits)
    elif edits:
        try:
            doc = editlist.load_doc(edits)
        except editlist.ListError as x:
            node.addWarning(str(x))
        else:
            if city.get("edits", {}).get("digest") != (editlist.digest(doc) if doc["edits"] else None):
                node.addWarning("the buildings file was not made with the edit list %s as it is now (run `edit <input> replay`)" % edits)
    level = node.parent().parm("level").evalAsString()
    marshal(node.geometry(), city, level)
    if level == "construction":
        construction_report(node, city)


def construction_report(node, city):
    """The asset's report of the construction level: the detail attribute pf_construction {building id: {pieces, memory_mb, mass_kg, state}} (the
    file's estimate before the asset lays the units; state built, large or refused) and a node warning per building over a limit."""
    import hou
    from . import construction
    rep = {}
    for b in city["buildings"]:
        if "construction" not in b:
            continue
        kinds = {r["kind"] for r in b["report"]}
        state = "refused" if "construction_refused" in kinds else "large" if "construction_large" in kinds else "built"
        s = b["construction"]
        rep[b["id"]] = {"pieces": s["pieces"], "memory_mb": s["memory_mb"], "mass_kg": s["mass_kg"], "state": state}
        if state != "built":
            node.addWarning("%s: the construction level has about %d pieces (%.0f MB, about %.0f MB while it cooks), %s the limit %d%s" % (
                b["id"], s["pieces"], s["memory_mb"], s.get("peak_mb", 0), "over" if state == "refused" else "near", s["limits"]["maxPieces" if state == "refused" else "warnPieces"],
                ": not built, its shell is shown" if state == "refused" else ""))
    total = construction.total_warning(city)
    if total:
        node.addWarning(total)
    geo = node.geometry()
    geo.addAttrib(hou.attribType.Global, "pf_construction", {})
    geo.setGlobalAttribValue("pf_construction", rep)


def picture(sop_node, path, size=(1000, 700), frame=None, cut=False, az=35.0, el=35.0, y=None, ortho=False):
    """A three-quarter view of the asset's output in its colours (Cd) on a grey ground, rendered with the OpenGL ROP (works in hython).
    frame: (x, z, r) frames a disc for a close-up. cut: a cut-away, everything on the camera's side of a vertical plane through the middle is cut off."""
    import hou
    geo = sop_node.parent()
    el, az = math.radians(el), math.radians(az)
    up = geo.createNode("unpack", "unpack")  # the facade pieces as faces: with packed prims the OpenGL ROP drew some prototypes black or not at all
    up.setInput(0, sop_node)
    up.parm("transfer_attributes").set("Cd pf_*")
    nm = geo.createNode("normal", "facets")  # vertex normals with a cusp: shared roof points would otherwise shade the roof faces as one smooth surface
    nm.setInput(0, up)
    nm.parm("type").set(1)
    nm.parm("cuspangle").set(10)
    cd = nm
    bb = cd.geometry().boundingBox()
    cx, cz, r = frame or (bb.center()[0], bb.center()[2], 0.5 * bb.sizevec().length())
    last = cd
    if cut:
        clip = geo.createNode("clip", "cutaway")
        clip.setInput(0, cd)
        clip.parmTuple("origin").set((cx, 0, cz))
        clip.parmTuple("dir").set((-math.sin(az), 0, -math.cos(az)))  # keeps the far half
        last = clip
    ground = geo.createNode("grid", "ground")
    ground.parmTuple("size").set((6 * r, 6 * r))
    ground.parmTuple("t").set((cx, -0.02, cz))
    gc = geo.createNode("color", "ground_colour")
    gc.setInput(0, ground)
    gc.parm("class").set(1)  # prim colour, like the buildings: a point Cd would win over it in the merge
    gc.parmTuple("color").set((0.45, 0.47, 0.45))
    m = geo.createNode("merge", "review")
    m.setInput(0, last)
    m.setInput(1, gc)
    m.setDisplayFlag(True)
    m.setRenderFlag(True)
    cam = hou.node("/obj").createNode("cam", "review_cam")
    cam.parm("resx").set(size[0])
    cam.parm("resy").set(size[1])
    fov = 2 * math.atan(cam.evalParm("aperture") / 2 / cam.evalParm("focal") * min(1.0, size[1] / size[0]))  # the narrower, vertical angle
    d = 0.8 * r / math.tan(fov / 2)  # the bounding sphere is loose around a flat city
    if ortho:  # a measured view, 2 r metres wide at the frame centre: a long lens far away (the OpenGL ROP's shadows break with an ortho camera)
        cam.parm("focal").set(20 * cam.evalParm("focal"))
        d = r / (cam.evalParm("aperture") / 2 / cam.evalParm("focal"))
    cy = y if y is not None else bb.center()[1] if not frame else 0.0
    cam.parmTuple("t").set((cx + d * math.cos(el) * math.sin(az), cy + d * math.sin(el), cz + d * math.cos(el) * math.cos(az)))
    cam.parmTuple("r").set((-math.degrees(el), math.degrees(az), 0))
    cam.parm("near").set(max(0.01, d / 1000))
    cam.parm("far").set(4 * d)
    hou.node("/obj").createNode("envlight", "sky").parm("light_intensity").set(0.7)
    sun = hou.node("/obj").createNode("hlight::2.0", "sun")
    sun.parm("light_type").set("distant")
    sun.parmTuple("r").set((-40, 100, 0))  # low and from the side, so that the roof faces differ
    sun.parm("light_intensity").set(1.4)
    rop = hou.node("/out").createNode("opengl", "review")
    rop.parm("camera").set(cam.path())
    rop.parm("picture").set(str(path).replace("\\", "/"))
    rop.render()


def main(argv=None):
    import hou
    ap = argparse.ArgumentParser(prog="hython -m polyfactory.citygen.building.houdini")
    ap.add_argument("buildings")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--level", choices=LEVELS, default="facade")
    ap.add_argument("--png")
    ap.add_argument("--frame", nargs=3, type=float, metavar=("X", "Z", "R"), help="frame a disc of radius R around (X, Z) for a close-up")
    ap.add_argument("--cut", action="store_true", help="a cut-away picture: the half nearer the camera is cut off")
    ap.add_argument("--az", type=float, default=35.0, help="the camera direction in degrees around Y, 0 looks from +z (the rear of a lot at z = 0)")
    ap.add_argument("--el", type=float, default=35.0, help="the camera elevation in degrees, 0 looks straight on")
    ap.add_argument("--ortho", action="store_true", help="a measured view: a long lens far away, the picture is 2 R metres wide at the frame centre (use with --frame)")
    ap.add_argument("--size", nargs=2, type=int, default=(1000, 700), metavar=("W", "H"), help="the picture size in pixels")
    ap.add_argument("--y", type=float, help="the height the camera looks at (default: the middle of the output, 0 with --frame)")
    a = ap.parse_args(argv)
    hou.hda.installFile(str(HDA))
    node = hou.node("/obj").createNode("geo", "buildings").createNode("pf_citygen_buildings")
    node.parm("buildings").set(str(Path(a.buildings).resolve()).replace("\\", "/"))
    node.parm("level").set(a.level)
    t = time.perf_counter()
    geo = node.geometry()
    secs = time.perf_counter() - t
    if node.errors():
        print("\n".join(node.errors()))
        return 1
    geo.saveToFile(a.out)
    print("%d points, %d prims, cooked in %.2f s" % (len(geo.points()), len(geo.prims()), secs))
    if a.png:
        picture(node, a.png, size=tuple(a.size), frame=a.frame, cut=a.cut, az=a.az, el=a.el, y=a.y, ortho=a.ortho)
    return 0


if __name__ == "__main__":
    sys.exit(main())
