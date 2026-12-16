"""BV6 RBD test: the construction level of a building in Houdini's RBD Bullet Solver SOP, headless in a fresh hython session that saves no .hip.

hython tests/building/hython_rbd.py [--hda file] [--frames N] [--mutate no_foundation|p64] <buildings.json> <out dir>

The construction data is generic: pieces are packed prims with name, pf_mass, pf_density; connections are two-point prims with pf_conn, pf_area
and pf_strength (N). The adapter below is the only RBD-specific part:
  pieces       point density, mass and name (the solver reads point attributes of packed prims); P cast to 32 bit (see rbd_p32); the pieces of the
               bottom course (their bottom under 0.01 m) are the foundation, inactive (active 0).
  constraints  Glue (constraint_name Glue, constraint_type all) with strength = pf_strength * IMPULSE_S.
Why each step: without rbd_p32 or without the foundation the building falls or cracks at rest (--mutate, measured; REPORT.md).

Two runs from the same rest state, FRAMES frames each (24 fps, 4 substeps):
  rest  nothing touches the building. Passes when no piece moves more than REST_MOVE and no glue breaks.
  ball  a steel ball (BALL_R m, BALL_V m/s) hits the front gable wall at BALL_Y m. Passes when glues break and pieces move more than MOVED: this
        proves the rest run could have seen motion (a solver that ignores the pieces would pass the rest run).
Cannot see: whether the building would stand without its foundation pieces fixed, whether the glue strengths are physically right (the strengths
are the data's, the impulse mapping is an assumption) and anything after FRAMES.
Writes the frames 1, 12, 24 and FRAMES of each run as bgeo.sc, the numbers as rbd_result.json, prints them, exits 1 if a run fails.
"""
import argparse
import json
import math
import sys
import time

import hou

# Bullet glue breaks when the impulse it carries, summed with a half-life (the solver's glue_impulse_halflife, 1 s), passes its strength. A steady
# force F settles at F * halflife / ln 2: strength = force * IMPULSE_S breaks the glue when a steady force passes the data's strength.
IMPULSE_S = 1.0 / math.log(2)
BALL_R, BALL_V, BALL_Y, BALL_RHO = 0.5, 12.0, 2.6, 7800.0
REST_MOVE = 1e-3  # metres
MOVED = 0.05  # metres

ap = argparse.ArgumentParser()
ap.add_argument("buildings")
ap.add_argument("out")
ap.add_argument("--hda")
ap.add_argument("--frames", type=int, default=48)
ap.add_argument("--mutate", choices=("no_foundation", "p64"), help="break one adapter step on purpose: the rest run must fail")
a = ap.parse_args()
if a.hda is None:
    from polyfactory.citygen.building import houdini
    a.hda = str(houdini.HDA)
hou.hda.installFile(a.hda)
geo = hou.node("/obj").createNode("geo")
n = geo.createNode("pf_citygen_buildings")
n.parm("buildings").set(a.buildings)
n.parm("level").set("construction")
pcs = geo.createNode("attribwrangle", "rbd_pieces")
pcs.setInput(0, n)
pcs.parm("class").set(1)
# The pieces of the bottom course are the foundation. Without it every glue of the two bottom courses broke on frame 2: Bullet hands a glue
# cluster's whole ground impulse (the building's weight times the frame time, 80 to 160 kN s on the Streckhof) to the glues near the contact.
pcs.parm("snippet").set('if (primintrinsic(0, "typename", @primnum) != "PackedGeometry") { removeprim(0, @primnum, 1); return; }  // vaults, shells of other buildings\n'
                        'int pt = primpoint(0, @primnum, 0); float b[] = primintrinsic(0, "bounds", @primnum);\n'
                        'setpointattrib(0, "density", pt, f@pf_density); setpointattrib(0, "mass", pt, f@pf_mass); setpointattrib(0, "name", pt, s@name);\n'
                        'setpointattrib(0, "active", pt, %s);' % ("1" if a.mutate == "no_foundation" else "b[2] > 0.01"))
# The asset keeps P in 64 bit. The RBD Bullet Solver SOP of 22.0.442 throws packed prims with a 64 bit P away (one piece alone flies to 1e8 m in two
# frames; the same piece with a 32 bit P rests): the adapter casts P to 32 bit.
if a.mutate != "p64":
    cast = geo.createNode("attribcast", "rbd_p32")
    cast.setInput(0, pcs)
    cast.parm("attribs1").set("P")
    cast.parm("precision1").set("fpreal32")
    pcs = cast
con = geo.createNode("attribwrangle", "rbd_constraints")
con.setInput(0, n, 1)  # the asset's second output: the connections
con.parm("class").set(1)
con.parm("snippet").set('s@constraint_name = "Glue"; s@constraint_type = "all"; f@strength = f@pf_strength * %r;' % IMPULSE_S)


def with_ball():
    """The pieces and a packed steel ball in front of the gable wall at the largest z, flying towards -z."""
    bb = pcs.geometry().boundingBox()
    sph = geo.createNode("sphere")
    sph.parm("type").set(2)  # polygon
    sph.parmTuple("rad").set((BALL_R,) * 3)
    sph.parm("freq").set(4)
    pk = geo.createNode("pack")
    pk.setInput(0, sph)
    w = geo.createNode("attribwrangle", "ball_set")
    w.setInput(0, pk)
    w.parm("class").set(2)  # points
    w.parm("snippet").set('@P = set(%r, %r, %r); v@v = set(0, 0, -%r); f@density = %r; f@mass = %r; i@active = 1; s@name = "ball";' % (
        bb.center()[0], BALL_Y, bb.maxvec()[2] + BALL_R + 0.3, BALL_V, BALL_RHO, BALL_RHO * 4 / 3 * math.pi * BALL_R ** 3))
    wp = geo.createNode("attribwrangle", "ball_name")
    wp.setInput(0, w)
    wp.parm("class").set(1)
    wp.parm("snippet").set('s@name = "ball"; s@pf_kind = "ball";')
    m = geo.createNode("merge")
    m.setInput(0, pcs)
    m.setInput(1, wp)
    return m


def run(tag, src):
    sol = geo.createNode("rbdbulletsolver", "solver_" + tag)
    sol.setInput(0, src)
    sol.setInput(1, con)
    sol.parm("useground").set(1)
    sol.parm("substeps").set(4)
    hou.setFrame(1)
    rest = {p.attribValue("name"): p.points()[0].position() for p in src.geometry().prims()}
    ncon = len(con.geometry().prims())
    worst, t0, rows = 0.0, time.perf_counter(), []
    for f in range(1, a.frames + 1):
        hou.setFrame(f)
        g = sol.geometry()
        moved = [(p.points()[0].position() - rest[p.attribValue("name")]).length() for p in g.prims() if p.attribValue("name") != "ball"]
        worst = max(worst, max(moved))
        if f in (1, 12, 24, a.frames):
            g.saveToFile("%s/%s_f%03d.bgeo.sc" % (a.out, tag, f))
        rows.append((f, max(moved), sum(m > MOVED for m in moved)))
    r = {"run": tag, "pieces": len(rest) - (tag == "ball"), "constraints": ncon, "constraints_left": len(sol.geometry(1).prims()), "frames": a.frames,
         "seconds": round(time.perf_counter() - t0, 1), "largest_move_m": round(worst, 5), "moved_over_%.2f_m_at_end" % MOVED: rows[-1][2],
         "per_frame": [(f, round(m, 4), k) for f, m, k in rows[::6] + rows[-1:]]}
    print(json.dumps(r))
    return r


rest, hit = run("rest", pcs), run("ball", with_ball())
json.dump([rest, hit], open(a.out + "/rbd_result.json", "w"), indent=1)
fails = []
if rest["largest_move_m"] > REST_MOVE or rest["constraints_left"] != rest["constraints"]:
    fails.append("rest: a piece moved %.4f m (limit %.4f), %d of %d glues are left" % (rest["largest_move_m"], REST_MOVE, rest["constraints_left"], rest["constraints"]))
if hit["constraints_left"] >= hit["constraints"] or hit["largest_move_m"] < MOVED:
    fails.append("ball: the hit broke %d glues and moved a piece %.4f m: the run cannot see motion" % (hit["constraints"] - hit["constraints_left"], hit["largest_move_m"]))
print("rbd %s" % ("ok" if not fails else "\n  FAIL ".join([""] + fails)))
sys.exit(1 if fails else 0)
