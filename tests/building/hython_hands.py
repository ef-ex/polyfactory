"""hython: <base.buildings.json> <hand.buildings.json> <element id>[*] ... : the asset builds both; the prims of pf_kind hand of each element id have the bounding box of what the
base file's geometry has for that element (the opening's reveal faces, the facade piece's instance; with a trailing * the walls of the volumes under the id: the box of a building without its roof and its gables), and nothing generated is left under it. Prints `<id> ok` per element and
WARNING-OK when the asset warns that the edit list is not the one that made the file. Exit 1 on any mismatch."""
import sys

import hou

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parents[2] / "polyfactory/scripts/python"))
from polyfactory.citygen.building import houdini  # noqa: E402

hou.hda.installFile(str(houdini.HDA))


def cook(f):
    node = hou.node("/obj").createNode("geo").createNode("pf_citygen_buildings")
    node.parm("buildings").set(f.replace("\\", "/"))
    node.parm("level").set("facade")
    return node, node.geometry()


def box(g, eid, kind=None, deep=False):
    """The box of the prims with this element id (deep: and every id under it)."""
    pts = []
    for p in g.prims():
        i = p.attribValue("pf_element_id")
        if (i == eid or deep and i.startswith(eid + "/v")) and (kind is None or p.attribValue("pf_kind") == kind) and (not deep or p.attribValue("pf_kind") == "wall"):
            bb = p.boundingBox()
            pts += [tuple(bb.minvec()), tuple(bb.maxvec())]
    return pts and ([min(q[i] for q in pts) for i in range(3)], [max(q[i] for q in pts) for i in range(3)])


(nb, gb), (nh, gh) = cook(sys.argv[1]), cook(sys.argv[2])
bad = 0
for eid in sys.argv[3:]:
    deep, eid = eid.endswith("*"), eid.rstrip("*")  # a trailing * is a building: the boxes of everything under it
    want, got = box(gb, eid, deep=deep), box(gh, eid, "hand")
    left = [p.attribValue("pf_element_id") for p in gh.prims() if p.attribValue("pf_kind") != "hand" and (p.attribValue("pf_element_id") + "/").startswith(eid + "/")]
    ok = bool(want) and bool(got) and not left and all(abs(a - b) < 1e-4 for a, b in zip(want[0] + want[1], got[0] + got[1]))
    print(eid, "ok" if ok else "FAIL want %s got %s left %s" % (want, got, left[:3]))
    bad += not ok
warn = lambda n: [w for m in (n,) + n.allSubChildren() for w in m.warnings()]
print("WARNING-OK" if any("edit list" in w for w in warn(nh)) and not any("edit list" in w for w in warn(nb)) else "no warning: %s / %s" % (warn(nh), warn(nb)))
sys.exit(1 if bad else 0)
