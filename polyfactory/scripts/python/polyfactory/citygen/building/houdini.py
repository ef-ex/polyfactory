"""Houdini side of the building description: the Python step of the pf_citygen_buildings HDA and a headless command.

hython -m polyfactory.citygen.building.houdini <buildings.json> -o <out.bgeo.sc> [--level mass|structure|shell] [--png file] [--frame x z r] [--cut] [--az deg]

The one Python step is marshal(): VEX cannot read JSON, so the buildings file becomes prims with attributes, all at y = 0, and it decides no geometry.
Each prim is one thing to build: an outline with its heights (_z0, _h), a wall with the holes of its openings, or a roof outline with its parameters.
Everything else (solids, holes, reveals, glass, gable and hip roofs, winding) is VEX and native nodes in the HDA (devScripts/create_pf_citygen_buildings_hda.py).
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

HDA = Path(__file__).parents[5] / "otls" / "pf_citygen_buildings.hda"
LEVELS = ("mass", "structure", "shell")
SCALARS = {"pf_building_id": "", "pf_element_id": "", "pf_kind": "", "pf_style": "", "_kind": "", "_family": "", "pf_storey": 0, "_rid": -1, "_nholes": 0,
           "_z0": 0.0, "_h": 0.0, "_pitch": 0.0, "_eave": 0.0}
ARRAYS = ("_holes", "_oids", "_glass", "_ridge", "_abut")


def rows(city, level):
    """(what to build, outline, attributes) per prim. what: solid (a closed prism), wall (a prism with holes), plate (top and bottom face only),
    roof or hole (a roof outline and its courtyards)."""
    out, rid = [], 0
    for b in city["buildings"]:
        if not b["footprint"]:
            continue
        by = {e["id"]: e for e in b["elements"]}
        ops = {}
        for o in (e for e in b["elements"] if e["kind"] == "opening"):
            ops.setdefault(o["parent"], []).append(o)
        tag = lambda e, kind, storey: {"pf_building_id": b["id"], "pf_style": b["style"], "pf_element_id": e["id"], "pf_kind": kind, "pf_storey": storey}
        for e in b["elements"]:
            k = e["kind"]
            if level == "mass" and k == "storey":
                out.append(("solid", e["polygon"], {**tag(e, "volume", e["number"]), "_z0": e["z0"], "_h": e["height"]}))
            elif level != "mass" and k == "wall" and (level == "structure" or e["role"] == "outer"):
                a = {**tag(e, "wall", by[e["parent"]]["number"]), "_z0": e["z0"], "_h": e["height"]}
                hs = sorted(ops.get(e["id"], []), key=lambda o: o["u0"]) if level == "shell" else []
                if hs:
                    a.update(_holes=[x for o in hs for x in (o["u0"], o["u1"], o["z0"], o["z0"] + o["height"])], _oids=[o["id"] for o in hs],
                             _glass=[int(o["type"] == "window") for o in hs])
                out.append(("wall" if hs else "solid", e["polygon"], a))
            elif level != "mass" and k == "slab":
                out.append(("solid" if level == "structure" else "plate", e["polygon"], {**tag(e, "slab", by[e["parent"]]["number"]), "_z0": e["z0"], "_h": e["thickness"]}))
            elif level == "shell" and k == "roof":
                a = {**tag(e, "roof", 0), "_rid": rid, "_family": e["family"], "_z0": e["z0"], "_pitch": e["pitchDeg"], "_eave": e["eaveM"], "_ridge": e["ridge_dir"],
                     "_abut": e.get("abut", []), "_nholes": len(e["holes"])}
                out += [("roof", e["polygon"], a)] + [("hole", h, a) for h in e["holes"]]
                rid += 1
    return out


def marshal(geo, city, level):
    """Add the buildings to a hou.Geometry that has P and the prim attributes as 64 bit (the HDA's p64 and schema nodes); in 32 bit they round to
    float32, 6e-5 m at 1 km."""
    rs = rows(city, level)
    pts = geo.createPoints([(float(x), 0.0, float(z)) for _, poly, _ in rs for x, z in poly])
    i, lists = 0, []
    for _, poly, _ in rs:
        lists.append(pts[i:i + len(poly)])
        i += len(poly)
    prims = geo.createPolygons(lists) if lists else []
    vals = {k: [a.get(k, d) for _, _, a in rs] for k, d in SCALARS.items()}
    vals["_kind"] = [w for w, _, _ in rs]
    for k, v in vals.items():  # declared upstream, 64 bit (the HDA's schema node)
        (geo.setPrimStringAttribValues if isinstance(SCALARS[k], str) else geo.setPrimIntAttribValues if isinstance(SCALARS[k], int) else geo.setPrimFloatAttribValues)(k, v)
    for pr, (_, _, a) in zip(prims, rs):
        for k in ARRAYS:
            if k in a:
                pr.setAttribValue(k, a[k])


def sop(node):
    """Body of the HDA's Python SOP: read the buildings file named on the asset."""
    import hou
    path = node.parent().evalParm("buildings")
    if not Path(path).is_file():
        raise hou.NodeError("buildings file not found: %r" % path)
    marshal(node.geometry(), json.loads(Path(path).read_text(encoding="utf-8")), node.parent().parm("level").evalAsString())


COLOUR = """// review colours: walls and slabs light, roof darker, glass dark blue
string k = s@pf_kind;
vector c = {0.86, 0.84, 0.8};
if (k == "slab") c = {0.72, 0.72, 0.74};
if (k == "opening") c = {0.7, 0.68, 0.64};
if (k == "roof") c = {0.5, 0.26, 0.2};
if (k == "glass") c = {0.08, 0.12, 0.32};
if (k == "volume") c = {0.8, 0.78, 0.74};
@Cd = c;
"""


def picture(sop_node, path, size=(1000, 700), frame=None, cut=False, az=35.0):
    """A three-quarter view of the asset's output in the review colours on a grey ground, rendered with the OpenGL ROP (works in hython).
    frame: (x, z, r) frames a disc for a close-up. cut: a cut-away, everything on the camera's side of a vertical plane through the middle is cut off."""
    import hou
    geo = sop_node.parent()
    el, az = math.radians(35), math.radians(az)
    cd = geo.createNode("attribwrangle", "colour")
    cd.setInput(0, sop_node)
    cd.parm("class").set(1)
    cd.parm("snippet").set(COLOUR)
    nm = geo.createNode("normal", "facets")  # vertex normals with a cusp: shared roof points would otherwise shade the roof faces as one smooth surface
    nm.setInput(0, cd)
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
    cy = bb.center()[1] if not frame else 0.0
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
    ap.add_argument("--level", choices=LEVELS, default="shell")
    ap.add_argument("--png")
    ap.add_argument("--frame", nargs=3, type=float, metavar=("X", "Z", "R"), help="frame a disc of radius R around (X, Z) for a close-up")
    ap.add_argument("--cut", action="store_true", help="a cut-away picture: the half nearer the camera is cut off")
    ap.add_argument("--az", type=float, default=35.0, help="the camera direction in degrees around Y, 0 looks from +z (the rear of a lot at z = 0)")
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
        picture(node, a.png, frame=a.frame, cut=a.cut, az=a.az)
    return 0


if __name__ == "__main__":
    sys.exit(main())
