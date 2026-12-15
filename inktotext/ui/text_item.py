"""Rendering of one typed TextBlock as a QGraphicsTextItem.

Bounds are tight to the laid-out text (text width is only constrained when
a line would run off the right page edge), so eraser/lasso hit-testing can
trust sceneBoundingRect(). Highlight is a translucent dodger-blue backing
painted behind the glyphs; the canvas clears it around PNG export.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QTextOption
from PySide6.QtWidgets import QGraphicsTextItem

from inktotext.model.types import TextBlock

HIGHLIGHT_COLOR = QColor(0x1E90FF)
_MIN_WIDTH = 50.0


def _font_for(block: TextBlock) -> QFont:
    font = QFont()
    font.setPixelSize(max(1, int(round(block.font_size))))
    return font


class TextItem(QGraphicsTextItem):
    def __init__(self, block: TextBlock, page_width: float,
                 highlighted: bool = False) -> None:
        super().__init__()
        self.block_id = block.id
        self._block = block
        self._page_width = page_width
        self._highlighted = False
        self.on_focus_lost = None  # callable set by CanvasView while editing
        self.setFlag(QGraphicsTextItem.GraphicsItemFlag.ItemIsSelectable, False)
        option = self.document().defaultTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDefaultTextOption(option)
        self.document().contentsChanged.connect(self._update_wrap)
        self.sync_from_block()
        self.set_highlighted(highlighted)

    @property
    def block(self) -> TextBlock:
        return self._block

    def sync_from_block(self) -> None:
        """Re-apply text/style/position from the model block (undo/redo,
        load, commit). Skips setPlainText while editing the same content
        would reset the caret, so callers sync only on commit/undo."""
        self.setPos(self._block.x, self._block.y)
        self.setFont(_font_for(self._block))
        self.setDefaultTextColor(QColor(self._block.color))
        if self.toPlainText() != self._block.text:
            self.setPlainText(self._block.text)
        self._update_wrap()

    def set_highlighted(self, highlighted: bool) -> None:
        if highlighted != self._highlighted:
            self._highlighted = highlighted
            self.update()

    @property
    def highlighted(self) -> bool:
        return self._highlighted

    def _update_wrap(self) -> None:
        available = self._page_width - self._block.x
        if available <= 0:
            return
        metrics = QFontMetricsF(self.font())
        longest = 0.0
        for line in self.toPlainText().split("\n"):
            longest = max(longest, metrics.horizontalAdvance(line) if line else 0.0)
        if longest > available:
            self.setTextWidth(max(_MIN_WIDTH, available))
        elif self.textWidth() > 0:
            self.setTextWidth(-1)

    def focusOutEvent(self, event) -> None:  # noqa: N802 (Qt name)
        super().focusOutEvent(event)
        if self.on_focus_lost is not None:
            self.on_focus_lost(self)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        if self._highlighted:
            rect = self.boundingRect().adjusted(-6, -4, 6, 4)
            fill = QColor(HIGHLIGHT_COLOR)
            fill.setAlpha(70)
            painter.fillRect(rect, fill)
        super().paint(painter, option, widget)
