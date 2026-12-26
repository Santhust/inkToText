"""Pure-Python geometry helpers for lasso hit-testing, the eraser, and
selection move/rotate transforms."""
from __future__ import annotations

import math

from inktotext.model.types import Page, Point, Stroke


def _on_segment(p: Point, a: Point, b: Point, eps: float = 1e-9) -> bool:
    """True if p lies on segment a–b (used so polygon edges count as inside)."""
    cross = (p.x - a.x) * (b.y - a.y) - (p.y - a.y) * (b.x - a.x)
    if abs(cross) > eps:
        return False
    return (
        min(a.x, b.x) - eps <= p.x <= max(a.x, b.x) + eps
        and min(a.y, b.y) - eps <= p.y <= max(a.y, b.y) + eps
    )


def point_in_polygon(p: Point, polygon: list[Point]) -> bool:
    """Ray-casting test; points on an edge count as inside."""
    n = len(polygon)
    if n == 0:
        return False
    if n == 1:
        return p == polygon[0]
    for i in range(n):
        if _on_segment(p, polygon[i], polygon[(i + 1) % n]):
            return True
    inside = False
    for i in range(n):
        a, b = polygon[i], polygon[(i + 1) % n]
        if (a.y > p.y) != (b.y > p.y):  # edge straddles the horizontal ray
            x_cross = a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y)
            if x_cross > p.x:
                inside = not inside
    return inside


def point_segment_distance(p: Point, a: Point, b: Point) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return ((p.x - a.x) ** 2 + (p.y - a.y) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / length_sq))
    proj_x, proj_y = a.x + t * dx, a.y + t * dy
    return ((p.x - proj_x) ** 2 + (p.y - proj_y) ** 2) ** 0.5


def stroke_hit_by_eraser(stroke: Stroke, point: Point, radius: float) -> bool:
    """Used to decide whether the eraser brush touches any part of a stroke."""
    pts = stroke.points
    if not pts:
        return False
    if len(pts) == 1:
        return ((pts[0].x - point.x) ** 2 + (pts[0].y - point.y) ** 2) ** 0.5 <= radius
    return any(
        point_segment_distance(point, pts[i], pts[i + 1]) <= radius
        for i in range(len(pts) - 1)
    )


def point_in_rect_expanded(point: Point, cx: float, cy: float,
                             half_w: float, half_h: float, radius: float) -> bool:
    """Eraser hit test for a rect centred at (cx, cy): point within the
    rect grown by radius (squared-distance to the clamped point)."""
    dx = max(abs(point.x - cx) - half_w, 0.0)
    dy = max(abs(point.y - cy) - half_h, 0.0)
    return dx * dx + dy * dy <= radius * radius


def points_bounds(points: list[Point]) -> tuple[float, float, float, float] | None:
    """(min_x, min_y, max_x, max_y) of points, or None when empty."""
    if not points:
        return None
    return (min(p.x for p in points), min(p.y for p in points),
            max(p.x for p in points), max(p.y for p in points))


def translate_points(points: list[Point], dx: float, dy: float) -> list[Point]:
    """New Points offset by (dx, dy); pressure/timestamp preserved."""
    return [Point(p.x + dx, p.y + dy, p.pressure, p.timestamp) for p in points]


def rotate_points(points: list[Point], cx: float, cy: float,
                  angle_degrees: float) -> list[Point]:
    """New Points rotated about (cx, cy). Positive angle is clockwise on
    screen (scene y grows downward). Pressure/timestamp preserved."""
    rad = math.radians(angle_degrees)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    out = []
    for p in points:
        dx, dy = p.x - cx, p.y - cy
        out.append(Point(cx + dx * cos_a - dy * sin_a,
                         cy + dx * sin_a + dy * cos_a,
                         p.pressure, p.timestamp))
    return out


def snap_angle(angle_degrees: float, step: float = 15.0) -> float:
    """Nearest multiple of ``step`` degrees."""
    if step <= 0:
        return float(angle_degrees)
    return round(angle_degrees / step) * step


def rect_polygon(a: Point, b: Point) -> list[Point]:
    """Rectangle polygon spanning corners *a* and *b* (any drag direction)."""
    x0, x1 = min(a.x, b.x), max(a.x, b.x)
    y0, y1 = min(a.y, b.y), max(a.y, b.y)
    return [Point(x0, y0), Point(x1, y0), Point(x1, y1), Point(x0, y1)]


def ellipse_polygon(a: Point, b: Point, segments: int = 48) -> list[Point]:
    """Ellipse polygon inscribed in the rect spanning *a* and *b*.

    Returns [] for a degenerate (zero-width or zero-height) drag, a
    click with no drag selects nothing via strokes_inside_polygon.
    """
    if segments < 3 or a.x == b.x or a.y == b.y:
        return []
    cx = (a.x + b.x) / 2.0
    cy = (a.y + b.y) / 2.0
    rx = abs(b.x - a.x) / 2.0
    ry = abs(b.y - a.y) / 2.0
    return [
        Point(cx + rx * math.cos(2.0 * math.pi * i / segments),
              cy + ry * math.sin(2.0 * math.pi * i / segments))
        for i in range(segments)
    ]


def _unit_towards(a: Point, b: Point) -> tuple[float, float]:
    dx, dy = b.x - a.x, b.y - a.y
    length = math.hypot(dx, dy)
    if length == 0:
        return (0.0, 0.0)
    return (dx / length, dy / length)


def _shape_pt(x: float, y: float) -> Point:
    """Shape points carry mid pressure so the rendered width is exactly the
    stroke's base_width (uniform, unlike hand-drawn pressure variation)."""
    return Point(x, y, 0.5, 0)


def rect_stroke_points(a: Point, b: Point) -> list[Point]:
    """Closed rectangle outline spanning corners *a* and *b* (any drag
    direction), as stroke points with the first point repeated to close.

    Points are planted ~2 scene units either side of every corner so the
    render-time midpoint smoothing rounds the corner by <1 unit instead of
    cutting it across the neighbouring midpoints. [] when degenerate."""
    x0, x1 = min(a.x, b.x), max(a.x, b.x)
    y0, y1 = min(a.y, b.y), max(a.y, b.y)
    if x0 == x1 or y0 == y1:
        return []
    corners = [Point(x0, y0), Point(x1, y0), Point(x1, y1), Point(x0, y1)]
    points: list[Point] = []
    for i, corner in enumerate(corners):
        prev, nxt = corners[i - 1], corners[(i + 1) % 4]
        ux, uy = _unit_towards(corner, prev)
        d = min(2.0, math.hypot(prev.x - corner.x, prev.y - corner.y) / 4.0)
        points.append(_shape_pt(corner.x + ux * d, corner.y + uy * d))
        points.append(_shape_pt(corner.x, corner.y))
        ux, uy = _unit_towards(corner, nxt)
        d = min(2.0, math.hypot(nxt.x - corner.x, nxt.y - corner.y) / 4.0)
        points.append(_shape_pt(corner.x + ux * d, corner.y + uy * d))
    points.append(points[0])
    return points


def ellipse_stroke_points(a: Point, b: Point) -> list[Point]:
    """Closed ellipse outline inscribed in the rect spanning *a* and *b*,
    with the first point repeated to close. Segment count grows with the
    perimeter (48-256) so large ellipses stay smooth under smoothing.
    [] when degenerate."""
    if a.x == b.x or a.y == b.y:
        return []
    cx, cy = (a.x + b.x) / 2.0, (a.y + b.y) / 2.0
    rx, ry = abs(b.x - a.x) / 2.0, abs(b.y - a.y) / 2.0
    perimeter = math.pi * (3.0 * (rx + ry)
                           - math.sqrt((3.0 * rx + ry) * (rx + 3.0 * ry)))
    segments = max(48, min(256, int(perimeter / 20.0)))
    points = [_shape_pt(cx + rx * math.cos(2.0 * math.pi * i / segments),
                         cy + ry * math.sin(2.0 * math.pi * i / segments))
              for i in range(segments)]
    points.append(points[0])
    return points


def line_stroke_points(a: Point, b: Point) -> list[Point]:
    """Straight segment *a*->*b*. [] for a zero-length click."""
    if a.x == b.x and a.y == b.y:
        return []
    return [_shape_pt(a.x, a.y), _shape_pt(b.x, b.y)]


def shape_points(kind: str, a: Point, b: Point) -> list[Point]:
    """Stroke points for a dragged shape: kind is Tool value
    ("rect" | "ellipse" | "line"). [] for unknown kind / degenerate drag."""
    if kind == "rect":
        return rect_stroke_points(a, b)
    if kind == "ellipse":
        return ellipse_stroke_points(a, b)
    if kind == "line":
        return line_stroke_points(a, b)
    return []


def constrain_shape_point(kind: str, anchor: Point, point: Point) -> Point:
    """Shift-drag constraint from *anchor* to *point*: square/circle for
    rect/ellipse (side = larger axis, drag signs preserved), 45-degree
    angle snap for line (length preserved)."""
    dx, dy = point.x - anchor.x, point.y - anchor.y
    if kind in ("rect", "ellipse"):
        side = max(abs(dx), abs(dy))
        sx = 1.0 if dx >= 0 else -1.0
        sy = 1.0 if dy >= 0 else -1.0
        return Point(anchor.x + sx * side, anchor.y + sy * side,
                     point.pressure, point.timestamp)
    if kind == "line":
        length = math.hypot(dx, dy)
        if length == 0:
            return point
        rad = math.radians(snap_angle(math.degrees(math.atan2(dy, dx)), 45.0))
        return Point(anchor.x + length * math.cos(rad),
                     anchor.y + length * math.sin(rad),
                     point.pressure, point.timestamp)
    return point


def strokes_inside_polygon(
    page: Page, polygon: list[Point], min_fraction: float = 0.5
) -> list[Stroke]:
    """Lasso rule: selected when *more than* min_fraction of points are inside."""
    if len(polygon) < 3:
        return []
    selected = []
    for stroke in page.strokes:
        if not stroke.points:
            continue
        inside = sum(point_in_polygon(p, polygon) for p in stroke.points)
        if inside / len(stroke.points) > min_fraction:
            selected.append(stroke)
    return selected
