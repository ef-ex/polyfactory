"""Checks for the helpers that the patterns brought: clip_line (geom.py) and repeated points in the build. Each check has been seen red under a mutation (list in n2b/REPORT.md).
Every check says in its comment what it cannot see.
"""
import math
import random

from hypothesis import given, settings

from polyfactory.citygen.streets import area, build, geom, network
from tests.streets.fixtures import st as street
from tests.streets.test_area import make_outline, seeds
from tests.streets.test_streets import dist_to_line


# clip_line against sampling: a point 0.5 m apart along a random polyline lies inside the polygon exactly when it lies on one of the parts.
# Cannot see: a stretch shorter than the sampling that is inside or outside; points within 1 cm of the outline (skipped).
@settings(max_examples=60, deadline=None)
@given(seeds)
def test_clip_line_agrees_with_sampling(seed):
    rnd = random.Random(seed)
    poly = make_outline(rnd, rnd.random() < 0.5, 200, 600)
    xs, zs = [p[0] for p in poly], [p[1] for p in poly]
    line = [(rnd.uniform(min(xs), max(xs)), rnd.uniform(min(zs), max(zs))) for _ in range(rnd.randint(2, 5))]
    parts = geom.clip_line(poly, line)
    ring = [tuple(p) for p in poly] + [tuple(poly[0])]
    for p, q in zip(line, line[1:]):
        n = max(1, int(math.dist(p, q) / 0.5))
        for i in range(n + 1):
            x = (p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n)
            if dist_to_line(x, ring) > 0.01:
                assert geom.inside([tuple(c) for c in poly], x) == any(dist_to_line(x, part) < 1e-6 for _, part in parts), x
    assert all(len(part) >= 2 and all(math.dist(a, b) > 1e-9 for a, b in zip(part, part[1:])) for _, part in parts)


# A street end that snaps onto the node at the vertex before it, and a crossing 3e-11 before a vertex: no street has a zero-length or tiny
# segment, the data is clean. Cannot see: other ways to get a repeated point.
def test_repeated_points_do_not_make_zero_length_segments():
    main = street("a", [(0, 0), (10, 0), (10.5, 0)])
    side = street("b", [(10, -30), (10, 0)])
    net = build.build([main, side])
    assert network.errors(net) == []
    assert all(math.dist(p, q) > 0 for s in net["streets"] for p, q in zip(s["points"], s["points"][1:]))
    near = build.build([street("a", [(0, 0), (10, 0), (20, 5)]), street("b", [(10 - 3e-11, -5), (10 - 3e-11, 5)])])  # a crossing 3e-11 before a vertex is that vertex
    assert network.errors(near) == [] and min(math.dist(p, q) for s in near["streets"] for p, q in zip(s["points"], s["points"][1:])) > 1e-6


# A polyline vertex that lies on the outline (as a point that a pattern moved there) gives one point, not two, and nothing runs along the outline edge twice.
def test_clip_line_vertex_on_the_outline():
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert geom.clip_line(sq, [(0, 5), (5, 5), (8, 8)]) == [(0, [(0, 5), (5, 5), (8, 8)])]
    assert geom.clip_line(sq, [(5, 5), (10, 5), (15, 5)]) == [(0, [(5, 5), (10, 5)])]
    slanted, rnd = [(0, 0), (10, 3), (7, 12), (-3, 9)], random.Random(1)
    for _ in range(300):  # a vertex moved onto a slanted edge by projection is on the edge only up to rounding
        v = geom.nearest(slanted + slanted[:1], (rnd.uniform(-30, 30), rnd.uniform(-30, 30)))[3]
        for _, part in geom.clip_line(slanted, [v, (4, 6), (5, 7)]) + geom.clip_line(slanted, [(5, 7), (4, 6), v]):
            assert all(math.dist(a, b) > 1e-9 for a, b in zip(part, part[1:])), (v, part)


# sub_line cuts a polyline at distances a and b; a cut that rounding puts 1e-13 beyond a vertex does not leave the vertex and the cut point both.
# Cannot see: other rounding.
def test_sub_line_leaves_no_repeated_point():
    line = [(0, 0), (10, 0), (20, 0)]
    assert geom.sub_line(line, 0, 10 + 1e-13) == [(0, 0), (10 + 1e-13, 0)]
    assert len(geom.sub_line(line, 1e-13, 20)) == 3
    assert geom.sub_line(line, 5, 15) == [(5, 0), (10, 0), (15, 0)]


# A radial area where a ring end lands on a spoke crossing: no street has a repeated point (it crashed the junction code with a division by zero). Found by the radial sweep (seed 112).
# Cannot see: the same cause in other shapes.
def test_ring_end_on_a_spoke_crossing_leaves_no_repeated_point():
    outline = [[380.2648566615527, -45.319072363930196], [264.92952604780027, 34.57373606325571], [135.12932424292964, 54.48785068346338], [-122.74926485240945, -31.212705988943654], [-11.482478039380203, -242.83657606717128], [90.22704066056558, -257.1117914672625], [255.8786999693751, -232.19118599817455], [392.1811602995502, -111.39776364838113]]
    net = area.generate({"outline": outline, "options": {"pattern": "radial", "ring_spacing": 122.44036611369432}})
    assert network.errors(net) == []
    assert all(math.dist(p, q) > 0 for s in net["streets"] for p, q in zip(s["points"], s["points"][1:]))
