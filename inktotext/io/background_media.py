"""Media -> Page backgrounds/blocks: rasterize PDF pages (QtPdf) and
encode pixmaps as base64 PNG for embedding in the JSON model."""
from __future__ import annotations

import base64
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QSize
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtPdf import QPdfDocument

from inktotext.model.types import SCENE_UNITS_PER_INCH, Page


def pixmap_to_b64(pixmap: QPixmap) -> str:
    """Encode a pixmap as base64 PNG (Lossless; QImage fallback path)."""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenMode.ReadWrite)
    if not pixmap.save(buffer, "PNG"):
        raise OSError("could not encode image as PNG")
    return base64.b64encode(bytes(buffer.data())).decode("ascii")


def image_to_b64(data: bytes) -> str:
    """Validate/decode image bytes and re-encode as PNG base64."""
    pixmap = QPixmap()
    if not pixmap.loadFromData(data):
        raise ValueError("not a readable image")
    return pixmap_to_b64(pixmap)


def render_pdf_page_image(pdf_path: str | Path, page_index: int,
                          target_width: int = 1654) -> QImage:
    """Render one PDF page to a QImage ~target_width px wide (200 DPI
    for A4) — crisp enough as an annotation background, far smaller
    than a full 300-DPI raster per page."""
    doc = QPdfDocument()
    if doc.load(str(pdf_path)) != QPdfDocument.Error.None_ \
            or doc.status() != QPdfDocument.Status.Ready:
        raise OSError(f"could not open PDF: {pdf_path}")
    return _render_page(doc, page_index, target_width)


def _render_page(doc: QPdfDocument, page_index: int,
                 target_width: int = 1654) -> QImage:
    size_pt = doc.pagePointSize(page_index)
    scale = target_width / max(size_pt.width(), 1.0)
    width = max(1, round(size_pt.width() * scale))
    height = max(1, round(size_pt.height() * scale))
    rendered = doc.render(page_index, QSize(width, height),
                          fillColor=QColor("white"))
    image = rendered.toImage() if isinstance(rendered, QPixmap) else rendered
    if image.isNull():
        raise OSError(f"could not render PDF page {page_index + 1}")
    return image


def qimage_to_b64(image: QImage) -> str:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenMode.ReadWrite)
    if not image.save(buffer, "PNG"):
        raise OSError("could not encode PDF page as PNG")
    return base64.b64encode(bytes(buffer.data())).decode("ascii")


def import_pdf_pages(path: str | Path, target_width: int = 1654) -> list[Page]:
    """One Page per PDF page: size from the PDF page (scene units at
    300/inch), the rendered page embedded as its background."""
    doc = QPdfDocument()
    if doc.load(str(path)) != QPdfDocument.Error.None_ \
            or doc.status() != QPdfDocument.Status.Ready:
        raise OSError(f"could not open PDF: {path}")
    pages: list[Page] = []
    for i in range(doc.pageCount()):
        size_pt = doc.pagePointSize(i)
        w = size_pt.width() * SCENE_UNITS_PER_INCH / 72.0
        h = size_pt.height() * SCENE_UNITS_PER_INCH / 72.0
        image = _render_page(doc, i, target_width)
        pages.append(Page(width=w, height=h,
                          background_b64=qimage_to_b64(image)))
    return pages
