"""Custom pen cursors: a center dot inside a circle (and shape variants).

Drawn dark-on-white with a white halo so the pointer stays visible both
over the blank page and over black ink. Screen-space pixmaps.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap

# The ring-diameter mapping itself is pure/text-only-testable, so it
# lives in tuning.py; re-exported here for cursor callers.
from inktotext.ui.tuning import (PEN_RING_MAX_PX, PEN_RING_MIN_PX,
                                 pen_ring_diameter_px)

__all__ = ["PEN_RING_MAX_PX", "PEN_RING_MIN_PX", "make_eraser_cursor",
           "make_pointer_cursor", "make_pointer_pixmap",
           "pen_ring_diameter_px"]

_DARK = QColor(0x1A1A1A)
_HALO = QColor(0xFFFFFF)


def _ring(painter: QPainter, cx: float, cy: float, radius: float) -> None:
    for color, width in ((_HALO, 3.5), (_DARK, 1.5)):
        pen = QPen(color)
        pen.setWidthF(width)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(int(round(cx - radius)), int(round(cy - radius)),
                            int(round(2 * radius)), int(round(2 * radius)))


def _dot(painter: QPainter, cx: float, cy: float, radius: float) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_HALO)
    painter.drawEllipse(int(round(cx - radius - 1)), int(round(cy - radius - 1)),
                        int(round(2 * (radius + 1))), int(round(2 * (radius + 1))))
    painter.setBrush(_DARK)
    painter.drawEllipse(int(round(cx - radius)), int(round(cy - radius)),
                        int(round(2 * radius)), int(round(2 * radius)))


def make_pointer_pixmap(shape: str, size_px: int) -> QPixmap:
    size = max(10, int(size_px))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        cx = cy = size / 2.0
        if shape == "crosshair":
            extent = size * 0.42
            for color, width in ((_HALO, 3.0), (_DARK, 1.2)):
                pen = QPen(color)
                pen.setWidthF(width)
                painter.setPen(pen)
                painter.drawLine(int(cx - extent), int(cy), int(cx + extent), int(cy))
                painter.drawLine(int(cx), int(cy - extent), int(cx), int(cy + extent))
            _dot(painter, cx, cy, max(1.5, size * 0.06))
        elif shape == "dot":
            _dot(painter, cx, cy, max(2.0, size * 0.14))
        elif shape == "circle":
            _ring(painter, cx, cy, size / 2.0 - 2.5)
        else:  # "dot_circle" (default)
            _ring(painter, cx, cy, size / 2.0 - 2.5)
            _dot(painter, cx, cy, max(2.0, size * 0.09))
    finally:
        painter.end()
    return pixmap


def make_pointer_cursor(shape: str, size_px: int) -> QCursor:
    if shape == "crosshair":
        return QCursor(Qt.CursorShape.CrossCursor)
    pixmap = make_pointer_pixmap(shape, size_px)
    return QCursor(pixmap, pixmap.width() // 2, pixmap.height() // 2)


def make_eraser_cursor(diameter_px: int) -> QCursor:
    """Dot+circle sized to the eraser brush footprint."""
    pixmap = make_pointer_pixmap("dot_circle", diameter_px)
    return QCursor(pixmap, pixmap.width() // 2, pixmap.height() // 2)
