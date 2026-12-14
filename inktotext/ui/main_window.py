"""Main window: holds the CanvasView, toolbar/menus, and delegates all
drawing behaviour to the canvas. Owns the QUndoStack and file dialogs.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QUndoStack
from PySide6.QtWidgets import QFileDialog, QMainWindow, QMessageBox, QToolBar

from inktotext.io.page_io import load_page, save_page
from inktotext.model.types import Page
from inktotext.ui.canvas import CanvasView, Tool

_TOOL_ACTIONS = [
    ("Pen", Tool.PEN, "P"),
    ("Eraser", Tool.ERASER, "E"),
    ("Lasso", Tool.LASSO, "L"),
    ("Pan", Tool.PAN, "H"),
]


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("inkToText")
        self.resize(1100, 800)

        self._undo_stack = QUndoStack(self)
        self._canvas = CanvasView(self._undo_stack, self)
        self.setCentralWidget(self._canvas)

        self._current_path: Path | None = None
        self._tool_actions: dict[Tool, QAction] = {}
        self._build_toolbar()
        self._build_menus()
        self._canvas.zoom_changed.connect(
            lambda s: self.statusBar().showMessage(f"Zoom {s:.0%}"))
        self._canvas.set_tool(Tool.PEN)
        self._undo_stack.indexChanged.connect(lambda _: self._refresh_title())
        QTimer.singleShot(0, self._canvas.fit_page)

    # ---------------------------------------------------------------- setup
    def _build_toolbar(self) -> None:
        bar = QToolBar("Tools", self)
        self.addToolBar(bar)
        group = QActionGroup(self)
        group.setExclusive(True)
        for label, tool, shortcut in _TOOL_ACTIONS:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setShortcut(shortcut)
            action.triggered.connect(lambda _checked, t=tool: self._canvas.set_tool(t))
            group.addAction(action)
            bar.addAction(action)
            self._tool_actions[tool] = action
        self._tool_actions[Tool.PEN].setChecked(True)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self._action("New", "Ctrl+N", self._new))
        file_menu.addAction(self._action("Open…", "Ctrl+O", self._open))
        file_menu.addAction(self._action("Save", "Ctrl+S", self._save))
        file_menu.addAction(self._action("Save As…", "Ctrl+Shift+S", self._save_as))
        file_menu.addSeparator()
        file_menu.addAction(self._action("Export PNG…", "Ctrl+E", self._export_png))
        file_menu.addSeparator()
        file_menu.addAction(self._action("Quit", "Ctrl+Q", self.close))

        edit_menu = self.menuBar().addMenu("&Edit")
        edit_menu.addAction(self._undo_stack.createUndoAction(self))
        edit_menu.addAction(self._undo_stack.createRedoAction(self))
        edit_menu.addSeparator()
        edit_menu.addAction(self._action(
            "Delete selection", "Del", self._canvas.delete_selection))
        edit_menu.addSeparator()
        edit_menu.addAction(self._action("Zoom to fit", "Ctrl+0", self._canvas.fit_page))

    def _action(self, text: str, shortcut: str, slot) -> QAction:
        action = QAction(text, self)
        action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        return action

    # ---------------------------------------------------------------- files
    def _refresh_title(self) -> None:
        try:
            dirty = not self._undo_stack.isClean()
        except RuntimeError:  # stack C++ object gone during interpreter teardown
            return
        name = self._current_path.name if self._current_path else "Untitled"
        self.setWindowTitle(f"{'*' if dirty else ''}{name} — inkToText")

    def _confirm_discard(self) -> bool:
        if self._undo_stack.isClean():
            return True
        answer = QMessageBox.question(
            self, "Unsaved changes", "Discard unsaved changes?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _open_page(self, page: Page, path: Path) -> None:
        self._canvas.set_page(page)
        self._undo_stack.clear()
        self._current_path = path
        self._undo_stack.setClean()
        self._refresh_title()
        self._canvas.fit_page()

    def _new(self) -> None:
        if self._confirm_discard():
            self._open_page(Page(), Path("Untitled"))

    def _open(self) -> None:
        if not self._confirm_discard():
            return
        path_str, _ = QFileDialog.getOpenFileName(
            self, "Open page", "", "inkToText page (*.json);;All files (*)")
        if not path_str:
            return
        try:
            page = load_page(path_str)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Open failed", str(exc))
            return
        self._open_page(page, Path(path_str))

    def _save(self) -> None:
        if self._current_path is None or self._current_path.name == "Untitled":
            self._save_as()
            return
        self._write(self._current_path)

    def _save_as(self) -> None:
        default = str(self._current_path or (Path.home() / "page.json"))
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Save page", default, "inkToText page (*.json);;All files (*)")
        if path_str:
            self._write(Path(path_str))

    def _write(self, path: Path) -> None:
        try:
            save_page(self._canvas.page, path)
        except OSError as exc:
            QMessageBox.warning(self, "Save failed", str(exc))
            return
        self._current_path = path
        self._undo_stack.setClean()
        self._refresh_title()

    def _export_png(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export PNG", str(Path.home() / "page.png"), "PNG image (*.png)")
        if not path_str:
            return
        try:
            self._canvas.export_png(path_str)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
