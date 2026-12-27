"""Rendering of one ImageBlock (rendered math) as a graphics item.

The pixmap is re-rendered from ``metadata["latex"]`` whenever the item
syncs, so a placed equation stays editable/re-renderable after reload.
When the LaTeX cannot be rendered, the raw LaTeX is drawn as text.
"""
from __future__ import annotations

import base64

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsPixmapItem

from inktotext.model.types import ImageBlock
from inktotext.render.math import render_latex

HIGHLIGHT_COLOR = QColor(0x1E90FF)


def embedded_pixmap(b64_png: str) -> QPixmap | None:
    """Decode a metadata["png_b64"] embedded image (e.g. pasted photo)."""
    try:
        raw = base64.b64decode(b64_png, validate=True)
    except (ValueError, TypeError):
        return None
    pixmap = QPixmap()
    return pixmap if pixmap.loadFromData(raw) else None


def math_pixmap(latex: str, display: bool = False,
                color: str = "#111111") -> QPixmap | None:
    """Rendered LaTeX as a QPixmap, or None when it cannot be rendered."""
    png = render_latex(latex, display=display, color=color)
    if png is None:
        return None
    pixmap = QPixmap()
    if not pixmap.loadFromData(png):
        return None
    return pixmap


def fit_size(pixmap: QPixmap, target_height: float,
             max_width: float) -> tuple[float, float]:
    """(width, height) fitting *target_height*, clamped to *max_width*."""
    if pixmap.isNull() or pixmap.height() == 0:
        return (max_width, target_height)
    scale = target_height / pixmap.height()
    width = pixmap.width() * scale
    height = target_height
    if width > max_width and max_width > 0:
        width = max_width
        height = pixmap.height() * (width / pixmap.width())
    return (width, height)


class ImageItem(QGraphicsPixmapItem):
    def __init__(self, block: ImageBlock, highlighted: bool = False) -> None:
        super().__init__()
        self.block_id = block.id
        self._block = block
        self._highlighted = False
        self._fallback_text: str | None = None
        self._latex_key: tuple | None = None
        self.sync_from_block()
        self.set_highlighted(highlighted)

    @property
    def block(self) -> ImageBlock:
        return self._block

    def sync_from_block(self) -> None:
        self.setPos(self._block.x, self._block.y)
        self.setRotation(self._block.rotation)
        latex = str(self._block.metadata.get("latex", "") or "")
        display = bool(self._block.metadata.get("display", False))
        color = str(self._block.metadata.get("color", "#111111"))
        png_b64 = str(self._block.metadata.get("png_b64", "") or "")
        key = (latex, display, color, self._block.width, self._block.height, png_b64)
        if key == self._latex_key:
            return
        self._latex_key = key
        if png_b64:
            pixmap = embedded_pixmap(png_b64)
        else:
            pixmap = math_pixmap(latex, display=display, color=color) if latex else None
        if pixmap is not None:
            self._fallback_text = None
            if self._block.width > 0 and self._block.height > 0:
                pixmap = pixmap.scaled(
                    int(round(self._block.width)), int(round(self._block.height)),
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)
            self.setPixmap(pixmap)
        else:
            self._fallback_text = latex or None
            self.setPixmap(QPixmap())

    def set_highlighted(self, highlighted: bool) -> None:
        if highlighted != self._highlighted:
            self._highlighted = highlighted
            self.update()

    @property
    def highlighted(self) -> bool:
        return self._highlighted

    def boundingRect(self):  # noqa: N802
        if self._block.width > 0 and self._block.height > 0:
            return QRectF(0, 0, self._block.width, self._block.height)
        return super().boundingRect()

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        if self._highlighted:
            rect = self.boundingRect().adjusted(-6, -4, 6, 4)
            fill = QColor(HIGHLIGHT_COLOR)
            fill.setAlpha(70)
            painter.fillRect(rect, fill)
        if self._fallback_text:
            painter.save()
            font = QFont()
            font.setPixelSize(max(8, int(self._block.height * 0.6) if self._block.height else 32))
            painter.setFont(font)
            painter.setPen(QColor(str(self._block.metadata.get("color", "#111111"))))
            painter.drawText(self.boundingRect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                             self._fallback_text)
            painter.restore()
            return
        super().paint(painter, option, widget)
