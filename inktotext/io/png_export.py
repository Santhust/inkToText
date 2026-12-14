"""PNG export: renders the scene's page rect into a QImage at 2x scale."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QGraphicsScene


def export_png(scene: QGraphicsScene, page_rect: QRectF,
               path: str | Path, scale: float = 2.0) -> None:
    width = max(1, round(page_rect.width() * scale))
    height = max(1, round(page_rect.height() * scale))
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    try:
        scene.render(painter, QRectF(0, 0, width, height), page_rect)
    finally:
        painter.end()
    if not image.save(str(path), "PNG"):
        raise OSError(f"could not write PNG to {path}")
