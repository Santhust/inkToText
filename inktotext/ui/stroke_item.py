"""Rendering only: turns a model Stroke into QGraphicsItems.

Knows nothing about input events; the canvas feeds it finished (or
in-progress) model strokes and it draws them. Width varies by pressure:
each segment uses the average pressure of its two endpoints.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import QGraphicsEllipseItem, QGraphicsItemGroup, QGraphicsLineItem

from inktotext.model.types import Point, Stroke

HIGHLIGHT_COLOR = QColor(0x1E90FF)
HIGHLIGHT_WIDTH_FACTOR = 3.0


def segment_width(stroke: Stroke, p1: Point, p2: Point) -> float:
    avg_pressure = (p1.pressure + p2.pressure) / 2.0
    return stroke.base_width * (0.4 + 1.6 * avg_pressure)


def _pen(color: QColor, width: float) -> QPen:
    pen = QPen(color)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


class StrokeItem(QGraphicsItemGroup):
    """One stroke drawn as round-capped segments (plus a tap-dot)."""

    def __init__(self, stroke: Stroke, highlighted: bool = False) -> None:
        super().__init__()
        self.stroke_id = stroke.id
        self._stroke = stroke
        self._prev: Point | None = None
        self.set_highlighted(highlighted)

    # --- live drawing -------------------------------------------------
    def append_point(self, point: Point) -> None:
        if self._prev is None:
            self._add_dot(point)
        else:
            self._add_segment(self._prev, point)
        self._prev = point

    # --- wholesale (re)build: load, undo/redo, selection change -------
    def set_highlighted(self, highlighted: bool) -> None:
        for child in list(self.childItems()):
            self.removeFromGroup(child)
        stroke = self._stroke
        if highlighted:
            for item in self._items_for(stroke, HIGHLIGHT_COLOR, HIGHLIGHT_WIDTH_FACTOR):
                self.addToGroup(item)
        for item in self._items_for(stroke, QColor(stroke.color), 1.0):
            self.addToGroup(item)
        self._prev = stroke.points[-1] if stroke.points else None

    def _items_for(self, stroke: Stroke, color: QColor, factor: float):
        pts = stroke.points
        if not pts:
            return
        if len(pts) == 1:
            yield self._dot(pts[0], color, segment_width(stroke, pts[0], pts[0]) * factor)
            return
        for a, b in zip(pts, pts[1:]):
            line = QGraphicsLineItem(a.x, a.y, b.x, b.y)
            line.setPen(_pen(color, segment_width(stroke, a, b) * factor))
            yield line

    def _add_segment(self, a: Point, b: Point) -> None:
        line = QGraphicsLineItem(a.x, a.y, b.x, b.y)
        line.setPen(_pen(QColor(self._stroke.color), segment_width(self._stroke, a, b)))
        self.addToGroup(line)

    def _dot(self, point: Point, color: QColor, width: float) -> QGraphicsEllipseItem:
        r = width / 2.0
        item = QGraphicsEllipseItem(point.x - r, point.y - r, 2 * r, 2 * r)
        item.setPen(_pen(color, 0))
        item.setBrush(color)
        return item

    def _add_dot(self, point: Point) -> None:
        width = segment_width(self._stroke, point, point)
        self.addToGroup(self._dot(point, QColor(self._stroke.color), width))
