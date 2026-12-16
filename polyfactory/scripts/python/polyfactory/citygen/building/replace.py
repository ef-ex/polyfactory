"""Replace an element by geometry made by hand (BV5): where the element stands, and the matrix that puts the file's bounding box on it.

An element stands in an oriented box: three unit axes and three lengths. A wall, slab, storey, volume or building takes the box of its outline and
heights, aligned to x, y (up) and z. An opening or a facade piece takes the wall frame: x along the wall line, y up, z into the wall. The box of an
opening reaches the wall thickness into the wall, the box of a piece reaches the depth of its kit module out of the wall plane. The data stores
`replace: {file, matrix}` on the element. The matrix has 16 numbers, 4 rows (the row-vector convention of Houdini's Matrix4: a point p of the file
becomes p * M). Rows 0 to 2 are the box axes times the scale of that axis, row 3 is the translation. The file box maps onto the element box corner to
corner. Only .obj files are read, with one scale per axis (a file that is flat along an axis is refused). Bands and roofs cannot be replaced.
"""
import hashlib
import math

from . import facade
from .structure import unit

KINDS = ("building", "volume", "storey", "wall", "slab", "opening", "facade")


def file_sha(path):
    """A short hash of a file's bytes (the list stores it, so that a changed file is noticed)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def obj_box(path):
    """(lo, hi) of the vertices of an .obj file, read in one pass. ValueError if there is no vertex, no face, a vertex that is not three finite numbers, or the geometry is
    flat along an axis."""
    lo, hi, faces = [math.inf] * 3, [-math.inf] * 3, 0
    try:
        with open(path, encoding="utf-8") as f:
            for n, l in enumerate(f, 1):
                if l.startswith("v "):
                    try:
                        p = [float(x) for x in l.split()[1:4]]
                    except ValueError:
                        p = []
                    if len(p) != 3 or not all(map(math.isfinite, p)):
                        raise ValueError("%s line %d is not a vertex of three finite numbers: %s" % (path, n, l.strip()[:40]))
                    lo, hi = [min(a, b) for a, b in zip(lo, p)], [max(a, b) for a, b in zip(hi, p)]
                elif l.startswith("f "):
                    faces += 1
    except UnicodeDecodeError:
        raise ValueError("%s is not a text .obj file" % path)
    if lo[0] == math.inf:
        raise ValueError("%s has no vertices (only .obj files are read)" % path)
    if not faces:
        raise ValueError("%s has vertices but no faces (f lines): there is nothing to show" % path)
    flat = "xyz"[next((i for i in range(3) if hi[i] - lo[i] < 1e-9), 0)] if any(hi[i] - lo[i] < 1e-9 for i in range(3)) else None
    if flat:
        raise ValueError("the geometry in %s has no extent along %s, so it cannot be fitted to a box" % (path, flat))
    return lo, hi


def box(e, by, K):
    """(centre, axes, lengths) of the oriented box of element e. by: the elements of its building by id. K: the modules of its kit. ValueError for a kind that has no box."""
    k = e["kind"]
    if k == "facade" and e["part"] == "band":
        raise ValueError("a band cannot be replaced (its id carries its module); replace the building or the wall")
    if k in ("building", "volume", "storey", "wall", "slab"):
        xs, zs = [p[0] for p in e["polygon"]], [p[1] for p in e["polygon"]]
        y0, h = e["z0"], e.get("height", e.get("thickness"))
        lo, hi = (min(xs), y0, min(zs)), (max(xs), y0 + h, max(zs))
        return tuple((a + b) / 2 for a, b in zip(lo, hi)), ((1, 0, 0), (0, 1, 0), (0, 0, 1)), tuple(b - a for a, b in zip(lo, hi))
    if k == "opening":
        w = by[e["parent"]]
        s0, s1, t0, t1, y0, h = e["u0"], e["u1"], 0.0, w["thickness"], e["z0"], e["height"]
    elif k == "facade":
        w, K = by[e["wall"]], K[e["module"]]
        s0, s1, t0, t1, y0, h = e["u"] - e["width"] / 2, e["u"] + e["width"] / 2, -facade.depth(K), 0.0, e["z0"], e["height"]
    else:
        raise ValueError("a %s cannot be replaced; the kinds are %s" % (k, ", ".join(KINDS)))
    a, b = w["line"]
    u = unit(a, b)
    sm, tm = (s0 + s1) / 2, (t0 + t1) / 2  # the wall frame: s along the line, t into the wall (the inward normal is u turned left)
    inward = (-u[1], u[0])
    c = (a[0] + u[0] * sm + inward[0] * tm, y0 + h / 2, a[1] + u[1] * sm + inward[1] * tm)
    return c, ((u[0], 0, u[1]), (0, 1, 0), (inward[0], 0, inward[1])), (s1 - s0, h, t1 - t0)


def matrix(e, by, K, path):
    """The 16 numbers that put the bounding box of the .obj file on the box of element e."""
    c, ax, ln = box(e, by, K)
    lo, hi = obj_box(path)
    rows = [[a * ln[i] / (hi[i] - lo[i]) for a in ax[i]] for i in range(3)]
    mid = [(lo[i] + hi[i]) / 2 for i in range(3)]
    return [x for r in rows for x in r + [0.0]] + [c[j] - sum(mid[i] * rows[i][j] for i in range(3)) for j in range(3)] + [1.0]


def apply(m, p):
    return tuple(sum(p[i] * m[4 * i + j] for i in range(3)) + m[12 + j] for j in range(3))


def errors(e, by, K):
    """Why the `replace` of element e is not what the file and the element give, or []. Cannot see: whether the geometry looks right in place."""
    r = e["replace"]
    try:
        want = matrix(e, by, K, r["file"])
    except (OSError, ValueError, KeyError) as x:
        return ["%s: the replacement cannot be placed: %s" % (e["id"], x)]
    ok = isinstance(r.get("matrix"), list) and len(r["matrix"]) == 16 and all(abs(a - b) < 1e-6 for a, b in zip(r["matrix"], want))
    return [] if ok else ["%s: the matrix does not put the file's box on the element's box" % e["id"]]
