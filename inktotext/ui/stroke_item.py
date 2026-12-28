"""Rendering only: turns a model Stroke into QGraphicsItems.

Knows nothing about input events. Two modes:
- live=True (while drawing): items are appended incrementally per point —
  cheap, no smoothing — so pen feel stays responsive on long strokes.
- final (committed/loaded): wholesale rebuild; with render smoothing on
  a filled outline polygon from path_builder (WindingFill, so overlapping
  outline at sharp turns fills instead of punching white holes), else raw
  segments. Raw model points are never modified here.
"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsEllipseItem, QGraphicsItemGroup, QGraphicsLineItem, QGraphicsPathItem, QGraphicsPolygonItem

from inktotext.model.types import Point, Stroke
from inktotext.ui import path_builder
from inktotext.ui.tuning import StrokeSettings

HIGHLIGHT_COLOR = QColor(0x1E90FF)
HIGHLIGHT_WIDTH_FACTOR = 3.0
_NO_PEN = QPen(Qt.PenStyle.NoPen)


def segment_width(stroke: Stroke, p1: Point, p2: Point,
                  settings: StrokeSettings | None = None) -> float:
    settings = settings or StrokeSettings()
    return settings.width_at((p1.pressure + p2.pressure) / 2.0,
                               stroke.base_width)


def _pen_style(style: str) -> Qt.PenStyle:
    return {
        "solid": Qt.PenStyle.SolidLine,
        "dashed": Qt.PenStyle.DashLine,
        "dotted": Qt.PenStyle.DotLine,
        "dash_dot": Qt.PenStyle.DashDotLine,
    }.get(style, Qt.PenStyle.SolidLine)


def _dash_pattern(style: str, width: float,
                  pen_width: float | None = None) -> list[float]:
    """Qt dash-pattern values, which are multiplied by the pen width at
    render time. Desired dash lengths (scene units) are derived from the
    stroke's nominal *width* so dashes stay sensible at any pen size,
    then divided by the actual *pen_width* (the highlight pass draws
    wider, but must keep the same absolute dash lengths/phase)."""
    w = float(width)
    divisor = float(pen_width) if pen_width else w
    if divisor <= 0:
        return []
    if style == "dashed":
        lengths = [max(14.0, 3.5 * w), max(9.0, 2.0 * w)]
    elif style == "dotted":
        lengths = [0.1, max(7.0, 1.6 * w)]  # near-zero on = round-cap dot
    elif style == "dash_dot":
        lengths = [max(22.0, 5.0 * w), max(9.0, 2.0 * w),
                   0.1, max(9.0, 2.0 * w)]
    else:
        return []
    return [length / divisor for length in lengths]


def _pen(color: QColor, width: float, style: str = "solid") -> QPen:
    pen = QPen(color)
    pen.setWidthF(width)
    pen.setStyle(_pen_style(style))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


class StrokeItem(QGraphicsItemGroup):
    """One stroke. Live items grow incrementally; rebuild() finalizes."""

    def __init__(self, stroke: Stroke, highlighted: bool = False,
                 settings: StrokeSettings | None = None, live: bool = False) -> None:
        super().__init__()
        self.stroke_id = stroke.id
        self._stroke = stroke
        self._settings = settings or StrokeSettings()
        self._live = live
        self._prev: Point | None = None
        self._live_path: QPainterPath | None = None
        self._live_path_item: QGraphicsPathItem | None = None
        self._highlighted = False
        if not live:
            self.set_highlighted(highlighted)

    # --- live drawing: one growing path item, O(1) work per point -------
    def append_point(self, point: Point) -> None:
        # The canvas has already appended `point` to stroke.points.
        if not self._live:
            self.rebuild()
            return
        color = QColor(self._stroke.color)
        color.setAlphaF(self._stroke.opacity)
        if self._prev is None:
            width = segment_width(self._stroke, point, point, self._settings)
            self.addToGroup(self._dot(point, color, width))
            self._live_path = QPainterPath(QPointF(point.x, point.y))
            self._live_path_item = QGraphicsPathItem(self._live_path)
            self._live_path_item.setPen(_pen(color, width, self._stroke.style))
            self.addToGroup(self._live_path_item)
        else:
            assert self._live_path is not None and self._live_path_item is not None
            self._live_path.lineTo(QPointF(point.x, point.y))
            self._live_path_item.setPath(self._live_path)
            self._live_path_item.setPen(_pen(
                color, segment_width(self._stroke, self._prev, point,
                                     self._settings)))
        self._prev = point

    # --- wholesale (re)build: finalize, load, undo/redo, selection -----
    def set_highlighted(self, highlighted: bool) -> None:
        if highlighted != self._highlighted or not self.childItems():
            self._highlighted = highlighted
            self.rebuild()

    def rebuild(self) -> None:
        self._live = False  # from now on this item renders the final form
        self._live_path = self._live_path_item = None
        self._clear_children()
        stroke, settings = self._stroke, self._settings
        if self._highlighted:
            for item in self._items_for(stroke, HIGHLIGHT_COLOR, HIGHLIGHT_WIDTH_FACTOR):
                self.addToGroup(item)
        color = QColor(stroke.color)
        color.setAlphaF(stroke.opacity)
        for item in self._items_for(stroke, color, 1.0):
            self.addToGroup(item)
        self._prev = stroke.points[-1] if stroke.points else None

    def _clear_children(self) -> None:
        # removeFromGroup alone would leave the old items in the scene.
        for child in list(self.childItems()):
            scene = child.scene()
            self.removeFromGroup(child)
            if scene is not None:
                scene.removeItem(child)
            shiboken6.delete(child)

    def _items_for(self, stroke: Stroke, color: QColor, factor: float):
        if not stroke.points:
            return
        settings = self._settings
        if stroke.style != "solid":
            # Styled strokes render as ONE path: Qt restarts the dash
            # pattern at every item, so per-segment items (each shorter
            # than one dash) would look solid, and the smoothed filled
            # outline cannot be dashed at all. Trade-off: a single path
            # has one pen width, so pressure variation along the stroke
            # is flattened to the nominal (default-pressure) width.
            pts = path_builder.dedupe_points(
                stroke.points, settings.render_dedupe_distance)
            if len(pts) == 1:
                yield self._dot(pts[0], color, segment_width(
                    stroke, pts[0], pts[0], settings) * factor)
                return
            # One path, but portions retracing an earlier leg (X-Y axes
            # returns along the x-axis) are dropped: a second dashed pass
            # over the same line would fill the first pass's gaps whenever
            # its dash phase fell there, making that leg look solid. The
            # moveTo at each dropped portion also restarts the dash
            # pattern, so the next leg dashes from its own start.
            path = QPainterPath()
            at: tuple[float, float] | None = None  # path's current point
            for seg_a, seg_b in path_builder.uncovered_segments(pts):
                if seg_a != at:
                    path.moveTo(QPointF(seg_a[0], seg_a[1]))
                path.lineTo(QPointF(seg_b[0], seg_b[1]))
                at = seg_b
            item = QGraphicsPathItem(path)
            nominal = settings.width_at(settings.default_pressure,
                                        stroke.base_width)
            pen = _pen(color, nominal * factor, stroke.style)
            # Lengths from the un-highlighted width, divided by the actual
            # (possibly highlighted) pen width, so both passes share the
            # same absolute dash lengths and phase.
            pen.setDashPattern(_dash_pattern(stroke.style, nominal,
                                             nominal * factor))
            item.setPen(pen)
            yield item
            return
        if settings.render_smoothing:
            lo, hi = settings.effective_range(stroke.base_width)
            outline = path_builder.outline_polygon(
                stroke.points, lo, hi,
                subdivisions=settings.flatten_subdivisions,
                width_factor=factor, default_pressure=settings.default_pressure,
                epsilon=settings.render_dedupe_distance)
            if outline:
                item = QGraphicsPolygonItem(
                    [QPointF(x, y) for x, y in outline])
                # WindingFill: self-overlapping outline (sharp turns, legacy
                # duplicate-heavy strokes) fills solid instead of punching
                # even-odd holes (white gaps).
                item.setFillRule(Qt.FillRule.WindingFill)
                item.setPen(_NO_PEN)
                item.setBrush(QBrush(color))
                yield item
            return
        # Smoothing off: raw straight segments with per-segment width.
        pts = path_builder.dedupe_points(stroke.points,
                                         settings.render_dedupe_distance)
        if len(pts) == 1:
            yield self._dot(pts[0], color,
                            segment_width(stroke, pts[0], pts[0], settings) * factor)
            return
        for a, b in zip(pts, pts[1:]):
            line = QGraphicsLineItem(a.x, a.y, b.x, b.y)
            line.setPen(_pen(color, segment_width(stroke, a, b, settings) * factor, stroke.style))
            yield line

    def _dot(self, point: Point, color: QColor, width: float) -> QGraphicsEllipseItem:
        r = width / 2.0
        item = QGraphicsEllipseItem(point.x - r, point.y - r, 2 * r, 2 * r)
        item.setPen(_pen(color, 0, self._stroke.style))
        item.setBrush(color)
        return item
