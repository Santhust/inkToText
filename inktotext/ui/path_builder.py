"""Render-time smoothing + filled-outline geometry. Pure Python (no Qt).

Raw model points go in; smoothed curve pieces and an outline polygon come
out. Nothing here mutates the input points. StrokeItem (Qt side) just
converts these results to QPolygonF.

Smoothing: midpoint quadratic Bézier — the curve passes through the
midpoints between consecutive raw points (no overshoot), with p0 and pn
as endpoints. Pressure is Bézier-weighted along each piece, so width
bulges near heavy raw points.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

Vec2 = tuple[float, float]


@dataclass(frozen=True)
class QuadSegment:
    start: Vec2
    control: Vec2
    end: Vec2
    pressure_start: float
    pressure_control: float
    pressure_end: float


@dataclass(frozen=True)
class Sample:
    x: float
    y: float
    pressure: float


def _mid(a: Vec2, b: Vec2) -> Vec2:
    return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)


def _avg(p, q) -> float:
    return (p.pressure + q.pressure) / 2.0


def dedupe_points(points, epsilon: float = 0.5) -> list:
    """Copy of `points` with consecutive near-duplicates removed.

    Collapses runs of points closer than `epsilon` scene units to the last
    kept point. Never returns empty for non-empty input; the input list and
    its points are not mutated. Non-consecutive repeats are kept.
    """
    kept = []
    for p in points:
        if kept and math.hypot(p.x - kept[-1].x, p.y - kept[-1].y) < epsilon:
            continue
        kept.append(p)
    return kept


def smoothed_segments(points, epsilon: float = 0.5) -> list[QuadSegment]:
    """Midpoint-quadratic pieces through `points` (model Point objects)."""
    pts = dedupe_points(list(points), epsilon)
    if len(pts) < 2:
        return []
    pos = [(p.x, p.y) for p in pts]
    if len(pts) == 2:
        return [QuadSegment(pos[0], _mid(pos[0], pos[1]), pos[1],
                            pts[0].pressure, _avg(pts[0], pts[1]), pts[1].pressure)]
    segments: list[QuadSegment] = []
    start, start_pressure = pos[0], pts[0].pressure
    for i in range(1, len(pts) - 1):
        end = _mid(pos[i], pos[i + 1])
        end_pressure = _avg(pts[i], pts[i + 1])
        segments.append(QuadSegment(start, pos[i], end,
                                    start_pressure, pts[i].pressure, end_pressure))
        start, start_pressure = end, end_pressure
    last = pos[-1]
    segments.append(QuadSegment(start, _mid(start, last), last,
                                start_pressure, pts[-1].pressure, pts[-1].pressure))
    return segments


def _eval_quad(seg: QuadSegment, t: float) -> Sample:
    u = 1.0 - t
    x = u * u * seg.start[0] + 2 * u * t * seg.control[0] + t * t * seg.end[0]
    y = u * u * seg.start[1] + 2 * u * t * seg.control[1] + t * t * seg.end[1]
    # Bézier-weight the pressures too, so width bulges near heavy raw points.
    pressure = (u * u * seg.pressure_start + 2 * u * t * seg.pressure_control
                + t * t * seg.pressure_end)
    return Sample(x, y, pressure)


def flatten(points, subdivisions: int = 8) -> list[Sample]:
    """Sample the smoothed curve; joint samples are not duplicated."""
    samples: list[Sample] = []
    for seg in smoothed_segments(points):
        for j in range(subdivisions + 1):
            if samples and j == 0:
                continue
            samples.append(_eval_quad(seg, j / subdivisions))
    return samples


def _tangent(samples: list[Sample], i: int) -> Vec2:
    prev = samples[max(0, i - 1)]
    nxt = samples[min(len(samples) - 1, i + 1)]
    dx, dy = nxt.x - prev.x, nxt.y - prev.y
    length = math.hypot(dx, dy)
    if length == 0:
        return (1.0, 0.0)
    return (dx / length, dy / length)


def outline_polygon(points, min_width: float, max_width: float,
                    subdivisions: int = 8, cap_steps: int = 4,
                    width_factor: float = 1.0, default_pressure: float = 0.5,
                    epsilon: float = 0.5) -> list[Vec2]:
    """Filled outline of the smoothed stroke: left side forward, end cap,
    right side back, start cap. Width at each sample comes from pressure.
    Consecutive near-duplicate points are collapsed first (rendering only)."""
    pts = dedupe_points(list(points), epsilon)
    if not pts:
        return []
    if len(pts) == 1:
        p = pts[0]
        r = _width(p.pressure, min_width, max_width, width_factor,
                   default_pressure) / 2.0
        return [(p.x + r * math.cos(2 * math.pi * k / 16),
                 p.y + r * math.sin(2 * math.pi * k / 16)) for k in range(16)]

    samples = flatten(pts, subdivisions)
    left: list[Vec2] = []
    right: list[Vec2] = []
    for i, s in enumerate(samples):
        tx, ty = _tangent(samples, i)
        nx, ny = -ty, tx
        half = _width(s.pressure, min_width, max_width, width_factor,
                      default_pressure) / 2.0
        left.append((s.x + nx * half, s.y + ny * half))
        right.append((s.x - nx * half, s.y - ny * half))

    polygon: list[Vec2] = list(left)
    polygon += _cap(samples[-1], _tangent(samples, len(samples) - 1),
                    _width(samples[-1].pressure, min_width, max_width,
                           width_factor, default_pressure) / 2.0,
                    cap_steps, at_end=True)[1:-1]
    polygon += list(reversed(right))
    polygon += _cap(samples[0], _tangent(samples, 0),
                    _width(samples[0].pressure, min_width, max_width,
                           width_factor, default_pressure) / 2.0,
                    cap_steps, at_end=False)[1:-1]
    return polygon


def _width(pressure: float, min_width: float, max_width: float, factor: float,
           default_pressure: float = 0.5) -> float:
    # Missing/zero pressure (legacy data) renders at the default pressure.
    p = pressure if pressure > 0 else default_pressure
    p = min(1.0, max(0.0, p))
    return (min_width + (max_width - min_width) * p) * factor


def _cap(center: Sample, tangent: Vec2, radius: float, steps: int,
         at_end: bool) -> list[Vec2]:
    """Semicircle fan from one side of the stroke to the other."""
    tx, ty = tangent
    nx, ny = -ty, tx  # left normal
    points = []
    for k in range(steps + 1):
        phi = math.pi * k / steps
        if at_end:   # bulge along +tangent, left (+n) -> right (-n)
            dx = math.cos(phi) * nx + math.sin(phi) * tx
            dy = math.cos(phi) * ny + math.sin(phi) * ty
        else:        # bulge along -tangent, right (-n) -> left (+n)
            dx = -math.cos(phi) * nx - math.sin(phi) * tx
            dy = -math.cos(phi) * ny - math.sin(phi) * ty
        points.append((center.x + radius * dx, center.y + radius * dy))
    return points
