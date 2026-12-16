"""Houdini side of the street network: the Python step of the pf_citygen_streets HDA and a headless command.

hython -m polyfactory.citygen.streets.houdini <network.json> -o <out.bgeo.sc> [--png file] [--frame x z r] [--no-lots]

The one Python step is marshal(): VEX cannot read JSON, so the network file becomes points and prims with attributes,
without geometry decisions. Streets are open centre lines with their trims, cross-section, mouth lines and covered ends; sidewalk corners are open
chains with their width; junctions, lots and block interiors are closed polygons; all at y = 0. Everything else (strips, kerbs, heights, winding) is VEX in the HDA (devScripts/create_pf_citygen_streets_hda.py).
"""
import argparse
import math
import sys
import time
from pathlib import Path

from . import edits as editlist
from . import freeze, network, templates

HDA = Path(__file__).parents[5] / "otls" / "pf_citygen_streets.hda"


def marshal(geo, net):
    """Add the network to a hou.Geometry that has P and the prim attributes as 64 bit (the HDA's p64 and schema nodes); in 32 bit
    they round to float32, 6e-5 m at 1 km."""
    tpl = {s["id"]: templates.resolve(s["template"]) for s in net["streets"]}
    flat = lambda pairs: [float(x) for p in pairs for x in p]
    rows = [("street", s["points"], {"pf_street_id": s["id"], "_trim_a": s["trim_a"], "_trim_b": s["trim_b"], "_left": templates.half_widths(t)[0],
                                     "_kerb": templates.kerb_height(t), "_w": [e["width"] for e in t["elements"]], "_types": [e["type"] for e in t["elements"]],
                                     "_ends": flat([s["mouth_a"], s["mouth_b"]]), "_cover_a": flat(s.get("cover_a", [])), "_cover_b": flat(s.get("cover_b", []))})
            for s, t in ((s, tpl[s["id"]]) for s in net["streets"])]
    rows += [("junction", n["polygon"], {"pf_node_id": n["id"]}) for n in net["nodes"] if len(n.get("polygon", [])) >= 3]
    rows += [("corner", c["chain"], {"pf_node_id": n["id"], "_width": c["width"], "_kerb": c["kerb"], "_ends": flat(c["ends"])})
             for n in net["nodes"] for c in n.get("corners", [])]
    rows += [("lot", l["polygon"], {"pf_lot_id": l["id"], "pf_block_id": l.get("block", ""), "pf_street_id": l["street"], "_kerb": templates.kerb_height(tpl[l["street"]])})
             for l in net.get("lots", [])]
    rows += [("block_interior", r["polygon"], {"pf_block_id": r["block"], "_kerb": templates.kerb_height(tpl[r["block"].rsplit(":", 1)[0]])})  # the block id is <street>:<side>
             for r in net.get("interiors", [])]
    pts = geo.createPoints([(x, 0.0, z) for _, line, _ in rows for x, z in line])
    prims, i = [], 0
    for kind, line, _ in rows:
        prims.append(geo.createPolygon(is_closed=kind not in ("street", "corner")))
        for p in pts[i:i + len(line)]:
            prims[-1].addVertex(p)
        i += len(line)
    for pr, (kind, _, a) in zip(prims, rows):  # the attributes are declared upstream, 64 bit (the HDA's schema node)
        pr.setAttribValue("_kind", kind)
        for k, v in a.items():
            pr.setAttribValue(k, v)


def edits_path(network_path, parm=""):
    """The edit list of a network file: the asset's Edit List parameter, or the file next to the network (area.network.json -> area.edits.json)."""
    if parm:
        return Path(parm)
    p = Path(network_path)
    return p.with_name(p.name[:-len(".network.json")] + ".edits.json" if p.name.endswith(".network.json") else p.stem + ".edits.json")


def outlines(network_path, parm=""):
    """The frozen areas as polylines [(freeze id, closed ring)]. They come from the edit list file, or from the edits inside the network file."""
    path = edits_path(network_path, parm)
    entries = editlist.load_doc(path)["edits"] if path.is_file() else network.load(network_path)["edits"]
    return [(e["id"], [tuple(q) for q in poly] + [tuple(poly[0])]) for e in freeze.active(entries) for poly in e["snapshot"]["outline"]]


def outline_sop(node, asset):
    """Body of the Python SOP that review() adds: one coloured line per frozen area, 0.4 m above the street plane."""
    import hou
    from .render import FROZEN
    a = hou.node(asset)
    geo = node.geometry()
    geo.addAttrib(hou.attribType.Prim, "pf_freeze_id", "")
    cd = geo.addAttrib(hou.attribType.Prim, "Cd", (1.0, 1.0, 1.0))
    for fid, ring in outlines(a.evalParm("network"), a.evalParm("edits")):
        pts = geo.createPoints([(x, 0.4, z) for x, z in ring])
        pr = geo.createPolygon(is_closed=False)
        for q in pts:
            pr.addVertex(q)
        pr.setAttribValue("pf_freeze_id", fid)
        pr.setAttribValue(cd, tuple(c / 255.0 for c in FROZEN))


def sop(node):
    """Body of the HDA's Python SOP: read the network file named on the asset."""
    import hou
    path = node.parent().evalParm("network")
    if not Path(path).is_file():
        raise hou.NodeError("network file not found: %r" % path)
    marshal(node.geometry(), network.load(path))


COLOUR = """vector c = set(150, 150, 150);
string k = s@pf_kind, e = s@pf_element;
%s
@Cd = c / 255.0;
"""


def _colour_vex():
    from .render import COLOURS, INTERIOR, JUNCTION, KERB, LOT
    rows = ['if (e == "%s") c = set%r;' % (k, v) for k, v in COLOURS.items()]
    rows += ['if (k == "junction") c = set%r;' % (JUNCTION,), 'if (k == "block_interior") c = set%r;' % (INTERIOR,), 'if (k == "kerb") c = set%r;' % (KERB,), 'if (k == "lot") c = set%r * (0.85 + 0.15 * rand(@primnum));  // neighbour lots differ a little; review() outlines them' % (LOT,)]
    return COLOUR % "\n".join(rows)


OUTLINE = """// each lot becomes its outline: an open line 5 cm above the lot, in the lot edge colour of render.py
int pts[] = primpoints(0, @primnum);
append(pts, pts[0]);
int line[];
foreach (int p; pts) {
    vector q = point(0, "P", p);
    append(line, addpoint(0, q + {0, 0.05, 0}));
}
int l = addprim(0, "polyline", line);
setprimattrib(0, "Cd", l, set%r / 255.0);
removeprim(0, @primnum, 1);
"""


def review(sop_node):
    """The review geometry of the asset's output: the element colours of render.py, and each lot outlined by a darker line. Returns its node."""
    from .render import LOT_EDGE
    geo = sop_node.parent()
    cd = geo.createNode("attribwrangle", "colour")
    cd.setInput(0, sop_node)
    cd.parm("class").set(1)
    cd.parm("snippet").set(_colour_vex())
    cd.parm("vex_precision").set("64")  # float32 P moves a point 6e-5 m at 1 km
    keep = geo.createNode("blast", "lots_only")
    keep.setInput(0, cd)
    keep.parm("group").set("@pf_kind=lot")
    keep.parm("grouptype").set(4)  # primitives
    keep.parm("negate").set(True)
    edge = geo.createNode("attribwrangle", "lot_outline")
    edge.setInput(0, keep)
    edge.parm("class").set(1)
    edge.parm("snippet").set(OUTLINE % (LOT_EDGE,))
    edge.parm("vex_precision").set("64")
    fz = geo.createNode("python", "freeze_outline")
    fz.parm("python").set("import hou\nfrom polyfactory.citygen.streets import houdini\nhoudini.outline_sop(hou.pwd(), %r)" % sop_node.path())
    out = geo.createNode("merge", "review")
    out.setInput(0, cd)
    out.setInput(1, edge)
    out.setInput(2, fz)
    out.setDisplayFlag(True)
    out.setRenderFlag(True)
    return out


def picture(sop_node, path, frame=None, size=(1000, 700)):
    """A three-quarter view of review(): element colours, lots outlined, interiors in their own colour; the OpenGL ROP (works in hython)."""
    import hou
    cd = review(sop_node)
    bb = cd.geometry().boundingBox()
    cx, cz, r = frame or (bb.center()[0], bb.center()[2], 0.5 * math.hypot(bb.sizevec()[0], bb.sizevec()[2]))
    cam = hou.node("/obj").createNode("cam", "review_cam")
    cam.parm("resx").set(size[0])
    cam.parm("resy").set(size[1])
    el, az = math.radians(40), math.radians(30)
    fov = 2 * math.atan(cam.evalParm("aperture") / 2 / cam.evalParm("focal"))
    d = 1.1 * r / math.tan(fov / 2)
    cam.parmTuple("t").set((cx + d * math.cos(el) * math.sin(az), d * math.sin(el), cz + d * math.cos(el) * math.cos(az)))
    cam.parmTuple("r").set((-math.degrees(el), math.degrees(az), 0))
    cam.parm("near").set(max(0.01, d / 1000))
    cam.parm("far").set(4 * d)
    hou.node("/obj").createNode("envlight", "sky").parm("light_intensity").set(2.0)
    sun = hou.node("/obj").createNode("hlight::2.0", "sun")
    sun.parm("light_type").set("distant")
    sun.parmTuple("r").set((-60, 30, 0))
    sun.parm("light_intensity").set(0.3)
    rop = hou.node("/out").createNode("opengl", "review")
    rop.parm("camera").set(cam.path())
    rop.parm("picture").set(str(path).replace("\\", "/"))
    rop.render()


def main(argv=None):
    import hou
    ap = argparse.ArgumentParser(prog="hython -m polyfactory.citygen.streets.houdini")
    ap.add_argument("network")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--png")
    ap.add_argument("--frame", nargs=3, type=float, metavar=("X", "Z", "R"), help="frame a disc of radius R around (X, Z) for a close-up")
    ap.add_argument("--no-lots", action="store_true")
    ap.add_argument("--edits", default="", help="the edit list file (default: next to the network file)")
    a = ap.parse_args(argv)
    hou.hda.installFile(str(HDA))
    node = hou.node("/obj").createNode("geo", "streets").createNode("pf_citygen_streets")
    node.parm("network").set(str(Path(a.network).resolve()).replace("\\", "/"))
    node.parm("lots").set(not a.no_lots)
    node.parm("edits").set(a.edits.replace("\\", "/"))
    t = time.perf_counter()
    geo = node.geometry()
    secs = time.perf_counter() - t
    if node.errors():
        print("\n".join(node.errors()))
        return 1
    geo.saveToFile(a.out)
    print("%d points, %d prims, cooked in %.2f s" % (len(geo.points()), len(geo.prims()), secs))
    if a.png:
        picture(node, a.png, a.frame)
    return 0


if __name__ == "__main__":
    sys.exit(main())
