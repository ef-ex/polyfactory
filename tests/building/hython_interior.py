"""Scene checks of the interior level (BV7) of the shipped pf_citygen_buildings HDA, in a fresh hython session that saves nothing.

hython tests/building/hython_interior.py [--hda file] [--mutate name] <buildings.json> ...
Every file is cooked at the level interior. Prints the measured values per file and exits 1 if a check fails. The oracle is the buildings file (rooms,
partitions, walls, doors, stairs, holes) and plain geometry; no check reads the VEX. Each check names what it cannot see:

volume   The faces of each floor, landing, partition and structure wall (with the faces of its openings and doors) enclose the volume that the file gives:
         outline area * height less width * height * thickness of each opening and door. Cannot see: a hole of the right size in the wrong place (holes and leaves measure places).
holes    Sample points of every door aperture (3 across, 3 high, 0.02 m in from jambs and head, on both face planes of the wall) lie in no face of the wall. Cannot see: anything between the samples.
leaves   Every leaf door of the file has one box piece at the middle of the door with half sizes 0.02, half width, half height, and no door without a leaf has one.
         Cannot see: the hinge side and the swing (a leaf is a closed box).
treads   Every flight has one box per riser but the last, in order along the flight, at the file's centre and size (TOL), inside the well in plan.
         Cannot see: stringers (there are none) and the landing (the volume check has it).
slabs    The upward faces of a slab with a stair hole add up to the slab area less the well. Cannot see: where the hole lies (it is the file's hole).
rungs    The rungs of a ladder are as many as the file says. Cannot see: their spacing.
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import hou
import numpy as np

from polyfactory.citygen.building import houdini
from polyfactory.citygen.building import interior as it
from polyfactory.citygen.building.geom import inside, ring_dist, sarea

sys.path.insert(0, str(Path(__file__).parent))
from hython_construction import cook  # noqa: E402


def pieces(geo):
    """The box pieces (packed prims) as arrays: C centres, H half sizes (rows sorted by their own axes), and their element ids. A box is the packed bounds moved by its full transform."""
    C, H, ids, bounds = [], [], [], {}
    el = geo.primStringAttribValues("pf_element_id")
    for i, pr in enumerate(geo.prims()):
        if pr.type() != hou.primType.PackedGeometry:
            continue
        gid = pr.intrinsicValue("geometryid")
        if gid not in bounds:
            bb = pr.getEmbeddedGeometry().boundingBox()
            bounds[gid] = (np.array(bb.center()), np.array(bb.sizevec()) / 2)
        c0, h = bounds[gid]
        m = np.array(pr.fullTransform().asTupleOfTuples())
        R, t = m[:3, :3], m[3, :3]
        C.append(c0 @ R + t)
        H.append(h * np.linalg.norm(R, axis=1))
        ids.append(el[i])
    return {"C": np.array(C), "H": np.array(H), "pf_element_id": ids}, None

TOL = 2e-4  # m: the box of a packed prim is stored in float32
SAMPLES = 3


def verts(pr):
    return [np.array(x.point().position()) for x in pr.vertices()]


def signed_volume(prims):
    v = 0.0
    for pr in prims:
        P = verts(pr)
        for i in range(1, len(P) - 1):
            v += np.dot(P[0], np.cross(P[i], P[i + 1])) / 6.0
    return v


def on_face(pr, p):
    """True if the point lies on the polygon: coplanar to 1e-6 and inside it (even-odd rule in the plane, so a concave face and a face with bridged holes count right)."""
    P = verts(pr)
    n = np.cross(P[1] - P[0], P[2] - P[0])
    ln = np.linalg.norm(n)
    if ln == 0 or abs(np.dot(n / ln, p - P[0])) > 1e-6:
        return False
    ax = [i for i in range(3) if i != int(np.argmax(np.abs(n)))]
    q, V = p[ax], [v[ax] for v in P]
    inside = False
    for a, b in zip(V, V[1:] + V[:1]):
        if (a[1] > q[1]) != (b[1] > q[1]) and q[0] < a[0] + (q[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
            inside = not inside
    return inside


def check_building(b, by_el, P, boxes, errs, note):
    els = {e["id"]: e for e in b["elements"]}
    doors = [e for e in b["elements"] if e["kind"] == "door"]
    holes_of = defaultdict(list)
    for o in [e for e in b["elements"] if e["kind"] == "opening"] + doors:
        holes_of[o["parent"]].append(o)
    n_vol = n_hole = n_tread = 0
    for e in b["elements"]:
        if e["kind"] not in ("floor", "landing", "partition", "wall") or e["level"] == "construction":
            continue
        if e["kind"] == "wall" and e["role"] == "spine":
            continue
        t = e.get("thickness") if e["kind"] in ("wall", "partition") else None
        h = e["height"] if "height" in e else e["thickness"]
        hs = holes_of.get(e["id"], []) if t else []
        faces = list(by_el.get(e["id"], [])) + [p for o in hs for p in by_el.get(o["id"], [])]
        if not faces:
            errs.append("volume: %s has no faces" % e["id"])
            continue
        want = abs(sarea([tuple(p) for p in e["polygon"]])) * h - sum((o["u1"] - o["u0"]) * o["height"] * t for o in hs)
        got = abs(signed_volume(faces))
        n_vol += 1
        if abs(got - want) > 1e-6 * max(1.0, want) + 1e-6:
            errs.append("volume: %s encloses %.6f m3, the file gives %.6f" % (e["id"], got, want))
    for d in doors:
        w = els[d["parent"]]
        a0, u, m, t, L = it.faces(w)
        sh = it.shift_of(w)
        wf = by_el.get(w["id"], [])
        for i in range(SAMPLES):
            s = d["u0"] - sh + 0.02 + (d["u1"] - d["u0"] - 0.04) * (i + 0.5) / SAMPLES
            for zf in (0.1, 0.5, 0.9):
                z = d["z0"] + 0.02 + (d["height"] - 0.04) * zf
                for side in (0.0, t):  # the two faces of the wall: a point of the aperture on a face plane lies in no face of the wall
                    p = np.array([a0[0] + u[0] * s + m[0] * side, z, a0[1] + u[1] * s + m[1] * side])
                    if any(on_face(pr, p) for pr in wf):
                        errs.append("holes: the point %s of the aperture of %s lies in a face of %s" % (p.round(2), d["id"], w["id"]))
        n_hole += 1
    leaf = [d for d in doors if d["leaf"]]
    for d in doors:
        idx = boxes.get(d["id"], [])
        if not d["leaf"]:
            if idx:
                errs.append("leaves: %s has no leaf in the file but %d pieces" % (d["id"], len(idx)))
            continue
        if len(idx) != 1:
            errs.append("leaves: %s has %d pieces" % (d["id"], len(idx)))
            continue
        w = els[d["parent"]]
        a0, u, m, t, L = it.faces(w)
        s = (d["u0"] + d["u1"]) / 2 - it.shift_of(w)
        want = np.array([a0[0] + u[0] * s + m[0] * t / 2, d["z0"] + d["height"] / 2, a0[1] + u[1] * s + m[1] * t / 2])
        i = idx[0]
        if np.abs(P["C"][i] - want).max() > TOL or np.abs(np.sort(P["H"][i]) - np.sort([0.02, (d["u1"] - d["u0"]) / 2, d["height"] / 2])).max() > TOL:
            errs.append("leaves: %s is at %s with half sizes %s, the file gives %s" % (d["id"], P["C"][i].round(4), P["H"][i].round(4), want.round(4)))
    for fl in (e for e in b["elements"] if e["kind"] == "flight"):
        st = els[fl["parent"]]
        idx = boxes.get(fl["id"], [])
        if len(idx) != fl["risers"] - 1:
            errs.append("treads: %s has %d boxes, %d risers" % (fl["id"], len(idx), fl["risers"]))
            continue
        dr = np.array([fl["dir"][0], 0.0, fl["dir"][1]])
        idx = sorted(idx, key=lambda i: np.dot(P["C"][i], dr))
        well = [tuple(p) for p in st["well"]]
        for k, i in enumerate(idx, 1):
            c = P["C"][i]
            want_c = np.array([fl["a"][0] + fl["dir"][0] * fl["tread"] * (k - 0.5), fl["z0"] + k * fl["riser"] - 0.03, fl["a"][1] + fl["dir"][1] * fl["tread"] * (k - 0.5)])
            if np.abs(c - want_c).max() > TOL or np.abs(np.sort(P["H"][i]) - np.sort([0.03, fl["tread"] / 2, fl["width"] / 2])).max() > TOL:
                errs.append("treads: %s tread %d is at %s with half sizes %s, the file gives %s" % (fl["id"], k, c.round(4), P["H"][i].round(4), want_c.round(4)))
            if not (inside(well, (c[0], c[2])) or ring_dist((c[0], c[2]), well) < 1e-6):
                errs.append("treads: %s tread %d is outside the well" % (fl["id"], k))
            n_tread += 1
    for h in (e for e in b["elements"] if e["kind"] == "hole"):
        sl = els[h["parent"]]
        tops = 0.0
        for pr in by_el.get(sl["id"], []):
            P_ = verts(pr)
            if np.cross(P_[1] - P_[0], P_[2] - P_[0])[1] > 0:
                tops += abs(sarea([(p[0], p[2]) for p in P_]))
        want = abs(sarea([tuple(p) for p in sl["polygon"]])) - abs(sarea([tuple(p) for p in h["polygon"]]))
        if abs(tops - want) > 1e-6 * want + 1e-6:
            errs.append("slabs: %s has a top face of %.4f m2 around its hole, the file gives %.4f" % (sl["id"], tops, want))
    for lad in (e for e in b["elements"] if e["kind"] == "stair" and e["type"] == "ladder"):
        got = len(boxes.get(lad["id"], []))
        if got != lad["rungs"]:
            errs.append("rungs: %s has %d rungs, the file gives %d" % (lad["id"], got, lad["rungs"]))
    return n_vol, n_hole, len(leaf), n_tread


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hda", default=str(houdini.HDA))
    ap.add_argument("files", nargs="+")
    a = ap.parse_args()
    hou.hda.installFile(a.hda)
    errs = []
    for f in a.files:
        city = json.loads(Path(f).read_text(encoding="utf-8"))
        geo, secs, _, _, warns = cook(a.hda, f.replace("\\", "/"), "interior")
        n0 = len(errs)
        by_el = defaultdict(list)
        kinds, eids = geo.primStringAttribValues("pf_kind"), geo.primStringAttribValues("pf_element_id")
        for pr, k, e in zip(geo.prims(), kinds, eids):
            if pr.type() == hou.primType.Polygon and k != "glass":
                by_el[e].append(pr)
        P, _ = pieces(geo)
        boxes = defaultdict(list)
        for i, e in enumerate(P["pf_element_id"]):
            boxes[e].append(i)
        for b in city["buildings"]:
            if "interior" in b.get("levels", []):
                r = check_building(b, by_el, P, boxes, errs, print)
                print("%s %s: %d solids measured, %d door apertures sampled, %d leaves, %d treads, cooked in %.2f s" % (Path(f).name, b["id"], *r[:1], r[1], r[2], r[3], secs))
        for e in errs[n0:]:
            print("FAIL " + e)
    print("%d failures" % len(errs))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
