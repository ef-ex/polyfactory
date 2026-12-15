"""Create `pf_citygen_streets`, the street geometry of a citygen v2 network file, as a SOP HDA.

    hython devScripts/create_pf_citygen_streets_hda.py

Plan: ideas/citygen_streets.md section 0.10, milestone N4. One parameter, the network file (and a toggle for lots).

    src [null] -> p64 [attribcast P to 64 bit] -> schema [detail wrangle, 64 bit] -> read [python] -> nolots [blast] -> lots [switch]
      -> build [prim wrangle, 64 bit] -> flip [reverse] -> clean_attribs -> clean_groups -> OUT

read is the one Python step (polyfactory.citygen.streets.houdini.marshal): VEX cannot read JSON. It writes the centre lines,
junction polygons and lot polygons with their data and decides nothing. build is one wrangle over all prims: strips, kerbs,
heights and winding. P is 64 bit, so a seam at 1.3 km is not rounded to float32 (1.2e-4 m there).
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
_pkg = hou.text.expandString("$POLYFACTORY").replace(chr(92), "/").rstrip("/") + "/scripts/python"
if os.path.isdir(_pkg) and _pkg not in sys.path:
    sys.path.append(_pkg)
from polyfactory.citygen.streets import houdini
houdini.sop(hou.pwd())
"""

SCHEMA = """// The attributes, declared here so that the numbers are 64 bit (an attribute made in Python is 32 bit) and all six pf_ ones always exist.
float f[];
string t[];
string num[] = {"_trim_a", "_trim_b", "_left", "_kerb"};
string str[] = {"pf_street_id", "pf_node_id", "pf_lot_id", "pf_element", "pf_kind", "_kind"};
foreach (string n; num) addprimattrib(0, n, 0.0);
foreach (string n; str) addprimattrib(0, n, "");
addprimattrib(0, "pf_element_index", -1);
addprimattrib(0, "_w", f);
addprimattrib(0, "_types", t);
"""

BUILD = r"""// One run over every prim. A street centre line becomes one strip per cross-section element between its two trims, kerb faces
// where the height changes, and end faces on the raised elements at both ends. The strip edges are the offset lines of
// geom.offset (mitered at each vertex), cut as junction.py cuts them, so a strip ends exactly on its junction mouth.

// The centre point c at distance s along the line and the offset vector v there: c + d * v lies d to the left (junction.py _Arm.at).
void station(vector P[]; vector M[]; float S[]; float s; vector c; vector v) {
    int j = 0;
    while (j < len(S) - 2 && S[j + 1] <= s) j++;
    float t = (s - S[j]) / (S[j + 1] - S[j]);
    c = lerp(P[j], P[j + 1], t);
    v = lerp(M[j], M[j + 1], t);
}

int pick(int lo[]; int hi[]; int up; int i) { return up ? hi[i] : lo[i]; }

void tag(int pr; string sid; string el; int idx; string kind) {
    setprimattrib(0, "pf_street_id", pr, sid);
    setprimattrib(0, "pf_element", pr, el);
    setprimattrib(0, "pf_element_index", pr, idx);
    setprimattrib(0, "pf_kind", pr, kind);
}

string kind = s@_kind;
int pp[] = primpoints(0, @primnum);
int n = len(pp);
if (kind != "street") {  // a junction at road level, a lot at the kerb height of its street; both face up
    s@pf_kind = kind;
    float ar = 0;
    for (int i = 0; i < n; i++) {
        vector p = point(0, "P", pp[i]);
        vector q = point(0, "P", pp[(i + 1) % n]);
        ar += p.x * q.z - q.x * p.z;
        if (kind == "lot") setpointattrib(0, "P", pp[i], set(p.x, f@_kerb, p.z));
    }
    if (ar < 0) setprimgroup(0, "_flip", @primnum, 1);
    return;
}
removeprim(0, @primnum, 1);  // the centre line is input only
vector P[]; float S[];
resize(P, n); resize(S, n);
for (int i = 0; i < n; i++) {
    P[i] = point(0, "P", pp[i]);
    S[i] = i ? S[i - 1] + distance(P[i - 1], P[i]) : 0;
}
float a = f@_trim_a, b = S[n - 1] - f@_trim_b;
if (a >= b) return;  // the two junctions eat the street; the network reports it (infeasible)
vector M[];  // geom.offset: the miter of the two segment normals, the left of a heading (dx, dz) is (dz, -dx)
resize(M, n);
for (int i = 0; i < n; i++) {
    vector u0 = normalize(P[max(i, 1)] - P[max(i, 1) - 1]);
    vector u1 = normalize(P[min(i, n - 2) + 1] - P[min(i, n - 2)]);
    vector n0 = set(u0.z, 0, -u0.x), n1 = set(u1.z, 0, -u1.x);
    float k = 1 + dot(n0, n1);
    M[i] = k > 1e-6 ? (n0 + n1) / k : n0;
}
float st[] = array(a);  // stations: the two cuts and the centre vertices between them
for (int i = 1; i < n - 1; i++) if (S[i] > a + 1e-6 && S[i] < b - 1e-6) append(st, S[i]);
append(st, b);
int ns = len(st);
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
float kh = f@_kerb;
string sid = s@pf_street_id;
int lo[], hi[];  // per station and edge: the point at road level and at kerb height, -1 where none is needed
resize(lo, ns * (m + 1)); resize(hi, ns * (m + 1));
for (int i = 0; i < ns; i++) {
    vector c, v;
    station(P, M, S, st[i], c, v);
    for (int k = 0; k <= m; k++) {
        int raised = (k > 0 && up[k - 1]) || (k < m && up[k]);
        int road = (k > 0 && !up[k - 1]) || (k < m && !up[k]);
        vector p = c + d[k] * v;
        lo[i * (m + 1) + k] = road || i == 0 || i == ns - 1 ? addpoint(0, p) : -1;
        hi[i * (m + 1) + k] = raised ? addpoint(0, p + set(0, kh, 0)) : -1;
    }
}
for (int i = 0; i < ns - 1; i++) {
    int q = i * (m + 1), r = q + m + 1;
    for (int e = 0; e < m; e++)
        tag(addprim(0, "poly", pick(lo, hi, up[e], q + e), pick(lo, hi, up[e], r + e), pick(lo, hi, up[e], r + e + 1), pick(lo, hi, up[e], q + e + 1)),
            sid, ty[e], e, "strip");
    for (int k = 1; k < m; k++)
        if (up[k - 1] != up[k])
            tag(addprim(0, "poly", lo[q + k], lo[r + k], hi[r + k], hi[q + k]), sid, "kerb", up[k - 1] ? k - 1 : k, "kerb");
}
int ends[] = array(0, ns - 1);
foreach (int i; ends) {  // close each run of raised elements at both ends
    for (int e = 0; e < m; e++) {
        if (!up[e] || (e > 0 && up[e - 1])) continue;
        int e1 = e;
        while (e1 + 1 < m && up[e1 + 1]) e1++;
        int pr = addprim(0, "poly");
        for (int k = e; k <= e1 + 1; k++) addvertex(0, pr, hi[i * (m + 1) + k]);
        for (int k = e1 + 1; k >= e; k--) addvertex(0, pr, lo[i * (m + 1) + k]);
        tag(pr, sid, "kerb", e, "kerb");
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

src = node(hda, "null", "src")
p64 = node(hda, "attribcast", "p64", src, attribs1="P", precision1="fpreal64")
schema = node(hda, "attribwrangle", "schema", p64, snippet=SCHEMA, vex_precision="64")
schema.parm("class").set(0)
read = node(hda, "python", "read", schema, python=READ)
read.setComment("The one Python step: VEX cannot read JSON. Marshalling only, see polyfactory.citygen.streets.houdini.")
nolots = node(hda, "blast", "nolots", read, group="@_kind=lot", grouptype=4)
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
t = hou.ToggleParmTemplate("lots", "Lots", default_value=True)
t.setHelp("Build the lots of the network as flat faces at sidewalk height.")
ptg.append(t)
defn.setParmTemplateGroup(ptg)
opts = defn.options()
opts.setUnlockNewInstances(False)
defn.setOptions(opts)
defn.save(HDA_PATH, template_node=hda)
hda.destroy()
geo.destroy()

back = hou.hda.definitionsInFile(HDA_PATH)[0]
assert back.parmTemplateGroup().find("network") and back.parmTemplateGroup().find("lots"), "parameters missing"
print("[pf_citygen_streets] created: " + HDA_PATH)
