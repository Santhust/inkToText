"""SVG export: renders scene page rects via QSvgGenerator.

Scene units are 300 per inch (see pdf_export), so the generator's
resolution is set to 300 DPI and the page size in device units equals
the scene size — the exported viewBox is exactly the page rect and
physical sizes come out true (A4 page -> 210x297 mm). SVG is a
single-page format, so a multi-page document exports as one file per
page: ``<stem>.svg``, ``<stem>-2.svg``, … next to the chosen path.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QGraphicsScene

_UNITS_PER_INCH = 300


def export_svg(scene: QGraphicsScene, rect: QRectF, path: str | Path) -> None:
    """Write one scene page rect as a single SVG file."""
    generator = QSvgGenerator()
    generator.setFileName(str(path))
    generator.setResolution(_UNITS_PER_INCH)
    generator.setSize(QSize(max(1, round(rect.width())),
                            max(1, round(rect.height()))))
    generator.setViewBox(QRectF(0, 0, rect.width(), rect.height()))
    generator.setTitle(Path(path).stem)
    generator.setDescription("Generated with inkToText")
    painter = QPainter(generator)
    try:
        if not painter.isActive():
            raise OSError(f"could not write SVG to {path}")
        scene.render(painter, QRectF(0, 0, rect.width(), rect.height()), rect)
    finally:
        painter.end()
    out = Path(path)
    if not out.exists() or out.stat().st_size == 0:
        raise OSError(f"could not write SVG to {path}")


def export_svg_pages(pages: list[tuple[QGraphicsScene, QRectF]],
                     path: str | Path) -> list[Path]:
    """Write each page to its own SVG file; returns the paths written.
    One page -> exactly ``path``; more -> ``<stem>.svg``, ``<stem>-2.svg``…"""
    if not pages:
        raise OSError("nothing to export to SVG")
    path = Path(path)
    written: list[Path] = []
    for index, (scene, rect) in enumerate(pages):
        target = path if len(pages) == 1 or index == 0 else \
            path.with_name(f"{path.stem}-{index + 1}{path.suffix}")
        export_svg(scene, rect, target)
        written.append(target)
    return written
