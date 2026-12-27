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


def _pip_xy(px: float, py: float, xs: list[float], ys: list[float]) -> bool:
    """Ray-casting + on-edge test over pre-extracted polygon coordinates.
    Single pass: on-segment and ray-straddle checks share each edge."""
    n = len(xs)
    if n == 0:
        return False
    if n == 1:
        return px == xs[0] and py == ys[0]
    inside = False
    ax, ay = xs[-1], ys[-1]
    for i in range(n):
        bx, by = xs[i], ys[i]
        cross = (px - ax) * (by - ay) - (py - ay) * (bx - ax)
        if abs(cross) <= 1e-9 and (
            min(ax, bx) - 1e-9 <= px <= max(ax, bx) + 1e-9
            and min(ay, by) - 1e-9 <= py <= max(ay, by) + 1e-9
        ):
            return True
        if (ay > py) != (by > py):  # edge straddles the horizontal ray
            x_cross = ax + (py - ay) * (bx - ax) / (by - ay)
            if x_cross > px:
                inside = not inside
        ax, ay = bx, by
    return inside


def point_in_polygon(p: Point, polygon: list[Point]) -> bool:
    """Ray-casting test; points on an edge count as inside."""
    if len(polygon) == 1:
        return p == polygon[0]
    return _pip_xy(p.x, p.y, [q.x for q in polygon], [q.y for q in polygon])


def point_segment_distance(p: Point, a: Point, b: Point) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return ((p.x - a.x) ** 2 + (p.y - a.y) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / length_sq))
    proj_x, proj_y = a.x + t * dx, a.y + t * dy
    return ((p.x - proj_x) ** 2 + (p.y - proj_y) ** 2) ** 0.5


def stroke_hit_by_eraser(stroke: Stroke, point: Point, radius: float) -> bool:
    """Used to decide whether the eraser brush touches any part of a stroke.
    Squared distances throughout (no sqrt per segment); whole-stroke and
    per-segment bounding-box rejection keeps far strokes/segments cheap."""
    pts = stroke.points
    if not pts:
        return False
    px, py = point.x, point.y
    r2 = radius * radius
    if len(pts) == 1:
        return (pts[0].x - px) ** 2 + (pts[0].y - py) ** 2 <= r2
    b = points_bounds(pts)
    if b is not None and (px < b[0] - radius or px > b[2] + radius
                          or py < b[1] - radius or py > b[3] + radius):
        return False
    for i in range(len(pts) - 1):
        a, bb = pts[i], pts[i + 1]
        if (px < min(a.x, bb.x) - radius or px > max(a.x, bb.x) + radius
                or py < min(a.y, bb.y) - radius
                or py > max(a.y, bb.y) + radius):
            continue
        dx, dy = bb.x - a.x, bb.y - a.y
        length_sq = dx * dx + dy * dy
        if length_sq == 0:
            dist2 = (px - a.x) ** 2 + (py - a.y) ** 2
        else:
            t = ((px - a.x) * dx + (py - a.y) * dy) / length_sq
            t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
            dist2 = (px - (a.x + t * dx)) ** 2 + (py - (a.y + t * dy)) ** 2
        if dist2 <= r2:
            return True
    return False


def point_in_rect_expanded(point: Point, cx: float, cy: float,
                             half_w: float, half_h: float, radius: float) -> bool:
    """Eraser hit test for a rect centred at (cx, cy): point within the
    rect grown by radius (squared-distance to the clamped point)."""
    dx = max(abs(point.x - cx) - half_w, 0.0)
    dy = max(abs(point.y - cy) - half_h, 0.0)
    return dx * dx + dy * dy <= radius * radius


def points_bounds(points: list[Point]) -> tuple[float, float, float, float] | None:
    """(min_x, min_y, max_x, max_y) of points, or None when empty.
    One pass (was four generator sweeps)."""
    if not points:
        return None
    min_x = max_x = points[0].x
    min_y = max_y = points[0].y
    for p in points:
        if p.x < min_x:
            min_x = p.x
        elif p.x > max_x:
            max_x = p.x
        if p.y < min_y:
            min_y = p.y
        elif p.y > max_y:
            max_y = p.y
    return (min_x, min_y, max_x, max_y)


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


_ARROW_HALF_ANGLE = math.radians(28.0)
_ARROW_WIDTH_FACTOR = 8.0    # head length per unit of stroke width
_ARROW_MIN_HEAD = 18.0       # legibility floor (~1.5 mm at 300/inch)
_ARROW_MAX_FRACTION = 0.35   # head never exceeds this share of the shaft
# Matches StrokeSettings.pen_size default; canvas passes the live pen size.
ARROW_DEFAULT_STROKE_WIDTH = 4.8


def _head_length(length: float, stroke_width: float) -> float:
    """Arrowhead length for a shaft/axis of *length* drawn at
    *stroke_width*: width-driven (consistent across lengths in one
    diagram), floored for legibility, capped at 35% of the shaft so a
    short drag isn't all head."""
    desired = max(_ARROW_WIDTH_FACTOR * stroke_width, _ARROW_MIN_HEAD)
    return min(desired, _ARROW_MAX_FRACTION * length)


def _arrow_barbs(tip: Point, ux: float, uy: float,
                 head_len: float) -> tuple[Point, Point]:
    """The two barb endpoints of an arrowhead at *tip* pointing along
    unit (*ux*, *uy*): each *head_len* back from the tip, splayed
    ±28° from the shaft direction."""
    base = math.atan2(uy, ux) + math.pi
    return tuple(
        _shape_pt(tip.x + head_len * math.cos(base + s * _ARROW_HALF_ANGLE),
                  tip.y + head_len * math.sin(base + s * _ARROW_HALF_ANGLE))
        for s in (1.0, -1.0)
    )  # type: ignore[return-value]


def _planted(vertices: list[Point]) -> list[Point]:
    """Stroke points through *vertices*, planting points ~2 units either
    side of every sharp corner so render-time midpoint smoothing keeps
    it sharp (same trick as rect_stroke_points). 180° reversals (a barb
    endpoint where the path doubles back) are left unplanted."""
    points: list[Point] = []
    for i, v in enumerate(vertices):
        if i == 0 or i == len(vertices) - 1:
            points.append(_shape_pt(v.x, v.y))
            continue
        prev, nxt = vertices[i - 1], vertices[i + 1]
        ux1, uy1 = _unit_towards(v, prev)
        ux2, uy2 = _unit_towards(v, nxt)
        if ux1 * ux2 + uy1 * uy2 < -0.99:  # reversal: just the vertex
            points.append(_shape_pt(v.x, v.y))
            continue
        d1 = min(2.0, math.hypot(prev.x - v.x, prev.y - v.y) / 4.0)
        d2 = min(2.0, math.hypot(nxt.x - v.x, nxt.y - v.y) / 4.0)
        points.append(_shape_pt(v.x + ux1 * d1, v.y + uy1 * d1))
        points.append(_shape_pt(v.x, v.y))
        points.append(_shape_pt(v.x + ux2 * d2, v.y + uy2 * d2))
    return points


def arrow_stroke_points(a: Point, b: Point,
                        stroke_width: float = ARROW_DEFAULT_STROKE_WIDTH) -> list[Point]:
    """Arrow *a*->*b*: shaft with a two-barb head at *b*, as one stroke
    (tip revisited between barbs, so the head draws tip->barb->tip->barb).
    Head size follows *stroke_width* (see _head_length).
    [] for a zero-length click."""
    if a.x == b.x and a.y == b.y:
        return []
    length = math.hypot(b.x - a.x, b.y - a.y)
    ux, uy = _unit_towards(a, b)
    barb1, barb2 = _arrow_barbs(b, ux, uy, _head_length(length, stroke_width))
    return _planted([a, b, barb1, b, barb2])


def axes_stroke_points(a: Point, b: Point,
                       stroke_width: float = ARROW_DEFAULT_STROKE_WIDTH) -> list[Point]:
    """X-Y axes with origin at *a*: x-axis from *a* to (b.x, a.y) and
    y-axis from *a* to (a.x, b.y), each tipped with an arrowhead pointing
    in the drag direction, as one stroke (the x-axis is retraced to bring
    the pen back to the origin). [] unless the drag moves in both axes."""
    dx, dy = b.x - a.x, b.y - a.y
    if dx == 0 or dy == 0:
        return []
    sx = 1.0 if dx > 0 else -1.0
    sy = 1.0 if dy > 0 else -1.0
    xtip, ytip = Point(b.x, a.y), Point(a.x, b.y)
    xb1, xb2 = _arrow_barbs(xtip, sx, 0.0, _head_length(abs(dx), stroke_width))
    yb1, yb2 = _arrow_barbs(ytip, 0.0, sy, _head_length(abs(dy), stroke_width))
    return _planted([a, xtip, xb1, xtip, xb2, xtip, a, ytip, yb1, ytip, yb2])


def shape_points(kind: str, a: Point, b: Point,
                 stroke_width: float = ARROW_DEFAULT_STROKE_WIDTH) -> list[Point]:
    """Stroke points for a dragged shape: kind is Tool value
    ("rect" | "ellipse" | "line" | "arrow" | "axes"). *stroke_width*
    sizes arrow/axes heads only. [] for unknown kind / degenerate drag."""
    if kind == "rect":
        return rect_stroke_points(a, b)
    if kind == "ellipse":
        return ellipse_stroke_points(a, b)
    if kind == "line":
        return line_stroke_points(a, b)
    if kind == "arrow":
        return arrow_stroke_points(a, b, stroke_width)
    if kind == "axes":
        return axes_stroke_points(a, b, stroke_width)
    return []


# ------------------------------------------------------- shape recognition
# Freehand stroke -> perfect shape, confidence-gated: returns None (keep the
# stroke as drawn) unless one interpretation fits clearly. Fit errors are
# measured against the stroke's own size so thresholds scale-invariant-ish.

_XY = tuple[float, float]


def _dedupe_xy(points: list[Point], eps: float = 1.0) -> list[_XY]:
    pts: list[_XY] = []
    for p in points:
        if not pts or math.hypot(p.x - pts[-1][0], p.y - pts[-1][1]) >= eps:
            pts.append((p.x, p.y))
    return pts


def _seg_dist_xy(p: _XY, a: _XY, b: _XY) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _path_length(pts: list[_XY]) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def _rms(values: list[float]) -> float:
    return math.sqrt(sum(v * v for v in values) / len(values)) if values else 0.0


def _rdp_indices(pts: list[_XY], eps: float) -> list[int]:
    """Ramer–Douglas–Peucker simplification; indices of the kept points."""
    if len(pts) <= 2:
        return list(range(len(pts)))
    keep = {0, len(pts) - 1}
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        a, b = pts[i], pts[j]
        seg_len = math.hypot(b[0] - a[0], b[1] - a[1])
        worst, worst_i = -1.0, -1
        for k in range(i + 1, j):
            if seg_len > 0:
                d = abs((pts[k][0] - a[0]) * (b[1] - a[1])
                        - (pts[k][1] - a[1]) * (b[0] - a[0])) / seg_len
            else:  # closed chain: endpoints coincide
                d = math.hypot(pts[k][0] - a[0], pts[k][1] - a[1])
            if d > worst:
                worst, worst_i = d, k
        if worst_i >= 0 and worst > eps:
            keep.add(worst_i)
            stack.append((i, worst_i))
            stack.append((worst_i, j))
    return sorted(keep)


def _recognize_closed(pts: list[_XY], diag: float,
                      stroke_width: float) -> tuple[str, list[Point]] | None:
    """Rect / ellipse / triangle from a closed loop, by fit-error score
    (RMS error in units of the bbox diagonal; lowest passing score wins)."""
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    rx, ry = (x1 - x0) / 2.0, (y1 - y0) / 2.0
    if rx <= 0 or ry <= 0:
        return None
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    candidates: list[tuple[float, str, list[Point]]] = []

    radial = [abs(math.hypot((x - cx) / rx, (y - cy) / ry) - 1.0) for x, y in pts]
    if _rms(radial) < 0.08 and max(radial) < 0.25:
        score = _rms(radial) * math.sqrt(rx * ry) / diag
        candidates.append((score, "ellipse",
                           ellipse_stroke_points(Point(x0, y0), Point(x1, y1))))

    edges = [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)),
             ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]
    dists = [min(_seg_dist_xy(p, a, b) for a, b in edges) for p in pts]
    if _rms(dists) / diag < 0.035 and max(dists) / diag < 0.12:
        candidates.append((_rms(dists) / diag, "rect",
                           rect_stroke_points(Point(x0, y0), Point(x1, y1))))

    approx = _rdp_indices(pts + [pts[0]], eps=0.03 * diag)
    verts = [pts[i] for i in approx[:-1]]  # drop the duplicated closing point
    if len(verts) == 3:
        tri_edges = [(verts[i], verts[(i + 1) % 3]) for i in range(3)]
        tdists = [min(_seg_dist_xy(p, a, b) for a, b in tri_edges) for p in pts]
        sharp = all(
            15.0 < math.degrees(math.acos(max(-1.0, min(1.0,
                ((verts[i - 1][0] - verts[i][0]) * (verts[(i + 1) % 3][0] - verts[i][0])
                 + (verts[i - 1][1] - verts[i][1]) * (verts[(i + 1) % 3][1] - verts[i][1]))
                / max(1e-9, math.hypot(verts[i - 1][0] - verts[i][0],
                                       verts[i - 1][1] - verts[i][1])
                      * math.hypot(verts[(i + 1) % 3][0] - verts[i][0],
                                   verts[(i + 1) % 3][1] - verts[i][1])))))) < 165.0
            for i in range(3))
        if sharp and _rms(tdists) / diag < 0.035 and max(tdists) / diag < 0.12:
            corners = [Point(x, y) for x, y in verts]
            candidates.append((_rms(tdists) / diag, "triangle",
                               _planted(corners + [corners[0]])))
    if not candidates:
        return None
    _score, kind, points = min(candidates, key=lambda c: c[0])
    return kind, points


def _recognize_arrow(pts: list[_XY], stroke_width: float) -> tuple[str, list[Point]] | None:
    """Single-stroke arrow: straight shaft, then a V head traced as
    tip -> barb -> tip -> barb. Strict pattern, so hooks/serifs don't pass."""
    idx = _rdp_indices(pts, eps=max(2.0, 0.02 * _path_length(pts)))
    verts = [pts[i] for i in idx]
    if len(verts) < 5:
        return None
    a = verts[0]
    tip_pos = max(range(len(verts)),
                  key=lambda i: math.hypot(verts[i][0] - a[0], verts[i][1] - a[1]))
    if tip_pos < 1 or tip_pos != len(verts) - 4:
        return None
    tip, barb1, retip, barb2 = verts[tip_pos], verts[tip_pos + 1], verts[tip_pos + 2], verts[tip_pos + 3]
    shaft = math.hypot(tip[0] - a[0], tip[1] - a[1])
    if shaft < 40.0:
        return None
    ux, uy = (tip[0] - a[0]) / shaft, (tip[1] - a[1]) / shaft
    v1 = (barb1[0] - tip[0], barb1[1] - tip[1])
    v2 = (barb2[0] - tip[0], barb2[1] - tip[1])
    d1, d2 = math.hypot(*v1), math.hypot(*v2)
    if not (0.07 * shaft <= d1 <= 0.5 * shaft and 0.07 * shaft <= d2 <= 0.5 * shaft):
        return None
    if v1[0] * ux + v1[1] * uy > -0.5 * d1 or v2[0] * ux + v2[1] * uy > -0.5 * d2:
        return None  # barbs must point back along the shaft
    if ux * v1[1] - uy * v1[0] == 0 or (ux * v1[1] - uy * v1[0]) * (ux * v2[1] - uy * v2[0]) > 0:
        return None  # barbs on opposite sides of the shaft
    cosang = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (d1 * d2)))
    if not (35.0 < math.degrees(math.acos(cosang)) < 120.0):
        return None
    if math.hypot(retip[0] - tip[0], retip[1] - tip[1]) > 0.18 * shaft:
        return None  # head must return to the tip between barbs
    shaft_pts = pts[: idx[tip_pos] + 1]
    devs = [_seg_dist_xy(p, a, tip) for p in shaft_pts]
    if max(devs) > max(5.0, 0.05 * shaft) or _rms(devs) > max(2.0, 0.02 * shaft):
        return None
    return "arrow", arrow_stroke_points(Point(*a), Point(*tip), stroke_width)


def _recognize_line(pts: list[_XY]) -> tuple[str, list[Point]] | None:
    a, b = pts[0], pts[-1]
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length < 30.0:
        return None
    devs = [_seg_dist_xy(p, a, b) for p in pts]
    if max(devs) > max(4.0, 0.035 * length) or _rms(devs) > max(2.0, 0.015 * length):
        return None
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    ts = [((p[0] - a[0]) * ux + (p[1] - a[1]) * uy) / length for p in pts]
    backtracks = sum(1 for t0, t1 in zip(ts, ts[1:]) if t1 - t0 < -0.01)
    if backtracks > max(1, 0.1 * (len(ts) - 1)):
        return None
    return "line", line_stroke_points(Point(*a), Point(*b))


def recognize_shape(points: list[Point],
                    stroke_width: float = ARROW_DEFAULT_STROKE_WIDTH) -> tuple[str, list[Point]] | None:
    """Recognize a freehand stroke as ('line'|'rect'|'ellipse'|'arrow'|
    'triangle', perfect stroke points), sized by *stroke_width* for arrow
    heads. None when nothing fits confidently (caller keeps the original)."""
    pts = _dedupe_xy(points)
    if len(pts) < 2:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    diag = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    if diag < 30.0:
        return None
    gap = math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1])
    if len(pts) >= 4 and gap <= 0.18 * diag and _path_length(pts) >= 1.9 * diag:
        closed = _recognize_closed(pts, diag, stroke_width)
        if closed is not None:
            return closed
    arrow = _recognize_arrow(pts, stroke_width)
    if arrow is not None:
        return arrow
    return _recognize_line(pts)


def constrain_shape_point(kind: str, anchor: Point, point: Point) -> Point:
    """Shift-drag constraint from *anchor* to *point*: square/circle for
    rect/ellipse and equal-length axes (side = larger axis, drag signs
    preserved), 45-degree angle snap for line/arrow (length preserved)."""
    dx, dy = point.x - anchor.x, point.y - anchor.y
    if kind in ("rect", "ellipse", "axes"):
        side = max(abs(dx), abs(dy))
        sx = 1.0 if dx >= 0 else -1.0
        sy = 1.0 if dy >= 0 else -1.0
        return Point(anchor.x + sx * side, anchor.y + sy * side,
                     point.pressure, point.timestamp)
    if kind in ("line", "arrow"):
        length = math.hypot(dx, dy)
        if length == 0:
            return point
        rad = math.radians(snap_angle(math.degrees(math.atan2(dy, dx)), 45.0))
        return Point(anchor.x + length * math.cos(rad),
                     anchor.y + length * math.sin(rad),
                     point.pressure, point.timestamp)
    return point


def strokes_inside_polygon(
    page: Page, polygon: list[Point], min_fraction: float = 0.5,
    strokes: list[Stroke] | None = None,
) -> list[Stroke]:
    """Lasso rule: selected when *more than* min_fraction of points are inside.

    Strokes whose bounds miss the polygon bounds, and points outside the
    polygon bounds, never reach the edge test; a stroke is decided as soon
    as its verdict is forced (enough points in, or too many out to recover).
    ``strokes`` overrides the candidate set (e.g. spatial-index hits)."""
    if len(polygon) < 3:
        return []
    xs = [q.x for q in polygon]
    ys = [q.y for q in polygon]
    pb = (min(xs), min(ys), max(xs), max(ys))
    selected = []
    for stroke in (page.strokes if strokes is None else strokes):
        pts = stroke.points
        if not pts:
            continue
        b = points_bounds(pts)
        if b is None or b[2] < pb[0] or b[0] > pb[2] or b[3] < pb[1] or b[1] > pb[3]:
            continue
        n = len(pts)
        threshold = min_fraction * n
        inside = 0
        for i, p in enumerate(pts):
            if pb[0] <= p.x <= pb[2] and pb[1] <= p.y <= pb[3] \
                    and _pip_xy(p.x, p.y, xs, ys):
                inside += 1
                if inside > threshold:
                    break
            if inside + (n - i - 1) <= threshold:
                break  # even all remaining points inside cannot select it
        else:
            if inside <= threshold:
                continue
        if inside > threshold:
            selected.append(stroke)
    return selected


class StrokeSpatialIndex:
    """Uniform-grid index over stroke bounding boxes for coarse queries.

    Build once per page state, then ask for candidate strokes overlapping a
    rect/point — exact tests (lasso fraction, eraser distance) still run on
    the candidates only. Strokes spanning many cells go in an always-checked
    ``large`` list. The index is a snapshot: rebuild when strokes move
    (the canvas keys it on stroke id + points identity/length). Candidate
    order is cell order, not page order — fine for set membership queries.
    """

    __slots__ = ("cell_size", "_cells", "_large", "_bounds")

    def __init__(self, strokes, cell_size: float = 256.0) -> None:
        self.cell_size = float(cell_size) or 256.0
        self._cells: dict[tuple[int, int], list[Stroke]] = {}
        self._large: list[Stroke] = []
        self._bounds: dict[str, tuple[float, float, float, float]] = {}
        for stroke in strokes:
            b = points_bounds(stroke.points)
            if b is None:
                continue
            self._bounds[stroke.id] = b
            cx0, cy0 = self._cell(b[0]), self._cell(b[1])
            cx1, cy1 = self._cell(b[2]), self._cell(b[3])
            if (cx1 - cx0 + 1) * (cy1 - cy0 + 1) > 64:
                self._large.append(stroke)
                continue
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1):
                    self._cells.setdefault((cx, cy), []).append(stroke)

    def _cell(self, v: float) -> int:
        return int(math.floor(v / self.cell_size))

    def bounds_of(self, stroke_id: str):
        return self._bounds.get(stroke_id)

    def __len__(self) -> int:
        return len(self._bounds)

    def candidates_in_rect(self, min_x: float, min_y: float,
                           max_x: float, max_y: float) -> list[Stroke]:
        cx0, cy0 = self._cell(min_x), self._cell(min_y)
        cx1, cy1 = self._cell(max_x), self._cell(max_y)
        out: list[Stroke] = []
        seen: set[str] = set()
        n_cells = (cx1 - cx0 + 1) * (cy1 - cy0 + 1)
        if n_cells <= max(64, len(self._cells)):
            keys = ((cx, cy) for cx in range(cx0, cx1 + 1)
                    for cy in range(cy0, cy1 + 1))
        else:  # huge query rect: scan occupied cells instead of the range
            keys = (k for k in self._cells
                    if cx0 <= k[0] <= cx1 and cy0 <= k[1] <= cy1)
        for key in keys:
            for stroke in self._cells.get(key, ()):
                if stroke.id not in seen:
                    seen.add(stroke.id)
                    out.append(stroke)
        out.extend(self._large)
        return out

    def candidates_at(self, x: float, y: float, radius: float) -> list[Stroke]:
        return self.candidates_in_rect(x - radius, y - radius,
                                       x + radius, y + radius)
