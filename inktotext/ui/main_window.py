"""Main window: holds the CanvasView, toolbar/menus, and delegates all
drawing behaviour to the canvas. Owns the QUndoStack and file dialogs.
"""
from __future__ import annotations

from dataclasses import fields
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QKeySequence, QPixmap, QUndoStack
from PySide6.QtCore import QThread
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog,
    QDialogButtonBox, QDockWidget, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QSlider, QSpinBox, QTableWidget, QTableWidgetItem, QTextEdit, QToolBar,
    QToolButton, QVBoxLayout, QWidget,
)

from inktotext.io.page_io import (
    CorruptDocumentError, backup_path, clear_recovery, load_document,
    load_recovery, recovery_file, save_document, save_recovery,
)
from inktotext.model.geometry import points_bounds
from inktotext.io.background_media import import_pdf_pages, pixmap_to_b64
from inktotext.model.search import SearchHit, find_in_text, search_document
from inktotext.model.types import (
    PAGE_SIZES, PAGE_TEMPLATES, Document, ImageBlock, Page, TextBlock,
    mm_to_scene, scene_to_mm,
)
from inktotext.ocr import create_provider
from inktotext.ocr.base import OCRBlock, OCRProvider, blocks_to_plain_text
from inktotext.ocr.rasterize import rasterize_strokes
from inktotext.ocr.settings import (
    OcrSettings,
    gemini_api_key,
    openai_api_key,
    resolve_debug_dir,
)
from inktotext.ui.canvas import SHAPE_TOOLS, CanvasView, Tool
from inktotext.ui.image_item import fit_size, math_pixmap
from inktotext.ui.ocr_worker import OCRWorker
from inktotext.ui.preferences_dialog import PreferencesDialog
from inktotext.ui.tuning import StrokeSettings

RECENT_FILES_KEY = "recentFiles"
MAX_RECENT_FILES = 5

# Single-letter tool keys, matched by key code in the app event filter.
_TOOL_KEYS = {
    Qt.Key.Key_P: Tool.PEN,
    Qt.Key.Key_T: Tool.TEXT,
    Qt.Key.Key_E: Tool.ERASER,
    Qt.Key.Key_L: Tool.LASSO,
    Qt.Key.Key_R: Tool.RECT_SELECT,
    Qt.Key.Key_C: Tool.ELLIPSE_SELECT,
    Qt.Key.Key_H: Tool.PAN,
}

# Fixed writing palette: inks that read well on white paper.
PEN_COLORS = [
    ("Ink Black", "#111111"),
    ("Midnight Blue", "#1b2a6b"),
    ("Royal Blue", "#1d4ed8"),
    ("Crimson", "#b91c1c"),
    ("Bordeaux", "#8a1538"),
    ("Forest Green", "#166534"),
    ("Plum", "#7e22ce"),
    ("Warm Brown", "#92400e"),
    ("Slate Gray", "#475569"),
]

# Line styles for new pen strokes (value stored on Stroke.style, label shown
# in the Pen button's dropdown; Edit > Style Selection restyles existing ink).
PEN_STYLES = [
    ("solid", "Solid"),
    ("dashed", "Dashed"),
    ("dotted", "Dotted"),
    ("dash_dot", "Dash-dot"),
]

SHORTCUTS = [
    ("P", "Pen tool"),
    ("[ / ]", "Decrease / increase pen size"),
    ("T", "Text tool (click page to type; Esc / Ctrl+Enter to finish)"),
    ("E", "Eraser tool"),
    ("L / R / C", "Select tools: Lasso (L), Rectangle select (R), Ellipse select (C) — drag a marquee to select, or click an object to select just it (Shift/Ctrl+click toggles objects in/out); drag inside the selection to move it, drag its top handle to rotate; Shift snaps rotate to 15°"),
    ("Shift+L / Shift+R / Shift+C / Shift+A / Shift+X", "Shape tools: Line (Shift+L), Rectangle (Shift+R), Ellipse (Shift+C), Arrow (Shift+A — drag tail to tip), X-Y Axes (Shift+X — drag from the origin to the far corner) — drag on the page to draw; hold Shift while dragging for a square/circle, equal-length axes, or a 45°-snapped line/arrow; Esc cancels mid-drag"),
    ("Shift+S", "Recognize freehand shape: draw roughly with the pen and lift — confident line/rectangle/ellipse/arrow/triangle snaps to the perfect shape (current pen width sizes arrow heads), anything else stays exactly as drawn"),
    ("H", "Pan tool"),
    ("Hold Space + drag", "Pan canvas temporarily"),
    ("Middle-drag", "Pan canvas"),
    ("Ctrl + wheel", "Zoom at cursor"),
    ("Shift + wheel", "Pan left / right"),
    ("Ctrl+0", "Fit page to window"),
    ("Ctrl+1", "Zoom to 100%"),
    ("Ctrl+Z", "Undo"),
    ("Ctrl+Shift+Z / Ctrl+Y", "Redo"),
    ("Del", "Delete lasso selection"),
    ("Ctrl+T", "Convert selection to text (OCR; optional auto-copy / replace-in-place in the OCR dock)"),
    ("Ctrl+F", "Find text (typed text + OCR results)"),
    ("Ctrl+N", "New document"),
    ("Ctrl+Shift+N", "New page (after current)"),
    ("PgUp / PgDn", "Previous / next page"),
    ("—", "Delete page (Page menu, no shortcut)"),
    ("Ctrl+O", "Open"),
    ("Ctrl+S", "Save"),
    ("Ctrl+Shift+S", "Save As"),
    ("Ctrl+E", "Export PNG"),
    ("Ctrl+Shift+E", "Export PDF (all pages; current-page PDF is in the File menu)"),
    ("—", "Export SVG / current page as SVG (File menu; multi-page exports one SVG per page)"),
    ("Ctrl+,", "Preferences"),
    ("Ctrl+Q", "Quit"),
]


class KeyboardShortcutsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Keyboard Shortcuts")
        self.resize(520, 480)
        table = QTableWidget(len(SHORTCUTS), 2)
        table.setHorizontalHeaderLabels(["Shortcut", "Action"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        for row, (keys, action) in enumerate(SHORTCUTS):
            table.setItem(row, 0, QTableWidgetItem(keys))
            table.setItem(row, 1, QTableWidgetItem(action))
        table.horizontalHeader().setStretchLastSection(True)
        table.resizeColumnsToContents()
        layout = QVBoxLayout(self)
        layout.addWidget(table)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("inkToText")
        self.resize(1100, 800)

        self._undo_stack = QUndoStack(self)
        self._qsettings = QSettings("inkToText", "inkToText")
        self._settings = self._load_stroke_settings()
        self._document = Document()
        self._dirty = False
        self._recovery_path = recovery_file()
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(1500)
        self._autosave_timer.timeout.connect(self._autosave_now)
        self._canvas = CanvasView(self._undo_stack, self, self._settings)
        self._canvas.set_page(self._document.current_page)
        self._canvas.set_pen_color(self._settings.pen_color)
        self.setCentralWidget(self._canvas)

        self._current_path: Path | None = None
        stored = self._qsettings.value(RECENT_FILES_KEY, []) or []
        if isinstance(stored, str):
            stored = [stored]
        self._recent_files: list[str] = [str(p) for p in stored][:MAX_RECENT_FILES]
        self._recent_menu: QMenu | None = None
        self._render_action: QAction | None = None
        self._filter_action: QAction | None = None
        self._toolbar: QToolBar | None = None
        self._page_label: QLabel | None = None
        self._pages_list: QListWidget | None = None
        self._refreshing_pages = False
        self._template_actions: dict[str, QAction] = {}
        self._find_dialog: QDialog | None = None
        self._prev_page_action: QAction | None = None
        self._next_page_action: QAction | None = None
        self._delete_page_action: QAction | None = None
        self._color_button: QToolButton | None = None
        self._color_actions: dict[str, QAction] = {}
        self._tool_actions: dict[Tool, QAction] = {}
        self._ocr_settings = self._load_ocr_settings()
        self._provider: OCRProvider = create_provider(self._ocr_settings)
        self._ocr_action: QAction | None = None
        self._ocr_thread: QThread | None = None
        self._ocr_worker: OCRWorker | None = None
        self._pending_ocr: dict | None = None
        self._ocr_blocks: list[OCRBlock] = []
        self._ocr_insert_ctx: dict | None = None
        self._ocr_blocks_layout = None
        self._ocr_empty_label: QLabel | None = None
        self._ocr_insert_button: QPushButton | None = None
        self._ocr_auto_copy_check: QCheckBox | None = None
        self._ocr_replace_check: QCheckBox | None = None
        self._ocr_status_label: QLabel | None = None
        self._undo_action: QAction | None = None
        self._redo_action: QAction | None = None
        self._delete_action: QAction | None = None
        self._select_all_action: QAction | None = None
        self._zoom_fit_action: QAction | None = None
        self._zoom_100_action: QAction | None = None
        self._text_size_spin: QSpinBox | None = None
        self._pen_size_spin: QDoubleSpinBox | None = None
        self._pen_style_actions: dict[str, QAction] = {}
        self._pen_size_slider: QSlider | None = None
        self._build_pages_sidebar()
        self._build_ocr_panel()
        self._build_toolbar()
        self._build_ocr_status()
        self._canvas.selection_changed.connect(self._on_selection_changed)
        self._canvas.text_editing_changed.connect(self._on_text_editing_changed)
        self._canvas.context_menu_requested.connect(self._show_context_menu)
        self._canvas.image_edit_requested.connect(self._edit_math_image)
        self._build_menus()
        self._update_page_ui()
        self._sync_color_ui()
        self._canvas.zoom_changed.connect(
            lambda s: self.statusBar().showMessage(f"Zoom {s:.0%}"))
        self._canvas.set_tool(Tool.PEN)
        # Single-letter tool shortcuts via QAction only fire when the
        # focused widget ignores the key; the text-size spinbox, toolbar
        # buttons and a focused text item all swallow letters, leaving
        # P/T/E/L/H dead while mouse clicks still work. An app-level
        # filter (below) handles them before delivery instead.
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._undo_stack.indexChanged.connect(self._on_stack_changed)
        QTimer.singleShot(0, self._canvas.fit_page)
        QTimer.singleShot(0, self._restore_last_document)

    # ---------------------------------------------------------------- setup
    def _build_toolbar(self) -> None:
        bar = QToolBar("Tools", self)
        self._toolbar = bar
        self.addToolBar(bar)

        # --- Non-select tools (Pen, Eraser, Text, Pan) ---
        non_select_actions: list[tuple[str, Tool, str]] = [
            ("Pen", Tool.PEN, "P"),
            ("Eraser", Tool.ERASER, "E"),
            ("Text", Tool.TEXT, "T"),
            ("Pan", Tool.PAN, "H"),
        ]
        group = QActionGroup(self)
        group.setExclusive(True)
        for label, tool, shortcut in non_select_actions:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setShortcut(shortcut)
            action.triggered.connect(lambda _checked, t=tool: self._canvas.set_tool(t))
            group.addAction(action)
            self._tool_actions[tool] = action
            if tool is Tool.PEN:
                # Split button: the main part selects the Pen (its default
                # action); the arrow opens a menu choosing the line style
                # new strokes are drawn in.
                pen_button = QToolButton(bar)
                pen_button.setText(label)
                pen_button.setToolTip(
                    "Pen tool (P); arrow chooses the line style for new strokes")
                pen_button.setDefaultAction(action)
                style_menu = QMenu(pen_button)
                style_group = QActionGroup(style_menu)
                style_group.setExclusive(True)
                for value, style_label in PEN_STYLES:
                    style_action = QAction(style_label, self)
                    style_action.setCheckable(True)
                    style_action.triggered.connect(
                        lambda _checked=False, s=value: self._set_pen_style(s))
                    style_group.addAction(style_action)
                    style_menu.addAction(style_action)
                    self._pen_style_actions[value] = style_action
                pen_button.setMenu(style_menu)
                pen_button.setPopupMode(
                    QToolButton.ToolButtonPopupMode.MenuButtonPopup)
                bar.addWidget(pen_button)
                self._sync_pen_style_ui()
            else:
                bar.addAction(action)
        self._tool_actions[Tool.PEN].setChecked(True)

        # --- Selection tools dropdown ---
        self._select_tool_button: QToolButton | None = QToolButton(self)
        self._select_tool_button.setText("Select")
        self._select_tool_button.setToolTip("Selection tool")
        self._select_tool_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        select_actions: list[tuple[str, Tool, str]] = [
            ("Lasso", Tool.LASSO, "L"),
            ("Rect select", Tool.RECT_SELECT, "R"),
            ("Ellipse select", Tool.ELLIPSE_SELECT, "C"),
        ]

        select_menu = QMenu(self._select_tool_button)
        select_group2 = QActionGroup(select_menu)
        select_group2.setExclusive(True)

        for label, tool, shortcut in select_actions:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setShortcut(shortcut)
            action.triggered.connect(lambda _checked, t=tool: self._canvas.set_tool(t))
            select_group2.addAction(action)
            select_menu.addAction(action)

        self._select_tool_button.setMenu(select_menu)
        bar.addWidget(self._select_tool_button)

        # --- Shape tools dropdown ---
        self._shape_tool_button: QToolButton | None = QToolButton(self)
        self._shape_tool_button.setText("Shapes")
        self._shape_tool_button.setToolTip("Shape tool")
        self._shape_tool_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        shape_actions: list[tuple[str, Tool, str]] = [
            ("Rectangle", Tool.RECT, "Shift+R"),
            ("Ellipse", Tool.ELLIPSE, "Shift+C"),
            ("Line", Tool.LINE, "Shift+L"),
            ("Arrow", Tool.ARROW, "Shift+A"),
            ("X-Y Axes", Tool.AXES, "Shift+X"),
            ("Recognize freehand", Tool.RECOGNIZE, "Shift+S"),
        ]

        shape_menu = QMenu(self._shape_tool_button)
        shape_group = QActionGroup(shape_menu)
        shape_group.setExclusive(True)

        for label, tool, shortcut in shape_actions:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setShortcut(shortcut)
            action.triggered.connect(lambda _checked, t=tool: self._canvas.set_tool(t))
            shape_group.addAction(action)
            shape_menu.addAction(action)
            self._tool_actions[tool] = action

        self._shape_tool_button.setMenu(shape_menu)
        bar.addWidget(self._shape_tool_button)

        # ---- separator + OCR action ----
        bar.addSeparator()
        self._ocr_action = QAction("Convert to text", self)
        self._ocr_action.setShortcut(QKeySequence("Ctrl+T"))
        self._ocr_action.setToolTip("Convert selection to text (Ctrl+T)")
        self._ocr_action.setEnabled(False)
        self._ocr_action.triggered.connect(self._convert_selection)
        bar.addAction(self._ocr_action)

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
        file_menu.addAction(self._action("Export PDF…", "Ctrl+Shift+E", self._export_pdf_all))
        file_menu.addAction(self._action("Export Current Page as PDF…", "", self._export_pdf_current))
        file_menu.addAction(self._action("Export SVG…", "", self._export_svg_all))
        file_menu.addAction(self._action("Export Current Page as SVG…", "", self._export_svg_current))
        file_menu.addAction(self._action(
            "Import PDF as Pages…", "", self._import_pdf))
        file_menu.addSeparator()
        file_menu.addAction(self._action("Quit", "Ctrl+Q", self.close))

        edit_menu = self.menuBar().addMenu("&Edit")
        # createUndoAction/createRedoAction come with NO shortcuts bound in
        # this PySide6 version — bind the standard ones explicitly or
        # Ctrl+Z/Ctrl+Y silently do nothing.
        undo_action = self._undo_stack.createUndoAction(self)
        undo_action.setShortcut(QKeySequence(QKeySequence.StandardKey.Undo))
        edit_menu.addAction(undo_action)
        self._undo_action = undo_action
        redo_action = self._undo_stack.createRedoAction(self)
        redo_action.setShortcuts([
            QKeySequence(QKeySequence.StandardKey.Redo),
            QKeySequence("Ctrl+Shift+Z"),
        ])
        edit_menu.addAction(redo_action)
        self._redo_action = redo_action
        edit_menu.addSeparator()
        self._cut_action = self._action(
            "Cut", "Ctrl+X", self._canvas.cut_selection)
        edit_menu.addAction(self._cut_action)
        self._copy_action = self._action(
            "Copy", "Ctrl+C", self._canvas.copy_selection)
        edit_menu.addAction(self._copy_action)
        self._paste_action = self._action(
            "Paste", "Ctrl+V", self._canvas.paste_selection)
        edit_menu.addAction(self._action(
            "Paste Image from Clipboard", "", self._paste_image))
        edit_menu.addAction(self._action("Find Text…", "Ctrl+F", self._open_find))
        edit_menu.addAction(self._paste_action)
        self._select_all_action = self._action(
            "Select All", "Ctrl+A", self._canvas.select_all)
        edit_menu.addAction(self._select_all_action)
        edit_menu.addSeparator()
        self._delete_action = self._action(
            "Delete selection", "Del", self._canvas.delete_selection)
        edit_menu.addAction(self._delete_action)
        edit_menu.addSeparator()
        self._recolor_action = self._action(
            "Recolor Selection…", "", self._recolor_selection)
        edit_menu.addAction(self._recolor_action)
        self._resize_action = self._action(
            "Resize Selection…", "", self._resize_selection)
        edit_menu.addAction(self._resize_action)
        self._opacity_action = self._action(
            "Opacity Selection…", "", self._opacity_selection)
        edit_menu.addAction(self._opacity_action)
        self._style_action = self._action(
            "Style Selection…", "", self._style_selection)
        edit_menu.addAction(self._style_action)
        self._resize_image_action = self._action(
            "Resize Image…", "", self._resize_image)
        edit_menu.addAction(self._resize_image_action)
        self._rotate_image_action = self._action(
            "Rotate Image…", "", self._rotate_image)
        edit_menu.addAction(self._rotate_image_action)
        # Alignment submenu
        align_menu = edit_menu.addMenu("Align")
        for label, mode in (
            ("Align Left", "left"), ("Align Center", "center"),
            ("Align Right", "right"), ("Align Top", "top"),
            ("Align Middle", "middle"), ("Align Bottom", "bottom"),
        ):
            align_menu.addAction(self._action(
                label, "", lambda _checked=False, m=mode: self._align(m)))
        edit_menu.addSeparator()
        self._duplicate_action = self._action(
            "Duplicate Selection", "Ctrl+D", self._duplicate_selection)
        edit_menu.addAction(self._duplicate_action)
        if self._ocr_action is not None:
            edit_menu.addAction(self._ocr_action)
        edit_menu.addSeparator()
        self._zoom_fit_action = self._action(
            "Zoom to fit", "Ctrl+0", self._canvas.fit_page)
        edit_menu.addAction(self._zoom_fit_action)
        self._zoom_100_action = self._action(
            "Zoom to 100%", "Ctrl+1", self._canvas.zoom_to_100_percent)
        edit_menu.addAction(self._zoom_100_action)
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

        page_menu = self.menuBar().addMenu("&Page")
        page_menu.addAction(self._action("New Page", "Ctrl+Shift+N", self._new_page))
        self._delete_page_action = self._action(
            "Delete Page", "", self._delete_current_page)
        page_menu.addAction(self._delete_page_action)
        page_menu.addSeparator()
        self._prev_page_action = self._action(
            "Previous Page", "PgUp", lambda: self._switch_page(self._document.current_index - 1))
        self._next_page_action = self._action(
            "Next Page", "PgDown", lambda: self._switch_page(self._document.current_index + 1))
        page_menu.addAction(self._prev_page_action)
        page_menu.addAction(self._next_page_action)
        page_menu.addSeparator()
        template_menu = page_menu.addMenu("Template")
        template_group = QActionGroup(self)
        template_group.setExclusive(True)
        for name in PAGE_TEMPLATES:
            action = QAction(name.capitalize(), self)
            action.setCheckable(True)
            action.triggered.connect(
                lambda _checked=False, t=name: self._set_page_template(t))
            template_group.addAction(action)
            template_menu.addAction(action)
            self._template_actions[name] = action
        page_menu.addAction(self._action("Page Size…", "", self._set_page_size))
        page_menu.addAction(self._action(
            "Set Background Image…", "", self._set_background_image))
        page_menu.addAction(self._action(
            "Clear Background Image", "", self._clear_background_image))

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(self._action(
            "Keyboard Shortcuts", "", lambda: KeyboardShortcutsDialog(self).exec()))

        self._build_color_controls()
        self._build_page_controls()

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
        dialog = PreferencesDialog(self._settings, self._ocr_settings, self)
        if dialog.exec():  # nonzero == Accepted
            self._canvas.apply_settings()
            self._canvas.set_text_font_size(
                self._settings.text_font_size, apply_to_selection=False)
            if self._text_size_spin is not None:
                self._text_size_spin.blockSignals(True)
                self._text_size_spin.setValue(int(round(self._settings.text_font_size)))
                self._text_size_spin.blockSignals(False)
            self._canvas.set_pen_color(self._settings.pen_color)
            self._canvas.set_pen_style(self._settings.pen_style)
            self._sync_pen_style_ui()
            self._sync_pen_size_ui()
            self._save_stroke_settings()
            self._save_ocr_settings()
            self._provider = create_provider(self._ocr_settings)
            self._update_ocr_status()
            self._sync_view_toggles()
            self._sync_color_ui()
            self._sync_ocr_option_ui()

    # ------------------------------------------------------------------- OCR
    def _load_ocr_settings(self) -> OcrSettings:
        settings = OcrSettings()
        for f in fields(settings):
            raw = self._qsettings.value(f"ocr/{f.name}", None)
            if raw is None:
                continue
            default = getattr(settings, f.name)
            try:
                value = bool(raw) if isinstance(default, bool) else type(default)(raw)
            except (TypeError, ValueError):
                continue
            setattr(settings, f.name, value)
        settings.validate()
        return settings

    def _save_ocr_settings(self) -> None:
        for f in fields(self._ocr_settings):
            self._qsettings.setValue(f"ocr/{f.name}", getattr(self._ocr_settings, f.name))
        self._qsettings.sync()

    def _on_ocr_options_toggled(self, _checked: bool = False) -> None:
        if self._ocr_auto_copy_check is not None:
            self._ocr_settings.auto_copy_to_clipboard = (
                self._ocr_auto_copy_check.isChecked())
        if self._ocr_replace_check is not None:
            self._ocr_settings.replace_selection_with_text = (
                self._ocr_replace_check.isChecked())
        self._ocr_settings.validate()
        self._save_ocr_settings()

    def _sync_ocr_option_ui(self) -> None:
        for check, value in (
                (self._ocr_auto_copy_check,
                 self._ocr_settings.auto_copy_to_clipboard),
                (self._ocr_replace_check,
                 self._ocr_settings.replace_selection_with_text)):
            if check is not None:
                check.blockSignals(True)
                check.setChecked(value)
                check.blockSignals(False)

    def _set_ocr_options_enabled(self, enabled: bool) -> None:
        for check in (self._ocr_auto_copy_check, self._ocr_replace_check):
            if check is not None:
                check.setEnabled(enabled)

    def _build_pages_sidebar(self) -> None:
        """Left dock with a thumbnail per page; click to switch pages."""
        dock = QDockWidget("Pages", self)
        dock.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea
                             | Qt.DockWidgetArea.RightDockWidgetArea)
        self._pages_list = QListWidget(dock)
        self._pages_list.setViewMode(QListWidget.ViewMode.IconMode)
        self._pages_list.setIconSize(QPixmap(112, 158).size())
        self._pages_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._pages_list.setMovement(QListWidget.Movement.Static)
        self._pages_list.currentRowChanged.connect(self._on_thumbnail_selected)
        dock.setWidget(self._pages_list)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)

    def _on_thumbnail_selected(self, row: int) -> None:
        if self._refreshing_pages or row < 0:
            return
        if row != self._document.current_index:
            self._switch_page(row)

    def _refresh_thumbnails(self) -> None:
        if self._pages_list is None:
            return
        self._refreshing_pages = True
        try:
            self._pages_list.clear()
            for index, page in enumerate(self._document.pages):
                item = QListWidgetItem(f"Page {index + 1}")
                item.setIcon(QIcon(self._canvas.render_thumbnail(page, width=224)))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._pages_list.addItem(item)
            self._pages_list.setCurrentRow(self._document.current_index)
        finally:
            self._refreshing_pages = False

    def _build_ocr_panel(self) -> None:
        dock = QDockWidget("Recognized text", self)
        dock.setObjectName("ocrDock")
        dock.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea
                             | Qt.DockWidgetArea.RightDockWidgetArea)
        body = QWidget(dock)
        layout = QVBoxLayout(body)
        self._ocr_error_label = QLabel("", body)
        self._ocr_error_label.setWordWrap(True)
        self._ocr_error_label.setStyleSheet("color: #b91c1c;")
        self._ocr_error_label.hide()
        layout.addWidget(self._ocr_error_label)
        scroll = QScrollArea(body)
        scroll.setObjectName("ocr_blocks_scroll")
        scroll.setWidgetResizable(True)
        container = QWidget(scroll)
        blocks_layout = QVBoxLayout(container)
        self._ocr_empty_label = QLabel("Recognized text will appear here…", container)
        blocks_layout.addWidget(self._ocr_empty_label)
        blocks_layout.addStretch(1)
        scroll.setWidget(container)
        layout.addWidget(scroll)
        self._ocr_blocks_layout = blocks_layout
        self._ocr_block_widgets: list[QWidget] = []
        self._ocr_copy_button = QPushButton("Copy", body)
        self._ocr_copy_button.setEnabled(False)
        self._ocr_copy_button.clicked.connect(self._copy_ocr_text)
        layout.addWidget(self._ocr_copy_button)
        self._ocr_insert_button = QPushButton("Insert on page", body)
        self._ocr_insert_button.setObjectName("ocr_insert_button")
        self._ocr_insert_button.setEnabled(False)
        self._ocr_insert_button.setToolTip(
            "Place the recognized blocks on the page below the selection")
        self._ocr_insert_button.clicked.connect(self._insert_ocr_on_page)
        layout.addWidget(self._ocr_insert_button)
        self._ocr_auto_copy_check = QCheckBox(
            "Copy recognized text to clipboard automatically", body)
        self._ocr_auto_copy_check.setObjectName("ocr_auto_copy_check")
        self._ocr_auto_copy_check.setChecked(
            self._ocr_settings.auto_copy_to_clipboard)
        self._ocr_auto_copy_check.setToolTip(
            "Put the recognized text on the clipboard as soon as OCR finishes")
        self._ocr_auto_copy_check.toggled.connect(self._on_ocr_options_toggled)
        layout.addWidget(self._ocr_auto_copy_check)
        self._ocr_replace_check = QCheckBox(
            "Replace selected handwriting with recognized text (undoable)", body)
        self._ocr_replace_check.setObjectName("ocr_replace_check")
        self._ocr_replace_check.setChecked(
            self._ocr_settings.replace_selection_with_text)
        self._ocr_replace_check.setToolTip(
            "Remove the selected strokes and put the recognized text on the "
            "page in their place; Ctrl+Z brings the handwriting back")
        self._ocr_replace_check.toggled.connect(self._on_ocr_options_toggled)
        layout.addWidget(self._ocr_replace_check)
        dock.setWidget(body)
        dock.hide()
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
        self._ocr_dock = dock

    # ------------------------------------------------------- OCR blocks UI
    def _clear_ocr_block_widgets(self) -> None:
        layout = self._ocr_blocks_layout
        if layout is None:
            return
        for widget in getattr(self, "_ocr_block_widgets", []):
            layout.removeWidget(widget)
            widget.deleteLater()
        self._ocr_block_widgets = []

    def _add_ocr_block_widget(self, widget: QWidget) -> None:
        layout = self._ocr_blocks_layout
        assert layout is not None
        layout.insertWidget(layout.count() - 1, widget)  # before stretch
        self._ocr_block_widgets.append(widget)

    def _refresh_math_preview(self, block: OCRBlock, label: QLabel) -> None:
        pixmap = math_pixmap(block.latex, display=block.display, color="#111111")
        if pixmap is None:
            label.setPixmap(QPixmap())
            raw = block.latex.strip()
            label.setText((f"$${raw}$$" if block.display else f"${raw}$") if raw else "(empty math)")
            return
        label.setText("")
        target = label.width() if label.width() > 40 else 360
        if pixmap.width() > target:
            pixmap = pixmap.scaledToWidth(target, Qt.TransformationMode.SmoothTransformation)
        label.setPixmap(pixmap)

    def _show_ocr_blocks(self, blocks: list[OCRBlock]) -> None:
        self._ocr_blocks = list(blocks)
        self._clear_ocr_block_widgets()
        if self._ocr_empty_label is not None:
            self._ocr_empty_label.setText(
                "" if blocks else "Recognized text will appear here…")
            self._ocr_empty_label.setVisible(not blocks)
        for block in self._ocr_blocks:
            if block.type == "table":
                self._add_ocr_block_widget(self._make_table_block_widget(block))
            elif block.type == "math":
                self._add_ocr_block_widget(self._make_math_block_widget(block))
            else:
                edit = QPlainTextEdit(block.content)
                edit.setObjectName("ocr_text_block")
                edit.textChanged.connect(
                    lambda b=block, e=edit: setattr(b, "content", e.toPlainText()))
                self._add_ocr_block_widget(edit)
        has_content = bool(blocks_to_plain_text(self._ocr_blocks).strip())
        if self._ocr_copy_button is not None:
            self._ocr_copy_button.setEnabled(has_content)
        if self._ocr_insert_button is not None:
            self._ocr_insert_button.setEnabled(bool(self._ocr_blocks))

    def _make_table_block_widget(self, block: OCRBlock) -> QTableWidget:
        rows = block.rows or [[""]]
        cols = max(1, max(len(r) for r in rows))
        table = QTableWidget(len(rows), cols)
        table.setObjectName("ocr_table_block")
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        for r, row in enumerate(rows):
            for c in range(cols):
                table.setItem(r, c, QTableWidgetItem(row[c] if c < len(row) else ""))

        def _changed(r: int, c: int) -> None:
            while len(block.rows) <= r:
                block.rows.append([])
            while len(block.rows[r]) <= c:
                block.rows[r].append("")
            item = table.item(r, c)
            block.rows[r][c] = item.text() if item else ""

        table.cellChanged.connect(_changed)
        return table

    def _make_math_block_widget(self, block: OCRBlock) -> QWidget:
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        preview = QLabel(box)
        preview.setObjectName("ocr_math_preview")
        layout.addWidget(preview)
        edit = QLineEdit(block.latex)
        edit.setObjectName("ocr_math_latex_edit")
        edit.setPlaceholderText("LaTeX…")
        layout.addWidget(edit)
        row = QHBoxLayout()
        display_check = QCheckBox("Display", box)
        display_check.setChecked(block.display)
        row.addWidget(display_check)
        copy_button = QPushButton("Copy LaTeX", box)
        copy_button.setObjectName("ocr_math_copy_button")
        row.addWidget(copy_button)
        row.addStretch(1)
        layout.addLayout(row)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(300)
        timer.timeout.connect(lambda: self._refresh_math_preview(block, preview))

        def _edited() -> None:
            block.latex = edit.text().strip().strip("$").strip()
            timer.start()

        def _toggled_display(checked: bool) -> None:
            block.display = checked
            self._refresh_math_preview(block, preview)

        def _copy_latex() -> None:
            QApplication.clipboard().setText(edit.text())
            self.statusBar().showMessage("Copied LaTeX", 3000)

        edit.textChanged.connect(_edited)
        display_check.toggled.connect(_toggled_display)
        copy_button.clicked.connect(_copy_latex)
        self._refresh_math_preview(block, preview)
        return box

    def _build_ocr_status(self) -> None:
        self._ocr_status_label = QLabel(self.statusBar())
        self.statusBar().addPermanentWidget(self._ocr_status_label)
        self._update_ocr_status()

    def _update_ocr_status(self) -> None:
        if self._ocr_status_label is None:
            return
        p = self._provider
        model = p.model_name or "not configured"
        key_missing = ((self._ocr_settings.provider == "openai-compatible"
                        and not openai_api_key())
                       or (self._ocr_settings.provider != "openai-compatible"
                           and not gemini_api_key()))
        suffix = " · no API key" if key_missing else ""
        self._ocr_status_label.setText(f"OCR: {p.name} · {model}{suffix}")
        self._ocr_status_label.setToolTip(
            f"OCR provider: {p.name}, model: {model}{suffix}")

    def _on_text_size_changed(self, value: int) -> None:
        self._settings.text_font_size = float(value)
        self._canvas.set_text_font_size(float(value))
        self._save_stroke_settings()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt name)
        """Handle P/T/E/L/H tool keys and [ ] pen-size keys before the
        focused widget sees them.

        Single-letter QAction shortcuts are suppressed whenever the
        focused widget accepts the key (spinbox, toolbar button, a
        graphics text item), which made the tool keys appear dead.
        Letters still go to real text fields (OCR results, line edits)
        and to the text box being edited; keys in other windows
        (Preferences, dialogs) are left alone.
        """
        if event.type() != QEvent.Type.KeyPress or event.isAutoRepeat():
            return False
        # Shift+R/C/L/A/X/S draw shapes; plain R/C/L select (see _TOOL_KEYS).
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            tool = {Qt.Key.Key_R: Tool.RECT,
                    Qt.Key.Key_C: Tool.ELLIPSE,
                    Qt.Key.Key_L: Tool.LINE,
                    Qt.Key.Key_A: Tool.ARROW,
                    Qt.Key.Key_X: Tool.AXES,
                    Qt.Key.Key_S: Tool.RECOGNIZE}.get(event.key())
        else:
            tool = _TOOL_KEYS.get(event.key())
        bracket = event.key() in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight)
        if tool is None and not bracket:
            return False
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                | Qt.KeyboardModifier.AltModifier
                                | Qt.KeyboardModifier.MetaModifier):
            return False  # Ctrl+T etc. belong to their own actions
        if self._canvas.is_text_editing:
            return False
        focus = QApplication.focusWidget()
        if focus is not None and focus.window() is not self:
            return False  # modal dialog / other window: leave its keys alone
        if self._in_text_field():
            return False
        if bracket:
            if self._canvas.tool not in (Tool.PEN, Tool.RECOGNIZE) \
                    and self._canvas.tool not in SHAPE_TOOLS:
                return False
            factor = 1.15 if event.key() == Qt.Key.Key_BracketRight else 1.0 / 1.15
            size = round(min(20.0, max(0.5, self._canvas.pen_size * factor)), 2)
            self._on_pen_size_changed(size)
            self.statusBar().showMessage(f"Pen size {size:.1f}", 2000)
            event.accept()
            return True
        self._canvas.set_tool(tool)
        action = self._tool_actions.get(tool)
        if action is not None:
            action.setChecked(True)
        event.accept()
        return True

    def _in_text_field(self) -> bool:
        widget = QApplication.focusWidget()
        while widget is not None:
            if isinstance(widget, QAbstractSpinBox):
                return False  # letters are meaningless in a spinbox
            if isinstance(widget, (QLineEdit, QPlainTextEdit, QTextEdit)):
                return True
            widget = widget.parentWidget()
        return False

    def _on_text_editing_changed(self, editing: bool) -> None:
        # While typing, single-letter tool shortcuts and doc undo/redo must
        # not steal keystrokes from the text box.
        for action in self._tool_actions.values():
            action.setEnabled(not editing)
        for action in (self._undo_action, self._redo_action, self._delete_action):
            if action is not None:
                action.setEnabled(not editing)
        if not editing and self._text_size_spin is not None:
            size = int(round(self._canvas.text_font_size))
            if self._text_size_spin.value() != size:
                self._text_size_spin.blockSignals(True)
                self._text_size_spin.setValue(size)
                self._text_size_spin.blockSignals(False)

    def _on_selection_changed(self, count: int) -> None:
        has_selection = count > 0
        has_ink = bool(self._canvas.selected_strokes())
        has_image = bool(self._canvas.selected_images())
        for action in (self._cut_action, self._copy_action, self._delete_action,
                       self._recolor_action, self._resize_action,
                       self._opacity_action, self._style_action,
                       self._resize_image_action, self._rotate_image_action,
                       self._duplicate_action):
            if action is not None:
                action.setEnabled(has_selection)
        if self._recolor_action is not None:
            self._recolor_action.setEnabled(has_selection and has_ink)
        if self._resize_action is not None:
            self._resize_action.setEnabled(has_selection and has_ink)
        if self._opacity_action is not None:
            self._opacity_action.setEnabled(has_selection and has_ink)
        if self._style_action is not None:
            self._style_action.setEnabled(has_selection and has_ink)
        if self._resize_image_action is not None:
            self._resize_image_action.setEnabled(has_selection and has_image)
        if self._rotate_image_action is not None:
            self._rotate_image_action.setEnabled(has_selection and has_image)
        # Paste is enabled when the clipboard holds text (the paste method
        # validates the JSON payload itself).
        if self._paste_action is not None:
            clipboard = QApplication.clipboard()
            mime = clipboard.mimeData() if clipboard else None
            self._paste_action.setEnabled(
                has_selection is not None and mime is not None
                and mime.hasText())
        if self._ocr_action is not None:
            self._ocr_action.setEnabled(has_ink and self._ocr_thread is None)

    def _show_context_menu(self, global_pos: QPoint, on_object: bool) -> None:
        """Right-click menu reusing the Edit-menu actions (their enabled
        state is maintained by _on_selection_changed)."""
        menu = QMenu(self)
        if on_object:
            for action in (self._cut_action, self._copy_action,
                           self._delete_action, self._duplicate_action):
                if action is not None:
                    menu.addAction(action)
            has_ink = bool(self._canvas.selected_strokes())
            has_image = bool(self._canvas.selected_images())
            ink_actions = ((self._ocr_action, self._recolor_action,
                            self._resize_action, self._opacity_action,
                            self._style_action) if has_ink else ())
            image_actions = ((self._resize_image_action,
                              self._rotate_image_action)
                             if has_image else ())
            if ink_actions or image_actions:
                menu.addSeparator()
                for action in (*ink_actions, *image_actions):
                    if action is not None:
                        menu.addAction(action)
            # Alignment submenu when more than one object is selected.
            if len(self._canvas._selected) > 1:
                align_menu = menu.addMenu("Align")
                for label, mode in (
                    ("Align Left", "left"), ("Align Center", "center"),
                    ("Align Right", "right"), ("Align Top", "top"),
                    ("Align Middle", "middle"), ("Align Bottom", "bottom"),
                ):
                    align_menu.addAction(self._action(
                        label, "", lambda _checked=False, m=mode: self._align(m)))
        else:
            for action in (self._paste_action, self._select_all_action):
                if action is not None:
                    menu.addAction(action)
            menu.addAction(self._action(
                "Paste Image from Clipboard", "", self._paste_image))
            menu.addSeparator()
            for action in (self._zoom_fit_action, self._zoom_100_action):
                if action is not None:
                    menu.addAction(action)
        menu.exec(global_pos)

    def _convert_selection(self) -> None:
        if self._ocr_thread is not None:
            return
        strokes = self._canvas.selected_strokes()
        if not strokes:
            return
        try:
            png = rasterize_strokes(strokes)
        except ValueError as exc:
            self._show_ocr_error(str(exc))
            return
        saved = self._save_debug_png(png)
        # Snapshot for finish-time auto-copy / replace. The request is
        # async, so capture the toggles, page, stroke points, bbox and
        # colour now; on completion a page switch or any edit to those
        # strokes aborts the replacement (the text still lands in the dock).
        all_points = [p for s in strokes for p in s.points]
        self._pending_ocr = {
            "page": self._canvas.page,
            "points": {s.id: list(s.points) for s in strokes},
            "bounds": points_bounds(all_points),
            "color": strokes[0].color,
            "font_size": self._canvas.text_font_size,
            "auto_copy": self._ocr_settings.auto_copy_to_clipboard,
            "replace": self._ocr_settings.replace_selection_with_text,
        }
        self._ocr_insert_ctx = dict(self._pending_ocr)
        self._set_ocr_options_enabled(False)
        self._ocr_dock.show()
        self._ocr_dock.raise_()
        self._show_ocr_blocks([])
        if self._ocr_empty_label is not None:
            self._ocr_empty_label.setText("Recognizing…")
            self._ocr_empty_label.setVisible(True)
        self._ocr_copy_button.setEnabled(False)
        if self._ocr_insert_button is not None:
            self._ocr_insert_button.setEnabled(False)
        self._ocr_error_label.hide()
        if self._ocr_action is not None:
            self._ocr_action.setEnabled(False)
        self.statusBar().showMessage(
            f"Recognizing via {self._provider.name}…"
            + (f" (debug PNG: {saved})" if saved else ""), 0)
        thread = QThread(self)
        worker = OCRWorker(self._provider, png)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_ocr_finished)
        worker.failed.connect(self._on_ocr_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._ocr_thread, self._ocr_worker = thread, worker
        thread.start()

    def _save_debug_png(self, png: bytes) -> Path | None:
        directory = resolve_debug_dir(self._ocr_settings)
        if directory is None:
            return None
        try:
            directory.mkdir(parents=True, exist_ok=True)
            from datetime import datetime
            path = directory / f"ocr-input-{datetime.now():%Y%m%d-%H%M%S-%f}.png"
            path.write_bytes(png)
            return path
        except OSError as exc:
            self.statusBar().showMessage(f"Could not save debug PNG: {exc}", 5000)
            return None

    def _finish_ocr_thread(self) -> None:
        self._ocr_thread = None
        self._ocr_worker = None
        self._set_ocr_options_enabled(True)
        self._on_selection_changed(len(self._canvas.selected_strokes()))

    def _recolor_selection(self, _checked: bool = False) -> None:
        """Prompt for a color and recolor all selected strokes."""
        if not self._canvas.selected_strokes():
            return
        chosen = QColorDialog.getColor(
            QColor(self._canvas.pen_color), self, "Recolor selection")
        if chosen.isValid():
            self._canvas.recolor_selection(chosen.name())

    def _resize_selection(self, _checked: bool = False) -> None:
        """Prompt for a width and resize all selected strokes."""
        if not self._canvas.selected_strokes():
            return
        current = self._canvas.pen_size
        width, ok = QInputDialog.getDouble(
            self, "Resize selection",
            "Base width (scene units):",
            current, 0.1, 100.0, 1,
        )
        if ok:
            self._canvas.resize_selection(width)

    def _opacity_selection(self, _checked: bool = False) -> None:
        """Prompt for an opacity and apply to all selected strokes."""
        if not self._canvas.selected_strokes():
            return
        value, ok = QInputDialog.getDouble(
            self, "Opacity selection",
            "Opacity (0.0–1.0):",
            1.0, 0.0, 1.0, 2,
        )
        if ok:
            self._canvas.opacity_selection(value)

    def _style_selection(self, _checked: bool = False) -> None:
        """Prompt for a line style and apply to all selected strokes."""
        if not self._canvas.selected_strokes():
            return
        styles = ["solid", "dashed", "dotted", "dash_dot"]
        style, ok = QInputDialog.getItem(
            self, "Style selection", "Line style:", styles, 0, False)
        if ok and style:
            self._canvas.style_selection(style)

    def _resize_image(self, _checked: bool = False) -> None:
        if not self._canvas.selected_images():
            return
        current_w = self._canvas.selected_images()[0].width
        current_h = self._canvas.selected_images()[0].height
        width, ok = QInputDialog.getDouble(
            self, "Resize image", "Width (scene units):",
            current_w, 1.0, 10000.0, 1,
        )
        if not ok:
            return
        height, ok = QInputDialog.getDouble(
            self, "Resize image", "Height (scene units):",
            current_h, 1.0, 10000.0, 1,
        )
        if ok:
            self._canvas.resize_selected_images(width, height)

    def _rotate_image(self, _checked: bool = False) -> None:
        if not self._canvas.selected_images():
            return
        current = self._canvas.selected_images()[0].rotation
        angle, ok = QInputDialog.getDouble(
            self, "Rotate image", "Rotation (degrees):",
            current, 0.0, 360.0, 1,
        )
        if ok:
            self._canvas.rotate_selected_images(angle)

    def _align(self, mode: str, _checked: bool = False) -> None:
        self._canvas.align_selection(mode)

    def _duplicate_selection(self, _checked: bool = False) -> None:
        self._canvas.duplicate_selection()

    def _build_page_blocks(self, blocks: list[OCRBlock], x: float, y: float,
                           color: str, font_size: float,
                           page_width: float) -> tuple[list[TextBlock], list[ImageBlock]]:
        """Convert OCR blocks to page items stacked downward from (x, y).

        Text and tables become TextBlocks; math becomes an ImageBlock
        carrying its LaTeX in metadata (falling back to a raw-LaTeX
        TextBlock when the expression cannot be rendered).
        """
        texts: list[TextBlock] = []
        images: list[ImageBlock] = []
        cursor_y = y
        gap = max(8.0, font_size * 0.5)
        max_width = max(50.0, page_width - x)
        for block in blocks:
            if block.type == "math":
                pixmap = math_pixmap(block.latex, display=block.display, color=color)
                if pixmap is not None:
                    target_h = font_size * (1.6 if block.display else 1.3)
                    width, height = fit_size(pixmap, target_h, max_width)
                    images.append(ImageBlock(
                        x=x, y=cursor_y, width=width, height=height,
                        metadata={"latex": block.latex, "display": block.display,
                                  "color": color}))
                    cursor_y += height + gap
                elif block.latex.strip():
                    raw = f"${block.latex.strip().strip('$')}$"
                    texts.append(TextBlock(x=x, y=cursor_y, text=raw, color=color,
                                           font_size=font_size))
                    cursor_y += font_size * 1.25 + gap
            elif block.type == "table":
                text = "\n".join("\t".join(row) for row in block.rows)
                if text.strip():
                    texts.append(TextBlock(x=x, y=cursor_y, text=text, color=color,
                                           font_size=font_size))
                    cursor_y += font_size * 1.25 * max(1, text.count("\n") + 1) + gap
            elif block.content.strip():
                texts.append(TextBlock(x=x, y=cursor_y, text=block.content,
                                       color=color, font_size=font_size))
                lines = max(1, block.content.count("\n") + 1)
                cursor_y += font_size * 1.25 * lines + gap
        return texts, images

    def _insert_ocr_on_page(self) -> None:
        ctx = self._ocr_insert_ctx
        if ctx is None or not self._ocr_blocks:
            return
        page = ctx["page"]
        bounds = ctx["bounds"]
        if page is not self._canvas.page or page is not self._document.current_page or bounds is None:
            self.statusBar().showMessage(
                "Not inserted on page (page switched since recognition)", 5000)
            return
        gap = max(8.0, ctx["font_size"] * 0.5)
        start_y = bounds[3] + gap  # below the original handwriting
        texts, images = self._build_page_blocks(
            self._ocr_blocks, bounds[0], start_y, ctx["color"],
            ctx["font_size"], page.width)
        if not texts and not images:
            return
        if self._canvas.place_ocr_blocks(texts, images, label="Insert recognized text"):
            self._mark_dirty()
            if self._ocr_insert_button is not None:
                self._ocr_insert_button.setEnabled(False)
            self._ocr_insert_ctx = None
            self.statusBar().showMessage(
                "Inserted recognized content on page (Ctrl+Z to undo)", 5000)
        else:
            self.statusBar().showMessage("Not inserted on page", 5000)

    def _edit_math_image(self, image_id: str) -> None:
        """Double-click on a placed math image: re-edit its LaTeX."""
        block = self._canvas.page.get_image(image_id)
        if block is None:
            return
        before = block.copy()
        latex0 = str(before.metadata.get("latex", ""))
        display0 = bool(before.metadata.get("display", False))
        color = str(before.metadata.get("color", "#111111"))
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit LaTeX")
        layout = QVBoxLayout(dialog)
        preview = QLabel(dialog)
        layout.addWidget(preview)
        edit = QLineEdit(latex0)
        edit.setObjectName("math_image_latex_edit")
        layout.addWidget(edit)
        display_check = QCheckBox("Display math", dialog)
        display_check.setChecked(display0)
        layout.addWidget(display_check)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog)
        layout.addWidget(buttons)
        holder = {"block": OCRBlock(type="math", latex=latex0, display=display0)}
        timer = QTimer(dialog)
        timer.setSingleShot(True)
        timer.setInterval(300)
        timer.timeout.connect(lambda: self._refresh_math_preview(holder["block"], preview))

        def _edited() -> None:
            holder["block"].latex = edit.text().strip().strip("$").strip()
            timer.start()

        edit.textChanged.connect(_edited)
        display_check.toggled.connect(
            lambda checked: (setattr(holder["block"], "display", checked),
                             self._refresh_math_preview(holder["block"], preview)))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        self._refresh_math_preview(holder["block"], preview)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        after = before.copy()
        after.metadata = dict(before.metadata)
        after.metadata["latex"] = holder["block"].latex
        after.metadata["display"] = holder["block"].display
        pixmap = math_pixmap(holder["block"].latex,
                             display=holder["block"].display, color=color)
        if pixmap is not None and before.width > 0 and pixmap.width() > 0:
            after.height = pixmap.height() * (before.width / pixmap.width())
        self._canvas.update_image_block(before, after)
        self._mark_dirty()

    def _apply_pending_ocr(self, blocks: list[OCRBlock]) -> list[str]:
        """Finish-time side effects: auto-copy, then replace-in-place.
        Returns status fragments. Empty results never trigger either."""
        notes: list[str] = []
        pending, self._pending_ocr = self._pending_ocr, None
        plain = blocks_to_plain_text(blocks)
        if pending is None or not plain.strip():
            return notes
        if pending["auto_copy"]:
            QApplication.clipboard().setText(plain)
            notes.append("copied to clipboard")
        if pending["replace"]:
            placed = False
            bounds = pending["bounds"]
            page = pending["page"]
            if (bounds is not None and page is self._canvas.page
                    and page is self._document.current_page):
                ids = list(pending["points"])
                unchanged = all(
                    (s := page.get_stroke(sid)) is not None
                    and s.points == pending["points"][sid]
                    for sid in ids)
                if unchanged:
                    texts, images = self._build_page_blocks(
                        blocks, bounds[0], bounds[1], pending["color"],
                        pending["font_size"], page.width)
                    placed = self._canvas.place_ocr_blocks(
                        texts, images, remove_stroke_ids=ids,
                        label="Replace handwriting with text")
                    if placed:
                        self._mark_dirty()
                        self._ocr_insert_ctx = None
                        if self._ocr_insert_button is not None:
                            self._ocr_insert_button.setEnabled(False)
            notes.append("handwriting replaced with recognized content (Ctrl+Z to undo)"
                         if placed else
                         "not placed on page (selection changed or page switched)")
        return notes

    def _on_ocr_finished(self, blocks: list[OCRBlock]) -> None:
        self._finish_ocr_thread()
        blocks = list(blocks or [])
        self._show_ocr_blocks(blocks)
        notes = self._apply_pending_ocr(blocks)
        counts = {t: sum(1 for b in blocks if b.type == t)
                  for t in ("text", "math", "table")}
        detail = ", ".join(f"{n} {t}" for t, n in counts.items() if n)
        message = (f"Recognized {len(blocks)} block(s) ({detail}) via "
                   f"{self._provider.name} ({self._provider.model_name})"
                   if blocks else
                   f"No content recognized via {self._provider.name} "
                   f"({self._provider.model_name})")
        if notes:
            message += "; " + "; ".join(notes)
        self.statusBar().showMessage(message, 5000)
        if not blocks_to_plain_text(blocks).strip():
            self._ocr_error_label.setText("No text was recognized in the selection.")
            self._ocr_error_label.show()

    def _on_ocr_failed(self, message: str) -> None:
        self._pending_ocr = None
        self._ocr_insert_ctx = None
        self._finish_ocr_thread()
        self._show_ocr_blocks([])
        self._show_ocr_error(message)
        self.statusBar().showMessage(message, 8000)

    def _show_ocr_error(self, message: str) -> None:
        self._ocr_dock.show()
        self._ocr_error_label.setText(message)
        self._ocr_error_label.show()

    def _copy_ocr_text(self) -> None:
        QApplication.clipboard().setText(blocks_to_plain_text(self._ocr_blocks))
        self.statusBar().showMessage("Copied recognized text", 3000)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt name)
        self._autosave_timer.stop()
        self._autosave_now()  # flush pending recovery snapshot before exit
        if self._ocr_thread is not None:
            self._ocr_thread.quit()
            self._ocr_thread.wait(int(self._ocr_settings.timeout_s * 1000) + 5000)
        super().closeEvent(event)

    # ------------------------------------------------------------ pen color
    @staticmethod
    def _swatch_icon(hex_color: str) -> QIcon:
        pixmap = QPixmap(16, 16)
        pixmap.fill(QColor(hex_color))
        return QIcon(pixmap)

    def _build_color_controls(self) -> None:
        assert self._toolbar is not None
        self._toolbar.addSeparator()
        self._toolbar.addWidget(QLabel("Pen color:", self._toolbar))
        self._color_button = QToolButton(self._toolbar)
        self._color_button.setObjectName("pen_color_button")
        self._color_button.setFixedSize(28, 24)
        self._color_button.setToolTip("Pen color")
        menu = QMenu(self._color_button)
        group = QActionGroup(self)
        group.setExclusive(True)
        for name, hex_color in PEN_COLORS:
            action = QAction(self._swatch_icon(hex_color), name, self)
            action.setCheckable(True)
            action.triggered.connect(
                lambda _checked=False, h=hex_color: self._set_pen_color(h))
            group.addAction(action)
            menu.addAction(action)
            self._color_actions[hex_color] = action
        menu.addSeparator()
        custom = QAction("Custom color…", self)
        custom.triggered.connect(self._choose_custom_color)
        menu.addAction(custom)
        self._color_button.setMenu(menu)
        self._color_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._toolbar.addWidget(self._color_button)
        self._toolbar.addWidget(QLabel("Pen size:", self._toolbar))
        # Slider works in tenths (5..200 == 0.5..20.0 scene units).
        self._pen_size_slider = QSlider(Qt.Orientation.Horizontal, self._toolbar)
        self._pen_size_slider.setObjectName("pen_size_slider")
        self._pen_size_slider.setRange(5, 200)
        self._pen_size_slider.setFixedWidth(110)
        self._pen_size_slider.setToolTip(
            "Pen width for new strokes at mid pressure (scene units); [ ] adjusts")
        self._pen_size_slider.valueChanged.connect(
            lambda v: self._on_pen_size_changed(v / 10.0, source="slider"))
        self._toolbar.addWidget(self._pen_size_slider)
        self._pen_size_spin = QDoubleSpinBox(self._toolbar)
        self._pen_size_spin.setObjectName("pen_size_spin")
        self._pen_size_spin.setRange(0.5, 20.0)
        self._pen_size_spin.setSingleStep(0.1)
        self._pen_size_spin.setDecimals(1)
        self._pen_size_spin.setToolTip(
            "Pen width for new strokes at mid pressure (scene units); [ ] adjusts")
        self._pen_size_spin.valueChanged.connect(
            lambda v: self._on_pen_size_changed(v, source="spin"))
        self._toolbar.addWidget(self._pen_size_spin)
        self._sync_pen_size_ui()
        self._toolbar.addWidget(QLabel("Text size:", self._toolbar))
        self._text_size_spin = QSpinBox(self._toolbar)
        self._text_size_spin.setRange(8, 200)
        self._text_size_spin.setValue(int(round(self._settings.text_font_size)))
        self._text_size_spin.setToolTip("Font size for typed text (scene units)")
        self._text_size_spin.valueChanged.connect(self._on_text_size_changed)
        self._toolbar.addWidget(self._text_size_spin)

    def _set_pen_color(self, hex_color: str) -> None:
        self._canvas.set_pen_color(hex_color)
        self._settings.pen_color = self._canvas.pen_color
        self._save_stroke_settings()
        self._sync_color_ui()

    def _sync_pen_style_ui(self) -> None:
        for value, action in self._pen_style_actions.items():
            action.setChecked(value == self._canvas.pen_style)

    def _set_pen_style(self, style: str) -> None:
        """Set the style new pen/shape strokes are drawn in (persisted as
        the last-used pen style) and switch to the Pen tool."""
        self._canvas.set_pen_style(style)
        self._settings.pen_style = self._canvas.pen_style
        self._save_stroke_settings()
        self._sync_pen_style_ui()
        self._canvas.set_tool(Tool.PEN)
        self._tool_actions[Tool.PEN].setChecked(True)

    def _on_pen_size_changed(self, value: float, source: str | None = None) -> None:
        size = min(20.0, max(0.5, float(value)))
        self._settings.pen_size = size
        self._canvas.set_pen_size(size)
        self._save_stroke_settings()
        self._sync_pen_size_ui(source=source)

    def _sync_pen_size_ui(self, source: str | None = None) -> None:
        size = self._canvas.pen_size
        if self._pen_size_spin is not None and source != "spin":
            self._pen_size_spin.blockSignals(True)
            self._pen_size_spin.setValue(size)
            self._pen_size_spin.blockSignals(False)
        if self._pen_size_slider is not None and source != "slider":
            self._pen_size_slider.blockSignals(True)
            self._pen_size_slider.setValue(int(round(size * 10)))
            self._pen_size_slider.blockSignals(False)

    def _choose_custom_color(self) -> None:
        chosen = QColorDialog.getColor(
            QColor(self._canvas.pen_color), self, "Choose pen color")
        if chosen.isValid():
            self._set_pen_color(chosen.name())

    def _sync_color_ui(self) -> None:
        if self._color_button is None:
            return
        current = self._canvas.pen_color.lower()
        # Scoped to the button by object name: an unscoped stylesheet would
        # cascade to the child popup QMenu, tinting it with the pen color
        # instead of the platform theme background.
        self._color_button.setStyleSheet(
            f"#pen_color_button {{ background-color: {current}; }}")
        for hex_color, action in self._color_actions.items():
            action.setChecked(hex_color.lower() == current)

    # --------------------------------------------------------------- pages
    def _build_page_controls(self) -> None:
        assert self._toolbar is not None
        self._toolbar.addSeparator()
        self._toolbar.addAction(self._prev_page_action)
        self._page_label = QLabel("Page 1 / 1", self._toolbar)
        self._toolbar.addWidget(self._page_label)
        self._toolbar.addAction(self._next_page_action)

    def _update_page_ui(self) -> None:
        doc = self._document
        if self._page_label is not None:
            self._page_label.setText(f"Page {doc.current_index + 1} / {len(doc.pages)}")
        for action, enabled in (
            (self._prev_page_action, doc.current_index > 0),
            (self._next_page_action, doc.current_index < len(doc.pages) - 1),
            (self._delete_page_action, len(doc.pages) > 1),
        ):
            if action is not None:
                action.setEnabled(enabled)
        current_template = doc.current_page.template
        for name, action in self._template_actions.items():
            action.setChecked(name == current_template)
        self._refresh_thumbnails()

    def _switch_page(self, index: int) -> None:
        if not (0 <= index < len(self._document.pages)) or index == self._document.current_index:
            return
        self._document.current_index = index
        self._canvas.set_page(self._document.current_page)
        self._undo_stack.clear()  # undo history is per-page
        self._update_page_ui()
        self._canvas.fit_page()

    def _new_page(self) -> None:
        self._document.add_page()
        self._mark_dirty()
        self._canvas.set_page(self._document.current_page)
        self._undo_stack.clear()
        self._update_page_ui()
        self._refresh_title()
        self._canvas.fit_page()

    def _delete_current_page(self) -> None:
        doc = self._document
        if len(doc.pages) <= 1:
            return
        strokes = doc.current_page.element_count()
        if strokes:
            answer = QMessageBox.question(
                self, "Delete page",
                f"Delete this page? It contains {strokes} element(s).",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        doc.delete_current_page()
        self._mark_dirty()
        self._canvas.set_page(doc.current_page)
        self._undo_stack.clear()
        self._update_page_ui()
        self._refresh_title()
        self._canvas.fit_page()

    # ---------------------------------------------------------------- files
    def _mark_dirty(self) -> None:
        self._dirty = True
        self._autosave_timer.start()  # debounce: restart on every change

    def _autosave_now(self) -> None:
        if not self._dirty:
            return
        untitled = self._current_path is None \
            or self._current_path.name == "Untitled"
        if untitled and not sum(p.element_count()
                                 for p in self._document.pages):
            return  # blank new document: nothing worth recovering
        try:
            save_recovery(self._document, self._current_path,
                          self._recovery_path)
        except OSError as exc:
            self.statusBar().showMessage(f"Autosave failed: {exc}", 5000)

    def _on_stack_changed(self, _index: int) -> None:
        try:
            if not self._undo_stack.isClean():
                self._mark_dirty()
        except RuntimeError:  # stack C++ object gone during interpreter teardown
            return
        self._refresh_title()

    def _refresh_title(self) -> None:
        name = self._current_path.name if self._current_path else "Untitled"
        self.setWindowTitle(f"{'*' if self._dirty else ''}{name} — inkToText")

    def _confirm_discard(self) -> bool:
        if not self._dirty:
            return True
        answer = QMessageBox.question(
            self, "Unsaved changes", "Discard unsaved changes?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    # ------------------------------------------------- templates & backgrounds
    def _set_page_template(self, template: str) -> None:
        page = self._document.current_page
        if page.template == template:
            return
        page.template = template
        self._mark_dirty()
        self._canvas.set_page(page)  # rebuilds sheet (template) items
        self._canvas.fit_page()
        self._update_page_ui()

    def _set_page_size(self) -> None:
        page = self._document.current_page
        dialog = QDialog(self)
        dialog.setWindowTitle("Page Size")
        form = QFormLayout(dialog)
        preset = QComboBox(dialog)
        preset.addItems(["Custom"] + list(PAGE_SIZES))
        width_spin = QDoubleSpinBox(dialog)
        height_spin = QDoubleSpinBox(dialog)
        for spin in (width_spin, height_spin):
            spin.setRange(10.0, 2000.0)
            spin.setDecimals(1)
            spin.setSuffix(" mm")
        width_spin.setValue(scene_to_mm(page.width))
        height_spin.setValue(scene_to_mm(page.height))

        def _apply_preset(name: str) -> None:
            if name in PAGE_SIZES:
                w, h = PAGE_SIZES[name]
                width_spin.setValue(scene_to_mm(w))
                height_spin.setValue(scene_to_mm(h))

        preset.currentTextChanged.connect(_apply_preset)
        form.addRow("Preset", preset)
        form.addRow("Width", width_spin)
        form.addRow("Height", height_spin)
        note = QLabel("Applies to the current page only. Content outside "
                      "the new bounds stays in the document but off-page.",
                      dialog)
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        page.width = mm_to_scene(width_spin.value())
        page.height = mm_to_scene(height_spin.value())
        self._mark_dirty()
        self._canvas.set_page(page)
        self._canvas.fit_page()
        self._update_page_ui()
        self.statusBar().showMessage(
            f"Page size {width_spin.value():.0f} × {height_spin.value():.0f} mm",
            4000)

    def _set_background_image(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "Background image", "",
            "Images (*.png *.jpg *.jpeg *.bmp *.webp *.gif);;All files (*)")
        if not path_str:
            return
        try:
            pixmap = QPixmap(path_str)
            if pixmap.isNull():
                raise ValueError("not a readable image")
            self._document.current_page.background_b64 = pixmap_to_b64(pixmap)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Background failed", str(exc))
            return
        self._mark_dirty()
        self._canvas.set_page(self._document.current_page)
        self._update_page_ui()
        self.statusBar().showMessage("Page background set", 3000)

    def _clear_background_image(self) -> None:
        page = self._document.current_page
        if not page.background_b64:
            return
        page.background_b64 = ""
        self._mark_dirty()
        self._canvas.set_page(page)
        self._update_page_ui()

    def _import_pdf(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "Import PDF as pages", "", "PDF (*.pdf)")
        if not path_str:
            return
        if not self._confirm_discard():
            return
        try:
            pages = import_pdf_pages(path_str)
        except OSError as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        if not pages:
            QMessageBox.warning(self, "Import failed", "PDF has no pages")
            return
        self._open_document(Document(pages=pages), Path(path_str))
        self._add_recent(Path(path_str))
        self.statusBar().showMessage(
            f"Imported {len(pages)} page(s) from {Path(path_str).name} "
            "as page backgrounds — now draw on them!", 6000)

    def _paste_image(self) -> None:
        pixmap = QApplication.clipboard().pixmap()
        if pixmap.isNull():
            self.statusBar().showMessage(
                "Clipboard holds no image (copy an image first)", 4000)
            return
        page = self._document.current_page
        max_w, max_h = page.width * 0.8, page.height * 0.8
        scale = min(max_w / pixmap.width(), max_h / pixmap.height(), 1.0)
        width = pixmap.width() * scale
        height = pixmap.height() * scale
        block = ImageBlock(
            x=(page.width - width) / 2.0, y=(page.height - height) / 2.0,
            width=width, height=height,
            metadata={"png_b64": pixmap_to_b64(pixmap)})
        self._canvas.insert_image_block(block)
        self.statusBar().showMessage("Image pasted (drag to move)", 3000)

    # ------------------------------------------------------------------- find
    def _open_find(self) -> None:
        if self._find_dialog is not None:
            self._find_dialog.show()
            self._find_dialog.raise_()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Find Text")
        dialog.setMinimumWidth(460)
        layout = QVBoxLayout(dialog)
        query_edit = QLineEdit(dialog)
        query_edit.setPlaceholderText("Search typed text and OCR results…")
        layout.addWidget(query_edit)
        results = QListWidget(dialog)
        layout.addWidget(results)
        hits: list[SearchHit] = []

        def _run() -> None:
            nonlocal hits
            query = query_edit.text()
            hits = search_document(self._document, query)
            for block in self._ocr_blocks:
                text = "\n".join(
                    [block.content, block.latex]
                    + [" ".join(row) for row in block.rows]).strip()
                if text:
                    hits.extend(find_in_text(text, query, -1, "ocr", ""))
            results.clear()
            for hit in hits:
                where = (f"page {hit.page_index + 1}" if hit.page_index >= 0
                         else "OCR results (not inserted)")
                item = QListWidgetItem(f"{where}: {hit.snippet}")
                item.setData(Qt.ItemDataRole.UserRole, hit)
                results.addItem(item)

        def _go(item: QListWidgetItem) -> None:
            hit = item.data(Qt.ItemDataRole.UserRole)
            if hit.kind == "ocr":
                self._ocr_dock.show()
                dialog.hide()
                return
            if hit.page_index != self._document.current_index:
                self._switch_page(hit.page_index)
            self._canvas.reveal_element(hit.element_id)
            dialog.hide()

        query_edit.textChanged.connect(_run)
        results.itemDoubleClicked.connect(_go)
        results.itemClicked.connect(_go)
        dialog.destroyed.connect(lambda _o=None: setattr(self, "_find_dialog", None))
        self._find_dialog = dialog
        dialog.show()
        query_edit.setFocus()

    def _open_document(self, document: Document, path: Path) -> None:
        self._document = document
        self._canvas.set_page(document.current_page)
        self._undo_stack.clear()
        self._current_path = path
        self._dirty = False
        self._undo_stack.setClean()
        try:
            clear_recovery(self._recovery_path)
        except OSError:
            pass
        self._update_page_ui()
        self._refresh_title()
        self._canvas.fit_page()

    def _new(self) -> None:
        if self._confirm_discard():
            self._open_document(Document(), Path("Untitled"))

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

    def _restore_last_document(self) -> None:
        """Startup reopen of the most recent file (top of Recents).

        Silent counterpart to _open_path: no dialogs and no discard
        prompt (nothing to discard yet). A missing/corrupt file is
        dropped from Recents and reported in the status bar; no
        fall-through to older entries.
        """
        # Unsaved-work recovery takes priority over reopening the last file.
        try:
            recovery = load_recovery(self._recovery_path)
        except (OSError, CorruptDocumentError):
            recovery = None
            try:
                clear_recovery(self._recovery_path)
            except OSError:
                pass
        if recovery is not None:
            doc, source, saved_at = recovery
            when = f" from {saved_at[:19].replace('T', ' ')}" if saved_at else ""
            where = f" for {Path(source).name}" if source else ""
            answer = QMessageBox.question(
                self, "Recover unsaved work",
                f"An autosaved recovery copy{where}{when} exists. "
                "Recover it? (No discards it and opens your last file.)",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes)
            if answer == QMessageBox.StandardButton.Yes:
                self._open_document(doc, Path(source) if source
                                     else Path("Untitled"))
                self._mark_dirty()  # differs from the saved file until Ctrl+S
                self.statusBar().showMessage(
                    "Recovered unsaved work — press Ctrl+S to save", 8000)
                return
            try:
                clear_recovery(self._recovery_path)
            except OSError:
                pass
        if not self._settings.restore_last_file_on_startup:
            return
        if not self._recent_files:
            return
        path_str = self._recent_files[0]
        try:
            document = load_document(path_str)
        except CorruptDocumentError:
            bak = backup_path(path_str)
            try:
                document = load_document(bak)
            except (OSError, ValueError):
                self._remove_recent(path_str)
                self.statusBar().showMessage(
                    f"Last opened file is corrupt and has no usable backup: "
                    f"{path_str} — started with a new page", 8000)
                return
            self._open_document(document, Path(path_str))
            self._mark_dirty()
            self.statusBar().showMessage(
                "Last opened file was corrupt; recovered the backup — "
                "press Ctrl+S to save", 8000)
            return
        except (OSError, ValueError):
            self._remove_recent(path_str)
            self.statusBar().showMessage(
                f"Last opened file not available: {path_str} — "
                "started with a new page", 8000)
            return
        self._open_document(document, Path(path_str))

    def _open_path(self, path_str: str) -> None:
        if not self._confirm_discard():
            return
        try:
            document = load_document(path_str)
        except CorruptDocumentError as exc:
            bak = backup_path(path_str)
            restored = False
            if bak.exists():
                answer = QMessageBox.question(
                    self, "Open failed",
                    f"{exc}\n\nRestore the backup {bak.name}? It holds the "
                    "previous saved version of this file.",
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes)
                if answer == QMessageBox.StandardButton.Yes:
                    try:
                        document = load_document(bak)
                    except (OSError, ValueError) as bak_exc:
                        QMessageBox.warning(
                            self, "Restore failed", str(bak_exc))
                    else:
                        path = Path(path_str)
                        self._open_document(document, path)
                        self._mark_dirty()
                        self._add_recent(path)
                        self.statusBar().showMessage(
                            "Recovered the backup — press Ctrl+S to save",
                            8000)
                        restored = True
            if not restored:
                QMessageBox.warning(self, "Open failed", str(exc))
                self._remove_recent(path_str)
            return
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Open failed", str(exc))
            self._remove_recent(path_str)
            return
        path = Path(path_str)
        self._open_document(document, path)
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
            save_document(self._document, path)
        except OSError as exc:
            QMessageBox.warning(self, "Save failed", str(exc))
            return
        self._current_path = path
        self._dirty = False
        self._undo_stack.setClean()
        try:
            clear_recovery(self._recovery_path)
        except OSError:
            pass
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

    def _default_pdf_path(self) -> Path:
        if self._current_path is not None \
                and self._current_path.name != "Untitled" \
                and self._current_path.suffix:
            return self._current_path.with_suffix(".pdf")
        return Path.home() / "page.pdf"

    def _export_pdf_all(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export PDF", str(self._default_pdf_path()),
            "PDF document (*.pdf)")
        if not path_str:
            return
        try:
            self._canvas.export_pdf_all(self._document.pages, path_str)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))

    def _export_pdf_current(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Current Page as PDF", str(self._default_pdf_path()),
            "PDF document (*.pdf)")
        if not path_str:
            return
        try:
            self._canvas.export_pdf_current(path_str)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))

    def _default_svg_path(self) -> Path:
        return self._default_pdf_path().with_suffix(".svg")

    def _export_svg_all(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export SVG", str(self._default_svg_path()),
            "SVG document (*.svg)")
        if not path_str:
            return
        try:
            written = self._canvas.export_svg_all(
                self._document.pages, path_str)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        if len(written) > 1:
            self.statusBar().showMessage(
                f"Exported {len(written)} SVG files ({written[0].name}, "
                f"{written[1].name}, …)", 6000)

    def _export_svg_current(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Current Page as SVG", str(self._default_svg_path()),
            "SVG document (*.svg)")
        if not path_str:
            return
        try:
            self._canvas.export_svg_current(path_str)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
