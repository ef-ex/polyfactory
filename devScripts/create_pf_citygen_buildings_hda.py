"""Create `pf_citygen_buildings`, the geometry of a citygen v2 buildings file (milestone BV3a), as a SOP HDA.

    hython devScripts/create_pf_citygen_buildings_hda.py [out.hda]

Plan: ideas/citygen_buildings.md section 0. Two parameters: the buildings file and the level to show (mass, structure, shell).

    src [null] -> p64 [attribcast P to 64 bit] -> schema [detail wrangle] -> read [python]
      -> solids [blast] -> build [prim wrangle]                                   closed prisms, walls with holes, slab plates, glass
      -> roofs [blast] -> route [prim wrangle] -> gables [blast] -> gable [prim wrangle]       gable roofs on rectangles
                                               -> hips [blast] -> cells [detail wrangle] -> skeleton [polyexpand2d] -+
                                                                                       -> eaves [prim wrangle] ------+-> merge -> weld [fuse] -> raise [point wrangle] -> faces [prim wrangle]
      -> all [merge] -> clean_attribs -> clean_groups -> OUT

read is the one Python step (polyfactory.citygen.building.houdini.marshal): VEX cannot read JSON. Every other step is VEX or a native node and runs once
over all buildings. The hip roof is the straight skeleton of polyexpand2d raised by its edge distance times tan(pitch), as the August pf_cap.vfl did;
each roof is moved into a cell of its own first, so that roofs that touch (row houses) do not share a skeleton. P is 64 bit.
"""
import os
import sys
from pathlib import Path

import hou

ROOT = Path(__file__).resolve().parents[1] / "polyfactory"
sys.path.insert(0, str(ROOT / "scripts/python"))
HDA_PATH = (sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "otls/pf_citygen_buildings.hda")).replace("\\", "/")  # another file: a mutation run

READ = """import os, sys
import hou
# The package lies next to the asset (<root>/otls/this.hda, <root>/scripts/python) or under $POLYFACTORY. No PYTHONPATH needed.
_lib = hou.pwd().parent().type().definition().libraryFilePath()
_env = os.environ.get("POLYFACTORY")
_tried = [os.path.join(os.path.dirname(os.path.dirname(_lib)), "scripts", "python")] + ([os.path.join(_env, "scripts", "python")] if _env else [])
for _p in _tried:
    if os.path.isfile(os.path.join(_p, "polyfactory", "citygen", "building", "__init__.py")):
        if _p not in sys.path:
            sys.path.append(_p)
        break
try:
    from polyfactory.citygen.building import houdini
except ImportError as e:
    raise hou.NodeError("pf_citygen_buildings cannot import polyfactory.citygen.building (%s). Looked in: %s%s" % (e, ", ".join(_tried), "" if _env else " ($POLYFACTORY is not set)"))
houdini.sop(hou.pwd())
"""

HELP = '''= CityGen Buildings =

#icon: SOP/polyextrude

"""Builds the geometry of a citygen buildings file: masses, walls and slabs, or the shell with windows, doors and roofs."""

The asset reads one buildings file (buildings.json, made by `python -m polyfactory.citygen.building build`). It has no inputs.

It writes closed solids and faces in metres, Y up (the file's x and z are Houdini's x and z):
* Mass: one closed box per storey.
* Structure: every wall and every slab as a closed solid with its thickness (spine and cross walls too). No roof.
* Shell: the outer walls with a hole per opening (with reveal faces), a glass pane 0.1 m behind the outer face of each window, the slabs as floor and
  ceiling faces, and the roofs: gable on a rectangle, hip (straight skeleton) on any other outline, courtyards included.

Every face has the prim attributes `pf_building_id`, `pf_element_id` (the element of the file it belongs to), `pf_kind` (volume, wall, slab, opening,
glass, roof; a gable triangle is wall with the roof id), `pf_storey` (int, 0 for roofs) and `pf_style`.

The asset finds its Python package next to the asset file (`<root>/otls`, `<root>/scripts/python`) or under `$POLYFACTORY`.

@parameters

Buildings File:
    The buildings.json to build.

Level:
    Which level of the description to show: mass, structure or shell.
'''

SCHEMA = """// The attributes, declared here so that the numbers are 64 bit (an attribute made in Python is 32 bit).
float f[];
string t[];
int n[];
string num[] = {"_z0", "_h", "_pitch", "_eave"};
string str[] = {"pf_building_id", "pf_element_id", "pf_kind", "pf_style", "_kind", "_family"};
string ints[] = {"pf_storey", "_rid", "_nholes"};
foreach (string k; num) addprimattrib(0, k, 0.0);
foreach (string k; str) addprimattrib(0, k, "");
foreach (string k; ints) addprimattrib(0, k, 0);
addprimattrib(0, "_off", {0.0, 0.0, 0.0});
addprimattrib(0, "_holes", f);
addprimattrib(0, "_ridge", f);
addprimattrib(0, "_oids", t);
addprimattrib(0, "_glass", n);
addprimattrib(0, "_abut", n);
"""

LIB = r"""
#define UP set(0.0, 1.0, 0.0)

// A polygon on the points pts (positions pos) whose front faces `out`. Houdini's front is the side where the points run clockwise, so its normal is
// minus the right-hand (Newell) normal of the point order.
int face(int pts[]; vector pos[]; vector out) {
    vector n = 0;
    int m = len(pos);
    for (int i = 0; i < m; i++) {
        vector a = pos[i];
        vector b = pos[(i + 1) % m];
        n += set((a.y - b.y) * (a.z + b.z), (a.z - b.z) * (a.x + b.x), (a.x - b.x) * (a.y + b.y));
    }
    int vs[] = pts;
    if (dot(n, out) > 0) vs = reverse(vs);
    return addprim(0, "poly", vs);
}

void tag(int pr; string kind; string eid; int storey; string bid; string sty) {
    setprimattrib(0, "pf_kind", pr, kind);
    setprimattrib(0, "pf_element_id", pr, eid);
    setprimattrib(0, "pf_storey", pr, storey);
    setprimattrib(0, "pf_building_id", pr, bid);
    setprimattrib(0, "pf_style", pr, sty);
}

// The polygon on the points G[idx], facing out.
int fi(int idx[]; int G[]; vector GP[]; vector out) {
    int pts[];
    vector pos[];
    foreach (int k; idx) {
        append(pts, G[k]);
        append(pos, GP[k]);
    }
    return face(pts, pos, out);
}

// Sorted, without values closer than 1e-9 to the one before.
function float[] uniq(float xs[]) {
    float s[] = sort(xs);
    float out[];
    foreach (float x; s)
        if (len(out) == 0 || x - out[-1] > 1e-9) append(out, x);
    return out;
}

int at(float xs[]; float x) {
    for (int i = 0; i < len(xs); i++)
        if (abs(xs[i] - x) <= 1e-9) return i;
    return -1;
}
"""

BUILD = LIB + r"""
// One run over the prims of the levels' solids. solid: a closed prism of the outline from _z0 to _z0 + _h. plate: only its bottom and top face (a slab
// in the shell, whose sides would lie on the outer face of the walls). wall: the quad [a, b, en, st] of a wall (outer face a to b, inner face en to st,
// mitred ends) as a closed solid with a hole per opening (_holes: u0, u1, bottom, top per opening along the wall line from a), the reveal faces of each
// hole, and a glass pane GLASS m behind the outer face of each window. The faces of a wall are cut on a grid of all hole edges, so every edge is shared
// by exactly two faces.

#define GLASS 0.1

int inhole(float H[]; float u; float z) {
    for (int h = 0; h < len(H); h += 4)
        if (u > H[h] && u < H[h + 1] && z > H[h + 2] && z < H[h + 3]) return 1;
    return 0;
}

void prism(vector V[]; float z0; float z1; int sides; string kind; string eid; int st; string bid; string sty) {
    int m = len(V);
    int lo[], hi[];
    vector pl[], ph[];
    for (int i = 0; i < m; i++) {
        vector a = set(V[i].x, z0, V[i].z);
        vector b = set(V[i].x, z1, V[i].z);
        append(pl, a);
        append(ph, b);
        append(lo, addpoint(0, a));
        append(hi, addpoint(0, b));
    }
    tag(face(lo, pl, -UP), kind, eid, st, bid, sty);
    tag(face(hi, ph, UP), kind, eid, st, bid, sty);
    if (!sides) return;
    for (int i = 0; i < m; i++) {
        int j = (i + 1) % m;
        vector d = V[j] - V[i];
        int q[];
        vector qp[];
        append(q, lo[i]); append(q, lo[j]); append(q, hi[j]); append(q, hi[i]);
        append(qp, pl[i]); append(qp, pl[j]); append(qp, ph[j]); append(qp, ph[i]);
        tag(face(q, qp, set(d.z, 0.0, -d.x)), kind, eid, st, bid, sty);  // right of a counter-clockwise outline (x right, z up) is outside
    }
}

void holed(vector V[]; float z0; float z1; float H[]; string oids[]; int glass[]; string eid; int st; string bid; string sty) {
    vector a = V[0], b = V[1], en = V[2], sp = V[3];
    float L = length(b - a);
    vector u = (b - a) / L;
    vector m = set(-u.z, 0.0, u.x);  // from the outer face into the wall
    float t = dot(sp - a, m);
    float uo[], ui[], zz[];
    append(uo, 0.0); append(uo, L);
    append(ui, dot(sp - a, u)); append(ui, dot(en - a, u));
    append(zz, z0); append(zz, z1);
    for (int h = 0; h < len(H); h += 4) {
        append(uo, H[h]); append(uo, H[h + 1]);
        append(ui, H[h]); append(ui, H[h + 1]);
        append(zz, H[h + 2]); append(zz, H[h + 3]);
    }
    uo = uniq(uo);
    ui = uniq(ui);
    zz = uniq(zz);
    int nz = len(zz), no = len(uo), ni = len(ui), base = no * nz;
    int G[];
    vector GP[];
    for (int i = 0; i < no; i++)
        for (int j = 0; j < nz; j++) {
            vector p = a + u * uo[i] + set(0.0, zz[j], 0.0);
            append(GP, p);
            append(G, addpoint(0, p));
        }
    for (int i = 0; i < ni; i++)
        for (int j = 0; j < nz; j++) {
            vector p = a + u * ui[i] + m * t + set(0.0, zz[j], 0.0);
            append(GP, p);
            append(G, addpoint(0, p));
        }
    // the outer and the inner face: the grid cells outside the holes
    for (int side = 0; side < 2; side++) {
        float us[] = side ? ui : uo;
        int o = side ? base : 0;
        for (int i = 0; i + 1 < len(us); i++)
            for (int j = 0; j + 1 < nz; j++) {
                if (inhole(H, (us[i] + us[i + 1]) / 2, (zz[j] + zz[j + 1]) / 2)) continue;
                int q[];
                append(q, o + i * nz + j); append(q, o + (i + 1) * nz + j); append(q, o + (i + 1) * nz + j + 1); append(q, o + i * nz + j + 1);
                tag(fi(q, G, GP, side ? m : -m), "wall", eid, st, bid, sty);
            }
    }
    // the reveals of each hole and its glass
    for (int h = 0; h < len(H); h += 4) {
        string oid = oids[h / 4];
        int o0 = at(uo, H[h]), o1 = at(uo, H[h + 1]), i0 = at(ui, H[h]), i1 = at(ui, H[h + 1]), jb = at(zz, H[h + 2]), jt = at(zz, H[h + 3]);
        for (int k = 0; k < 2; k++) {  // the jambs: left faces +u, right faces -u
            int oc = k ? o1 : o0, ic = k ? i1 : i0;
            int q[];
            for (int j = jb; j <= jt; j++) append(q, oc * nz + j);
            for (int j = jt; j >= jb; j--) append(q, base + ic * nz + j);
            tag(fi(q, G, GP, k ? -u : u), "opening", oid, st, bid, sty);
        }
        for (int k = 0; k < 2; k++) {  // the sill faces up, the head faces down
            int j = k ? jt : jb;
            int q[];
            for (int i = o0; i <= o1; i++) append(q, i * nz + j);
            for (int i = i1; i >= i0; i--) append(q, base + i * nz + j);
            tag(fi(q, G, GP, k ? -UP : UP), "opening", oid, st, bid, sty);
        }
        if (glass[h / 4]) {
            int q[];
            vector qp[];
            float cu[] = {0.0, 1.0, 1.0, 0.0};
            float cz[] = {0.0, 0.0, 1.0, 1.0};
            for (int c = 0; c < 4; c++) {
                vector p = a + u * H[h + int(cu[c])] + m * GLASS + set(0.0, H[h + 2 + int(cz[c])], 0.0);
                append(qp, p);
                append(q, addpoint(0, p));
            }
            tag(face(q, qp, -m), "glass", oid, st, bid, sty);
        }
    }
    // the two ends (mitre faces), facing away from the middle of the wall
    vector mid = (a + b + en + sp) / 4;
    for (int k = 0; k < 2; k++) {
        int oc = k ? no - 1 : 0, ic = k ? ni - 1 : 0;
        vector p = k ? b : a, w = k ? en : sp;
        vector n = cross(w - p, UP);
        if (dot(n, mid - p) > 0) n = -n;
        int q[];
        for (int j = 0; j < nz; j++) append(q, oc * nz + j);
        for (int j = nz - 1; j >= 0; j--) append(q, base + ic * nz + j);
        tag(fi(q, G, GP, n), "wall", eid, st, bid, sty);
    }
    // the bottom and the top
    for (int k = 0; k < 2; k++) {
        int j = k ? nz - 1 : 0;
        int q[];
        for (int i = 0; i < no; i++) append(q, i * nz + j);
        for (int i = ni - 1; i >= 0; i--) append(q, base + i * nz + j);
        tag(fi(q, G, GP, k ? UP : -UP), "wall", eid, st, bid, sty);
    }
}

string bid = s@pf_building_id, sty = s@pf_style, eid = s@pf_element_id, what = s@_kind;
int src[] = primpoints(0, @primnum);
vector V[];
foreach (int p; src) {
    vector q = point(0, "P", p);
    append(V, set(q.x, 0.0, q.z));
}
if (what == "wall") {
    holed(V, f@_z0, f@_z0 + f@_h, f[]@_holes, s[]@_oids, i[]@_glass, eid, i@pf_storey, bid, sty);
} else {
    float sa = 0;
    for (int i = 0; i < len(V); i++) sa += V[i].x * V[(i + 1) % len(V)].z - V[(i + 1) % len(V)].x * V[i].z;
    if (sa < 0) V = reverse(V);
    prism(V, f@_z0, f@_z0 + f@_h, what == "solid", s@pf_kind, eid, i@pf_storey, bid, sty);
}
removeprim(0, @primnum, 1);
"""

ROUTE = r"""// A gable roof needs a rectangle without courtyard; any other outline of a gable family gets the hip roof (straight skeleton).
if (s@_kind == "roof" && s@_family == "gable" && i@_nholes == 0) {
    int src[] = primpoints(0, @primnum);
    int ok = len(src) == 4;
    for (int k = 0; ok && k < 4; k++) {
        vector p0 = point(0, "P", src[k]);
        vector p1 = point(0, "P", src[(k + 1) % 4]);
        vector p2 = point(0, "P", src[(k + 2) % 4]);
        if (abs(dot(normalize(p1 - p0), normalize(p2 - p1))) > 1e-6) ok = 0;
    }
    if (ok) setprimgroup(0, "_gable", @primnum, 1);
}
"""

GABLE = LIB + r"""
// A gable roof on a rectangle: two slopes at the pitch from the eaves (parallel to the ridge direction) to the ridge in the middle, with the eave
// overhang beyond the walls and the same overhang (verge) beyond each gable end, and a gable triangle in the plane of each end wall. The roof passes
// through the top of the walls (_z0) at their outer face. Along an edge in _abut (a taller part of the building stands there) there is no overhang
// and no gable. Each slope is cut on the grid of the eave, wall and ridge lines and the gable planes, so the gable triangles share their edges.
string bid = s@pf_building_id, sty = s@pf_style, eid = s@pf_element_id;
int src[] = primpoints(0, @primnum);
vector V[];
foreach (int p; src) {
    vector q = point(0, "P", p);
    append(V, set(q.x, 0.0, q.z));
}
float rr[] = f[]@_ridge;
vector r = normalize(set(rr[0], 0.0, rr[1]));
vector c = set(-r.z, 0.0, r.x);
float s0 = 1e18, s1 = -1e18, t0 = 1e18, t1 = -1e18;
foreach (vector p; V) {
    s0 = min(s0, dot(p, r)); s1 = max(s1, dot(p, r));
    t0 = min(t0, dot(p, c)); t1 = max(t1, dot(p, c));
}
float e = f@_eave;
float v0 = e, v1 = e, ea = e, eb = e;
int g0 = 1, g1 = 1;
int ab[] = i[]@_abut;
foreach (int k; ab) {
    vector p = V[k], w = V[(k + 1) % len(V)];
    if (abs(dot(p - w, r)) < 1e-6) {  // an end edge, across the ridge
        if (abs(dot(p, r) - s0) < 1e-6) { v0 = 0; g0 = 0; } else { v1 = 0; g1 = 0; }
    } else {
        if (abs(dot(p, c) - t0) < 1e-6) ea = 0; else eb = 0;
    }
}
float tp = tan(radians(f@_pitch)), z = f@_z0, tm = (t0 + t1) / 2;
float cs[] = uniq(array(s0 - v0, s0, s1, s1 + v1));
float ra[] = uniq(array(t0 - ea, t0, tm));
float rb[] = reverse(uniq(array(tm, t1, t1 + eb)));  // from the eave at t1 + eb to the ridge
int G[];
vector GP[];
int nc = len(cs), na = len(ra), nb = len(rb);
for (int i = 0; i < nc; i++) {
    for (int j = 0; j < na; j++) {
        vector p = r * cs[i] + c * ra[j] + set(0.0, z + (ra[j] - t0) * tp, 0.0);
        append(GP, p);
        append(G, addpoint(0, p));
    }
}
for (int i = 0; i < nc; i++) {
    for (int j = 0; j < nb - 1; j++) {  // the ridge row is side A's
        vector p = r * cs[i] + c * rb[j] + set(0.0, z + (t1 - rb[j]) * tp, 0.0);
        append(GP, p);
        append(G, addpoint(0, p));
    }
}
int base = nc * na;
for (int side = 0; side < 2; side++) {
    int n = side ? nb : na;
    for (int i = 0; i + 1 < nc; i++)
        for (int j = 0; j + 1 < n; j++) {
            int q[];
            for (int k = 0; k < 4; k++) {
                int ii = i + (k == 1 || k == 2), jj = j + (k >= 2);
                append(q, side ? (jj == nb - 1 ? ii * na + na - 1 : base + ii * (nb - 1) + jj) : ii * na + jj);
            }
            tag(fi(q, G, GP, UP), "roof", eid, 0, bid, sty);
        }
}
for (int k = 0; k < 2; k++) {
    if (!(k ? g1 : g0)) continue;
    int i = at(cs, k ? s1 : s0);
    int q[];
    append(q, i * na + at(ra, t0));
    append(q, i * na + na - 1);
    append(q, base + i * (nb - 1) + at(rb, t1));
    tag(fi(q, G, GP, k ? r : -r), "wall", eid, 0, bid, sty);
}
removeprim(0, @primnum, 1);
"""

CELLS = r"""#define SLOW 1e-4  // 1e-5 and below: polyexpand2d fails to triangulate (measured on the row of four)
// Each hip roof (its outline and courtyards, one _rid) moves into a cell of its own, D apart, so that roofs that touch do not share one straight
// skeleton. _off is the move; raise takes it back. Cells near the origin also keep polyexpand2d's float32 skeleton points close (3e-5 m at 500 m).
int np = nprimitives(0), nr = 0;
for (int pr = 0; pr < np; pr++) {
    int rid = prim(0, "_rid", pr);
    nr = max(nr, rid + 1);
}
float lx[], lz[], hx[], hz[];
resize(lx, nr); resize(lz, nr); resize(hx, nr); resize(hz, nr);
for (int k = 0; k < nr; k++) { lx[k] = 1e18; lz[k] = 1e18; hx[k] = -1e18; hz[k] = -1e18; }
for (int pr = 0; pr < np; pr++) {
    int rid = prim(0, "_rid", pr);
    foreach (int pt; primpoints(0, pr)) {
        vector p = point(0, "P", pt);
        lx[rid] = min(lx[rid], p.x); hx[rid] = max(hx[rid], p.x);
        lz[rid] = min(lz[rid], p.z); hz[rid] = max(hz[rid], p.z);
    }
}
int cell[];
resize(cell, nr);
int nc = 0;
float D = 0;
for (int k = 0; k < nr; k++) {
    cell[k] = lx[k] < 1e17 ? nc++ : -1;
    if (cell[k] >= 0) D = max(D, max(hx[k] - lx[k], hz[k] - lz[k]));
}
D += 20.0;
int C = max(1, int(ceil(sqrt(float(nc)))));
// The speed of each edge for a weighted straight skeleton (vertex k starts edge k): SLOW on the edges in _abut, so that the roof face of such an
// edge stands vertical, a gable against the taller part or the neighbour, instead of a hip. polyexpand2d reads 0 as 1, so not 0.
addvertexattrib(0, "_speed", 1.0);
for (int pr = 0; pr < np; pr++) {
    int ab[] = prim(0, "_abut", pr);
    string kind = prim(0, "_kind", pr);
    if (kind == "roof")
        foreach (int k; ab) setvertexattrib(0, "_speed", pr, k, SLOW);
}
for (int pr = 0; pr < np; pr++) {
    int rid = prim(0, "_rid", pr);
    vector off = set((cell[rid] % C) * D - lx[rid], 0.0, (cell[rid] / C) * D - lz[rid]);
    setprimattrib(0, "_off", pr, off);
    foreach (int pt; primpoints(0, pr)) {
        vector p = point(0, "P", pt);
        setpointattrib(0, "P", pt, set(p.x + off.x, 0.0, p.z + off.z));
    }
}
"""

EAVES = r"""// The overhang of a hip roof: per outline edge a strip from the edge out to the eave line _eave away (0 on the edges in _abut), mitred with its
// neighbours. Right of each edge is outside the roof (outlines counter-clockwise, courtyards clockwise, x right and z up). _edgedist is 0 on the
// edge and minus the overhang on the eave, so raise puts the strip in the plane of its roof face. Only the strips leave this node.
addvertexattrib(0, "_edgedist", 0.0);
addprimattrib(0, "_edgespeed", 1.0);
int src[] = primpoints(0, @primnum);
int m = len(src);
vector V[];
foreach (int p; src) {
    vector q = point(0, "P", p);
    append(V, set(q.x, 0.0, q.z));
}
int ab[] = i[]@_abut;
float E[];
for (int k = 0; k < m; k++) append(E, (s@_kind == "roof" && find(ab, k) >= 0) ? 0.0 : f@_eave);
vector M[];
for (int k = 0; k < m; k++) {  // the mitre point at V[k], between edge k - 1 and edge k
    int h = (k + m - 1) % m;
    vector d0 = normalize(V[k] - V[h]), d1 = normalize(V[(k + 1) % m] - V[k]);
    vector p0 = V[k] + set(d0.z, 0.0, -d0.x) * E[h], p1 = V[k] + set(d1.z, 0.0, -d1.x) * E[k];
    float den = d0.x * d1.z - d0.z * d1.x;
    append(M, abs(den) < 1e-9 ? p1 : p0 + d0 * (((p1.x - p0.x) * d1.z - (p1.z - p0.z) * d1.x) / den));
}
for (int k = 0; k < m; k++) {
    if (E[k] <= 1e-9) continue;
    int j = (k + 1) % m;
    int q[];
    append(q, addpoint(0, V[k])); append(q, addpoint(0, V[j])); append(q, addpoint(0, M[j])); append(q, addpoint(0, M[k]));
    int pr = addprim(0, "poly", q);
    float d[] = array(0.0, 0.0, -E[k], -E[k]);
    for (int v = 0; v < 4; v++) setvertexattrib(0, "_edgedist", pr, v, d[v]);
    setprimattrib(0, "_rid", pr, i@_rid);
    setprimattrib(0, "_edgespeed", pr, 1.0);
    setprimattrib(0, "_z0", pr, f@_z0);
    setprimattrib(0, "_pitch", pr, f@_pitch);
    setprimattrib(0, "_off", pr, v@_off);
    setprimattrib(0, "pf_building_id", pr, s@pf_building_id);
    setprimattrib(0, "pf_element_id", pr, s@pf_element_id);
    setprimattrib(0, "pf_style", pr, s@pf_style);
}
removeprim(0, @primnum, 1);
"""

RAISE = r"""// y = the wall top _z0 plus the time of the wavefront times tan(pitch) (pf_cap.vfl of August: the straight skeleton is the constant-pitch roof),
// then back out of the cell. The time is the edge distance over the edge speed (polyexpand2d's help), the same for every vertex of a point.
int v = pointvertex(0, @ptnum);
int pr = vertexprim(0, v);
float sp = prim(0, "_edgespeed", pr);
float d = vertex(0, "_edgedist", v) / sp;
float z0 = prim(0, "_z0", pr);
float pitch = prim(0, "_pitch", pr);
vector off = prim(0, "_off", pr);
vector q = @P;
// A slow edge's face leans by its speed times the time (1e-4 x 10 m = 1 mm): a point of such a face goes back onto the vertical plane of its edge.
foreach (int w; pointvertices(0, @ptnum)) {
    int f = vertexprim(0, w);
    if (prim(0, "_edgespeed", f) >= 0.5) continue;
    vector e[];
    foreach (int x; primvertices(0, f))
        if (vertex(0, "_edgedist", x) == 0.0) {
            vector y = point(0, "P", vertexpoint(0, x));
            append(e, y);
        }
    if (len(e) < 2) continue;
    vector t = normalize(set(e[1].x - e[0].x, 0.0, e[1].z - e[0].z));
    q = e[0] + t * dot(q - e[0], t);
    break;
}
@P = set(q.x - off.x, z0 + d * tan(radians(pitch)), q.z - off.z);
"""

FACES = r"""// polyexpand2d repeats a point where the wavefront collapses: each face is made again without repeats, facing up, as a roof face.
int pts[] = primpoints(0, @primnum);
int keep[];
foreach (int p; pts)
    if (len(keep) == 0 || keep[-1] != p) append(keep, p);
while (len(keep) > 1 && keep[0] == keep[-1]) pop(keep);
if (len(keep) >= 3) {
    vector n = 0;
    int m = len(keep);
    for (int i = 0; i < m; i++) {
        vector a = point(0, "P", keep[i]);
        vector b = point(0, "P", keep[(i + 1) % m]);
        n += set((a.y - b.y) * (a.z + b.z), (a.z - b.z) * (a.x + b.x), (a.x - b.x) * (a.y + b.y));
    }
    if (length(n) > 1e-12) {
        if (n.y > 0) keep = reverse(keep);
        int pr = addprim(0, "poly", keep);
        setprimattrib(0, "pf_kind", pr, f@_edgespeed < 0.5 ? "wall" : "roof");  // the face of a slow edge is a vertical gable
        setprimattrib(0, "pf_element_id", pr, s@pf_element_id);
        setprimattrib(0, "pf_building_id", pr, s@pf_building_id);
        setprimattrib(0, "pf_style", pr, s@pf_style);
        setprimattrib(0, "pf_storey", pr, 0);
    }
}
removeprim(0, @primnum, 0);
"""


def node(net, kind, name, src=None, **parms):
    n = net.createNode(kind, name)
    if src is not None:
        n.setInput(0, src)
    for k, v in parms.items():
        n.parm(k).set(v)
    return n


def wrangle(net, name, src, code, cls):
    w = node(net, "attribwrangle", name, src, snippet=code, vex_precision="64")
    w.parm("class").set(cls)  # 0 detail, 1 primitive, 2 point
    return w


if os.path.exists(HDA_PATH):
    os.remove(HDA_PATH)
geo = hou.node("/obj").createNode("geo", "_build_pf_citygen_buildings")
sub = geo.createNode("subnet", "pf_citygen_buildings")
hda = sub.createDigitalAsset(name="pf_citygen_buildings", hda_file_name=HDA_PATH, description="CityGen Buildings",
                             min_num_inputs=0, max_num_inputs=0, version="1.0")
hda.allowEditingOfContents()
defn = hda.type().definition()
defn.setIcon("SOP_polyextrude")
defn.addSection("HelpText", HELP)

src = node(hda, "null", "src")
p64 = node(hda, "attribcast", "p64", src, attribs1="P", precision1="fpreal64")
schema = wrangle(hda, "schema", p64, SCHEMA, 0)
read = node(hda, "python", "read", schema, python=READ)
read.setComment("The one Python step: VEX cannot read JSON. Marshalling only, see polyfactory.citygen.building.houdini.")
solids = node(hda, "blast", "solids", read, group="@_kind=roof @_kind=hole", grouptype=4)
build = wrangle(hda, "build", solids, BUILD, 1)
roofs = node(hda, "blast", "roofs", read, group="@_kind=roof @_kind=hole", grouptype=4, negate=True)
route = wrangle(hda, "route", roofs, ROUTE, 1)
gables = node(hda, "blast", "gables", route, group="_gable", grouptype=4, negate=True)
gable = wrangle(hda, "gable", gables, GABLE, 1)
hips = node(hda, "blast", "hips", route, group="_gable", grouptype=4)
cells = wrangle(hda, "cells", hips, CELLS, 0)
skel = node(hda, "polyexpand2d", "skeleton", cells, planepossrc=1, output=1, sidedetermination=2, outputinside=1, outputoutside=0,
            doedgedistattrib=1, edgedistattrib="_edgedist", uselocalinsidescale=1, localinsidescale="_speed", doedgespeedattrib=1,
            edgespeedattrib="_edgespeed")
skel.parm("offset").setExpression('bbox(opinputpath(".", 0), D_XSIZE) + bbox(opinputpath(".", 0), D_ZSIZE) + 1')
eaves = wrangle(hda, "eaves", cells, EAVES, 1)
both = hda.createNode("merge", "hip_parts")
both.setInput(0, skel)
both.setInput(1, eaves)
weld = node(hda, "fuse::2.0", "weld", both, tol3d=1e-3, deldegen=0, delunusedpoints=1)
rise = wrangle(hda, "raise", weld, RAISE, 2)
faces = wrangle(hda, "faces", rise, FACES, 1)
allm = hda.createNode("merge", "all")
for k, n in enumerate((build, gable, faces)):
    allm.setInput(k, n)
clean = node(hda, "attribdelete", "clean_attribs", allm, ptdel="_*", vtxdel="_*", primdel="_*", dtldel="_*")
groups = node(hda, "groupdelete", "clean_groups", clean, group1="_*")
out = node(hda, "output", "OUT", groups)
out.setDisplayFlag(True)
out.setRenderFlag(True)
hda.layoutChildren()

ptg = hou.ParmTemplateGroup()
f = hou.StringParmTemplate("buildings", "Buildings File", 1, string_type=hou.stringParmType.FileReference, file_type=hou.fileType.Any)
f.setHelp("The buildings.json to build (python -m polyfactory.citygen.building build ...).")
f.setTags({"filechooser_pattern": "*.json"})
ptg.append(f)
lv = hou.MenuParmTemplate("level", "Level", ("mass", "structure", "shell"), ("Mass", "Structure", "Shell"), default_value=2)
lv.setHelp("Which level of the description to show: mass (storey boxes), structure (walls and slabs) or shell (walls with openings, glass, slabs, roofs).")
ptg.append(lv)
defn.setParmTemplateGroup(ptg)
opts = defn.options()
opts.setUnlockNewInstances(False)
defn.setOptions(opts)
defn.save(HDA_PATH, template_node=hda)
hda.destroy()
geo.destroy()

back = hou.hda.definitionsInFile(HDA_PATH)[0]
assert back.parmTemplateGroup().find("buildings") and back.parmTemplateGroup().find("level"), "parameters missing"
assert "CityGen Buildings" in back.sections()["HelpText"].contents(), "help card missing"
print("[pf_citygen_buildings] created: " + HDA_PATH)
