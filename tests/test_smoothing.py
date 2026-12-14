"""Filter + path-builder tests. Pure Python: no Qt, no display needed."""
import math
import sys

import pytest

from inktotext.model.types import Point
from inktotext.ui.input_filter import EMAFilter2D, OneEuroFilter2D, PassthroughFilter
from inktotext.ui.path_builder import (
    dedupe_points, flatten, outline_polygon, smoothed_segments,
)
from inktotext.ui.tuning import StrokeSettings


def pts(*coords, pressure=0.5, t0=0, dt=10):
    return [Point(x, y, pressure, t0 + i * dt) for i, (x, y) in enumerate(coords)]


def test_pure_modules_do_not_import_qt():
    assert not any(m.startswith("PySide6") for m in sys.modules)


# ------------------------------------------------------------------- filter
def test_filter_first_point_passes_through():
    f = OneEuroFilter2D()
    assert f.filter(Point(3, 4, 0.5, 100)) == Point(3, 4, 0.5, 100)


def test_filter_reduces_jitter():
    raw = [Point(100 + (5 if i % 2 else -5), 50, 0.5, i * 10) for i in range(100)]
    f = OneEuroFilter2D()
    out = [f.filter(p) for p in raw]
    def jitter(seq):
        xs = [p.x for p in seq]
        return sum(abs(b - a) for a, b in zip(xs, xs[1:])) / (len(xs) - 1)
    assert jitter(out) < jitter(raw) * 0.5
    assert abs(sum(p.x for p in out) / len(out) - 100.0) < 1.0


def test_filter_step_settles_without_overshoot():
    f = OneEuroFilter2D()
    seq = [Point(0, 0, 0.5, i * 10) for i in range(5)] + \
          [Point(100, 0, 0.9, 50 + i * 10) for i in range(60)]
    out = [f.filter(p) for p in seq]
    xs = [p.x for p in out]
    assert all(b >= a - 1e-9 for a, b in zip(xs, xs[1:]))   # monotonic here
    assert xs[-1] > 99.0                                    # settles on target
    assert max(xs) <= 100.0 + 1e-9                          # no overshoot
    assert out[-1].pressure == 0.9                          # pressure untouched


def test_filter_zero_dt_does_not_crash():
    f = OneEuroFilter2D()
    out = [f.filter(Point(float(i), 0, 0.5, 42)) for i in range(5)]
    assert all(math.isfinite(p.x) for p in out)


def test_filter_reset_restores_passthrough():
    f = OneEuroFilter2D()
    f.filter(Point(0, 0, 0.5, 0))
    f.filter(Point(100, 0, 0.5, 10))
    f.reset()
    assert f.filter(Point(7, 8, 0.5, 999)) == Point(7, 8, 0.5, 999)


def test_filter_reset_on_pen_down_no_carryover_from_far_stroke():
    # Regression: a stroke starting far from the previous one must begin at
    # its own first raw point, not curve in from previous filter state.
    f = OneEuroFilter2D()
    for i in range(20):
        f.filter(Point(float(i), 0, 0.5, i * 10))
    f.reset()  # what _begin_pen does on every pen-down
    first = f.filter(Point(500, 400, 0.6, 5000))
    assert first == Point(500, 400, 0.6, 5000)


def test_filter_flush_preserves_final_raw_point_exactly():
    f = OneEuroFilter2D()
    out = [f.filter(Point(float(i * 10), 0, 0.5, i * 10)) for i in range(1, 6)]
    assert out[-1].x < 50.0  # filtered trail lags the raw endpoint
    flushed = f.flush(Point(50, 0, 0.5, 50))
    assert flushed == Point(50, 0, 0.5, 50)
    # flush also resets: next stroke's first point passes through again
    assert f.filter(Point(9, 9, 0.5, 1000)) == Point(9, 9, 0.5, 1000)
    assert PassthroughFilter().flush(Point(1, 2, 0.3, 7)) == Point(1, 2, 0.3, 7)


def test_ema_filter_converges_and_flushes():
    f = EMAFilter2D(alpha=0.5)
    seq = [Point(0, 0, 0.5, i * 10) for i in range(3)] + \
          [Point(100, 0, 0.5, 30 + i * 10) for i in range(30)]
    out = [f.filter(p) for p in seq]
    xs = [p.x for p in out]
    assert all(b >= a for a, b in zip(xs, xs[1:]))     # monotonic approach
    assert xs[-1] > 99.0                               # converged to target
    assert f.flush(Point(100, 0, 0.5, 999)) == Point(100, 0, 0.5, 999)
    assert f.filter(Point(5, 5, 0.5, 2000)) == Point(5, 5, 0.5, 2000)  # reset by flush


def test_ema_alpha_one_is_passthrough():
    f = EMAFilter2D(alpha=1.0)
    assert f.filter(Point(1, 1, 0.5, 0)) == Point(1, 1, 0.5, 0)
    assert f.filter(Point(50, 60, 0.5, 10)) == Point(50, 60, 0.5, 10)


def test_settings_defaults_and_validation():
    s = StrokeSettings()
    assert s.input_filter_kind == "one_euro"
    assert s.pointer_shape == "dot_circle" and s.pointer_size_px == 24
    assert s.one_euro_min_cutoff == 2.0
    s.max_width = 0.5            # below min -> clamped up to min
    s.input_filter_kind = "bogus"
    s.pointer_shape = "bogus"
    s.pointer_size_px = 500
    s.ema_alpha = 7.0
    s.validate()
    assert s.max_width == s.min_width
    assert s.input_filter_kind == "one_euro"
    assert s.pointer_shape == "dot_circle"
    assert s.pointer_size_px == 64
    assert s.ema_alpha == 1.0


def test_zero_pressure_uses_default_width():
    s = StrokeSettings()
    assert s.width_at(0.0) == s.width_at(s.default_pressure)
    poly = outline_polygon(pts((0, 0), (100, 0), pressure=0.0), s.min_width, s.max_width)
    ys = [y for _, y in poly]
    assert max(ys) - min(ys) == pytest.approx(s.width_at(0.5), abs=0.3)


# --------------------------------------------------------------------- dedupe
def test_dedupe_collapses_consecutive_near_duplicates():
    p = pts((0, 0), (0.2, 0), (0.4, 0), (5, 0), (5.1, 0), (9, 0))
    assert [(q.x, q.y) for q in dedupe_points(p, epsilon=0.5)] == [(0, 0), (5, 0), (9, 0)]


def test_dedupe_keeps_nonconsecutive_duplicates_and_boundary():
    p = pts((0, 0), (10, 0), (0, 0), (10.5, 0))
    out = dedupe_points(p, epsilon=0.5)
    assert [(q.x, q.y) for q in out] == [(0, 0), (10, 0), (0, 0), (10.5, 0)]


def test_dedupe_all_identical_collapses_to_one_and_does_not_mutate():
    p = pts((3, 3), (3, 3), (3, 3))
    out = dedupe_points(p, epsilon=0.5)
    assert len(out) == 1
    assert len(p) == 3  # input untouched
    # ...and that single kept point still renders as a dot (i-dot case)
    poly = outline_polygon(p, 2.0, 6.0)
    assert len(poly) == 16


def test_short_two_point_stroke_renders_as_line():
    poly = outline_polygon(pts((0, 0), (20, 0)), 2.0, 6.0)
    xs = [x for x, _ in poly]
    assert min(xs) < 0 and max(xs) > 20  # caps extend past both endpoints
    assert smoothed_segments(pts((0, 0), (20, 0)))


# -------------------------------------------------------------- path builder
def test_segments_chain_and_endpoints():
    p = pts((0, 0), (10, 20), (30, 20), (40, 0))
    segs = smoothed_segments(p)
    assert segs[0].start == (0, 0)
    assert segs[-1].end == (40, 0)
    for a, b in zip(segs, segs[1:]):
        assert a.end == b.start  # continuous chain


def test_flatten_passes_through_midpoints():
    p = pts((0, 0), (100, 0), (100, 100))
    samples = flatten(p, subdivisions=8)
    assert (samples[0].x, samples[0].y) == (0, 0)
    assert (samples[-1].x, samples[-1].y) == (100, 100)
    assert any(abs(s.x - 100.0) < 1e-9 and abs(s.y - 50.0) < 1e-9 for s in samples)


def test_flatten_interpolates_pressure():
    p = [Point(0, 0, 0.0, 0), Point(50, 0, 1.0, 10), Point(100, 0, 0.0, 20)]
    samples = flatten(p, subdivisions=8)
    assert samples[0].pressure == 0.0
    assert samples[-1].pressure == 0.0
    # Bézier-weighted: bulges toward the heavy middle point, without reaching it
    assert 0.5 < max(s.pressure for s in samples) < 1.0


def test_degenerate_inputs():
    assert smoothed_segments([]) == []
    assert smoothed_segments(pts((1, 1))) == []
    assert flatten([]) == []
    assert outline_polygon([], 2, 6) == []


def test_outline_width_from_pressure():
    s = StrokeSettings()
    # pressure 0 is treated as missing -> default pressure (0.5 -> width 4.8)
    for pressure, expected in [(0.0, 4.8), (1.0, s.max_width), (0.5, 4.8)]:
        poly = outline_polygon(pts((0, 0), (200, 0), pressure=pressure), s.min_width, s.max_width)
        ys = [y for _, y in poly]
        assert max(ys) - min(ys) == pytest.approx(expected, abs=0.3)


def test_outline_area_matches_length_times_width():
    s = StrokeSettings(min_width=4.0, max_width=4.0)
    poly = outline_polygon(pts((0, 0), (100, 0)), 4.0, 4.0)
    area = abs(sum(x1 * y2 - x2 * y1
                   for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]))) / 2.0
    # rectangle 100x4 plus two semicircular caps of radius 2
    assert area == pytest.approx(400 + math.pi * 4, rel=0.05)


def test_outline_single_point_is_dot():
    poly = outline_polygon(pts((10, 10)), 2.0, 6.0)
    assert len(poly) == 16
    r = 4.0 / 2  # pressure 0.5 -> width 4
    assert all(abs(math.hypot(x - 10, y - 10) - r) < 1e-9 for x, y in poly)


def test_raw_points_never_mutated():
    p = pts((0, 0), (10, 5), (20, 0))
    before = list(p)
    flatten(p)
    outline_polygon(p, 1.6, 8.0)
    assert p == before
