"""The VEX of the construction level of pf_citygen_buildings (milestone BV6), imported by create_pf_citygen_buildings_hda.py.

Every piece (a brick, an earth lift, a joist, a board strip, a rafter, ...) is a point at the centre of its box with orient, `_size` (length, height,
depth in its own frame: x along it, y up, z across) and the prototype name pf_proto "box/LxHxD" (0.1 mm). One packed box per prototype is copied
to the points, so a brick house holds a few dozen boxes. A cut brick is its own prototype. Vaults are polygons (not boxes).
"""

PIECE = r"""

// A piece: a point at the box centre c with its length along x, its height along y and its size sz (length, height, depth), rounded to 0.1 mm.
// Its mass is the rounded box volume times the density. Returns the point.
int piece(vector c; vector x; vector y; vector sz; string name; string eid; string bid; string sty; string kind; string part; int st; string mat;
          float dens; float mt; float jt) {
    vector s = set(rint(sz.x * 1e4) / 1e4, rint(sz.y * 1e4) / 1e4, rint(sz.z * 1e4) / 1e4);
    vector X = normalize(x), Y = normalize(y);
    vector Z = normalize(cross(X, Y));
    matrix3 m = set(X, Y, Z);
    int p = addpoint(0, c);
    setpointattrib(0, "orient", p, quaternion(m));
    setpointattrib(0, "_size", p, s);
    setpointattrib(0, "_r", p, kind == "masonry" ? 0.5 * length(s) : 0.0);
    setpointattrib(0, "_mt", p, mt);
    setpointattrib(0, "_jt", p, jt);
    setpointattrib(0, "pf_proto", p, sprintf("box/%.4fx%.4fx%.4f", s.x, s.y, s.z));
    setpointattrib(0, "name", p, name);
    setpointattrib(0, "pf_element_id", p, eid);
    setpointattrib(0, "pf_building_id", p, bid);
    setpointattrib(0, "pf_style", p, sty);
    setpointattrib(0, "pf_kind", p, kind);
    setpointattrib(0, "pf_part", p, part);
    setpointattrib(0, "pf_storey", p, st);
    setpointattrib(0, "pf_material", p, mat);
    setpointattrib(0, "pf_density", p, dens);
    setpointattrib(0, "pf_mass", p, s.x * s.y * s.z * dens);
    vector cd = mat == "brick" ? set(0.62, 0.27, 0.18) : mat == "earth" ? set(0.66, 0.55, 0.40) : mat == "steel" ? set(0.25, 0.27, 0.3) : set(0.72, 0.55, 0.32);
    if (part == "soldier") cd = set(0.5, 0.2, 0.14);
    setpointattrib(0, "Cd", p, cd);
    setpointgroup(0, "_piece", p, 1);
    return p;
}

void declare() {
    addpointattrib(0, "orient", vector4(set(0.0, 0.0, 0.0, 1.0)));
    setattribtypeinfo(0, "point", "orient", "quaternion");
    addpointattrib(0, "_size", {0, 0, 0});
    addpointattrib(0, "Cd", {1, 1, 1});
    string fs[] = {"_r", "_mt", "_jt", "pf_density", "pf_mass"};
    foreach (string k; fs) addpointattrib(0, k, 0.0);
    string ss[] = {"pf_proto", "name", "pf_element_id", "pf_building_id", "pf_style", "pf_kind", "pf_part", "pf_material"};
    foreach (string k; ss) addpointattrib(0, k, "");
    addpointattrib(0, "pf_storey", 0);
}
"""

BRICKS = PIECE + r"""
// One run over the masonry rows: lay the units of a wall course by course. A row (_rows, 9 numbers: parity, row, w0, w1, u0, u1, unit length,
// pitch, first length) is a line of units across the wall depth w0..w1 from u0 to u1 along the wall line; the courses take the rows of their parity
// (Blockverband: stretcher and header courses take turns; the corner goes to the walls in turn). A unit is cut by the holes (_holes, 6 numbers:
// u0, u1, z0, z1, w0, w1; w0 < 0 is through the wall, else only the part deeper than w0 goes: a parapet niche or a joist pocket), by the slope of
// a gable (_slope: the top is under the two roof planes), and by the eaves (_eaves, 10 numbers each: the rafters' underside and the foot purlin).
// A part thinner than MIN is left out (a joint). Soldier courses (_sold: u0, u1, z0, z1) are bricks on end over the openings.
#define MIN 0.01

// The parts of box bx (u0 u1 w0 w1 z0 z1) outside hole h (u0 u1 z0 z1 w0 w1), 6 numbers per part. A cut in depth keeps the front part to w0 - hj.
function float[] minus(float bx[]; float h[]; float hj) {
    float o[];
    float e = 1e-7;
    float hw0 = h[4] < 0 ? -1e9 : h[4];
    if (bx[0] >= h[1] - e || bx[1] <= h[0] + e || bx[4] >= h[3] - e || bx[5] <= h[2] + e || bx[3] <= hw0 + e || bx[2] >= h[5] - e) return bx;
    if (bx[0] < h[0]) append(o, array(bx[0], h[0], bx[2], bx[3], bx[4], bx[5]));
    if (bx[1] > h[1]) append(o, array(h[1], bx[1], bx[2], bx[3], bx[4], bx[5]));
    float m0 = max(bx[0], h[0]), m1 = min(bx[1], h[1]);
    if (bx[4] < h[2]) append(o, array(m0, m1, bx[2], bx[3], bx[4], h[2]));
    if (bx[5] > h[3]) append(o, array(m0, m1, bx[2], bx[3], h[3], bx[5]));
    float n0 = max(bx[4], h[2]), n1 = min(bx[5], h[3]);
    if (h[4] >= 0 && bx[2] < h[4] - hj) append(o, array(m0, m1, bx[2], min(bx[3], h[4] - hj), n0, n1));
    if (bx[3] > h[5]) append(o, array(m0, m1, h[5], bx[3], n0, n1));
    return o;
}

// The highest top a unit may have under the eaves: per eave edge, at its plan corners within the edge's span (extended by d2 at both ends: at an
// inner corner of the roof outline the foot purlins run on past the edge until they meet), under the rafters' underside (z0 + tan * d - upright
// rafter depth) and, from d1 on, under the foot purlin's bottom. Beyond d2 from an eave line the eave does not cap.
float cap(vector pts[]; float ev[]) {
    float top = 1e9;
    for (int k = 0; k < len(ev); k += 10) {
        vector a = set(ev[k], 0.0, ev[k + 1]), b = set(ev[k + 2], 0.0, ev[k + 3]);
        float L = length(b - a);
        vector u = (b - a) / L;
        float dmin = 1e9, dmax = -1e9;
        int any = 0;
        foreach (vector p; pts) {
            float t = dot(p - a, u);
            if (t < -ev[k + 8] - 1e-6 || t > L + ev[k + 8] + 1e-6) continue;
            float d = abs(u.x * (p.z - a.z) - u.z * (p.x - a.x));
            dmin = min(dmin, d);
            dmax = max(dmax, d);
            any = 1;
        }
        if (!any || dmin > ev[k + 8] - 1e-6) continue;
        float z0 = ev[k + 4], tp = ev[k + 5], rhc = ev[k + 6], d1 = ev[k + 7], ph = ev[k + 9];
        float c = z0 + tp * dmin - rhc;
        if (dmax > d1 - 1e-6) c = min(c, z0 + tp * d1 - rhc - ph);
        top = min(top, c);
    }
    return top;
}

string eid = s@pf_element_id, bid = s@pf_building_id, sty = s@pf_style, mat = s@_mat;
int st = i@pf_storey;
float dens = f@_dens, mt = f@_mt, jt = f@_jt;
vector a = v@_a, b = v@_b, nin = v@_in, un = v@_unit;
float L = length(b - a);
vector ux = (b - a) / L;
float z0 = f@_z0, H = f@_h, crs = f@_course, slope = f@_slope;
float hj = crs - un.z;
float R[] = f[]@_rows;
float HO[] = f[]@_holes;
float SO[] = f[]@_sold;
float EV[] = f[]@_eaves;
declare();
int nc = int(ceil(H / crs - 1e-6));
for (int c = 0; c < nc; c++) {
    float zc0 = z0 + c * crs, zc1 = min(zc0 + un.z, z0 + H);
    if (zc1 - zc0 < MIN) continue;
    for (int r = 0; r < len(R); r += 9) {
        if (int(R[r]) != c % 2) continue;
        float w0 = R[r + 2], w1 = R[r + 3], u0 = R[r + 4], u1 = R[r + 5], ln = R[r + 6], pitch = R[r + 7], first = R[r + 8];
        float lo = u0, hi = u1;
        if (slope >= 0) {  // a gable: the course is as long as the roof planes allow at its top
            lo = max(lo, (zc1 - z0) / slope);
            hi = min(hi, L - (zc1 - z0) / slope);
        }
        float x = u0;
        int i = 0;
        while (x < u1 - 1e-7) {
            float x1 = min(x + (i == 0 ? first : ln), u1);
            float parts[] = array(max(x, lo), min(x1, hi), w0, w1, zc0, zc1);
            if (parts[1] - parts[0] < MIN) resize(parts, 0);
            for (int h = 0; h < len(HO) && len(parts); h += 6) {
                float hole[] = HO[h:h + 6];
                float nx[];
                for (int q = 0; q < len(parts); q += 6) append(nx, minus(parts[q:q + 6], hole, hj));
                parts = nx;
            }
            int np = 0;
            for (int q = 0; q < len(parts); q += 6) {
                float bx[] = parts[q:q + 6];
                if (len(EV)) {
                    vector cs[] = array(a + ux * bx[0] + nin * bx[2], a + ux * bx[1] + nin * bx[2], a + ux * bx[0] + nin * bx[3], a + ux * bx[1] + nin * bx[3]);
                    bx[5] = min(bx[5], cap(cs, EV));
                }
                if (bx[1] - bx[0] < MIN || bx[3] - bx[2] < MIN || bx[5] - bx[4] < MIN) continue;
                vector ctr = a + ux * (bx[0] + bx[1]) / 2 + nin * (bx[2] + bx[3]) / 2 + set(0.0, (bx[4] + bx[5]) / 2, 0.0);
                string nm = sprintf("%s/c%d/r%d/%d", eid, c, int(R[r + 1]), i) + (len(parts) > 6 ? sprintf(".%d", np) : "");
                piece(ctr, ux, UP, set(bx[1] - bx[0], bx[5] - bx[4], bx[3] - bx[2]), nm, eid, bid, sty, "masonry", "unit", st, mat, dens, mt, jt);
                np++;
            }
            x = x1 + hj;
            i++;
        }
    }
}
// Soldier courses: bricks on end (height = brick length) with their width across the wall in rows of one head, their thickness along the wall.
float depth = f@_depth;
int kd = max(1, int(floor((depth + hj) / (un.y + hj) + 0.5)));
for (int s = 0; s < len(SO); s += 4) {
    float s0 = SO[s], s1 = SO[s + 1], h0 = SO[s + 2], h1 = SO[s + 3];
    float hh = min(un.x, h1 - h0);
    int nu = int(floor((s1 - s0 + hj) / (un.z + hj)));
    float gap = (s1 - s0 - nu * un.z) / max(nu - 1, 1);  // the joints share the width of the opening
    for (int k = 0; k < kd; k++) {
        float wa = k * (un.y + hj), wb = min(wa + un.y, depth);
        for (int j = 0; j < nu; j++) {
            float ua = s0 + j * (un.z + gap);
            vector ctr = a + ux * (ua + un.z / 2) + nin * (wa + wb) / 2 + set(0.0, h0 + hh / 2, 0.0);
            piece(ctr, ux, UP, set(un.z, hh, wb - wa), sprintf("%s/l%d/%d/%d", eid, s / 4, k, j), eid, bid, sty, "masonry", "soldier", st, mat, dens, mt, jt);
        }
    }
}
removeprim(0, @primnum, 1);
"""

MEMBERS = PIECE + r"""
// One run over the member, covering and vault rows. member: a box from end face centre _a to _b, section _sec (width, height) with its height
// along _up. covering: one board strip per joist (_strips: ax az bx bz width, 5 each) at _z0, _h thick. vault: a brick arch between _a and _b
// (the axis at the springing height), span _w, rise _h, shell _depth, as one closed solid of NV segments (a polygon piece, not a box).
#define NV 8
string eid = s@pf_element_id, bid = s@pf_building_id, sty = s@pf_style, mat = s@_mat, role = s@_role;
int st = i@pf_storey;
float dens = f@_dens, mt = f@_mt, jt = f@_jt;
string kind = s@_kind;
declare();
if (kind == "member") {
    vector a = v@_a, b = v@_b, sec = v@_sec;
    piece((a + b) / 2, b - a, v@_up, set(length(b - a), sec.y, sec.x), eid, eid, bid, sty, "member", role, st, mat, dens, mt, jt);
} else if (kind == "covering") {
    float S[] = f[]@_strips;
    for (int k = 0; k < len(S); k += 5) {
        vector a = set(S[k], f@_z0 + f@_h / 2, S[k + 1]), b = set(S[k + 2], f@_z0 + f@_h / 2, S[k + 3]);
        piece((a + b) / 2, b - a, UP, set(length(b - a), f@_h, S[k + 4]), sprintf("%s/%d", eid, k / 5), eid, bid, sty, "covering", "boards", st, mat, dens, mt, jt);
    }
} else if (kind == "vault") {
    vector a = v@_a, b = v@_b;
    vector d = normalize(b - a), n = normalize(cross(d, UP));
    float w = f@_w, rise = f@_h, t = f@_depth;
    float r = (w * w / 4 + rise * rise) / (2 * rise), th = asin(w / 2 / r);
    vector P[];
    for (int e = 0; e < 2; e++)
        for (int side = 0; side < 2; side++)
            for (int i = 0; i <= NV; i++) {
                float ang = -th + 2 * th * i / NV;
                float rr = side ? r + t : r;
                vector q = (e ? b : a) + n * (rr * sin(ang)) + UP * (rr * cos(ang) - (r - rise));
                append(P, q);
            }
    int id[];
    foreach (vector q; P) append(id, addpoint(0, q));
    int m = NV + 1;  // points per arc; index: end * 2m + side * m + i
    vector ctr = (a + b) / 2 + UP * rise;
    int prs[];
    for (int i = 0; i < NV; i++)
        for (int side = 0; side < 2; side++) {
            int q[] = array(id[side * m + i], id[side * m + i + 1], id[2 * m + side * m + i + 1], id[2 * m + side * m + i]);
            vector pos[] = array(P[side * m + i], P[side * m + i + 1], P[2 * m + side * m + i + 1], P[2 * m + side * m + i]);
            vector cen = (pos[0] + pos[1] + pos[2] + pos[3]) / 4;
            vector out = side ? cen - ((a + b) / 2 - UP * (r - rise)) : ((a + b) / 2 - UP * (r - rise)) - cen;
            append(prs, face(q, pos, out));
        }
    for (int e = 0; e < 2; e++) {
        int q[];
        vector pos[];
        for (int i = 0; i <= NV; i++) { append(q, id[e * 2 * m + i]); append(pos, P[e * 2 * m + i]); }
        for (int i = NV; i >= 0; i--) { append(q, id[e * 2 * m + m + i]); append(pos, P[e * 2 * m + m + i]); }
        append(prs, face(q, pos, e ? d : -d));
    }
    for (int i = 0; i < 2; i++) {  // the two springing faces
        int k = i ? NV : 0;
        int q[] = array(id[k], id[m + k], id[3 * m + k], id[2 * m + k]);
        vector pos[] = array(P[k], P[m + k], P[3 * m + k], P[2 * m + k]);
        append(prs, face(q, pos, i ? n : -n));
    }
    float area = th * ((r + t) * (r + t) - r * r), vol = area * length(b - a);
    foreach (int pr; prs) {
        tag(pr, "vault", eid, st, bid, sty);
        setprimattrib(0, "name", pr, eid);
        setprimattrib(0, "pf_part", pr, "vault");
        setprimattrib(0, "pf_material", pr, mat);
        setprimattrib(0, "pf_density", pr, dens);
        setprimattrib(0, "pf_mass", pr, vol * dens);
        setprimattrib(0, "Cd", pr, set(0.55, 0.25, 0.17));
    }
}
removeprim(0, @primnum, 1);
"""

FRAME = PIECE + r"""
// One run (detail) over the roof faces of the shell (gable and hip wrangles), for the roofs that have a frame row in input 1 (_fp: 2 numbers per
// key of houdini.FRAME). The faces of one roof that lie in one plane are one slope. Per slope, in its coordinates t (along the eave, c) and h (up the
// slope in plan, -g), with the eave line h0 where the plane is at the wall top z0:
//   rafters every rafterSpacing along t, their top face in the roof plane, from the lowest to the highest point of the slope at t (between the
//   inner faces of the masonry gables, _fp gables); a foot purlin on the eave walls (footM from the eave line, its top under the rafters);
//   wiener_dachstuhl: a middle purlin at midPurlinAt of the rise on posts every trussSpacing, each post on a tie (Bundtram, half per slope,
//   from the post to the ridge line; only on slopes with a ridge line, not on the hip ends);
//   kehlbalkendach: a collar (half per slope) under each rafter at collarAt of the rise.
// Where two purlins of a roof cross (the foot purlins at an inner corner) the one laid first runs through and the other stops at its side face.
// A slope whose middle purlin would leave no post as tall as it is wide over the tie gets no middle purlin, posts or ties.
// Ponytail: no hip or valley rafters, no Brustriegel or Streben; the halves of a tie or collar meet under the ridge as two pieces; a lap joint at a
// purlin crossing is two boxes, one stopped at the other.

// The stretches [h0, h1] of the line t = const inside the slope's faces (flat lists of (t, h) per face, with counts), joined.
function float[] chordt(float T[]; float Hh[]; int cnt[]; float t) {
    float xs[];
    int o = 0;
    foreach (int n; cnt) {
        float hs[];
        for (int i = 0; i < n; i++) {
            int j = (i + 1) % n;
            float ta = T[o + i], tb = T[o + j];
            if ((ta <= t) != (tb <= t)) append(hs, Hh[o + i] + (t - ta) / (tb - ta) * (Hh[o + j] - Hh[o + i]));
        }
        hs = sort(hs);
        for (int i = 0; i + 1 < len(hs); i += 2) append(xs, array(hs[i], hs[i + 1]));
        o += n;
    }
    float out[];  // join touching stretches
    int idx[] = argsort(xs[::2]);  // sort by start
    foreach (int k; idx) {
        float s0 = xs[2 * k], s1 = xs[2 * k + 1];
        if (len(out) && s0 <= out[-1] + 1e-6) out[-1] = max(out[-1], s1);
        else append(out, array(s0, s1));
    }
    return out;
}

// The longest stretch of chordt at t: (lo, hi), or (1, 0) if none.
vector2 longest(float T[]; float Hh[]; int cnt[]; float t) {
    float c[] = chordt(T, Hh, cnt, t);
    vector2 best = set(1.0, 0.0);
    for (int i = 0; i < len(c); i += 2) if (c[i + 1] - c[i] > best.y - best.x) best = set(c[i], c[i + 1]);
    return best;
}

// A point on the roof plane at (t, h), lowered by `down` along the plane normal.
vector on(vector c; vector g; vector n; float z0; float tp; float h0; float t; float h; float down) {
    return c * t - g * h + set(0.0, z0 + tp * (h - h0), 0.0) - n * down;
}

// The stretch [u0, u1] of a purlin along c at plan distance hh (its top at height y), shortened where it would cross a purlin laid before (PA, PB:
// their end centres, pw wide, ph high).
vector2 uncross(vector c; vector g; float hh; float y; float u0; float u1; float pw; float ph; vector PA[]; vector PB[]) {
    float a0 = u0, a1 = u1;
    vector2 c2 = set(c.x, c.z), o2 = set(-g.x * hh, -g.z * hh);
    for (int k = 0; k < len(PA); k++) {
        if (abs(PA[k].y - (y - ph / 2)) > ph) continue;
        vector2 A2 = set(PA[k].x, PA[k].z), e2 = set(PB[k].x - PA[k].x, PB[k].z - PA[k].z);
        float le = length(e2);
        e2 /= le;
        float sn = c2.x * e2.y - c2.y * e2.x;
        if (abs(sn) < 0.1) continue;  // parallel
        vector2 w = o2 - A2;
        float t = -(e2.x * w.y - e2.y * w.x) / (e2.x * c2.y - e2.y * c2.x), sp = (c2.x * w.y - c2.y * w.x) / sn;
        float half = pw / 2 * (1 + abs(dot(c2, e2))) / abs(sn);
        if (sp < -half || sp > le + half || t - half >= a1 || t + half <= a0) continue;
        if (t < (a0 + a1) / 2) a0 = max(a0, t + half); else a1 = min(a1, t - half);
    }
    return set(a0, a1);
}

declare();
vector PA[], PB[];  // the purlins laid so far in this roof
string key[];
int prs[];
for (int pr = 0; pr < nprimitives(0); pr++) {
    if (prim(0, "pf_kind", pr) != "roof") continue;
    string eid = prim(0, "pf_element_id", pr);
    if (findattribval(1, "prim", "pf_element_id", eid + "/frame") < 0) continue;
    vector n = 0;
    int pts[] = primpoints(0, pr);
    vector P0 = point(0, "P", pts[0]);
    for (int i = 0; i < len(pts); i++) {
        vector a = point(0, "P", pts[i]), b = point(0, "P", pts[(i + 1) % len(pts)]);
        n += set((a.y - b.y) * (a.z + b.z), (a.z - b.z) * (a.x + b.x), (a.x - b.x) * (a.y + b.y));
    }
    n = normalize(n);
    if (n.y < 0) n = -n;
    if (n.y < 0.2 || n.y > 0.995) continue;  // fire walls, soffits and flat caps carry no rafters
    append(key, sprintf("%s|%+.4f|%+.4f|%+.4f|%+.3f", eid, n.x, n.y, n.z, dot(n, P0)));
    append(prs, pr);
}
int order[] = argsort(key);
int gi = 0;  // the slope number within its roof (the keys sort by roof id first)
string last = "";
for (int k = 0; k < len(order);) {
    int k1 = k;
    string kk = key[order[k]];
    string eid = prim(0, "pf_element_id", prs[order[k]]);
    while (k1 < len(order) && key[order[k1]] == kk) k1++;
    if (eid != last) { gi = 0; resize(PA, 0); resize(PB, 0); }
    last = eid;
    int fr = findattribval(1, "prim", "pf_element_id", eid + "/frame"), rr = findattribval(1, "prim", "pf_element_id", eid);
    float fp[] = prim(1, "_fp", fr);
    string typ = prim(1, "_ftype", fr), mat = prim(1, "_mat", fr), fid = eid + "/frame", bid = prim(1, "pf_building_id", fr), sty = prim(1, "pf_style", fr);
    float dens = prim(1, "_dens", fr), jt = prim(1, "_jt", fr), mt = prim(1, "_mt", fr);
    float z0 = prim(1, "_z0", rr), tp = tan(radians(prim(1, "_pitch", rr)));
    // _fp: rafterM(w, h) spacing purlinM(w, h) postM(w, h) tieM(w, h) trussSpacing midAt collarM(w, h) collarAt footM gables(lo, hi) (2 numbers each)
    float rw = fp[0], rh = fp[1], rsp = fp[2], pw = fp[4], ph = fp[5], qw = fp[6], tw = fp[8], th = fp[9], tsp = fp[10], mid = fp[12];
    float cw = fp[14], ch = fp[15], cat = fp[16], footM = fp[18];
    // the slope's frame
    int pr0 = prs[order[k]];
    vector n = 0;
    int pts0[] = primpoints(0, pr0);
    for (int i = 0; i < len(pts0); i++) {
        vector a = point(0, "P", pts0[i]), b = point(0, "P", pts0[(i + 1) % len(pts0)]);
        n += set((a.y - b.y) * (a.z + b.z), (a.z - b.z) * (a.x + b.x), (a.x - b.x) * (a.y + b.y));
    }
    n = normalize(n);
    if (n.y < 0) n = -n;
    vector g = normalize(set(n.x, 0.0, n.z));  // downhill in plan
    vector c = set(-g.z, 0.0, g.x);
    float rq[] = prim(1, "_ridge", rr);
    float sg = dot(c, set(rq[0], 0.0, rq[1]));  // t along c is +- the ridge coordinate
    float lim0 = sg > 0 ? fp[20] : -fp[21], lim1 = sg > 0 ? fp[21] : -fp[20];
    vector p0 = point(0, "P", pts0[0]);
    float h0 = dot(p0, -g) - (p0.y - z0) / tp;
    float T[], Hh[];
    int cnt[];
    float tmin = 1e18, tmax = -1e18, hmax = -1e18;
    for (int q = k; q < k1; q++) {
        int pp[] = primpoints(0, prs[order[q]]);
        foreach (int p; pp) {
            vector x = point(0, "P", p);
            append(T, dot(x, c));
            append(Hh, dot(x, -g));
            tmin = min(tmin, T[-1]); tmax = max(tmax, T[-1]); hmax = max(hmax, Hh[-1]);
        }
        append(cnt, len(pp));
    }
    float rhc = rh / cos(atan(tp));
    vector dup = normalize(-g + set(0.0, tp, 0.0));
    string sl = sprintf("%s/s%d", fid, gi);
    // rafters
    float ta = max(tmin, lim0) + rw / 2, tb = min(tmax, lim1) - rw / 2;
    int nr = ta <= tb ? int(floor((tb - ta) / rsp)) + 1 : 0;
    float t0 = (ta + tb) / 2 - (nr - 1) * rsp / 2;
    float Rt[], Rlo[], Rhi[];
    for (int j = 0; j < nr; j++) {
        float t = t0 + j * rsp;
        vector2 a = longest(T, Hh, cnt, t - rw / 2 + 1e-4), m = longest(T, Hh, cnt, t), b = longest(T, Hh, cnt, t + rw / 2 - 1e-4);
        float lo = max(max(a.x, m.x), b.x), hi = min(min(a.y, m.y), b.y);
        hi -= rh * sin(atan(tp));  // the end face is square to the rafter: its lower edge, not its top, reaches the ridge or hip line
        if (hi - lo < 0.3) continue;
        // ponytail: no valley rafter (Kehlsparren), so a jack rafter whose foot ends on a valley above the foot purlin would hang in the air: it
        // is left out. Add the valley rafter when L and T roofs need a closed frame.
        if (lo > h0 + footM + pw / 2) continue;
        vector A = on(c, g, n, z0, tp, h0, t, lo, rh / 2), B = on(c, g, n, z0, tp, h0, t, hi, rh / 2);
        piece((A + B) / 2, B - A, n, set(length(B - A), rh, rw), sprintf("%s/r%d", sl, j), fid, bid, sty, "frame", "rafter", 0, mat, dens, mt, jt);
        append(Rt, t); append(Rlo, lo); append(Rhi, hi);
    }
    // a horizontal member along c at plan distance h, its top at y, clipped to the slope and to the gable margin; one per stretch
    float hp = h0 + footM, ytop = z0 + tp * (footM - pw / 2) - rhc;
    for (int pass = 0; pass < 2; pass++) {
        if (pass == 1 && typ != "wiener_dachstuhl") break;
        float hh = pass ? h0 + mid * (hmax - h0) : hp;
        float yt = pass ? z0 + tp * (hh - pw / 2 - h0) - rhc : ytop;
        if (pass == 1 && yt - ph - (z0 + th) < qw) break;  // no room for a post over the tie
        // the stretches of the line h = hh in the slope: swap the roles of t and h
        float cs[] = chordt(Hh, T, cnt, hh);
        for (int i = 0; i < len(cs); i += 2) {
            vector2 uu = uncross(c, g, hh, yt, max(cs[i], lim0), min(cs[i + 1], lim1), pw, ph, PA, PB);
            float u0 = uu.x, u1 = uu.y;
            if (u1 - u0 < 0.5) continue;
            vector A = c * u0 - g * hh + set(0.0, yt - ph / 2, 0.0), B = c * u1 - g * hh + set(0.0, yt - ph / 2, 0.0);
            string pn = sprintf("%s/%s%d", sl, pass ? "m" : "f", i / 2);
            piece((A + B) / 2, B - A, UP, set(u1 - u0, ph, pw), pn, fid, bid, sty, "frame", "purlin", 0, mat, dens, mt, jt);
            append(PA, A); append(PB, B);
            if (pass == 1) {  // posts on ties every trussSpacing along the purlin, ties to the ridge line
                vector2 top = longest(Hh, T, cnt, hmax - 0.01);
                int ridge = top.y - top.x > 1.0;
                int np = int(floor((u1 - u0 - qw) / tsp)) + 1;
                float s0 = (u0 + u1) / 2 - (np - 1) * tsp / 2;
                for (int j = 0; j < np; j++) {
                    float t = s0 + j * tsp;
                    float yb = z0 + (ridge ? th : 0.0), ye = yt - ph;
                    vector Pb = c * t - g * hh + set(0.0, yb, 0.0), Pe = c * t - g * hh + set(0.0, ye, 0.0);
                    piece((Pb + Pe) / 2, Pe - Pb, -g, set(ye - yb, qw, qw), sprintf("%s/p%d", pn, j), fid, bid, sty, "frame", "post", 0, mat, dens, mt, jt);
                    if (ridge) {
                        vector Ta = c * t - g * (hh - qw / 2) + set(0.0, z0 + th / 2, 0.0), Tb = c * t - g * hmax + set(0.0, z0 + th / 2, 0.0);
                        piece((Ta + Tb) / 2, Tb - Ta, UP, set(length(Tb - Ta), th, tw), sprintf("%s/t%d", pn, j), fid, bid, sty, "frame", "tie", 0, mat, dens, mt, jt);
                    }
                }
            }
        }
    }
    if (typ == "kehlbalkendach") {  // a half collar under each rafter, from the rafter to the ridge line
        float yc = z0 + cat * (hmax - h0) * tp;
        float hc = h0 + (yc + ch / 2 - z0 + rhc) / tp;
        for (int j = 0; j < len(Rt); j++) {
            float t = Rt[j];
            if (hmax - hc < 0.1 || Rhi[j] < hmax - 0.01) continue;  // only under rafters that reach the ridge
            vector A = c * t - g * hc + set(0.0, yc, 0.0), B = c * t - g * hmax + set(0.0, yc, 0.0);
            piece((A + B) / 2, B - A, UP, set(hmax - hc, ch, cw), sprintf("%s/k%d", sl, j), fid, bid, sty, "frame", "collar", 0, mat, dens, mt, jt);
        }
    }
    gi++;
    k = k1;
}
for (int pr = nprimitives(0) - 1; pr >= 0; pr--) removeprim(0, pr, 1);
"""

UNROOF = r"""
// The roof faces and gable triangles of a roof that has a frame (level construction) are not output: the frame and the gable masonry stand there.
if (findattribval(1, "prim", "pf_element_id", s@pf_element_id + "/frame") >= 0) removeprim(0, @primnum, 1);
"""

BOXES = r"""
// One closed box per prototype name (pf_proto) of the pieces, centred, its size from _size. The pieces themselves are removed here.
addprimattrib(0, "pf_proto", "");
int n0 = npoints(0);
string names[] = uniquevals(0, "point", "pf_proto");
foreach (string nm; names) {
    vector s = point(0, "_size", findattribval(0, "point", "pf_proto", nm));
    s /= 2;
    vector b[] = array(set(-s.x, -s.y, -s.z), set(s.x, -s.y, -s.z), set(s.x, s.y, -s.z), set(-s.x, s.y, -s.z),
                       set(-s.x, -s.y, s.z), set(s.x, -s.y, s.z), set(s.x, s.y, s.z), set(-s.x, s.y, s.z));
    int ix[] = array(0, 1, 2, 3, 4, 5, 6, 7, 0, 1, 5, 4, 3, 2, 6, 7, 0, 3, 7, 4, 1, 2, 6, 5);
    vector outs[] = array({0, 0, -1}, {0, 0, 1}, {0, -1, 0}, {0, 1, 0}, {-1, 0, 0}, {1, 0, 0});
    for (int f = 0; f < 6; f++) {
        int q[];
        vector pos[];
        for (int i = 0; i < 4; i++) {
            append(pos, b[ix[4 * f + i]]);
            append(q, addpoint(0, b[ix[4 * f + i]]));
        }
        setprimattrib(0, "pf_proto", face(q, pos, outs[f]), nm);
    }
}
for (int i = n0 - 1; i >= 0; i--) removepoint(0, i);
"""

CONNECT = r"""
// One run over the pieces (points): a connection (a polyline of two piece points) to every piece it touches, each pair once. Two boxes touch when no
// axis of the 15 of the separating axis test parts them by more than TOL (a mortar joint is 0.01 m). The contact area is the part of the touching
// face of one box over which the other box's nearest face lies within TOL (exact for square and for tilted boxes). A connection between two masonry pieces is mortar
// (pf_strength = mortar tensile strength * area), any other a joint (timber joint strength * area); pf_strength is in N.
// Masonry neighbours are found with nearpoints within the two half diagonals; members and board strips (long) test every other non-masonry piece of
// their building and look for masonry along their length every 0.4 m.
#define TOL 0.012

matrix3 frm(int p) {
    vector4 q = point(0, "orient", p);
    return qconvert(q);
}

int masonry(int p) {
    string k = point(0, "pf_kind", p);
    return k == "masonry";
}

// > 0: the contact area of boxes i and j; 0: no contact.
float contact(int i; int j) {
    vector ci = point(0, "P", i), cj = point(0, "P", j);
    vector si = point(0, "_size", i), sj = point(0, "_size", j);
    vector hi = si / 2, hj = sj / 2;
    if (length(ci - cj) > length(hi) + length(hj) + TOL) return 0;
    matrix3 A = frm(i), B = frm(j);
    vector ax[] = array(set(A.xx, A.xy, A.xz), set(A.yx, A.yy, A.yz), set(A.zx, A.zy, A.zz));
    vector bx[] = array(set(B.xx, B.xy, B.xz), set(B.yx, B.yy, B.yz), set(B.zx, B.zy, B.zz));
    vector d = cj - ci;
    vector axes[] = ax;
    append(axes, bx);
    for (int a = 0; a < 3; a++) for (int b = 0; b < 3; b++) {
        vector x = cross(ax[a], bx[b]);
        if (length(x) > 1e-6) append(axes, normalize(x));
    }
    foreach (vector L; axes) {
        float ra = abs(dot(ax[0], L)) * hi.x + abs(dot(ax[1], L)) * hi.y + abs(dot(ax[2], L)) * hi.z;
        float rb = abs(dot(bx[0], L)) * hj.x + abs(dot(bx[1], L)) * hj.y + abs(dot(bx[2], L)) * hj.z;
        if (abs(dot(d, L)) > ra + rb + TOL) return 0;
    }
    // The contact plane: the face axis (of i or of j) with the largest gap. F owns it, O is the other box. The area is the part of F's face from
    // which a step of up to TOL along its normal enters O: the shadow on F's face of the part of O within TOL of it (O cut by the two planes,
    // its corners and edge crossings there projected, their convex hull), cut to F's face.
    float best = -1e9;
    int who = 0;
    for (int a = 0; a < 6; a++) {
        vector L = a < 3 ? ax[a] : bx[a - 3];
        float ra = abs(dot(ax[0], L)) * hi.x + abs(dot(ax[1], L)) * hi.y + abs(dot(ax[2], L)) * hi.z;
        float rb = abs(dot(bx[0], L)) * hj.x + abs(dot(bx[1], L)) * hj.y + abs(dot(bx[2], L)) * hj.z;
        float gap = abs(dot(d, L)) - ra - rb;
        if (gap > best + 1e-9) { best = gap; who = a; }
    }
    vector fa[] = who < 3 ? ax : bx, oa[] = who < 3 ? bx : ax;
    vector fh = who < 3 ? hi : hj, oh = who < 3 ? hj : hi;
    vector cf = who < 3 ? ci : cj, co = who < 3 ? cj : ci;
    int k = who % 3, k1 = (k + 1) % 3, k2 = (k + 2) % 3;
    vector N = fa[k];
    if (dot(co - cf, N) < 0) N = -N;
    vector fc = cf + N * getcomp(fh, k);  // the centre of F's face toward O
    vector cs[];  // O's corners as (u, v, s) on F's face, s the height over it; corner q has the signs of its bits 1, 2, 4
    for (int q = 0; q < 8; q++) {
        vector x = co - fc + oa[0] * getcomp(oh, 0) * (q & 1 ? 1 : -1) + oa[1] * getcomp(oh, 1) * (q & 2 ? 1 : -1) + oa[2] * getcomp(oh, 2) * (q & 4 ? 1 : -1);
        append(cs, set(dot(x, fa[k1]), dot(x, fa[k2]), dot(x, N)));
    }
    vector2 pts[];
    foreach (vector c; cs) if (c.z >= 0 && c.z <= TOL) append(pts, set(c.x, c.y));
    for (int q = 0; q < 8; q++)
        for (int bit = 1; bit < 8; bit *= 2) {
            if (q & bit) continue;
            vector p0 = cs[q], p1 = cs[q | bit];
            float lvs[] = array(0.0, TOL);
            foreach (float lv; lvs) {
                if ((p0.z - lv) * (p1.z - lv) < 0) {
                    vector x = p0 + (p1 - p0) * ((lv - p0.z) / (p1.z - p0.z));
                    append(pts, set(x.x, x.y));
                }
            }
        }
    if (len(pts) < 3) return 0;
    // the convex hull of the points (gift wrapping: no sort, the float keys of a sort lose the small coordinates), then cut to F's face
    int n = len(pts), start = 0;
    for (int q = 1; q < n; q++)
        if (pts[q].x < pts[start].x - 1e-12 || (abs(pts[q].x - pts[start].x) <= 1e-12 && pts[q].y < pts[start].y)) start = q;
    vector2 hl[];
    int cur = start;
    for (int guard = 0; guard <= n; guard++) {
        append(hl, pts[cur]);
        int nxt = (cur + 1) % n;
        for (int q = 0; q < n; q++) {
            vector2 a2 = pts[cur], b2 = pts[nxt], p = pts[q];
            float cr = (b2.x - a2.x) * (p.y - a2.y) - (b2.y - a2.y) * (p.x - a2.x);
            if (cr < -1e-12 || (abs(cr) <= 1e-12 && length(p - a2) > length(b2 - a2))) nxt = q;
        }
        cur = nxt;
        if (cur == start) break;
    }
    vector poly[];
    foreach (vector2 p; hl) append(poly, set(p.x, p.y, 0.0));
    vector ws[] = array({1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0});
    float lims[] = array(getcomp(fh, k1), getcomp(fh, k1), getcomp(fh, k2), getcomp(fh, k2));
    for (int c = 0; c < 4 && len(poly) >= 3; c++) {
        vector nx[];
        for (int q = 0; q < len(poly); q++) {
            vector p0 = poly[q], p1 = poly[(q + 1) % len(poly)];
            float f0 = dot(p0, ws[c]) - lims[c], f1 = dot(p1, ws[c]) - lims[c];
            if (f0 <= 0) append(nx, p0);
            if (f0 * f1 < 0) append(nx, p0 + (p1 - p0) * (f0 / (f0 - f1)));
        }
        poly = nx;
    }
    float area = 0;
    for (int q = 0; q < len(poly); q++) {
        vector p0 = poly[q], p1 = poly[(q + 1) % len(poly)];
        area += p0.x * p1.y - p1.x * p0.y;
    }
    area = abs(area) / 2;
    return area < 1e-4 ? 0 : area;
}

void link(int i; int j; float area) {
    int both = masonry(i) && masonry(j);
    float mt = point(0, "_mt", i), jt = point(0, "_jt", i);
    float mpa = both ? mt : jt;
    int pr = addprim(0, "polyline", i, j);
    setprimattrib(0, "pf_conn", pr, both ? "mortar" : "joint");
    setprimattrib(0, "pf_area", pr, area);
    setprimattrib(0, "pf_strength", pr, mpa * 1e6 * area);
}

addprimattrib(0, "pf_conn", "");
addprimattrib(0, "pf_area", 0.0);
addprimattrib(0, "pf_strength", 0.0);
float rmax = detail(0, "_rmax");  // the largest half diagonal of a masonry piece; per material: _rmax_<material>
int mas = s@pf_kind == "masonry";
string bid = s@pf_building_id;
if (mas) {
    int nb[] = nearpoints(0, @P, f@_r + detail(0, "_rmax_" + s@pf_material) + TOL, 400);
    foreach (int j; nb) {
        if (j <= @ptnum || !masonry(j)) continue;
        float ar = contact(@ptnum, j);
        if (ar > 0) link(@ptnum, j, ar);
    }
} else {
    int done[];
    int ms[] = findattribval(0, "point", "pf_building_id", bid);  // the pieces of this building
    foreach (int j; ms) {
        if (j <= @ptnum || masonry(j)) continue;
        float ar = contact(@ptnum, j);
        if (ar > 0) link(@ptnum, j, ar);
    }
    if (rmax > 0) {
        vector s = v@_size;
        matrix3 M = qconvert(p@orient);
        vector x = set(M.xx, M.xy, M.xz);
        int ns = int(ceil(s.x / 0.4));
        for (int k = 0; k <= ns; k++) {
            vector q = @P + x * (-s.x / 2 + s.x * k / ns);
            int nb[] = nearpoints(0, q, 0.5 * length(set(0.4, s.y, s.z)) + 2 * rmax + TOL, 400);
            foreach (int j; nb) {
                if (!masonry(j) || find(done, j) >= 0) continue;
                append(done, j);
                float ar = contact(@ptnum, j);
                if (ar > 0) link(@ptnum, j, ar);
            }
        }
    }
}
"""

CRUMBS = r"""
// A masonry part thinner than CRUMB that touches no piece is left out: a sliver of a top course that the cut under an eave has freed from the
// course below (its units were cut away there). A mason fills that place with mortar. A whole unit without a connection stays, so a check can
// still see it.
#define CRUMB 0.03
vector sz = v@_size;
if (s@pf_kind == "masonry" && neighbourcount(0, @ptnum) == 0 && min(sz.x, min(sz.y, sz.z)) < CRUMB) removepoint(0, @ptnum);
"""

RMAX = r"""
// The largest half diagonal of the masonry pieces, in all (_rmax) and per material (_rmax_<material>): the search radius of CONNECT.
float all = 0;
string mats[] = uniquevals(0, "point", "pf_material");
foreach (string m; mats) {
    float r = 0;
    int ps[] = findattribval(0, "point", "pf_material", m);
    foreach (int p; ps) {
        float rp = point(0, "_r", p);
        r = max(r, rp);
    }
    setdetailattrib(0, "_rmax_" + m, r);
    all = max(all, r);
}
setdetailattrib(0, "_rmax", all);
"""
