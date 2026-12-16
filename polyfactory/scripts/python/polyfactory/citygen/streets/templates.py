"""Street templates: one JSON file each in library/citygen/street_templates, or one inline in a street.

A template is {"name", "elements": [{"type", "width"}, ...] from left to right, "corner_radius",
optional "centre_offset", optional "kerb_height"}. centre_offset is the distance from the left edge to the centre line.
kerb_height (m, default KERB_HEIGHT) is how far the sidewalk and verge sit above the road.
"""
import json
import os
from pathlib import Path

KERB_HEIGHT = 0.15
RAISED = ("sidewalk", "verge")  # the elements at kerb height (the VEX of the HDA has the same list)
DIR = Path(os.environ.get("PF_STREET_TEMPLATES") or Path(__file__).parents[5] / "library/citygen/street_templates")


def names(directory=None):
    return sorted(p.stem for p in Path(directory or DIR).glob("*.json"))


def load(name, directory=None):
    k = (name, str(directory or DIR))
    if k not in _TEXT:
        p = Path(directory or DIR) / (name + ".json")
        if not p.is_file():
            raise KeyError("unknown street template %r, have: %s" % (name, ", ".join(names(directory))))
        _TEXT[k] = p.read_text()
    return json.loads(_TEXT[k])  # a fresh dict each time: a caller may change it


_TEXT = {}  # the file text per path, read once per process


def resolve(t):
    """A name or an inline dict becomes the template dict."""
    return load(t) if isinstance(t, str) else t


def total(t):
    return sum(e["width"] for e in resolve(t)["elements"])


def kerb_height(t):
    return resolve(t).get("kerb_height", KERB_HEIGHT)


def half_widths(t):
    """(left, right) distance from the centre line to the kerb edges, seen along the street."""
    t = resolve(t)
    w = total(t)
    left = t.get("centre_offset", w / 2)
    return left, w - left


def raised(t):
    """The raised runs as [lo, hi] offsets from the centre line (left positive), and the widths of the outermost sidewalk on the left and right (0 if none)."""
    t = resolve(t)
    d, out = half_widths(t)[0], []
    for e in t["elements"]:
        if e["type"] in RAISED:
            if out and abs(out[-1][0] - d) < 1e-12:
                out[-1][0] = d - e["width"]
            else:
                out.append([d - e["width"], d])
        d -= e["width"]
    side = lambda e: e["width"] if e["type"] == "sidewalk" else 0.0
    return out, side(t["elements"][0]), side(t["elements"][-1])


def mirrored(t):
    """The same street seen from the other end. A symmetric template stays as it is (name kept)."""
    r = resolve(t)
    left, right = half_widths(r)
    if left == right and [e["width"] for e in r["elements"]] == [e["width"] for e in r["elements"][::-1]] \
            and [e["type"] for e in r["elements"]] == [e["type"] for e in r["elements"][::-1]]:
        return t
    name = r.get("name", "inline")
    m = dict(r, name=name[:-1] if name.endswith("~") else name + "~", elements=r["elements"][::-1])
    m["centre_offset"] = right
    return m


def errors(t):
    """Readable problems of a template dict."""
    try:
        t = resolve(t)
    except KeyError as e:
        return [str(e)]
    out = []
    if not t.get("elements"):
        return ["template has no elements"]
    for i, e in enumerate(t["elements"]):
        if not isinstance(e.get("type"), str) or not isinstance(e.get("width"), (int, float)) or e["width"] <= 0:
            out.append("element %d needs a type and a positive width" % i)
    if not isinstance(t.get("corner_radius"), (int, float)) or t["corner_radius"] < 0:
        out.append("corner_radius must be a number of at least 0")
    if not isinstance(t.get("kerb_height", KERB_HEIGHT), (int, float)) or t.get("kerb_height", KERB_HEIGHT) < 0:
        out.append("kerb_height must be a number of at least 0")
    if out:
        return out
    left = half_widths(t)[0]
    if not 0 < left < total(t):
        out.append("centre_offset must lie inside the template")
    return out
