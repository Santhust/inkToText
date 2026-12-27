"""Page background rendering: white sheet, optional embedded background
image (PDF page / photo), and ruled/grid/dotted templates.

Shared by the live canvas, PDF-export throwaway scenes, and page
thumbnails so all three show the same sheet."""
from __future__ import annotations

import base64

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene

from inktotext.model.types import Page

TEMPLATE_SPACING = 120.0        # scene units (~10 mm at 300/inch)
_LINE_COLOR = QColor("#b9cde4")
_DOT_COLOR = QColor("#9db8d2")
_BORDER_COLOR = QColor(0x33, 0x33, 0x33)


def decode_background(page: Page) -> QPixmap | None:
    """The page's embedded background PNG as a pixmap, or None."""
    if not page.background_b64:
        return None
    try:
        raw = base64.b64decode(page.background_b64, validate=True)
    except (ValueError, TypeError):
        return None
    pixmap = QPixmap()
    if not pixmap.loadFromData(raw):
        return None
    return pixmap


def _template_item(page: Page) -> QGraphicsPathItem | None:
    w, h, step = page.width, page.height, TEMPLATE_SPACING
    path = QPainterPath()
    if page.template in ("ruled", "grid"):
        y = step
        while y < h:
            path.moveTo(0, y)
            path.lineTo(w, y)
            y += step
    if page.template == "grid":
        x = step
        while x < w:
            path.moveTo(x, 0)
            path.lineTo(x, h)
            x += step
    elif page.template == "dotted":
        r = 4.0
        y = step / 2.0
        while y < h:
            x = step / 2.0
            while x < w:
                path.addEllipse(x - r, y - r, 2 * r, 2 * r)
                x += step
            y += step
        item = QGraphicsPathItem(path)
        item.setPen(QPen(Qt.PenStyle.NoPen))
        item.setBrush(QBrush(_DOT_COLOR))
        return item
    if path.isEmpty():
        return None
    item = QGraphicsPathItem(path)
    pen = QPen(_LINE_COLOR)
    pen.setWidthF(1.5)
    item.setPen(pen)
    return item


def add_page_background(scene: QGraphicsScene, page: Page,
                        border: bool = True) -> None:
    """Add sheet + optional background image + template under the content
    (z=-3/-2, below strokes at z=0 and blocks at z=1)."""
    rect = QRectF(0, 0, page.width, page.height)
    pixmap = decode_background(page)
    if pixmap is not None:
        item = QGraphicsPixmapItem(pixmap.scaled(
            max(1, round(page.width)), max(1, round(page.height)),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        item.setZValue(-3)
        scene.addItem(item)
    else:
        sheet = QGraphicsRectItem(rect)
        sheet.setBrush(QBrush(QColor("white")))
        sheet.setPen(QPen(Qt.PenStyle.NoPen))
        sheet.setZValue(-3)
        scene.addItem(sheet)
        if template_item := _template_item(page):
            template_item.setZValue(-2)
            scene.addItem(template_item)
    if border:
        outline = QGraphicsRectItem(rect)
        outline.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        pen = QPen(_BORDER_COLOR)
        pen.setCosmetic(True)
        outline.setPen(pen)
        outline.setZValue(-1)
        scene.addItem(outline)
