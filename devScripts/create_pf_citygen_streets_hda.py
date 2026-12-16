"""Create `pf_citygen_streets`, the street geometry of a citygen v2 network file, as a SOP HDA.

    hython devScripts/create_pf_citygen_streets_hda.py

Plan: ideas/citygen_streets.md section 0.10, milestone N4. One parameter, the network file (and a toggle for lots).

    src [null] -> p64 [attribcast P to 64 bit] -> schema [detail wrangle, 64 bit] -> read [python] -> nolots [blast] -> lots [switch]
      -> build [prim wrangle, 64 bit] -> flip [reverse] -> clean_attribs -> clean_groups -> OUT

read is the one Python step (polyfactory.citygen.streets.houdini.marshal): VEX cannot read JSON. It writes the centre lines,
corner chains, junction polygons and lot polygons with their data and decides nothing. build is one wrangle over all prims: strips,
kerbs, end faces, sidewalk corners, heights and winding. P is 64 bit, so a seam at 1.3 km is not rounded to float32 (1.2e-4 m there).
"""
import os
import sys
from pathlib import Path

import hou

ROOT = Path(__file__).resolve().parents[1] / "polyfactory"
sys.path.insert(0, str(ROOT / "scripts/python"))
HDA_PATH = str(ROOT / "otls/pf_citygen_streets.hda").replace("\\", "/")

READ = """import os, sys
import hou
# The package lies next to the asset (<root>/otls/this.hda, <root>/scripts/python) or under $POLYFACTORY. No PYTHONPATH needed.
_lib = hou.pwd().parent().type().definition().libraryFilePath()
_env = os.environ.get("POLYFACTORY")
_tried = [os.path.join(os.path.dirname(os.path.dirname(_lib)), "scripts", "python")] + ([os.path.join(_env, "scripts", "python")] if _env else [])
for _p in _tried:
    if os.path.isfile(os.path.join(_p, "polyfactory", "citygen", "streets", "__init__.py")):
        if _p not in sys.path:
            sys.path.append(_p)
        break
try:
    from polyfactory.citygen.streets import houdini
except ImportError as e:
    raise hou.NodeError("pf_citygen_streets cannot import polyfactory.citygen.streets (%s). Looked in: %s%s" % (e, ", ".join(_tried), "" if _env else " ($POLYFACTORY is not set)"))
houdini.sop(hou.pwd())
"""

HELP = '''= CityGen Streets =

#icon: SOP/polyextrude

"""Builds the street surfaces of a citygen street network file."""

The asset reads one network file (network.json, made by `python -m polyfactory.citygen.streets`). It has no inputs.

It writes flat faces in metres, Y up:
* a strip per template element (lane, sidewalk, ...) of every street, between its junction mouths,
* kerb faces where the height changes, and end faces where a sidewalk ends,
* one face per junction, and the sidewalk corners around it,
* one face per lot and one per block interior, the rest of a frontage block (with Lots on).

Every face has the prim attributes `pf_kind` (strip, kerb, junction, corner, lot, block_interior), `pf_street_id`, `pf_node_id`, `pf_lot_id`,
`pf_block_id`, `pf_element` and `pf_element_index`. Sidewalks, verges, corners, lots and block interiors sit at the kerb height of their street.

The asset finds its Python package next to the asset file (`<root>/otls`, `<root>/scripts/python`) or under `$POLYFACTORY`.

@parameters

Network File:
    The network.json to build.

Edit List:
    The edit list of the network (python -m polyfactory.citygen.streets edit ...). Empty: the file next to the network file,
    <name>.edits.json for <name>.network.json. The review picture outlines the frozen areas of the list in violet.

Lots:
    Build the lots and block interiors of the network as flat faces at sidewalk height.
'''

SCHEMA = """// The attributes, declared here so that the numbers are 64 bit (an attribute made in Python is 32 bit) and all seven pf_ ones always exist.
float f[];
string t[];
string num[] = {"_trim_a", "_trim_b", "_left", "_kerb", "_width"};
string str[] = {"pf_street_id", "pf_node_id", "pf_lot_id", "pf_block_id", "pf_element", "pf_kind", "_kind"};
string arr[] = {"_w", "_ends", "_cover_a", "_cover_b"};
foreach (string n; num) addprimattrib(0, n, 0.0);
foreach (string n; str) addprimattrib(0, n, "");
foreach (string n; arr) addprimattrib(0, n, f);
addprimattrib(0, "pf_element_index", -1);
addprimattrib(0, "_types", t);
"""

BUILD = r"""// One run over every prim. A street centre line becomes one strip per cross-section element between its two mouth lines, kerb faces
// where the height changes, and end faces on the raised elements at both ends where nothing raised continues them. A sidewalk corner
// chain becomes a raised band with its kerb face. Every edge line is the offset of geom.offset, so a strip ends exactly on its mouth.

// Where offset line i meets offset line j (geom._meet). Line -1 is the start line through P[0] along e0, line len(U) the end line.
vector meet(vector P[]; vector U[]; vector N[]; vector e0; vector e1; int i; int j; float d) {
    int nu = len(U);
    vector p = i < 0 ? P[0] : P[i] + d * N[i];
    vector a = i < 0 ? e0 : U[i];
    vector q = j >= nu ? P[nu] : P[j] + d * N[j];
    vector b = j >= nu ? e1 : U[j];
    float den = a.x * b.z - a.z * b.x;
    if (abs(den) < 1e-12) {  // parallel: the offset of the shared point
        vector v = i < 0 ? P[0] : (j >= nu ? P[nu] : P[j]);
        vector nn = i < 0 ? N[j] : N[i];
        return v + d * nn;
    }
    float s = ((q.x - p.x) * b.z - (q.z - p.z) * b.x) / den;
    return p + s * a;
}

// geom.offset: the polyline P offset by d to its left, one point per input point, ends on the lines along e0 and e1. A segment whose offset
// runs backwards is removed (the one that folds first), and its points share the point where the segments around it meet. A point farther
// than 4 |d| from its own vertex is pulled back to that distance (geom.MITER).
void offsetline(vector P[]; float d; vector e0; vector e1; vector O[]) {
    int nu = len(P) - 1;
    vector U[], N[];
    resize(U, nu); resize(N, nu);
    for (int i = 0; i < nu; i++) {
        U[i] = normalize(P[i + 1] - P[i]);
        N[i] = set(U[i].z, 0, -U[i].x);
    }
    int act[];
    for (int i = 0; i < nu; i++) append(act, i);
    vector J[];
    while (1) {
        int sides[] = array(-1);
        append(sides, act);
        append(sides, nu);
        resize(J, 0);
        for (int k = 0; k < len(sides) - 1; k++) append(J, meet(P, U, N, e0, e1, sides[k], sides[k + 1], d));
        float worst = 1e30;
        int wk = -1;
        for (int k = 0; k < len(act); k++) {
            int i = act[k];
            float ld = dot(J[k + 1] - J[k], U[i]);
            if (ld >= -1e-9) continue;
            float l0 = dot(meet(P, U, N, e0, e1, i, sides[k + 2], 0) - meet(P, U, N, e0, e1, sides[k], i, 0), U[i]);
            float x = l0 > 0 ? l0 / (l0 - ld) : 0;  // the part of d at which it folds
            if (x < worst) { worst = x; wk = k; }
        }
        if (wk < 0) break;
        removeindex(act, wk);
    }
    resize(O, nu + 1);
    int k = 0;
    float lim = 4.0 * abs(d);  // geom.MITER: the miter limit, each point at most 4 |d| from its own vertex
    for (int v = 0; v <= nu; v++) {
        while (k < len(act) && act[k] < v) k++;
        O[v] = J[k];
        float r = distance(O[v], P[v]);
        if (r > lim) O[v] = P[v] + (O[v] - P[v]) * (lim / r);
    }
}

// A face on the points v at the positions q, wound so that Houdini's normal points along want (its normal is the reverse of the
// right-hand Newell normal). A point equal to the one before it is left out; fewer than three points make no face (returns -1).
int face(int v[]; vector q[]; vector want) {
    int w[];
    vector r[];
    for (int i = 0; i < len(v); i++) {
        if (len(r) && distance(q[i], r[-1]) < 1e-9) continue;
        append(w, v[i]);
        append(r, q[i]);
    }
    while (len(r) > 1 && distance(r[0], r[-1]) < 1e-9) { pop(w); pop(r); }
    int k = len(w);
    if (k < 3) return -1;
    vector nw = 0;
    for (int i = 0; i < k; i++) {
        vector a = r[i], b = r[(i + 1) % k];
        nw += set((a.y - b.y) * (a.z + b.z), (a.z - b.z) * (a.x + b.x), (a.x - b.x) * (a.y + b.y));
    }
    int keep = dot(nw, want) < 0;
    int pr = addprim(0, "poly");
    for (int i = 0; i < k; i++) addvertex(0, pr, w[keep ? i : k - 1 - i]);
    return pr;
}

void tag(int pr; string sid; string nid; string el; int idx; string kind) {
    if (pr < 0) return;
    setprimattrib(0, "pf_street_id", pr, sid);
    setprimattrib(0, "pf_node_id", pr, nid);
    setprimattrib(0, "pf_element", pr, el);
    setprimattrib(0, "pf_element_index", pr, idx);
    setprimattrib(0, "pf_kind", pr, kind);
}

vector UP = {0, 1, 0};
string kind = s@_kind;
int pp[] = primpoints(0, @primnum);
int n = len(pp);
if (kind == "junction" || kind == "lot" || kind == "block_interior") {  // a junction at road level, a lot or interior at the kerb height of its street; all face up
    s@pf_kind = kind;
    float ar = 0;
    for (int i = 0; i < n; i++) {
        vector p = point(0, "P", pp[i]);
        vector q = point(0, "P", pp[(i + 1) % n]);
        ar += p.x * q.z - q.x * p.z;
        if (kind != "junction") setpointattrib(0, "P", pp[i], set(p.x, f@_kerb, p.z));
    }
    if (ar < 0) setprimgroup(0, "_flip", @primnum, 1);
    return;
}
removeprim(0, @primnum, 1);  // centre lines and corner chains are input only
float E[] = f[]@_ends;
vector e0 = set(E[0], 0, E[1]), e1 = set(E[2], 0, E[3]);
float kh = f@_kerb;
vector P[];
resize(P, n);
for (int i = 0; i < n; i++) P[i] = point(0, "P", pp[i]);
if (kind == "corner") {  // the band between the chain and its offset towards the road, raised, with its kerb face on the offset line
    vector O[];
    float wd = f@_width;
    offsetline(P, wd, e0, e1, O);
    O[0] = P[0] - wd * e0;  // geom.band_inner: the ends lie exactly the width along the mouth lines
    O[n - 1] = P[n - 1] + wd * e1;
    int top[], bot[], v[];
    vector q[];
    for (int i = 0; i < n; i++) {
        append(top, addpoint(0, P[i] + kh * UP));
        append(v, top[i]);
        append(q, P[i] + kh * UP);
    }
    for (int i = n - 1; i >= 0; i--) {
        append(bot, addpoint(0, O[i]));
        append(top, addpoint(0, O[i] + kh * UP));
        append(v, top[-1]);
        append(q, O[i] + kh * UP);
    }
    string nid = s@pf_node_id;
    tag(face(v, q, UP), "", nid, "sidewalk", -1, "corner");
    for (int i = 0; i < n - 1; i++) {  // bot and the second half of top run from the last chain point back to the first
        int a = n - 1 - i, b = n - 2 - i;
        vector t = O[i + 1] - O[i];
        if (length(t) < 1e-9) continue;
        tag(face(array(bot[a], bot[b], top[n + b], top[n + a]), array(O[i], O[i + 1], O[i + 1] + kh * UP, O[i] + kh * UP), set(t.z, 0, -t.x)),
            "", nid, "kerb", -1, "kerb");
    }
    return;
}
float S[];
resize(S, n);
for (int i = 0; i < n; i++) S[i] = i ? S[i - 1] + distance(P[i - 1], P[i]) : 0;
float a = f@_trim_a, b = S[n - 1] - f@_trim_b;
if (a >= b - 1e-6) return;  // the two junctions eat the street; the network reports it (infeasible)
vector C[];  // geom.cut_line: the centre line between the trims
int j = 0;
while (j < n - 2 && S[j + 1] <= a) j++;
append(C, lerp(P[j], P[j + 1], (a - S[j]) / (S[j + 1] - S[j])));
for (int i = 1; i < n - 1; i++) if (S[i] > a + 1e-6 && S[i] < b - 1e-6) append(C, P[i]);
j = 0;
while (j < n - 2 && S[j + 1] <= b) j++;
append(C, lerp(P[j], P[j + 1], (b - S[j]) / (S[j + 1] - S[j])));
int ns = len(C);
float w[] = f[]@_w;
string ty[] = s[]@_types;
int m = len(w);
float d[];  // offset of each element edge, left to right
int up[];  // the raised elements
resize(d, m + 1); resize(up, m);
d[0] = f@_left;
for (int e = 0; e < m; e++) {
    d[e + 1] = d[e] - w[e];
    up[e] = ty[e] == "sidewalk" || ty[e] == "verge";
}
string sid = s@pf_street_id;
vector X[];  // per station and edge the position, from the offset line of that edge
resize(X, ns * (m + 1));
for (int k = 0; k <= m; k++) {
    vector O[];
    offsetline(C, d[k], e0, e1, O);
    for (int i = 0; i < ns; i++) X[i * (m + 1) + k] = O[i];
}
int lo[], hi[];  // per station and edge: the point at road level and at kerb height, -1 where none is needed
resize(lo, ns * (m + 1)); resize(hi, ns * (m + 1));
for (int i = 0; i < ns; i++) {
    for (int k = 0; k <= m; k++) {
        int raised = (k > 0 && up[k - 1]) || (k < m && up[k]);
        int road = (k > 0 && !up[k - 1]) || (k < m && !up[k]);
        vector p = X[i * (m + 1) + k];
        lo[i * (m + 1) + k] = road ? addpoint(0, p) : -1;
        hi[i * (m + 1) + k] = raised ? addpoint(0, p + kh * UP) : -1;
    }
}
for (int i = 0; i < ns - 1; i++) {
    int q = i * (m + 1), r = q + m + 1;
    for (int e = 0; e < m; e++) {
        float h = up[e] ? kh : 0;
        int v[] = up[e] ? array(hi[q + e], hi[r + e], hi[r + e + 1], hi[q + e + 1]) : array(lo[q + e], lo[r + e], lo[r + e + 1], lo[q + e + 1]);
        vector g[] = array(X[q + e] + h * UP, X[r + e] + h * UP, X[r + e + 1] + h * UP, X[q + e + 1] + h * UP);
        tag(face(v, g, UP), sid, "", ty[e], e, "strip");
    }
    for (int k = 1; k < m; k++) {
        if (up[k - 1] == up[k]) continue;
        vector t = X[r + k] - X[q + k], left = set(t.z, 0, -t.x);  // the kerb faces the road: right of a raised element on the left, else left
        tag(face(array(lo[q + k], lo[r + k], hi[r + k], hi[q + k]), array(X[q + k], X[r + k], X[r + k] + kh * UP, X[q + k] + kh * UP), up[k - 1] ? -left : left),
            sid, "", "kerb", up[k - 1] ? k - 1 : k, "kerb");
    }
}
// End faces: each run of raised elements at both ends, less what a raised surface beyond the mouth covers (the other street of a shared
// mouth, a sidewalk corner). A face looks away from the street. A point between two element edges lies on the mouth line between them.
for (int end = 0; end < 2; end++) {
    int i = end ? ns - 1 : 0;
    float cov[] = end ? f[]@_cover_b : f[]@_cover_a;
    vector away = end ? C[ns - 1] - C[ns - 2] : C[0] - C[1];
    for (int e = 0; e < m; e++) {
        if (!up[e] || (e > 0 && up[e - 1])) continue;
        int er = e;
        while (er + 1 < m && up[er + 1]) er++;
        float cut[] = array(d[er + 1], d[e]);  // the uncovered parts of the run, as pairs of offsets from low to high
        for (int c = 0; c < len(cov); c += 2) {
            float nc[];
            for (int u = 0; u < len(cut); u += 2) {
                if (cov[c + 1] <= cut[u] + 1e-9 || cov[c] >= cut[u + 1] - 1e-9) {
                    append(nc, cut[u]);
                    append(nc, cut[u + 1]);
                    continue;
                }
                if (cov[c] > cut[u] + 1e-9) { append(nc, cut[u]); append(nc, cov[c]); }
                if (cov[c + 1] < cut[u + 1] - 1e-9) { append(nc, cov[c + 1]); append(nc, cut[u + 1]); }
            }
            cut = nc;
        }
        for (int u = 0; u < len(cut); u += 2) {
            float xs[] = array(cut[u]);  // the part's ends and the element edges inside it
            for (int k = er; k > e; k--) if (d[k] > cut[u] + 1e-9 && d[k] < cut[u + 1] - 1e-9) append(xs, d[k]);
            append(xs, cut[u + 1]);
            int vv[];
            vector pos[];
            for (int z = 0; z < len(xs); z++) {  // the position of offset x on the mouth line, between the element edges around it
                int k = er + 1;
                while (k > e + 1 && d[k - 1] <= xs[z]) k--;
                vector g = lerp(X[i * (m + 1) + k], X[i * (m + 1) + k - 1], (xs[z] - d[k]) / (d[k - 1] - d[k]));
                append(vv, addpoint(0, g));
                append(pos, g);
            }
            for (int z = len(xs) - 1; z >= 0; z--) {
                append(vv, addpoint(0, pos[z] + kh * UP));
                append(pos, pos[z] + kh * UP);
            }
            tag(face(vv, pos, away), sid, "", "kerb", e, "kerb");
        }
    }
}
"""


def node(net, kind, name, src=None, **parms):
    n = net.createNode(kind, name)
    if src is not None:
        n.setInput(0, src)
    for k, v in parms.items():
        n.parm(k).set(v)
    return n


if os.path.exists(HDA_PATH):
    os.remove(HDA_PATH)
geo = hou.node("/obj").createNode("geo", "_build_pf_citygen_streets")
sub = geo.createNode("subnet", "pf_citygen_streets")
hda = sub.createDigitalAsset(name="pf_citygen_streets", hda_file_name=HDA_PATH, description="CityGen Streets",
                             min_num_inputs=0, max_num_inputs=0, version="1.0")
hda.allowEditingOfContents()
defn = hda.type().definition()
defn.setIcon("SOP_polyextrude")
defn.addSection("HelpText", HELP)

src = node(hda, "null", "src")
p64 = node(hda, "attribcast", "p64", src, attribs1="P", precision1="fpreal64")
schema = node(hda, "attribwrangle", "schema", p64, snippet=SCHEMA, vex_precision="64")
schema.parm("class").set(0)
read = node(hda, "python", "read", schema, python=READ)
read.setComment("The one Python step: VEX cannot read JSON. Marshalling only, see polyfactory.citygen.streets.houdini.")
nolots = node(hda, "blast", "nolots", read, group="@_kind=lot @_kind=block_interior", grouptype=4)
lots = hda.createNode("switch", "lots")
lots.setInput(0, nolots)
lots.setInput(1, read)
lots.parm("input").setExpression('ch("../lots")')
build = node(hda, "attribwrangle", "build", lots, snippet=BUILD, vex_precision="64")
build.parm("class").set(1)
flip = node(hda, "reverse", "flip", build, group="_flip")
clean = node(hda, "attribdelete", "clean_attribs", flip, ptdel="_*", vtxdel="_*", primdel="_*", dtldel="_*")
groups = node(hda, "groupdelete", "clean_groups", clean, group1="_*")
out = node(hda, "output", "OUT", groups)
out.setDisplayFlag(True)
out.setRenderFlag(True)
hda.layoutChildren()

ptg = hou.ParmTemplateGroup()
f = hou.StringParmTemplate("network", "Network File", 1, string_type=hou.stringParmType.FileReference, file_type=hou.fileType.Any)
f.setHelp("The network.json of the street network (python -m polyfactory.citygen.streets ...).")
f.setTags({"filechooser_pattern": "*.json"})
ptg.append(f)
e = hou.StringParmTemplate("edits", "Edit List", 1, string_type=hou.stringParmType.FileReference, file_type=hou.fileType.Any)
e.setHelp("The edit list of the network. Empty: the .edits.json next to the network file. The review picture outlines its frozen areas.")
e.setTags({"filechooser_pattern": "*.json"})
ptg.append(e)
t = hou.ToggleParmTemplate("lots", "Lots", default_value=True)
t.setHelp("Build the lots and block interiors of the network as flat faces at sidewalk height.")
ptg.append(t)
defn.setParmTemplateGroup(ptg)
opts = defn.options()
opts.setUnlockNewInstances(False)
defn.setOptions(opts)
defn.save(HDA_PATH, template_node=hda)
hda.destroy()
geo.destroy()

back = hou.hda.definitionsInFile(HDA_PATH)[0]
assert all(back.parmTemplateGroup().find(k) for k in ("network", "edits", "lots")), "parameters missing"
assert "CityGen Streets" in back.sections()["HelpText"].contents(), "help card missing"
print("[pf_citygen_streets] created: " + HDA_PATH)
