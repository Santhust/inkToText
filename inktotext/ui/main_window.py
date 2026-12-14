"""Main window: holds the CanvasView, toolbar/menus, and delegates all
drawing behaviour to the canvas. Owns the QUndoStack and file dialogs.
"""
from __future__ import annotations

from dataclasses import fields
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QUndoStack
from PySide6.QtWidgets import QFileDialog, QMainWindow, QMenu, QMessageBox, QToolBar

from inktotext.io.page_io import load_page, save_page
from inktotext.model.types import Page
from inktotext.ui.canvas import CanvasView, Tool
from inktotext.ui.preferences_dialog import PreferencesDialog
from inktotext.ui.tuning import StrokeSettings

RECENT_FILES_KEY = "recentFiles"
MAX_RECENT_FILES = 5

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
        self._qsettings = QSettings("inkToText", "inkToText")
        self._settings = self._load_stroke_settings()
        self._canvas = CanvasView(self._undo_stack, self, self._settings)
        self.setCentralWidget(self._canvas)

        self._current_path: Path | None = None
        stored = self._qsettings.value(RECENT_FILES_KEY, []) or []
        if isinstance(stored, str):
            stored = [stored]
        self._recent_files: list[str] = [str(p) for p in stored][:MAX_RECENT_FILES]
        self._recent_menu: QMenu | None = None
        self._render_action: QAction | None = None
        self._filter_action: QAction | None = None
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
        self._recent_menu = file_menu.addMenu("Recent Files")
        self._rebuild_recent_menu()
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
        edit_menu.addSeparator()
        edit_menu.addAction(self._action(
            "Preferences…", "Ctrl+,", self._open_preferences))

        view_menu = self.menuBar().addMenu("&View")
        self._render_action = QAction("Render smoothing", self)
        self._render_action.setCheckable(True)
        self._render_action.setChecked(self._settings.render_smoothing)
        self._render_action.triggered.connect(self._on_render_toggled)
        view_menu.addAction(self._render_action)
        self._filter_action = QAction("Input smoothing", self)
        self._filter_action.setCheckable(True)
        self._filter_action.setChecked(self._settings.input_filter_enabled
                                       and self._settings.input_filter_kind != "off")
        self._filter_action.triggered.connect(self._on_filter_toggled)
        view_menu.addAction(self._filter_action)

    def _action(self, text: str, shortcut: str, slot) -> QAction:
        action = QAction(text, self)
        action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        return action

    # ------------------------------------------------------- stroke settings
    def _load_stroke_settings(self) -> StrokeSettings:
        settings = StrokeSettings()
        for field in fields(settings):
            raw = self._qsettings.value(f"settings/{field.name}", None)
            if raw is None:
                continue
            default = getattr(settings, field.name)
            try:
                value = bool(raw) if isinstance(default, bool) else type(default)(raw)
            except (TypeError, ValueError):
                continue
            setattr(settings, field.name, value)
        settings.validate()
        return settings

    def _save_stroke_settings(self) -> None:
        for field in fields(self._settings):
            self._qsettings.setValue(
                f"settings/{field.name}", getattr(self._settings, field.name))
        self._qsettings.sync()

    def _sync_view_toggles(self) -> None:
        if self._render_action is not None:
            self._render_action.setChecked(self._settings.render_smoothing)
        if self._filter_action is not None:
            self._filter_action.setChecked(
                self._settings.input_filter_enabled
                and self._settings.input_filter_kind != "off")

    def _on_render_toggled(self, checked: bool) -> None:
        self._canvas.set_render_smoothing(checked)
        self._save_stroke_settings()

    def _on_filter_toggled(self, checked: bool) -> None:
        self._canvas.set_input_filter_enabled(checked)
        self._save_stroke_settings()
        self._sync_view_toggles()

    def _open_preferences(self) -> None:
        dialog = PreferencesDialog(self._settings, self)
        if dialog.exec():  # nonzero == Accepted
            self._canvas.apply_settings()
            self._save_stroke_settings()
            self._sync_view_toggles()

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

    # --------------------------------------------------------- recent files
    def _rebuild_recent_menu(self) -> None:
        if self._recent_menu is None:
            return
        self._recent_menu.clear()
        if not self._recent_files:
            placeholder = QAction("No recent files", self)
            placeholder.setEnabled(False)
            self._recent_menu.addAction(placeholder)
            return
        for index, path_str in enumerate(self._recent_files):
            path = Path(path_str)
            action = QAction(f"{index + 1}. {path.name} — {path.parent}", self)
            action.setToolTip(path_str)
            action.triggered.connect(
                lambda _checked=False, p=path_str: self._open_path(p))
            self._recent_menu.addAction(action)
        self._recent_menu.addSeparator()
        clear = QAction("Clear Recent", self)
        clear.triggered.connect(self._clear_recent)
        self._recent_menu.addAction(clear)

    def _set_recent(self, files: list[str]) -> None:
        self._recent_files = files[:MAX_RECENT_FILES]
        self._qsettings.setValue(RECENT_FILES_KEY, self._recent_files)
        self._rebuild_recent_menu()

    def _add_recent(self, path: Path) -> None:
        absolute = str(Path(path).resolve())
        self._set_recent([absolute] + [p for p in self._recent_files if p != absolute])

    def _remove_recent(self, path_str: str) -> None:
        self._set_recent([p for p in self._recent_files if p != path_str])

    def _clear_recent(self) -> None:
        self._set_recent([])

    # ------------------------------------------------------------------ open
    def _open(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "Open page", "", "inkToText page (*.json);;All files (*)")
        if path_str:
            self._open_path(path_str)

    def _open_path(self, path_str: str) -> None:
        if not self._confirm_discard():
            return
        try:
            page = load_page(path_str)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Open failed", str(exc))
            self._remove_recent(path_str)
            return
        path = Path(path_str)
        self._open_page(page, path)
        self._add_recent(path)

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
        self._add_recent(path)

    def _export_png(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export PNG", str(Path.home() / "page.png"), "PNG image (*.png)")
        if not path_str:
            return
        try:
            self._canvas.export_png(path_str)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
