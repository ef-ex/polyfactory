"""Drawn-street fixtures for the street network checks. Each is a list of drawn streets."""
import math


def st(name, pts, tpl="collector"):
    return {"name": name, "points": [list(p) for p in pts], "template": tpl}


def grid(n=4, step=50.0):
    e = (n - 1) * step
    return [st("h%d" % i, [(-20, i * step), (e + 20, i * step)]) for i in range(n)] + \
           [st("v%d" % i, [(i * step, -20), (i * step, e + 20)], "local_residential") for i in range(n)]


def grid_curved():
    g = [s for s in grid(4, 100.0) if s["name"] not in ("h1", "v2")]
    g.append(st("curve", [(-20 + i * 56.67, 100 + 14 * math.sin(i / 6 * 2 * math.pi)) for i in range(7)]))
    g.append(st("diag", [(-20, 40), (320, 250)], "local_residential"))
    return g


def star(n=5, r=80.0, tpl="collector"):
    return [st("s%d" % i, [(0, 0), (r * math.cos(2 * math.pi * i / n + 0.3), r * math.sin(2 * math.pi * i / n + 0.3))], tpl) for i in range(n)]


def grid_diagonals(n=8, step=100.0, off=3.0):
    """A grid with two diagonals corner to corner, each drawn `off` m beside the corners: it crosses a street 'off' m from the grid crossing."""
    e = (n - 1) * step
    return grid(n, step) + [st("d1", [(0, off), (e, e + off)]), st("d2", [(0, e + off), (e, off)], "local_residential")]


FIXTURES = {
    "grid4x4": grid,
    "grid_curved_diag": grid_curved,
    "grid8_diag": grid_diagonals,
    "t": lambda: [st("main", [(-80, 0), (80, 0)]), st("side", [(0, 80), (0, 0)], "local_residential")],
    "star5": star,
    "parallel12": lambda: [st("a", [(0, 0), (120, 0)], "local_residential"), st("b", [(0, 12), (120, 12)], "local_residential")],
    "lone": lambda: [st("only", [(0, 0), (60, 10), (120, 0)], "boulevard_bus_bike")],
    "short2": lambda: [st("main", [(-80, 0), (80, 0)]), st("side", [(0, 82), (0, 2)], "local_residential")],
}
