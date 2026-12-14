"""QUndoCommands. They mutate the model Page; the canvas syncs the scene
through the added/removed callbacks. Undo therefore never replays events.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtGui import QUndoCommand

from inktotext.model.types import Page, Stroke

SyncCallback = Callable[[Stroke], None]


class AddStrokeCommand(QUndoCommand):
    def __init__(self, page: Page, stroke: Stroke,
                 on_added: SyncCallback, on_removed: SyncCallback) -> None:
        super().__init__("Add stroke")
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
