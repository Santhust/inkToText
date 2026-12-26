"""Selection move/rotate: pure geometry helpers + Stroke.copy."""
import math

import pytest

from inktotext.model.geometry import (points_bounds, rotate_points,
                                      snap_angle, translate_points)
from inktotext.model.types import Point, Stroke


def _pts():
    return [Point(0, 0, 0.25, 100), Point(100, 0, 0.75, 116), Point(100, 50, 1.0, 132)]


def test_translate_preserves_meta_and_relative_geometry():
    out = translate_points(_pts(), 30.0, -10.0)
    assert [(p.x, p.y) for p in out] == [(30.0, -10.0), (130.0, -10.0), (130.0, 40.0)]
    assert [(p.pressure, p.timestamp) for p in out] == \
        [(0.25, 100), (0.75, 116), (1.0, 132)]


def test_rotate_zero_is_identity():
    pts = _pts()
    out = rotate_points(pts, 50.0, 25.0, 0.0)
    for a, b in zip(pts, out):
        assert (b.x, b.y) == pytest.approx((a.x, a.y))


def test_rotate_90_clockwise_on_screen():
    # Point right of centre rotates DOWN (screen coords, y down) at +90°.
    out = rotate_points(_pts()[:2], 0.0, 0.0, 90.0)
    assert (out[0].x, out[0].y) == pytest.approx((0.0, 0.0))
    assert (out[1].x, out[1].y) == pytest.approx((0.0, 100.0))


def test_rotate_preserves_distances_and_meta():
    pts = _pts()
    cx, cy = 40.0, 20.0
    out = rotate_points(pts, cx, cy, 37.0)
    for a, b in zip(pts, out):
        d_before = math.hypot(a.x - cx, a.y - cy)
        d_after = math.hypot(b.x - cx, b.y - cy)
        assert d_after == pytest.approx(d_before)
        assert (b.pressure, b.timestamp) == (a.pressure, a.timestamp)
    # pairwise distances unchanged (rigid transform)
    def dist(p, q):
        return math.hypot(p.x - q.x, p.y - q.y)
    assert dist(out[0], out[2]) == pytest.approx(dist(pts[0], pts[2]))


def test_rotate_180_and_negative():
    out = rotate_points([Point(10, 0, 0.5, 0)], 0.0, 0.0, 180.0)
    assert (out[0].x, out[0].y) == pytest.approx((-10.0, 0.0))
    out = rotate_points([Point(0, 10, 0.5, 0)], 0.0, 0.0, -90.0)
    assert (out[0].x, out[0].y) == pytest.approx((10.0, 0.0))


def test_points_bounds():
    assert points_bounds(_pts()) == (0, 0, 100, 50)
    assert points_bounds([]) is None
    assert points_bounds([Point(5, -3, 0.5, 0)]) == (5, -3, 5, -3)


def test_snap_angle():
    assert snap_angle(0.0) == 0.0
    assert snap_angle(7.4) == 0.0
    assert snap_angle(7.6) == 15.0
    assert snap_angle(-23.0) == -30.0
    assert snap_angle(44.0) == 45.0
    assert snap_angle(10.0, step=0) == 10.0


def test_stroke_copy_is_independent_snapshot():
    s = Stroke(points=_pts(), color="#ff0000", base_width=6.0)
    c = s.copy()
    assert c == s and c.id == s.id
    c.points = translate_points(c.points, 10.0, 0.0)
    assert s.points[0].x == 0.0  # original untouched
    assert c.points[0].x == 10.0
