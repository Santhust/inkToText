"""QUndoCommands. They mutate the model Page; the canvas syncs the scene
through the added/removed callbacks. Undo therefore never replays events.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtGui import QUndoCommand

from inktotext.model.types import ImageBlock, Page, Stroke, TextBlock

SyncCallback = Callable[[Stroke], None]
TextSyncCallback = Callable[[TextBlock], None]
ImageSyncCallback = Callable[[ImageBlock], None]


class AddStrokeCommand(QUndoCommand):
    def __init__(self, page: Page, stroke: Stroke,
                 on_added: SyncCallback, on_removed: SyncCallback,
                 text: str = "Add stroke") -> None:
        super().__init__(text)
        self._page, self._stroke = page, stroke
        self._on_added, self._on_removed = on_added, on_removed

    def redo(self) -> None:
        self._page.add_stroke(self._stroke)
        self._on_added(self._stroke)

    def undo(self) -> None:
        self._page.remove_stroke(self._stroke.id)
        self._on_removed(self._stroke)


class RemoveStrokesCommand(QUndoCommand):
    """Used for both eraser scrubs and delete-selection."""

    def __init__(self, page: Page, strokes: list[Stroke],
                 on_added: SyncCallback, on_removed: SyncCallback,
                 text: str) -> None:
        super().__init__(text)
        self._page, self._strokes = page, list(strokes)
        self._on_added, self._on_removed = on_added, on_removed

    def redo(self) -> None:
        for stroke in self._strokes:
            self._page.remove_stroke(stroke.id)
            self._on_removed(stroke)

    def undo(self) -> None:
        for stroke in self._strokes:
            self._page.add_stroke(stroke)
            self._on_added(stroke)


class UpdateStrokesCommand(QUndoCommand):
    """Move/rotate of a selection as one step: before/after Stroke
    snapshots (same ids); the live strokes' points are replaced to match."""
    def __init__(self, page: Page, before: list[Stroke], after: list[Stroke],
                 on_changed: SyncCallback, text: str = "Move selection") -> None:
        super().__init__(text)
        self._page = page
        self._before = [s.copy() for s in before]
        self._after = [s.copy() for s in after]
        self._on_changed = on_changed

    def _apply(self, snapshots: list[Stroke]) -> None:
        for snapshot in snapshots:
            stroke = self._page.get_stroke(snapshot.id)
            if stroke is None:
                continue
            stroke.points = list(snapshot.points)
            stroke.color = snapshot.color
            stroke.base_width = snapshot.base_width
            stroke.opacity = snapshot.opacity
            stroke.style = snapshot.style
            self._on_changed(stroke)

    def redo(self) -> None:
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)


def _apply_text(block: TextBlock, snapshot: TextBlock) -> None:
    block.x, block.y = snapshot.x, snapshot.y
    block.text = snapshot.text
    block.color = snapshot.color
    block.font_size = snapshot.font_size


class AddTextCommand(QUndoCommand):
    def __init__(self, page: Page, block: TextBlock,
                 on_added: TextSyncCallback, on_removed: TextSyncCallback) -> None:
        super().__init__("Add text")
        self._page, self._block = page, block
        self._on_added, self._on_removed = on_added, on_removed

    def redo(self) -> None:
        self._page.add_text(self._block)
        self._on_added(self._block)

    def undo(self) -> None:
        self._page.remove_text(self._block.id)
        self._on_removed(self._block)


class RemoveTextsCommand(QUndoCommand):
    def __init__(self, page: Page, blocks: list[TextBlock],
                 on_added: TextSyncCallback, on_removed: TextSyncCallback,
                 text: str = "Erase text") -> None:
        super().__init__(text)
        self._page, self._blocks = page, list(blocks)
        self._on_added, self._on_removed = on_added, on_removed

    def redo(self) -> None:
        for block in self._blocks:
            self._page.remove_text(block.id)
            self._on_removed(block)

    def undo(self) -> None:
        for block in self._blocks:
            self._page.add_text(block)
            self._on_added(block)


class UpdateTextCommand(QUndoCommand):
    """One edit session (typing, move, recolour/resize) as a single step.
    Holds before/after snapshots; the live block is mutated to match."""
    def __init__(self, page: Page, before: TextBlock, after: TextBlock,
                 on_changed: TextSyncCallback) -> None:
        super().__init__("Edit text")
        self._page = page
        self._before, self._after = before.copy(), after.copy()
        self._on_changed = on_changed

    def _apply(self, snapshot: TextBlock) -> None:
        block = self._page.get_text(snapshot.id)
        if block is None:
            return
        _apply_text(block, snapshot)
        self._on_changed(block)

    def redo(self) -> None:
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)


def _apply_image(block: ImageBlock, snapshot: ImageBlock) -> None:
    block.x, block.y = snapshot.x, snapshot.y
    block.width, block.height = snapshot.width, snapshot.height
    block.rotation = snapshot.rotation
    block.metadata = dict(snapshot.metadata)


class AddImageCommand(QUndoCommand):
    def __init__(self, page: Page, block: ImageBlock,
                 on_added: ImageSyncCallback, on_removed: ImageSyncCallback) -> None:
        super().__init__("Add image")
        self._page, self._block = page, block
        self._on_added, self._on_removed = on_added, on_removed

    def redo(self) -> None:
        self._page.add_image(self._block)
        self._on_added(self._block)

    def undo(self) -> None:
        self._page.remove_image(self._block.id)
        self._on_removed(self._block)


class RemoveImagesCommand(QUndoCommand):
    def __init__(self, page: Page, blocks: list[ImageBlock],
                 on_added: ImageSyncCallback, on_removed: ImageSyncCallback,
                 text: str = "Erase image") -> None:
        super().__init__(text)
        self._page, self._blocks = page, list(blocks)
        self._on_added, self._on_removed = on_added, on_removed

    def redo(self) -> None:
        for block in self._blocks:
            self._page.remove_image(block.id)
            self._on_removed(block)

    def undo(self) -> None:
        for block in self._blocks:
            self._page.add_image(block)
            self._on_added(block)


class UpdateImageCommand(QUndoCommand):
    """One edit session (LaTeX re-render, move) as a single step."""
    def __init__(self, page: Page, before: ImageBlock, after: ImageBlock,
                 on_changed: ImageSyncCallback) -> None:
        super().__init__("Edit image")
        self._page = page
        self._before, self._after = before.copy(), after.copy()
        self._on_changed = on_changed

    def _apply(self, snapshot: ImageBlock) -> None:
        block = self._page.get_image(snapshot.id)
        if block is None:
            return
        _apply_image(block, snapshot)
        self._on_changed(block)

    def redo(self) -> None:
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)
