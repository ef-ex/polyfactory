"""Create `pf_citygen_buildings`, the geometry of a citygen v2 buildings file (milestone BV3a), as a SOP HDA.

    hython devScripts/create_pf_citygen_buildings_hda.py [out.hda]

Plan: ideas/citygen_buildings.md section 0. Two parameters: the buildings file and the level to show (mass, structure, shell).

    src [null] -> p64 [attribcast P to 64 bit] -> schema [detail wrangle] -> read [python]
      -> solids [blast] -> build [prim wrangle]                                   closed prisms, walls with holes, slab plates, glass
      -> roofs [blast] -> route [prim wrangle] -> gables [blast] -> gable [prim wrangle]       gable roofs on rectangles
                                               -> hips [blast] -> hip [prim wrangle]          hip roofs on any other outline
      -> all [merge] -> clean_attribs -> clean_groups -> OUT

read is the one Python step (polyfactory.citygen.building.houdini.marshal): VEX cannot read JSON. Every other step is VEX or a native node and runs once
over all buildings. The hip roof is a weighted straight skeleton made in VEX in 64 bit (an _abut edge has weight 0, a vertical fire wall), raised by
its time times tan(pitch), as the August pf_cap.vfl did with polyexpand2d. polyexpand2d is not used: its weighted skeleton failed to triangulate or
gave wrong faces on outlines with several abut edges (BV3a audit B1, M1), and it makes float32 points. P is 64 bit.
"""
import os
import sys
from pathlib import Path

import hou

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pf_citygen_construction_vex import BOXES, BRICKS, CONNECT, CRUMBS, FRAME, MEMBERS, RMAX, UNROOF  # noqa: E402  (the construction level, BV6)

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

Edit List:
    The edit list (.buildings_edits.json) that made the buildings file. Empty: the one next to a .buildings.json file. The node warns if the file was made with another list.
    An element with a `replace` in the file (edit op replace) is built from its .obj file, placed by the stored matrix, with the element's id and pf_kind hand.
'''

SCHEMA = """// The attributes, declared here so that the numbers are 64 bit (an attribute made in Python is 32 bit).
float f[];
string t[];
int n[];
string num[] = {"_z0", "_h", "_pitch", "_eave", "_u", "_w", "_course", "_slope", "_depth", "_dens", "_mt", "_jt"};
string str[] = {"pf_building_id", "pf_element_id", "pf_kind", "pf_style", "pf_part", "pf_proto", "_kind", "_family", "_solid", "_mat", "_role", "_ftype"};
string ints[] = {"pf_storey", "_rid", "_nholes", "_np"};
foreach (string k; num) addprimattrib(0, k, 0.0);
foreach (string k; str) addprimattrib(0, k, "");
foreach (string k; ints) addprimattrib(0, k, 0);
addprimattrib(0, "_off", {0.0, 0.0, 0.0});
string vec[] = {"_cw", "_cd", "_a", "_b", "_in", "_unit", "_sec", "_up"};
foreach (string k; vec) addprimattrib(0, k, {0.0, 0.0, 0.0});
string arr[] = {"_prof", "_pd", "_nd", "_gaps", "_c", "_rows", "_sold", "_eaves", "_strips", "_fp"};
foreach (string k; arr) addprimattrib(0, k, f);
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
        if (glass[h / 4] == 2) continue;  // a replaced opening (edit op replace): the hole stays, the hand-made geometry fills it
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
        if (glass[h / 4] == 1) {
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

HIP = LIB + r"""
// The hip roof of every outline that is not a gable rectangle: a weighted straight skeleton, made here in 64 bit, one run over the roof prims (the
// courtyards are the prims of kind hole with the same _rid). Every edge moves inward at speed 1 (weight 1). An edge in _abut stays (weight 0), so its
// face is a vertical gable, a fire wall. The height of a point is the wall top _z0 plus its time times tan(pitch) (the method of the August
// pf_cap.vfl). The wavefront is simulated event by event (Felkel and Obdrzalek 1998, with weights as in Biedl et al. 2015): an edge that shrinks to
// a point (edge event, it wins ties) or a reflex vertex that hits an edge (split event). Special cases: a vertex between two antiparallel edges (a
// spike) slides to the nearer neighbour at once; two parallel edges of weights 1 and 0 next to each other get a weight 0 edge across between them
// (a step in the roof); a loop of weight 0 edges only never closes, so its edges made at events, or else all of them, move from then on.
// Each face is the chain of the arcs of its edge. The eave strips (the overhang, none on an _abut edge) are made here too.
// If the skeleton fails (it has not on any measured input), the roof is a flat cap at _z0 and the node warns.

#define TINY 1e-7

float cr(vector a; vector b) { return a.x * b.z - a.z * b.x; }

vector vpos(vector O[]; vector VL[]; float T0[]; int v; float t) { return O[v] + VL[v] * (t - T0[v]); }

function int[] loopof(int NX[]; int v) {
    int out[] = array(v);
    int u = NX[v];
    while (u != v && len(out) <= len(NX)) { append(out, u); u = NX[u]; }
    return out;
}

// The vertices between edges el and er at p (time t, node n), linked between pv and nx when those are >= 0.
function int[] vjoin(vector L0[]; vector D[]; vector N[]; int W[]; int XS[]; int XF[];
           int EL[]; int ER[]; int PV[]; int NX[]; int SN[]; int AL[]; int SP[]; vector O[]; vector VL[]; float T0[];
           int el; int er; vector p; float t; int n; int pv; int nx) {
    int pr[] = array(el, er);
    if (abs(cr(D[el], D[er])) < TINY && dot(D[el], D[er]) > 0 && W[el] != W[er]) {
        vector d = (W[er] > W[el] ? 1.0 : -1.0) * N[el];
        append(L0, p); append(D, d); append(N, set(-d.z, 0.0, d.x)); append(W, 0); append(XS, n); append(XF, n);
        pr = array(el, len(L0) - 1, len(L0) - 1, er);
    }
    int vs[];
    for (int k = 0; k < len(pr); k += 2) {
        int a = pr[k], b = pr[k + 1];
        vector n1 = N[a], n2 = N[b];
        float det = cr(n1, n2), wa = W[a], wb = W[b];
        vector v = 0;
        int sp = 0;
        if (abs(det) < TINY) {
            if (dot(n1, n2) > 0) v = wa * n1; else sp = 1;
        } else v = set((wa * n2.z - wb * n1.z) / det, 0.0, (n1.x * wb - n2.x * wa) / det);
        append(EL, a); append(ER, b); append(O, p); append(T0, t); append(SN, n); append(PV, -1); append(NX, -1); append(AL, 1); append(VL, v);
        append(SP, sp);
        append(vs, len(EL) - 1);
    }
    if (len(vs) == 2) { NX[vs[0]] = vs[1]; PV[vs[1]] = vs[0]; }
    if (pv >= 0) { NX[pv] = vs[0]; PV[vs[0]] = pv; }
    if (nx >= 0) { PV[nx] = vs[-1]; NX[vs[-1]] = nx; }
    return vs;
}

// A vertex ends at node n: its path is an arc of the faces on both its sides.
void stop(int AA[]; int AB[]; int AF[]; int EL[]; int ER[]; int SN[]; int AL[]; int v; int n) {
    append(AA, SN[v]); append(AB, n); append(AF, EL[v]);
    append(AA, SN[v]); append(AB, n); append(AF, ER[v]);
    AL[v] = 0;
}

// A loop of two vertices (or fewer) has no area left: it ends where it is, and its edges are arcs of their faces.
void small(vector NP[]; float NT[]; int AA[]; int AB[]; int AF[]; int EL[]; int ER[]; int NX[]; int SN[]; int AL[]; vector O[]; vector VL[];
           float T0[]; int v; float t) {
    if (!AL[v]) return;
    int lp[] = loopof(NX, v);
    if (len(lp) > 2) return;
    int ns[];
    foreach (int u; lp) {
        append(NP, vpos(O, VL, T0, u, t)); append(NT, t);
        append(ns, len(NP) - 1);
        stop(AA, AB, AF, EL, ER, SN, AL, u, ns[-1]);
    }
    for (int i = 0; i < len(lp); i++) { append(AA, ns[i]); append(AB, ns[(i + 1) % len(lp)]); append(AF, ER[lp[i]]); }
}

string bid = s@pf_building_id, sty = s@pf_style, eid = s@pf_element_id;
if (s@_kind == "roof") {
    float z0 = f@_z0, tp = tan(radians(f@_pitch)), eave = f@_eave;
    int ab[] = i[]@_abut;
    int rings[] = array(@primnum);
    int rid = i@_rid;
    for (int k = 0; k < findattribvalcount(0, "prim", "_rid", rid); k++) {
        int q = findattribval(0, "prim", "_rid", rid, k);
        if (q != @primnum) append(rings, q);
    }
    vector org = point(0, "P", primpoint(0, @primnum, 0));  // local coordinates, for the conditioning of the sums
    org.y = 0;
    vector L0[], D[], N[], O[], VL[], NP[];
    int W[], XS[], XF[], EL[], ER[], PV[], NX[], SN[], AL[], SP[], AA[], AB[], AF[], RE[];  // RE: the first edge of each ring and the one after its last
    float T0[], NT[];
    foreach (int ri; int r; rings) {  // the rings: repeated points dropped, one edge per side
        int src[] = primpoints(0, r);
        vector P[];
        int ws[];
        for (int k = 0; k < len(src); k++) {
            vector a = point(0, "P", src[k]) - org, b = point(0, "P", src[(k + 1) % len(src)]) - org;
            a.y = 0;
            b.y = 0;
            if (length(b - a) > 1e-7) { append(P, a); append(ws, (ri == 0 && find(ab, k) >= 0) ? 0 : 1); }
        }
        int m = len(P), first = len(L0), vs[], cn[];
        append(RE, first);
        append(RE, first + m);
        for (int k = 0; k < m; k++) {
            vector d = normalize(P[(k + 1) % m] - P[k]);
            append(L0, P[k]); append(D, d); append(N, set(-d.z, 0.0, d.x)); append(W, ws[k]); append(XS, -1); append(XF, -1);
            append(NP, P[k]); append(NT, 0.0); append(cn, len(NP) - 1);
        }
        for (int k = 0; k < m; k++) {
            XS[first + k] = cn[k];
            XF[first + k] = cn[(k + 1) % m];
            append(vs, vjoin(L0, D, N, W, XS, XF, EL, ER, PV, NX, SN, AL, SP, O, VL, T0, first + (k + m - 1) % m, first + k, P[k], 0.0, cn[k], -1, -1));
        }
        for (int i = 0; i < len(vs); i++) { PV[vs[i]] = vs[(i + len(vs) - 1) % len(vs)]; NX[vs[i]] = vs[(i + 1) % len(vs)]; }
    }
    int norig = len(L0), fail = 0;
    float now = 0;
    for (int step = 0; ; step++) {
        if (step > 50 * len(EL) + 100) { fail = 1; break; }
        int sp = -1;
        for (int v = 0; v < len(EL) && sp < 0; v++) if (AL[v] && SP[v]) sp = v;
        if (sp >= 0) {  // a spike: the edge to the nearer neighbour shrinks to it at once
            int p = PV[sp], nx = NX[sp];
            vector x = vpos(O, VL, T0, sp, now), qn = vpos(O, VL, T0, nx, now), qp = vpos(O, VL, T0, p, now);
            int nr = length(qn - x) <= length(qp - x);
            int a = nr ? sp : p, b = nr ? nx : sp;
            vector q = nr ? qn : qp;
            append(NP, q); append(NT, now);
            int n = len(NP) - 1;
            stop(AA, AB, AF, EL, ER, SN, AL, a, n);
            stop(AA, AB, AF, EL, ER, SN, AL, b, n);
            if (PV[a] == b) continue;
            int y[] = vjoin(L0, D, N, W, XS, XF, EL, ER, PV, NX, SN, AL, SP, O, VL, T0, EL[a], ER[b], q, now, n, PV[a], NX[b]);
            small(NP, NT, AA, AB, AF, EL, ER, NX, SN, AL, O, VL, T0, y[0], now);
            continue;
        }
        float best = 1e300;
        int kind = 0, e1 = -1, e2 = -1;
        for (int v = 0; v < len(EL); v++) {  // edge events
            if (!AL[v]) continue;
            int w = NX[v], e = ER[v];
            float s0 = dot(vpos(O, VL, T0, w, now) - vpos(O, VL, T0, v, now), D[e]), ds = dot(VL[w] - VL[v], D[e]), t = -1;
            if (s0 <= 1e-9) { if (ds <= 1e-12) t = now; }
            else if (ds < -1e-12) t = now - s0 / ds;
            if (t >= 0 && t < best) { best = t; kind = 1; e1 = v; e2 = w; }
        }
        for (int v = 0; v < len(EL); v++) {  // split events of the reflex vertices
            if (!AL[v] || cr(D[EL[v]], D[ER[v]]) > -1e-12 || (VL[v].x == 0 && VL[v].z == 0)) continue;
            vector pv = vpos(O, VL, T0, v, now);
            for (int a = 0; a < len(EL); a++) {
                if (!AL[a] || a == v || NX[a] == v) continue;
                int e = ER[a];
                if (e == EL[v] || e == ER[v]) continue;
                float num = W[e] * now - dot(pv - L0[e], N[e]), den = dot(VL[v], N[e]) - W[e];
                if (den > -1e-12 || num > 1e-9) continue;
                float t = now + max(0.0, num / den);
                if (t >= best - 1e-9) continue;
                vector h = vpos(O, VL, T0, v, t), pa = vpos(O, VL, T0, a, t), pb = vpos(O, VL, T0, NX[a], t);
                float along = dot(h - pa, D[e]);
                if (along < -1e-9 || along > dot(pb - pa, D[e]) + 1e-9) continue;
                best = t; kind = 2; e1 = v; e2 = a;
            }
        }
        if (kind == 0) {
            int v0 = -1;
            for (int v = 0; v < len(EL) && v0 < 0; v++) if (AL[v]) v0 = v;
            if (v0 < 0) break;
            int lp[] = loopof(NX, v0), moving = 0, made = 0;
            foreach (int u; lp) { moving += W[ER[u]]; made += ER[u] >= norig; }
            if (moving) { fail = 1; break; }
            // a loop of weight 0 edges only: its edges made at events, or else all of them, move from now on, each as a new edge (a planar face)
            int ns[], nw[], vs[];
            foreach (int u; lp) {
                append(NP, vpos(O, VL, T0, u, now)); append(NT, now);
                append(ns, len(NP) - 1);
                stop(AA, AB, AF, EL, ER, SN, AL, u, ns[-1]);
            }
            for (int i = 0; i < len(lp); i++) {
                int e = ER[lp[i]], j = (i + 1) % len(lp);
                if (made == 0 || e >= norig) {  // the face of a wall that stays goes on up: no arc across it here
                    append(AA, ns[i]); append(AB, ns[j]); append(AF, e);
                    append(L0, L0[e] - N[e] * now); append(D, D[e]); append(N, N[e]); append(W, 1); append(XS, ns[i]); append(XF, ns[j]);
                    e = len(L0) - 1;
                }
                append(nw, e);
            }
            for (int i = 0; i < len(lp); i++)
                append(vs, vjoin(L0, D, N, W, XS, XF, EL, ER, PV, NX, SN, AL, SP, O, VL, T0, nw[(i + len(lp) - 1) % len(lp)], nw[i],
                                NP[ns[i]], now, ns[i], -1, -1));
            for (int i = 0; i < len(vs); i++) { PV[vs[i]] = vs[(i + len(vs) - 1) % len(vs)]; NX[vs[i]] = vs[(i + 1) % len(vs)]; }
            continue;
        }
        now = max(now, best);
        if (kind == 1) {  // the edge between e1 and e2 shrinks to a point
            vector m = (vpos(O, VL, T0, e1, now) + vpos(O, VL, T0, e2, now)) / 2;
            append(NP, m); append(NT, now);
            int n = len(NP) - 1;
            stop(AA, AB, AF, EL, ER, SN, AL, e1, n);
            stop(AA, AB, AF, EL, ER, SN, AL, e2, n);
            if (PV[e1] == e2) continue;
            int x[] = vjoin(L0, D, N, W, XS, XF, EL, ER, PV, NX, SN, AL, SP, O, VL, T0, EL[e1], ER[e2], m, now, n, PV[e1], NX[e2]);
            small(NP, NT, AA, AB, AF, EL, ER, NX, SN, AL, O, VL, T0, x[0], now);
        } else {  // vertex e1 hits the edge after vertex e2 and splits it
            int b = NX[e2], e = ER[e2], pv = PV[e1], nv = NX[e1], l = EL[e1], r = ER[e1];
            vector h = vpos(O, VL, T0, e1, now);
            append(NP, h); append(NT, now);
            int n = len(NP) - 1;
            stop(AA, AB, AF, EL, ER, SN, AL, e1, n);
            int x[] = vjoin(L0, D, N, W, XS, XF, EL, ER, PV, NX, SN, AL, SP, O, VL, T0, l, e, h, now, n, pv, b);
            int y[] = vjoin(L0, D, N, W, XS, XF, EL, ER, PV, NX, SN, AL, SP, O, VL, T0, e, r, h, now, n, e2, nv);
            small(NP, NT, AA, AB, AF, EL, ER, NX, SN, AL, O, VL, T0, x[0], now);
            small(NP, NT, AA, AB, AF, EL, ER, NX, SN, AL, O, VL, T0, y[0], now);
        }
    }
    // the faces: per edge, the chain of its arcs from its end node back to its start node
    int chains[], starts[];
    int ord[] = argsort(AF);
    int lo = 0;
    for (int e = 0; e < len(L0) && !fail; e++) {
        int mine[], used[];
        while (lo < len(ord) && AF[ord[lo]] < e) lo++;
        for (int k = lo; k < len(ord) && AF[ord[k]] == e; k++) append(mine, ord[k]);
        resize(used, len(mine));
        append(starts, len(chains));
        int s = XS[e], f = XF[e], cur = f;
        append(chains, s);
        if (f != s) append(chains, f);
        for (int it = 0; it <= len(mine); it++) {
            if (cur == s && it > 0) break;
            int nxt = -1;
            for (int i = 0; i < len(mine) && nxt < 0; i++)
                if (!used[i] && (AA[mine[i]] == cur || AB[mine[i]] == cur)) { used[i] = 1; nxt = AA[mine[i]] == cur ? AB[mine[i]] : AA[mine[i]]; }
            if (nxt < 0) { fail = 1; break; }
            cur = nxt;
            if (cur != s) append(chains, cur);
        }
        if (cur != s) fail = 1;
    }
    append(starts, len(chains));
    vector up = set(0.0, 1.0, 0.0);
    if (fail) {
        warning("pf_citygen_buildings: the hip roof %s failed, it is a flat cap", eid);
        int pts[];
        vector pos[];
        foreach (int p; primpoints(0, @primnum)) { vector q = point(0, "P", p); q.y = z0; append(pos, q); append(pts, addpoint(0, q)); }
        tag(face(pts, pos, up), "roof", eid, 0, bid, sty);
    } else {
        int pt[];
        vector P3[];
        for (int n = 0; n < len(NP); n++) { append(P3, org + NP[n] + set(0.0, z0 + NT[n] * tp, 0.0)); append(pt, -1); }
        for (int e = 0; e < len(L0); e++) {
            int pts[];
            vector pos[];
            for (int k = starts[e]; k < starts[e + 1]; k++) {
                int n = chains[k];
                if (pt[n] < 0) {  // one point for nodes closer than 1e-6 m, decided once per node, so every face that has the node agrees
                    for (int j = 0; j < len(NP) && pt[n] < 0; j++) if (pt[j] >= 0 && length(P3[j] - P3[n]) < 1e-6) { pt[n] = pt[j]; P3[n] = P3[j]; }
                    if (pt[n] < 0) pt[n] = addpoint(0, P3[n]);
                }
                if (len(pts) && pts[-1] == pt[n]) continue;
                append(pts, pt[n]); append(pos, P3[n]);
            }
            while (len(pts) > 1 && pts[0] == pts[-1]) { pop(pos); pop(pts); }
            if (len(pts) < 3) continue;
            vector nn = 0;
            for (int i = 0; i < len(pos); i++) nn += cross(pos[i] - pos[0], pos[(i + 1) % len(pos)] - pos[0]);
            if (length(nn) < 1e-9) continue;
            tag(face(pts, pos, W[e] ? up : -N[e]), W[e] ? "roof" : "wall", eid, 0, bid, sty);
        }
        // the eave strips: per outline edge with an overhang, from the edge out to the eave line, mitred with its neighbours
        for (int r = 0; r < len(RE); r += 2) {
            int e0 = RE[r], m = RE[r + 1] - RE[r], mp[];
            float E[];
            vector M[];
            for (int k = 0; k < m; k++) { append(E, W[e0 + k] ? eave : 0.0); append(mp, -1); }
            for (int k = 0; k < m; k++) {
                int h = (k + m - 1) % m;
                vector d0 = D[e0 + h], d1 = D[e0 + k], v = L0[e0 + k];
                vector p0 = v - N[e0 + h] * E[h], p1 = v - N[e0 + k] * E[k];
                float den = cr(d0, d1);
                append(M, abs(den) < 1e-9 ? p1 : p0 + d0 * (cr(p1 - p0, d1) / den));
            }
            for (int k = 0; k < m; k++) {
                if (E[k] <= 1e-9) continue;
                int j = (k + 1) % m;
                vector lo3 = set(0.0, z0 - E[k] * tp, 0.0);
                if (mp[k] < 0) mp[k] = addpoint(0, org + M[k] + lo3);
                if (mp[j] < 0) mp[j] = addpoint(0, org + M[j] + lo3);
                int a = XS[e0 + k], c = XS[e0 + j];
                if (pt[a] < 0) pt[a] = addpoint(0, P3[a]);
                if (pt[c] < 0) pt[c] = addpoint(0, P3[c]);
                int q[] = array(pt[a], pt[c], mp[j], mp[k]);
                vector qp[] = array(P3[a], P3[c], org + M[j] + lo3, org + M[k] + lo3);
                tag(face(q, qp, up), "roof", eid, 0, bid, sty);
            }
        }
    }
}
removeprim(0, @primnum, 1);
"""


BAND = LIB + r"""
// One run over the bands of the facade level. A band is its path along the outer face of a wall (the prim's points, y = 0), a profile _prof of
// (z, y) pairs (z out of the wall, y up from _z0) and the directions _pd, _nd of the neighbour bands' segments at its ends (empty: no neighbour).
// The profile is swept along the path as one closed solid per stretch between the gaps (_gaps: s0, s1 pairs along the path). Where a neighbour
// continues the band, and at every corner inside the path, the cross section lies on the mitre: the offset lines of the two segments meet there,
// at z * (n1 + n2) / (1 + n1.n2). At a gap end and at an end without a neighbour the band ends square.

vector outn(vector d) { return normalize(set(d.z, 0.0, -d.x)); }  // right of the direction: out of a counter-clockwise outline
vector mitre(vector n1; vector n2) { return (n1 + n2) / (1.0 + dot(n1, n2)); }

string eid = s@pf_element_id, bid = s@pf_building_id, sty = s@pf_style;
int st = i@pf_storey;
vector cd = v@_cd;
float z0 = f@_z0;
float pr[] = f[]@_prof;
float pd[] = f[]@_pd;
float nd[] = f[]@_nd;
float gp[] = f[]@_gaps;
int src[] = primpoints(0, @primnum);
vector V[];
for (int j = 0; j < i@_np; j++) {  // the real points of the path (a polygon of 2 points is padded to 3)
    vector x = point(0, "P", src[j]);
    append(V, set(x.x, 0.0, x.z));
}
int nv = len(V), np = len(pr) / 2;
float S[];
vector Nn[];
append(S, 0.0);
for (int j = 0; j < nv - 1; j++) {
    append(S, S[-1] + length(V[j + 1] - V[j]));
    append(Nn, outn(V[j + 1] - V[j]));
}
vector M[];  // the mitre at each path point
for (int j = 0; j < nv; j++) {
    vector m;
    if (j == 0) m = len(pd) ? mitre(outn(set(pd[0], 0.0, pd[1])), Nn[0]) : Nn[0];
    else if (j == nv - 1) m = len(nd) ? mitre(Nn[-1], outn(set(nd[0], 0.0, nd[1]))) : Nn[-1];
    else m = mitre(Nn[j - 1], Nn[j]);
    append(M, m);
}
float sa = 0;
for (int i = 0; i < np; i++) {
    int k = (i + 1) % np;
    sa += pr[2 * i] * pr[2 * k + 1] - pr[2 * k] * pr[2 * i + 1];
}
float sg = sa < 0 ? -1.0 : 1.0;  // the profile's turning direction, so that the faces point out
float L = S[-1];
float iv[];  // the stretches between the gaps
float s = 0;
for (int g = 0; g < len(gp); g += 2) {
    if (gp[g] - s > 1e-6) {
        append(iv, s);
        append(iv, gp[g]);
    }
    s = max(s, gp[g + 1]);
}
if (L - s > 1e-6) {
    append(iv, s);
    append(iv, L);
}
for (int r = 0; r < len(iv); r += 2) {
    float a = iv[r], b = iv[r + 1];
    float ss[];
    append(ss, a);
    for (int j = 1; j < nv - 1; j++)
        if (S[j] > a + 1e-6 && S[j] < b - 1e-6) append(ss, S[j]);
    append(ss, b);
    int ring[];  // station k: np points
    vector rp[];
    vector T[];  // the direction of the segment that ends at station k (station 0: the one it starts)
    foreach (float x; ss) {
        int j = 0;
        while (j < nv - 2 && x > S[j + 1] + 1e-9) j++;
        vector c = V[j] + (V[j + 1] - V[j]) * ((x - S[j]) / max(S[j + 1] - S[j], 1e-12));
        vector m = Nn[j];
        if (abs(x) < 1e-9) m = M[0];
        else if (abs(x - L) < 1e-9) m = M[-1];
        else for (int q = 1; q < nv - 1; q++) if (abs(x - S[q]) < 1e-9) m = M[q];
        append(T, normalize(V[j + 1] - V[j]));
        for (int i = 0; i < np; i++) {
            vector pt = c + m * pr[2 * i] + set(0.0, z0 + pr[2 * i + 1], 0.0);
            append(rp, pt);
            append(ring, addpoint(0, pt));
        }
    }
    int nk = len(ss);
    for (int k = 0; k < nk - 1; k++) {
        vector nseg = outn(T[k + 1]);
        for (int i = 0; i < np; i++) {
            int i2 = (i + 1) % np;
            float dz = pr[2 * i2] - pr[2 * i], dy = pr[2 * i2 + 1] - pr[2 * i + 1];
            int q[];
            vector qp[];
            int ids[] = array(k * np + i, k * np + i2, (k + 1) * np + i2, (k + 1) * np + i);
            foreach (int x; ids) {
                append(q, ring[x]);
                append(qp, rp[x]);
            }
            int f = face(q, qp, sg * (nseg * dy - set(0.0, dz, 0.0)));
            tag(f, "facade", eid, st, bid, sty);
            setprimattrib(0, "Cd", f, cd);
            setprimattrib(0, "pf_part", f, "band");
        }
    }
    for (int e = 0; e < 2; e++) {  // the two caps
        int k = e ? nk - 1 : 0;
        int q[];
        vector qp[];
        for (int i = 0; i < np; i++) {
            append(q, ring[k * np + i]);
            append(qp, rp[k * np + i]);
        }
        int f = face(q, qp, e ? T[k] : -T[k]);
        tag(f, "facade", eid, st, bid, sty);
        setprimattrib(0, "Cd", f, cd);
        setprimattrib(0, "pf_part", f, "band");
    }
}
removeprim(0, @primnum, 1);
"""

PROTO = LIB + r"""
// One run over the solids of the prototypes: a kit module at one size (_w, _h), in its own frame: x across the piece (centre 0), y up from its
// bottom, z out of the wall (the wall plane is z = 0). _c holds every coordinate as a pair (f, o), the value f * size + o (x uses _w, y uses _h).
// box: x0 x1 y0 y1 z0 z1. prism: z0 z1, then the front polygon (x y per point). extrude: x0 x1, then the side profile (z y per point).
// Each solid is closed, its faces pointing out. Its prims carry pf_proto, the prototype's name.

float val(float c[]; int i; float size) { return c[2 * i] * size + c[2 * i + 1]; }

int mk(vector pos[]; int idx[]; vector out; string nm) {
    int pts[];
    vector ps[];
    foreach (int k; idx) {
        append(pts, addpoint(0, pos[k]));
        append(ps, pos[k]);
    }
    int pr = face(pts, ps, out);
    setprimattrib(0, "pf_proto", pr, nm);
    return pr;
}

string nm = s@pf_proto, kind = s@_solid;
float W = f@_w, H = f@_h;
float c[] = f[]@_c;
if (kind == "box") {
    float x0 = val(c, 0, W), x1 = val(c, 1, W), y0 = val(c, 2, H), y1 = val(c, 3, H), z0 = val(c, 4, 0), z1 = val(c, 5, 0);
    vector b[] = array(set(x0, y0, z0), set(x1, y0, z0), set(x1, y1, z0), set(x0, y1, z0), set(x0, y0, z1), set(x1, y0, z1), set(x1, y1, z1), set(x0, y1, z1));
    mk(b, array(0, 1, 2, 3), {0, 0, -1}, nm);
    mk(b, array(4, 5, 6, 7), {0, 0, 1}, nm);
    mk(b, array(0, 1, 5, 4), {0, -1, 0}, nm);
    mk(b, array(3, 2, 6, 7), {0, 1, 0}, nm);
    mk(b, array(0, 3, 7, 4), {-1, 0, 0}, nm);
    mk(b, array(1, 2, 6, 5), {1, 0, 0}, nm);
} else {
    int prism = kind == "prism";
    int n = len(c) / 4 - 1;  // points of the polygon or the profile
    float a0 = val(c, 0, prism ? 0.0 : W), a1 = val(c, 1, prism ? 0.0 : W);
    vector P2[];  // (first, second) of each point: prism (x, y), extrude (z, y)
    for (int i = 0; i < n; i++) append(P2, set(val(c, 2 + 2 * i, prism ? W : 0.0), val(c, 3 + 2 * i, H), 0.0));
    float sa = 0;
    for (int i = 0; i < n; i++) sa += P2[i].x * P2[(i + 1) % n].y - P2[(i + 1) % n].x * P2[i].y;
    float sg = sa < 0 ? -1.0 : 1.0;
    vector pos[];
    for (int e = 0; e < 2; e++)
        for (int i = 0; i < n; i++)
            append(pos, prism ? set(P2[i].x, P2[i].y, e ? a1 : a0) : set(e ? a1 : a0, P2[i].y, P2[i].x));
    vector ax = prism ? set(0.0, 0.0, 1.0) : set(1.0, 0.0, 0.0);
    int lo[], hi[];
    for (int i = 0; i < n; i++) {
        append(lo, i);
        append(hi, n + i);
    }
    mk(pos, lo, -ax, nm);
    mk(pos, hi, ax, nm);
    for (int i = 0; i < n; i++) {
        int k = (i + 1) % n;
        vector d = P2[k] - P2[i];
        vector o2 = set(d.y, -d.x, 0.0) * sg;  // out of the polygon in its own plane
        vector out = prism ? set(o2.x, o2.y, 0.0) : set(0.0, o2.y, o2.x);
        mk(pos, array(i, k, n + k, n + i), out, nm);
    }
}
removeprim(0, @primnum, 1);
"""

PLACE = r"""
// One run over the pieces: a point on the outer face of the wall line _a to _b at _u along it and _z0 high, with N out of the wall and up = Y,
// so the prototype's z axis points out of the wall and its x axis runs along the wall (x = up cross N, from _b towards _a).
vector a = v@_a, b = v@_b;
vector u = normalize(b - a);
int p = addpoint(0, a + u * f@_u + set(0.0, f@_z0, 0.0));
setpointattrib(0, "N", p, set(u.z, 0.0, -u.x));
setpointattrib(0, "up", p, {0, 1, 0});
string ks[] = {"pf_proto", "pf_element_id", "pf_building_id", "pf_kind", "pf_part", "pf_style"};
foreach (string k; ks) {
    string v = prim(0, k, @primnum);
    setpointattrib(0, k, p, v);
}
setpointattrib(0, "pf_storey", p, i@pf_storey);
setpointattrib(0, "Cd", p, v@_cd);
removeprim(0, @primnum, 1);
"""

COLOUR = r"""
// Colours: walls, openings (the reveals), gable faces and masses in the building's wall colour (_cw of its rows in input 1); slabs, glass and
// roofs in fixed review colours (UNSOURCED); facade bands and pieces keep the Cd of their colour role (trim, plinth or wood of the building).
string k = s@pf_kind;
string own[] = {"facade", "masonry", "member", "frame", "covering", "vault"};  // these keep their own colour (the construction level: per material)
if (find(own, k) < 0) {
    vector c = {0.72, 0.72, 0.74};
    if (k == "wall" || k == "opening" || k == "volume") c = prim(1, "_cw", findattribval(1, "prim", "pf_building_id", s@pf_building_id));
    if (k == "roof") c = {0.5, 0.26, 0.2};
    if (k == "glass") c = {0.08, 0.12, 0.32};
    if (k == "hand") c = {0.9, 0.45, 0.1};  // replaced by geometry made by hand: orange, so that it can be seen
    @Cd = c;
}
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
defn.setMaxNumOutputs(2)  # output 2: the connections of the construction level
defn.addSection("HelpText", HELP)

src = node(hda, "null", "src")
p64 = node(hda, "attribcast", "p64", src, attribs1="P", precision1="fpreal64")
schema = wrangle(hda, "schema", p64, SCHEMA, 0)
read = node(hda, "python", "read", schema, python=READ)
read.setComment("The one Python step: VEX cannot read JSON. Marshalling only, see polyfactory.citygen.building.houdini.")
solids = node(hda, "blast", "solids", read, group="@_kind=roof @_kind=hole @_kind=band @_kind=piece @_kind=proto @_kind=hand @_kind=masonry @_kind=member @_kind=covering @_kind=vault @_kind=frame", grouptype=4)
build = wrangle(hda, "build", solids, BUILD, 1)
roofs = node(hda, "blast", "roofs", read, group="@_kind=roof @_kind=hole", grouptype=4, negate=True)
route = wrangle(hda, "route", roofs, ROUTE, 1)
gables = node(hda, "blast", "gables", route, group="_gable", grouptype=4, negate=True)
gable = wrangle(hda, "gable", gables, GABLE, 1)
hips = node(hda, "blast", "hips", route, group="_gable", grouptype=4)
hip = wrangle(hda, "hip", hips, HIP, 1)
bands = node(hda, "blast", "bands", read, group="@_kind=band", grouptype=4, negate=True)
band = wrangle(hda, "band", bands, BAND, 1)
protos = node(hda, "blast", "protos", read, group="@_kind=proto", grouptype=4, negate=True)
proto = wrangle(hda, "proto", protos, PROTO, 1)
pclean = node(hda, "attribdelete", "clean_protos", proto, ptdel="_*", vtxdel="_*", primdel="_*", dtldel="_*")
pclean.setComment("The faces of a prototype carry every _* attribute of the rows (the schema adds them to all prims): delete them before packing, because the clean node at the end cannot reach inside a packed prim.")
pack = node(hda, "pack", "pack_protos", pclean, packbyname=1, nameattribute="pf_proto", transfer_attributes="pf_proto", packedfragments=0)
pack.setComment("One packed geometry per prototype (a kit module at one size). Every piece is an instance of it. Packed fragments of one shared geometry drew some prototypes black in the OpenGL view (BV3b).")
pieces = node(hda, "blast", "pieces", read, group="@_kind=piece", grouptype=4, negate=True)
place = wrangle(hda, "place", pieces, PLACE, 1)
inst = node(hda, "copytopoints::2.0", "instances", pack, useidattrib=1, idattrib="pf_proto", targetattribs=1)
inst.setInput(1, place)
inst.parm("applyto1").set(2)  # prims: the packed prim carries the piece's id, kind, part, storey, style and colour
inst.parm("applyattribs1").set("Cd pf_*")
cmas = node(hda, "blast", "masonry", read, group="@_kind=masonry", grouptype=4, negate=True)
bricks = wrangle(hda, "bricks", cmas, LIB + BRICKS, 1)
bricks.setComment("Construction level: the units of every wall, course by course, as points (one per brick, lift or cut part), each with its prototype name.")
cmem = node(hda, "blast", "members", read, group="@_kind=member @_kind=covering @_kind=vault", grouptype=4, negate=True)
members = wrangle(hda, "member", cmem, LIB + MEMBERS, 1)
roofsurf = hda.createNode("merge", "roof_faces")
roofsurf.setInput(0, gable)
roofsurf.setInput(1, hip)
frame = wrangle(hda, "frame", roofsurf, LIB + FRAME, 0)
frame.setInput(1, read)
frame.setComment("Construction level: rafters, purlins, posts, ties or collars laid on the roof faces of the shell (one run over all slopes).")
unroof = wrangle(hda, "unroof", roofsurf, UNROOF, 1)
unroof.setInput(1, read)
cmerge = hda.createNode("merge", "construction")
for k, n in enumerate((bricks, members, frame)):
    cmerge.setInput(k, n)
cpts = node(hda, "blast", "pieces_c", cmerge, group="_piece", grouptype=3, negate=True, removegrp=0)
vaults0 = node(hda, "blast", "vaults", cmerge, group="_piece", grouptype=3)
vaults = node(hda, "attribdelete", "vaults_points", vaults0, ptdel="* ^P")
vaults.setComment("The vault prims keep their attributes on the prims. No point attribute may leave here: an orient merged onto the pieces' points would turn them (a solver reads it).")
rmax = wrangle(hda, "rmax", cpts, RMAX, 0)
connect = wrangle(hda, "connect", rmax, CONNECT, 2)
connect.setComment("Construction level, output 2: one polyline per pair of pieces that touch (pf_conn mortar or joint, pf_strength in N, pf_area), on points at the piece centres with name.")
crumbs = wrangle(hda, "crumbs", connect, CRUMBS, 2)
crumbs.setComment("A masonry sliver that touches no piece (cut free under an eave) is left out, from the pieces and from their connections.")
kept = wrangle(hda, "pieces_kept", crumbs, "removeprim(0, @primnum, 0);", 1)
kept.setComment("The pieces without their connection prims.")
boxes = wrangle(hda, "boxes", kept, LIB + BOXES, 0)
bclean = node(hda, "attribdelete", "clean_boxes", boxes, ptdel="* ^P", vtxdel="*", primdel="* ^pf_proto", dtldel="*")
bclean.setComment("One closed box per piece size. The _* attributes are deleted before packing: the clean node at the end cannot reach inside a packed prim.")
bpack = node(hda, "pack", "pack_boxes", bclean, packbyname=1, nameattribute="pf_proto", transfer_attributes="pf_proto", packedfragments=0)
cinst = node(hda, "copytopoints::2.0", "pieces_out", bpack, useidattrib=1, idattrib="pf_proto", targetattribs=1)
cinst.setInput(1, kept)
cinst.parm("applyto1").set(2)
cinst.parm("applyattribs1").set("Cd pf_* name")
cpclean = node(hda, "attribdelete", "pieces_points", cinst, ptdel="* ^P")
cpclean.setComment("The attributes of a piece live on its packed prim; its point keeps P only (an orient there would turn it a second time when unpacked).")
cclean = node(hda, "attribdelete", "clean_connections", crumbs, ptdel="* ^P ^name ^pf_*", vtxdel="*", primdel="* ^pf_conn ^pf_area ^pf_strength", dtldel="*")
cclean.setComment("A connection keeps pf_conn, pf_area and pf_strength; its two points keep P, name and the piece's pf_ attributes (the prim attributes of the pieces' points came along empty).")
cgroups = node(hda, "groupdelete", "clean_connection_groups", cclean, group1="_*")
hands = node(hda, "blast", "hands", read, group="@_kind=hand", grouptype=4, negate=True)
hands.setComment("The geometry of replaced elements (edit list op replace): loaded by the read step from the .obj file, placed by the stored matrix, with the id of the element.")
allm = hda.createNode("merge", "all")
for k, n in enumerate((build, unroof, band, inst, hands, cpclean, vaults)):
    allm.setInput(k, n)
nopcd = node(hda, "attribdelete", "no_point_colour", allm, ptdel="Cd")
nopcd.setComment("The construction pieces come from points with Cd: a point Cd would win over every prim colour in a merge downstream.")
colour = wrangle(hda, "colour", nopcd, COLOUR, 1)
colour.setInput(1, read)
clean = node(hda, "attribdelete", "clean_attribs", colour, ptdel="_*", vtxdel="_*", primdel="_*", dtldel="_*")
groups = node(hda, "groupdelete", "clean_groups", clean, group1="_*")
nocons = node(hda, "attribdelete", "no_piece_attribs", groups, primdel="name pf_density pf_mass pf_material")
level = hda.createNode("switch", "construction_attribs_only")
level.setInput(0, groups)
level.setInput(1, nocons)
level.parm("input").setExpression('strcmp(chs("../level"), "construction") != 0')
level.setComment("The piece attributes (name, pf_density, pf_mass, pf_material) leave the asset at the level construction only: the other levels keep their BV5 contract.")
out = node(hda, "output", "OUT", level)
out.setDisplayFlag(True)
out.setRenderFlag(True)
out2 = node(hda, "output", "OUT_connections", cgroups, outputidx=1)
hda.layoutChildren()

ptg = hou.ParmTemplateGroup()
f = hou.StringParmTemplate("buildings", "Buildings File", 1, string_type=hou.stringParmType.FileReference, file_type=hou.fileType.Any)
f.setHelp("The buildings.json to build (python -m polyfactory.citygen.building build ...).")
f.setTags({"filechooser_pattern": "*.json"})
ptg.append(f)
lv = hou.MenuParmTemplate("level", "Level", ("mass", "structure", "shell", "facade", "construction", "interior"), ("Mass", "Structure", "Shell", "Facade", "Construction", "Interior"), default_value=3)
lv.setHelp("Which level of the description to show: mass (storey boxes), structure (walls and slabs), shell (walls with openings, glass, slabs, roofs), facade (the shell with bands, cornices, window frames and ornament), construction (bricks, joists, vaults, floor boards and the roof frame of the buildings made with --construct or the edit op construct; the second output holds their connections) or interior (the rooms, inner walls with doors, stairs and floors of the buildings made with --interior or the edit op interior, cut at the roof).")
ptg.append(lv)
ed = hou.StringParmTemplate("edits", "Edit List", 1, string_type=hou.stringParmType.FileReference, file_type=hou.fileType.Any)
ed.setHelp("The edit list of the buildings file. Empty: the .buildings_edits.json next to a .buildings.json file. The node warns if the buildings file was made with another list.")
ed.setTags({"filechooser_pattern": "*.json"})
ptg.append(ed)
defn.setParmTemplateGroup(ptg)
opts = defn.options()
opts.setUnlockNewInstances(False)
defn.setOptions(opts)
defn.save(HDA_PATH, template_node=hda)
hda.destroy()
geo.destroy()

back = hou.hda.definitionsInFile(HDA_PATH)[0]
assert all(back.parmTemplateGroup().find(k) for k in ("buildings", "level", "edits")), "parameters missing"
assert "CityGen Buildings" in back.sections()["HelpText"].contents(), "help card missing"
print("[pf_citygen_buildings] created: " + HDA_PATH)
