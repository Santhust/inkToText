"""PDF export: renders scene page rects vectorially into a QPdfWriter.

Scene units are 300 per inch (2480x3508 is A4 at 300 DPI). The PDF page
size is set in points (72/inch, so the MediaBox is true A4), but
QPainter coordinates on a QPdfWriter are device pixels at the writer's
resolution (1200 DPI by default), so the render target is computed in
device pixels as rect * resolution/300. Mixing the two up shrinks the
whole page into the top-left corner. Strokes and typed text stay
vector paths/text rather than an embedded raster, keeping files small
and crisp at any zoom.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSizeF
from PySide6.QtGui import QColor, QPageSize, QPainter, QPdfWriter
from PySide6.QtWidgets import QGraphicsScene

_UNITS_PER_INCH = 300.0  # scene units per inch (A4 page size in model/types.py)


def _page_size_pt(rect: QRectF) -> tuple[float, float]:
    return (rect.width() * 72.0 / _UNITS_PER_INCH,
            rect.height() * 72.0 / _UNITS_PER_INCH)


def export_pdf(pages: list[tuple[QGraphicsScene, QRectF]],
               path: str | Path) -> None:
    """Write one PDF page per (scene, rect) pair, in order."""
    if not pages:
        raise OSError("nothing to export to PDF")
    writer = QPdfWriter(str(path))
    writer.setCreator("inkToText")
    # One painter for the whole document: QPdfWriter.newPage() only
    # advances to a fresh page while a painter is active on it.
    painter = QPainter(writer)
    try:
        if not painter.isActive():
            raise OSError(f"could not write PDF to {path}")
        for index, (scene, rect) in enumerate(pages):
            if index > 0:
                if not writer.newPage():
                    raise OSError(f"could not write PDF to {path}")
            width_pt, height_pt = _page_size_pt(rect)
            writer.setPageSize(QPageSize(QSizeF(width_pt, height_pt),
                                         QPageSize.Unit.Point))
            # Painter coordinates are device pixels at writer.resolution()
            # (1200 by default), NOT points — see module docstring.
            device_scale = writer.resolution() / _UNITS_PER_INCH
            target = QRectF(0, 0, rect.width() * device_scale,
                            rect.height() * device_scale)
            painter.fillRect(target, QColor("white"))
            scene.render(painter, target, rect)
    finally:
        painter.end()
    out = Path(path)
    if not out.exists() or out.stat().st_size == 0:
        raise OSError(f"could not write PDF to {path}")
