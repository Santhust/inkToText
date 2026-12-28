"""CanvasView: input translation + scene. All Qt event handling lives here;
it converts events into model Points and hands finished Strokes to undo
commands. It never builds model objects from rendered items.
"""
from __future__ import annotations

import json
import logging
import math
import uuid
from contextlib import contextmanager
import os
import time
from enum import Enum

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QContextMenuEvent, QCursor, QMouseEvent, QPainter, QPainterPath, QPen, QPolygonF, QTabletEvent, QTransform, QUndoStack, QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication, QGraphicsEllipseItem, QGraphicsLineItem, QGraphicsPathItem, QGraphicsPolygonItem, QGraphicsRectItem,
    QGraphicsScene, QGraphicsView,
)

from inktotext.io.pdf_export import export_pdf as render_pdf_to_file
from inktotext.io.png_export import export_png as render_png_to_file
from inktotext.io.svg_export import export_svg, export_svg_pages
from inktotext.model.geometry import StrokeSpatialIndex, constrain_shape_point, ellipse_polygon, point_in_polygon, point_in_rect_expanded, points_bounds, recognize_shape, rect_polygon, rotate_points, shape_points, snap_angle, stroke_hit_by_eraser, strokes_inside_polygon, translate_points
from inktotext.model.types import ImageBlock, Page, Point, Stroke, TextBlock
from inktotext.ui.commands import AddImageCommand, AddStrokeCommand, AddTextCommand, RemoveImagesCommand, RemoveStrokesCommand, RemoveTextsCommand, UpdateImageCommand, UpdateStrokesCommand, UpdateTextCommand
from inktotext.ui.cursor import make_eraser_cursor, make_pointer_cursor
from inktotext.ui.image_item import ImageItem
from inktotext.ui.page_background import add_page_background
from inktotext.ui.input_filter import EMAFilter2D, OneEuroFilter2D, PassthroughFilter
from inktotext.ui.stroke_item import StrokeItem
from inktotext.ui.text_item import TextItem
from inktotext.ui.tuning import StrokeSettings, pen_ring_diameter_px

logger = logging.getLogger(__name__)
if os.environ.get("INKTOTEXT_DEBUG") and not logging.getLogger().handlers:
    logging.basicConfig(level=logging.DEBUG,
                        format="%(levelname)s %(name)s: %(message)s")

TABLET_ENTRY_GAP_S = 1.0   # tablet-event silence this long => pen re-enters our surface
MOUSE_PRESSURE = 0.5       # fallback pressure for plain mouse input
ERASER_RADIUS_PX = 14.0    # on-screen brush radius, converted to scene units
ZOOM_MIN, ZOOM_MAX = 0.05, 16.0
SEL_BOX_PAD_PX = 10.0      # selection box padding around the ink (screen px)
SEL_HIT_TOLERANCE_PX = 6.0  # grab tolerance for the selection box (screen px)
CLICK_HIT_TOLERANCE_PX = 8.0  # grab tolerance for click-selecting an object
SEL_HANDLE_RADIUS_PX = 9.0  # rotate-handle radius (screen px)
SEL_HANDLE_GAP_PX = 30.0   # handle centre distance above the box (screen px)
SEL_MOVE_THRESHOLD_SQ = 16.0  # scene units^2, mirrors the text-drag threshold
SEL_ROTATE_THRESHOLD_DEG = 0.5


class Tool(Enum):
    PEN = "pen"
    ERASER = "eraser"
    LASSO = "lasso"
    RECT_SELECT = "rect_select"
    ELLIPSE_SELECT = "ellipse_select"
    PAN = "pan"
    TEXT = "text"
    RECT = "rect"
    ELLIPSE = "ellipse"
    LINE = "line"
    ARROW = "arrow"
    AXES = "axes"
    RECOGNIZE = "recognize"  # freehand pen stroke, snapped to a shape on lift


SELECT_TOOLS = frozenset({Tool.LASSO, Tool.RECT_SELECT, Tool.ELLIPSE_SELECT})
SHAPE_TOOLS = frozenset({Tool.RECT, Tool.ELLIPSE, Tool.LINE, Tool.ARROW, Tool.AXES})


class CanvasView(QGraphicsView):
    zoom_changed = Signal(float)
    selection_changed = Signal(int)  # selected element (stroke+text) count
    text_editing_changed = Signal(bool)  # True while a text box is being edited
    image_edit_requested = Signal(str)  # ImageBlock id, on double-click
    context_menu_requested = Signal(QPoint, bool)  # global pos, hit an object

    def __init__(self, undo_stack: QUndoStack, parent=None,
                 settings: StrokeSettings | None = None) -> None:
        super().__init__(parent)
        self._undo_stack = undo_stack
        self._settings = settings or StrokeSettings()
        self._input_filter = self._make_input_filter()
        self._page = Page()
        self._stroke_index: StrokeSpatialIndex | None = None
        self._stroke_index_key: tuple | None = None
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setBackgroundBrush(QBrush(QColor(0x5A5A5A)))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)  # panning handled manually
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._tool = Tool.PEN
        self._pen_color = "#111111"
        _saved_style = getattr(self._settings, "pen_style", "solid")
        self._pen_style: str = _saved_style if _saved_style in (
            "solid", "dashed", "dotted", "dash_dot") else "solid"
        self._pen_size: float = min(20.0, max(0.5, float(self._settings.pen_size)))
        self._pen_cursor_diameter: int | None = None
        self._pen_cursor_color: str | None = None  # hex; cache key w/ diameter
        self._expected_cursor: QCursor | None = None
        self._last_cursor_force_at = 0.0
        self._cursor_force_pending = False  # set on leave/focus-out/proximity-out
        self._items: dict[str, StrokeItem] = {}
        self._text_items: dict[str, TextItem] = {}
        self._image_items: dict[str, ImageItem] = {}
        self._selected: set[str] = set()
        self._text_font_size: float = float(self._settings.text_font_size)
        # typed-text edit/drag state (mutually exclusive with stroke _mode)
        self._editing_item: TextItem | None = None
        self._editing_is_new = False
        self._editing_before: TextBlock | None = None
        self._text_drag: dict | None = None  # block, item, start, orig, moved, source

        # in-progress stroke state (exactly one of these modes is active)
        self._mode: Tool | None = None
        self._input_source: str | None = None  # "tablet" | "mouse"
        self._building: Stroke | None = None
        self._recognize_raw: list[Point] = []  # pre-filter samples, RECOGNIZE mode only
        self._live_item: StrokeItem | None = None
        self._pen_events_seen = 0
        self._dedup_dropped = 0
        self._last_raw_point: Point | None = None
        self._resumed_after_barrel = False
        self._erasing: dict[str, Stroke] | None = None
        self._erasing_texts: dict[str, TextBlock] = {}
        self._erasing_images: dict[str, ImageBlock] = {}
        self._barrel_erasing = False  # erase session started via pen barrel button
        self._lasso_points: list[Point] = []
        self._lasso_item: QGraphicsPolygonItem | None = None
        self._select_anchor: Point | None = None  # rect/ellipse drag start
        self._select_current: Point | None = None
        self._shape_item = None  # live rect/ellipse marquee preview
        self._shape_anchor: Point | None = None  # shape-tool drag start
        self._shape_current: Point | None = None
        # selection overlay + move/rotate drag (select tools only)
        self._sel_box_item: QGraphicsRectItem | None = None
        self._sel_handle_item: QGraphicsEllipseItem | None = None
        self._sel_drag: dict | None = None
        self._last_tablet_at = 0.0

        self._space_down = False
        self._panning = False
        self._pan_last: QPointF | None = None
        self._rebuild_scene()

    # ------------------------------------------------------------------ API
    @property
    def page(self) -> Page:
        return self._page

    @property
    def tool(self) -> Tool:
        return self._tool

    @property
    def pen_color(self) -> str:
        return self._pen_color

    def set_pen_color(self, color: str) -> None:
        parsed = QColor(color)
        if parsed.isValid():
            self._pen_color = parsed.name().lower()
            self._refresh_pen_cursor()  # recolor ring/dot live (Pen tool)
            if self._editing_item is not None:
                self._editing_item.block.color = self._pen_color
                self._editing_item.setDefaultTextColor(parsed)

    @property
    def pen_size(self) -> float:
        return self._pen_size

    def set_pen_size(self, size: float) -> None:
        """Size (scene units at mid pressure) snapshotted into new strokes
        at pen-down; existing ink keeps the size it was drawn with."""
        self._pen_size = min(20.0, max(0.5, float(size)))
        self._settings.pen_size = self._pen_size
        self._refresh_pen_cursor()

    @property
    def pen_style(self) -> str:
        return self._pen_style

    def set_pen_style(self, style: str) -> None:
        if style not in ("solid", "dashed", "dotted", "dash_dot"):
            style = "solid"
        self._pen_style = style
        self._settings.pen_style = style

    def _pen_cursor_diameter_px(self) -> int:
        """Pen ring diameter (screen px) from the pure helper in tuning.py:
        exaggerated so pen-size changes stay visible at fit zoom."""
        scale = self._scale() if self._scale() > 0 else 1.0
        return pen_ring_diameter_px(self._pen_size, scale)

    def _refresh_pen_cursor(self, force: bool = False) -> None:
        if self._tool is not Tool.PEN:
            return
        diameter = self._pen_cursor_diameter_px()
        if force or diameter != self._pen_cursor_diameter \
                or self._pen_color != self._pen_cursor_color:
            self._pen_cursor_diameter = diameter
            self._pen_cursor_color = self._pen_color
            shape = self._settings.pointer_shape
            self._apply_cursor(make_pointer_cursor(
                shape, diameter, QColor(self._pen_color)), reassert=force)

    def _apply_cursor(self, cursor: QCursor, reassert: bool = False) -> None:
        self._expected_cursor = cursor
        if reassert and cursor.shape() != Qt.CursorShape.ArrowCursor:
            # Toggle through Arrow first: Qt's Wayland platform caches the
            # last cursor sent for both the pointer and the tablet tool
            # (CursorSurface) and dedups an identical re-set, so simply
            # re-setting the same cursor after the compositor dropped it
            # (e.g. on proximity loss) would never be re-sent.
            arrow = QCursor(Qt.CursorShape.ArrowCursor)
            self.setCursor(arrow)
            self.viewport().setCursor(arrow)
        self.setCursor(cursor)
        # The displayed cursor is the viewport's; set it explicitly too so
        # a divergent viewport cursor (scene-item hover, text editing)
        # cannot shadow the view's.
        self.viewport().setCursor(cursor)

    def _ensure_cursor(self, force: bool = False, reason: str = "") -> None:
        """Re-apply our cursor if something external replaced it.

        On Wayland, losing tablet proximity makes the compositor restore
        the mouse (arrow) cursor for the tablet device, and Qt does not
        automatically re-apply the widget cursor when the pen re-enters
        proximity — so without this, the custom pen cursor never comes
        back until the tool is re-selected.

        NOTE: cursor() returns a copy that compares unequal even when it
        legitimately holds our cursor, so compare by shape (a Wayland
        reset shows up as ArrowCursor replacing Bitmap/Cross/hand).
        The shape check alone is not sufficient: a compositor-side reset
        for the tablet device leaves the widget cursor property unchanged
        (still Bitmap), so the check passes while the arrow is displayed.
        `force=True` re-asserts unconditionally (with the Arrow toggle
        in _apply_cursor to defeat Qt's identical-cursor dedup); use it
        on proximity-enter, widget enter/focus-in, and throttled hover.
        """
        expected = self._expected_cursor
        if expected is None:
            return
        if not force \
                and self.cursor().shape() == expected.shape() \
                and self.viewport().cursor().shape() == expected.shape():
            return
        logger.debug("re-asserting cursor shape=%s view=%s viewport=%s force=%s reason=%s",
                     expected.shape(), self.cursor().shape(),
                     self.viewport().cursor().shape(), force, reason or "-")
        if force:
            self._last_cursor_force_at = time.monotonic()
            self._cursor_force_pending = False
            self._apply_cursor(expected, reassert=True)
        else:
            self._apply_cursor(expected)

    @staticmethod
    def _event_global_pos(event) -> QPointF | None:
        fn = getattr(event, "globalPosition", None)
        return fn() if callable(fn) else None

    def _warp_pointer_to_pen(self, global_pos: QPointF | None) -> None:
        """Last-resort tablet-cursor recovery: force a pointer
        leave+enter cycle on this window, ending at the pen position.

        Qt's Wayland backend only pushes a widget cursor to devices while
        this window has *pointer* (mouse) focus (QWaylandCursor::
        changeCursor gates on pointer()->focusWindow()), and its pointer
        enter handler is what re-pushes the stored cursor to the tablet
        tool. When the pen enters while the mouse is elsewhere, the seat
        cursor stays the default arrow and the tablet tool shows it, no
        matter how often we setCursor. A single warp to the pen may not
        generate an enter (pointer already counted inside, or compositor
        tracking the pointer to the tablet), so warp just outside the
        window first, then back in to the pen — mirroring the physical
        mouse entering from outside, which is known to fix the cursor.
        No-op when the pen position is outside our rect, or where the
        compositor lacks pointer-warp (Qt then just warns)."""
        if global_pos is None:
            logger.debug("tablet-entry warp skipped: no global pen position")
            return
        rect = QRectF(self.mapToGlobal(self.rect().topLeft()), self.size())
        cursor_pos = QCursor.pos()
        pen_inside = rect.contains(global_pos)
        logger.debug("tablet-entry warp check: pen=%s rect=%s cursor=%s pen_inside=%s cursor_inside=%s",
                     global_pos, rect, cursor_pos, pen_inside,
                     rect.contains(cursor_pos))
        if not pen_inside:
            return
        outside_y = min(max(global_pos.y(), rect.top() + 1), rect.bottom() - 1)
        outside = QPointF(rect.left() - 2, outside_y)
        target = global_pos.toPoint()
        logger.debug("tablet-entry warp: pointer out to %s, then in to %s",
                     outside, target)
        QCursor.setPos(outside.toPoint())
        QTimer.singleShot(50, lambda: QCursor.setPos(target))

    def _tablet_entry_cursor(self, global_pos: QPointF | None = None) -> None:
        """Cursor recovery on pen (re)entry to this surface: forced
        re-assert, bracketed by an override-cursor toggle (which Qt
        applies independently of the stored widget cursor), then the
        pointer warp fallback. See _warp_pointer_to_pen."""
        logger.debug("tablet entry cursor recovery global=%s", global_pos)
        expected = self._expected_cursor
        app = QApplication.instance()
        if expected is not None and app is not None:
            app.setOverrideCursor(expected)
            try:
                self._ensure_cursor(force=True, reason="tablet-entry")
            finally:
                app.restoreOverrideCursor()
        else:
            self._ensure_cursor(force=True, reason="tablet-entry")
        self._warp_pointer_to_pen(global_pos)

    def _maybe_force_cursor(self) -> None:
        """Tablet-hover safety net: force a re-assert when a cursor loss
        was flagged (proximity-out/focus-out/leave) or none has happened
        recently; otherwise just repair a visible shape mismatch. The
        5s floor keeps the Arrow toggle from firing per hover sample."""
        if self._cursor_force_pending \
                or time.monotonic() - self._last_cursor_force_at >= 5.0:
            self._ensure_cursor(force=True, reason="hover-throttle")
        else:
            self._ensure_cursor()

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt name)
        self._ensure_cursor(force=True, reason="enter")
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt name)
        self._cursor_force_pending = True
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802 (Qt name)
        self._ensure_cursor(force=True, reason="focus-in")
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802 (Qt name)
        self._cursor_force_pending = True
        super().focusOutEvent(event)

    def set_tool(self, tool: Tool) -> None:
        # Switching tools finishes any text edit first (no-op when not
        # editing), so no editor can linger focused under another tool.
        self._commit_text_edit()
        self._sel_cancel()
        self._text_drag = None
        # Defensive: clear editor state from any item that still holds
        # scene focus without an active edit session, so it cannot
        # swallow letter keys under the new tool.
        focused = self._scene.focusItem()
        if isinstance(focused, TextItem) and focused is not self._editing_item:
            focused.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            focused.clearFocus()
        self._tool = tool
        if tool in (Tool.PEN, Tool.RECOGNIZE):
            self._refresh_pen_cursor(force=True)
        elif tool is Tool.ERASER:
            # Circle sized to the actual eraser brush footprint.
            self._apply_cursor(make_eraser_cursor(int(ERASER_RADIUS_PX * 2)),
                               reassert=True)
        elif tool in SELECT_TOOLS or tool in SHAPE_TOOLS:
            self._apply_cursor(QCursor(Qt.CursorShape.CrossCursor),
                               reassert=True)
        elif tool is Tool.TEXT:
            self._apply_cursor(QCursor(Qt.CursorShape.IBeamCursor),
                               reassert=True)
        else:  # PAN
            self._apply_cursor(QCursor(Qt.CursorShape.OpenHandCursor),
                               reassert=True)
        self._sync_selection_overlay()

    @property
    def text_font_size(self) -> float:
        return self._text_font_size

    @property
    def is_text_editing(self) -> bool:
        return self._editing_item is not None

    def set_text_font_size(self, size: float, apply_to_selection: bool = True) -> None:
        size = min(200.0, max(8.0, float(size)))
        self._text_font_size = size
        self._settings.text_font_size = size
        if self._editing_item is not None:
            self._editing_item.block.font_size = size
            self._editing_item.sync_from_block()
            return
        if not apply_to_selection:
            return
        blocks = self.selected_texts()
        if not blocks:
            return
        stack = self._undo_stack
        stack.beginMacro("Text size")
        for block in blocks:
            before = block.copy()
            block.font_size = size
            stack.push(UpdateTextCommand(
                self._page, before, block.copy(), self._on_text_changed))
        stack.endMacro()

    def selected_strokes(self) -> list[Stroke]:
        """Selected strokes in page order (for OCR rasterization)."""
        return [s for s in self._page.strokes if s.id in self._selected]

    def selected_texts(self) -> list[TextBlock]:
        return [t for t in self._page.texts if t.id in self._selected]

    def selected_images(self) -> list[ImageBlock]:
        return [i for i in self._page.images if i.id in self._selected]

    def set_page(self, page: Page) -> None:
        self._commit_text_edit()
        if self._selected:
            self._selected.clear()
            self.selection_changed.emit(0)
        self._cancel_in_progress()
        self._page = page
        self._stroke_index = None
        self._stroke_index_key = None
        self._rebuild_scene()

    def fit_page(self) -> None:
        self.fitInView(self._page_rect(), Qt.AspectRatioMode.KeepAspectRatio)
        self.zoom_changed.emit(self._scale())
        self._refresh_pen_cursor()
        self._sync_selection_overlay()

    def zoom_to_100_percent(self) -> None:
        """100% zoom: 1 scene unit per view pixel, keeping the current
        view centre fixed so the page doesn't jump to its origin."""
        center = self.mapToScene(self.viewport().rect().center())
        self.resetTransform()
        self.centerOn(center)
        self.zoom_changed.emit(self._scale())
        self._refresh_pen_cursor()
        self._sync_selection_overlay()

    def delete_selection(self) -> None:
        strokes = [self._page.get_stroke(sid) for sid in self._selected]
        strokes = [s for s in strokes if s is not None]
        texts = [self._page.get_text(tid) for tid in self._selected]
        texts = [t for t in texts if t is not None]
        images = [self._page.get_image(iid) for iid in self._selected]
        images = [i for i in images if i is not None]
        if not strokes and not texts and not images:
            return
        self._selected.clear()
        self.selection_changed.emit(0)
        self._sync_selection_overlay()
        stack = self._undo_stack
        commands = []
        if strokes:
            commands.append(RemoveStrokesCommand(
                self._page, strokes, self._on_stroke_added, self._on_stroke_removed,
                "Delete selection"))
        if texts:
            commands.append(RemoveTextsCommand(
                self._page, texts, self._on_text_added, self._on_text_removed,
                "Delete selection"))
        if images:
            commands.append(RemoveImagesCommand(
                self._page, images, self._on_image_added, self._on_image_removed,
                "Delete selection"))
        if len(commands) == 1:
            stack.push(commands[0])
        else:
            stack.beginMacro("Delete selection")
            for cmd in commands:
                stack.push(cmd)
            stack.endMacro()

    def select_all(self) -> None:
        """Select every stroke, text block, and image on the current page."""
        all_ids = {s.id for s in self._page.strokes}
        all_ids |= {t.id for t in self._page.texts}
        all_ids |= {i.id for i in self._page.images}
        self._apply_selection(all_ids)

    def replace_strokes_with_text(self, stroke_ids: list[str],
                                  block: TextBlock) -> bool:
        """OCR replace-in-place: remove ``stroke_ids`` (all must still be on
        the current page) and insert ``block`` as one macro undo step, then
        select the new block. False = nothing changed (stale selection)."""
        strokes = [self._page.get_stroke(sid) for sid in stroke_ids]
        if not strokes or any(s is None for s in strokes):
            return False
        self._commit_text_edit()
        self._sel_cancel()
        stack = self._undo_stack
        stack.beginMacro("Replace handwriting with text")
        stack.push(RemoveStrokesCommand(
            self._page, strokes, self._on_stroke_added,
            self._on_stroke_removed, "Replace handwriting with text"))
        stack.push(AddTextCommand(
            self._page, block, self._on_text_added, self._on_text_removed))
        stack.endMacro()
        self._apply_selection({block.id})
        return True

    def place_ocr_blocks(self, text_blocks: list[TextBlock],
                         image_blocks: list[ImageBlock],
                         remove_stroke_ids: list[str] | None = None,
                         label: str = "Insert recognized text") -> bool:
        """Insert OCR text/image blocks as one undo macro, optionally
        removing the source strokes first (replace-in-place). False
        when a stroke to remove is no longer on the page."""
        remove_stroke_ids = remove_stroke_ids or []
        strokes = [self._page.get_stroke(sid) for sid in remove_stroke_ids]
        if any(s is None for s in strokes):
            return False
        if not text_blocks and not image_blocks and not strokes:
            return False
        self._commit_text_edit()
        self._sel_cancel()
        stack = self._undo_stack
        stack.beginMacro(label)
        if strokes:
            stack.push(RemoveStrokesCommand(
                self._page, strokes, self._on_stroke_added,
                self._on_stroke_removed, label))
        for block in text_blocks:
            stack.push(AddTextCommand(
                self._page, block, self._on_text_added, self._on_text_removed))
        for block in image_blocks:
            stack.push(AddImageCommand(
                self._page, block, self._on_image_added, self._on_image_removed))
        stack.endMacro()
        placed = {b.id for b in text_blocks} | {b.id for b in image_blocks}
        if placed:
            self._apply_selection(placed)
        return True

    def update_image_block(self, before: ImageBlock, after: ImageBlock) -> None:
        """Apply a re-edit (e.g. new LaTeX) as one undo step."""
        self._undo_stack.push(UpdateImageCommand(
            self._page, before, after, self._on_image_changed))

    def insert_image_block(self, block: ImageBlock) -> None:
        """Place an image block (e.g. pasted photo) as one undo step."""
        self._commit_text_edit()
        self._sel_cancel()
        self._undo_stack.push(AddImageCommand(
            self._page, block, self._on_image_added, self._on_image_removed))
        self._apply_selection({block.id})

    def reveal_element(self, element_id: str) -> bool:
        """Select an element on the current page and centre it (search)."""
        item = (self._items.get(element_id) or self._text_items.get(element_id)
                or self._image_items.get(element_id))
        if item is None:
            return False
        self._apply_selection({element_id})
        self.centerOn(item.sceneBoundingRect().center())
        return True

    @contextmanager
    def _without_selection_chrome(self):
        """Hide selection highlights/overlay for the duration of an export."""
        was_selected = set(self._selected)
        for sid in was_selected:  # highlights must not leak into the export
            if item := self._items.get(sid):
                item.set_highlighted(False)
            if titem := self._text_items.get(sid):
                titem.set_highlighted(False)
            if iitem := self._image_items.get(sid):
                iitem.set_highlighted(False)
        overlay = [i for i in (self._sel_box_item, self._sel_handle_item)
                   if i is not None]
        for item in overlay:  # selection chrome must not leak into export
            item.setVisible(False)
        try:
            yield
        finally:
            for item in overlay:
                item.setVisible(True)
            for sid in was_selected:
                if item := self._items.get(sid):
                    item.set_highlighted(True)
                if titem := self._text_items.get(sid):
                    titem.set_highlighted(True)

    def export_png(self, path: str) -> None:
        with self._without_selection_chrome():
            render_png_to_file(self._scene, self._page_rect(), path, scale=2.0)

    def export_pdf_current(self, path: str) -> None:
        """Vector PDF of the page currently on screen (live scene)."""
        with self._without_selection_chrome():
            render_pdf_to_file([(self._scene, self._page_rect())], path)

    def export_svg_current(self, path: str) -> None:
        """SVG of the page currently on screen (live scene)."""
        with self._without_selection_chrome():
            export_svg(self._scene, self._page_rect(), path)

    def export_svg_all(self, pages, path: str) -> list:
        """One SVG file per page (see io/svg_export); returns paths."""
        scenes = [(self._scene_for_page(page),
                   QRectF(0, 0, page.width, page.height)) for page in pages]
        return export_svg_pages(scenes, path)

    def export_pdf_all(self, pages, path: str) -> None:
        """Vector PDF with one page per model Page, in document order.

        Builds a throwaway scene per page so the live canvas, selection
        and undo stack are untouched (no cycling through set_page()).
        Single-page size comes from each page's own rect.
        """
        scenes = [(self._scene_for_page(page),
                   QRectF(0, 0, page.width, page.height)) for page in pages]
        render_pdf_to_file(scenes, path)

    def _scene_for_page(self, page: Page) -> QGraphicsScene:
        """Throwaway scene rendering one model Page (background/template
        included). Used by PDF export and page thumbnails."""
        scene = QGraphicsScene()
        add_page_background(scene, page, border=False)
        for stroke in page.strokes:
            scene.addItem(StrokeItem(stroke, highlighted=False,
                                     settings=self._settings))
        for block in page.texts:
            item = TextItem(block, page.width, highlighted=False)
            item.setZValue(1)
            scene.addItem(item)
        for block in page.images:
            item = ImageItem(block, highlighted=False)
            item.setZValue(1)
            scene.addItem(item)
        return scene

    def render_thumbnail(self, page: Page, width: int = 248) -> "QPixmap":
        """Small pixmap of a whole page, for the page sidebar."""
        from PySide6.QtGui import QImage, QPainter, QPixmap
        height = max(1, round(width * page.height / max(page.width, 1.0)))
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        try:
            self._scene_for_page(page).render(
                painter, QRectF(0, 0, width, height),
                QRectF(0, 0, page.width, page.height))
        finally:
            painter.end()
        return QPixmap.fromImage(image)

    # ------------------------------------------------------- scene syncing
    def _page_rect(self) -> QRectF:
        return QRectF(0, 0, self._page.width, self._page.height)

    def _page_contains(self, point: Point) -> bool:
        """Return True if *point* lies inside the page rect (0,0,w,h)."""
        rect = self._page_rect()
        return rect.contains(point.x, point.y)

    def _clamp_to_page(self, point: Point) -> Point:
        """Nearest point inside the page rect (shape drags clamp to the
        page edge instead of freezing like the marquee tools)."""
        return Point(min(max(point.x, 0.0), self._page.width),
                     min(max(point.y, 0.0), self._page.height),
                     point.pressure, point.timestamp)

    def _rebuild_scene(self) -> None:
        self._scene.clear()
        self._items.clear()
        self._text_items.clear()
        self._image_items.clear()
        add_page_background(self._scene, self._page, border=True)
        for stroke in self._page.strokes:
            self._on_stroke_added(stroke)
        for block in self._page.texts:
            self._on_text_added(block)
        for block in self._page.images:
            self._on_image_added(block)

    # ------------------------------------------------------------- settings
    def _make_input_filter(self):
        s = self._settings
        if not s.input_filter_enabled or s.input_filter_kind == "off":
            return PassthroughFilter()
        if s.input_filter_kind == "ema":
            return EMAFilter2D(s.ema_alpha)
        return OneEuroFilter2D(s.one_euro_min_cutoff, s.one_euro_beta,
                               s.one_euro_d_cutoff)

    def set_render_smoothing(self, enabled: bool) -> None:
        self._settings.render_smoothing = enabled
        for item in self._items.values():
            item.rebuild()
        if self._live_item is not None:
            self._live_item.rebuild()

    def set_input_filter_enabled(self, enabled: bool) -> None:
        self._settings.input_filter_enabled = enabled
        if enabled and self._settings.input_filter_kind == "off":
            self._settings.input_filter_kind = "one_euro"  # restore last algorithm
        self._input_filter = self._make_input_filter()  # takes effect next stroke

    def refresh_cursor(self) -> None:
        self.set_tool(self._tool)  # regenerates the cursor for the active tool

    def apply_settings(self) -> None:
        """Preferences dialog accepted: rebuild filter, cursor, and items."""
        self._settings.validate()
        self._pen_size = min(20.0, max(0.5, float(self._settings.pen_size)))
        self._pen_style = self._settings.pen_style if hasattr(self._settings, "pen_style") else "solid"
        self._input_filter = self._make_input_filter()
        self.refresh_cursor()
        for item in self._items.values():
            item.rebuild()
        if self._live_item is not None:
            self._live_item.rebuild()

    def _on_stroke_added(self, stroke: Stroke) -> None:
        if stroke.id in self._items:
            return
        item = StrokeItem(stroke, highlighted=stroke.id in self._selected,
                          settings=self._settings)
        self._items[stroke.id] = item
        self._scene.addItem(item)

    def _on_stroke_removed(self, stroke: Stroke) -> None:
        if item := self._items.pop(stroke.id, None):
            self._scene.removeItem(item)

    def _apply_selection(self, new_selected: set[str]) -> None:
        for sid in self._selected - new_selected:
            if item := self._items.get(sid):
                item.set_highlighted(False)
            if titem := self._text_items.get(sid):
                titem.set_highlighted(False)
            if iitem := self._image_items.get(sid):
                iitem.set_highlighted(False)
        self._selected = set(new_selected)
        for sid in self._selected:
            if item := self._items.get(sid):
                item.set_highlighted(True)
            if titem := self._text_items.get(sid):
                titem.set_highlighted(True)
            if iitem := self._image_items.get(sid):
                iitem.set_highlighted(True)
            if iitem := self._image_items.get(sid):
                iitem.set_highlighted(True)
        self.selection_changed.emit(len(self._selected))
        self._sync_selection_overlay()

    # ------------------------------------------- selection move / rotate
    # With the Lasso tool active a selection shows a bounding box plus a
    # rotate handle above it. Pressing inside the box drags (moves) the
    # whole selection; pressing the handle rotates the strokes around the
    # box centre (typed text stays put — TextBlock has no rotation yet).
    # Live preview offsets/transforms the scene items only; the model is
    # baked on release as a single undo step (points are immutable copies).

    def _px_to_scene(self, px: float) -> float:
        scale = self._scale()
        return px / scale if scale > 0 else px

    def _selection_rect(self) -> QRectF | None:
        """Scene rect around the selection's ink/text, padded on screen."""
        rect: QRectF | None = None
        for stroke in self.selected_strokes():
            bounds = points_bounds(stroke.points)
            if bounds is None:
                continue
            r = QRectF(bounds[0], bounds[1],
                       bounds[2] - bounds[0], bounds[3] - bounds[1])
            rect = r if rect is None else rect.united(r)
        for block in self.selected_texts():
            if item := self._text_items.get(block.id):
                r = item.sceneBoundingRect()
                rect = r if rect is None else rect.united(r)
        for block in self.selected_images():
            if item := self._image_items.get(block.id):
                r = item.sceneBoundingRect()
                rect = r if rect is None else rect.united(r)
        if rect is None:
            return None
        pad = self._px_to_scene(SEL_BOX_PAD_PX)
        return rect.adjusted(-pad, -pad, pad, pad)

    def _handle_geometry(self, rect: QRectF) -> tuple[float, float, float]:
        """(centre_x, centre_y, radius) of the rotate handle, scene units."""
        return (rect.center().x(),
                rect.top() - self._px_to_scene(SEL_HANDLE_GAP_PX),
                self._px_to_scene(SEL_HANDLE_RADIUS_PX))

    def _remove_selection_overlay(self) -> None:
        for item in (self._sel_box_item, self._sel_handle_item):
            if item is not None and item.scene() is not None:
                self._scene.removeItem(item)
        self._sel_box_item = self._sel_handle_item = None

    def _sync_selection_overlay(self) -> None:
        """(Re)draw box+handle for the current selection. Select tools
        only, so the box never shows under the pen/eraser tools."""
        self._remove_selection_overlay()
        if self._tool not in SELECT_TOOLS or not self._selected:
            return
        rect = self._selection_rect()
        if rect is None:
            return
        pen = QPen(QColor(0x1E90FF))
        pen.setCosmetic(True)
        box = QGraphicsRectItem(rect)
        box.setPen(pen)
        box.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        box.setZValue(5)
        self._scene.addItem(box)
        self._sel_box_item = box
        if self.selected_strokes():  # rotation applies to strokes only
            hx, hy, hr = self._handle_geometry(rect)
            handle = QGraphicsEllipseItem(hx - hr, hy - hr, 2 * hr, 2 * hr)
            handle.setPen(pen)
            handle.setBrush(QBrush(QColor(0xFFFFFF)))
            handle.setZValue(6)
            self._scene.addItem(handle)
            self._sel_handle_item = handle

    def _object_at(self, point: Point) -> str | None:
        """Topmost object under *point*: images/texts by bounding rect,
        strokes by ink-proximity (screen-space tolerance)."""
        tol = self._px_to_scene(CLICK_HIT_TOLERANCE_PX)
        for block in reversed(self._page.images):
            if (item := self._image_items.get(block.id)) is not None \
                    and item.sceneBoundingRect().contains(point.x, point.y):
                return block.id
        for block in reversed(self._page.texts):
            if (item := self._text_items.get(block.id)) is not None \
                    and item.sceneBoundingRect().contains(point.x, point.y):
                return block.id
        candidates = {s.id for s in self._spatial_index().candidates_at(
            point.x, point.y, tol)}
        for stroke in reversed(self._page.strokes):
            if stroke.id in candidates and stroke_hit_by_eraser(stroke, point, tol):
                return stroke.id
        return None

    def _sel_press(self, point: Point, source: str, modifiers=None) -> bool:
        """Start a selection move/rotate drag when the press lands on the
        handle or inside the selection box; a press directly on an object
        selects it first (Shift/Ctrl toggles it in/out of the selection).
        False -> caller starts a new marquee (lasso / rect / ellipse)."""
        # Gate selection to the page rect; ignore presses outside.
        if not self._page_contains(point):
            return False
        if self._tool not in SELECT_TOOLS or self._editing_item is not None:
            return False
        kind = None
        rect = self._selection_rect() if self._selected else None
        if rect is not None and self._sel_handle_item is not None:
            hx, hy, hr = self._handle_geometry(rect)
            hit_r = hr + self._px_to_scene(SEL_HIT_TOLERANCE_PX)
            if (point.x - hx) ** 2 + (point.y - hy) ** 2 <= hit_r ** 2:
                kind = "rotate"
        if kind is None:
            hit_id = self._object_at(point)
            additive = modifiers is not None and bool(modifiers & (
                Qt.KeyboardModifier.ShiftModifier
                | Qt.KeyboardModifier.ControlModifier))
            if hit_id is not None and additive:
                new_selected = set(self._selected)
                if hit_id in new_selected:
                    new_selected.discard(hit_id)
                    self._apply_selection(new_selected)
                    return True  # toggled off; handled, but no drag to start
                new_selected.add(hit_id)
                self._apply_selection(new_selected)
                kind = "move"
            elif hit_id is not None and hit_id not in self._selected:
                self._apply_selection({hit_id})
                kind = "move"
            elif rect is not None:
                tol = self._px_to_scene(SEL_HIT_TOLERANCE_PX)
                if rect.adjusted(-tol, -tol, tol, tol).contains(point.x, point.y):
                    kind = "move"
        if kind is None:
            return False
        rect = self._selection_rect()
        if rect is None:
            return False
        center = rect.center()
        drag_strokes = list(self.selected_strokes())
        drag_texts = list(self.selected_texts())
        drag_images = list(self.selected_images())
        # Compute the overall bounds of the selected content so the move
        # drag can be clamped to keep the selection inside the page rect.
        bounds = None
        for s in drag_strokes:
            sb = points_bounds(s.points)
            if sb:
                bounds = sb if bounds is None else (
                    min(bounds[0], sb[0]), min(bounds[1], sb[1]),
                    max(bounds[2], sb[2]), max(bounds[3], sb[3]))
        for t in drag_texts:
            item = self._text_items.get(t.id)
            if item is not None:
                r = item.sceneBoundingRect()
                tb = (r.left(), r.top(), r.right(), r.bottom())
                bounds = tb if bounds is None else (
                    min(bounds[0], tb[0]), min(bounds[1], tb[1]),
                    max(bounds[2], tb[2]), max(bounds[3], tb[3]))
        for i in drag_images:
            item = self._image_items.get(i.id)
            if item is not None:
                r = item.sceneBoundingRect()
                ib = (r.left(), r.top(), r.right(), r.bottom())
                bounds = ib if bounds is None else (
                    min(bounds[0], ib[0]), min(bounds[1], ib[1]),
                    max(bounds[2], ib[2]), max(bounds[3], ib[3]))

        self._sel_drag = {
            "kind": kind, "source": source, "start": point,
            "strokes": {s.id: s.copy() for s in drag_strokes},
            "texts": {t.id: t.copy() for t in drag_texts},
            "images": {i.id: i.copy() for i in drag_images},
            "bounds": bounds,  # (min_x, min_y, max_x, max_y) or None
            "center": (center.x(), center.y()),
            "start_angle": math.degrees(math.atan2(point.y - center.y(),
                                                   point.x - center.x())),
            "dx": 0.0, "dy": 0.0, "angle": 0.0, "moved": False,
        }
        return True

    def _sel_move(self, point: Point, modifiers=None) -> bool:
        drag = self._sel_drag
        if drag is None:
            return False
        if drag["kind"] == "move":
            dx = point.x - drag["start"].x
            dy = point.y - drag["start"].y
            if not drag["moved"] and dx * dx + dy * dy < SEL_MOVE_THRESHOLD_SQ:
                return True
            drag["moved"] = True
            # Clamp the delta so the whole selection stays within the page.
            bounds = drag.get("bounds")
            page_rect = self._page_rect()
            if bounds is not None:
                min_x, min_y, max_x, max_y = bounds
                dx = max(page_rect.left() - min_x,
                         min(dx, page_rect.right() - max_x))
                dy = max(page_rect.top() - min_y,
                         min(dy, page_rect.bottom() - max_y))
            drag["dx"], drag["dy"] = dx, dy
            for sid in drag["strokes"]:
                if item := self._items.get(sid):
                    item.setPos(dx, dy)
            for tid, orig in drag["texts"].items():
                if titem := self._text_items.get(tid):
                    titem.setPos(orig.x + dx, orig.y + dy)
            for iid, orig in drag.get("images", {}).items():
                if iitem := self._image_items.get(iid):
                    iitem.setPos(orig.x + dx, orig.y + dy)
            for overlay in (self._sel_box_item, self._sel_handle_item):
                if overlay is not None:
                    overlay.setPos(dx, dy)
        else:  # rotate
            cx, cy = drag["center"]
            angle = math.degrees(math.atan2(point.y - cy, point.x - cx)) \
                - drag["start_angle"]
            angle = (angle + 180.0) % 360.0 - 180.0
            if modifiers is not None and modifiers & Qt.KeyboardModifier.ShiftModifier:
                angle = snap_angle(angle, 15.0)
            drag["angle"] = angle
            drag["moved"] = abs(angle) >= SEL_ROTATE_THRESHOLD_DEG
            transform = QTransform().translate(cx, cy).rotate(angle).translate(-cx, -cy)
            for sid in drag["strokes"]:
                if item := self._items.get(sid):
                    item.setTransform(transform)
            for overlay in (self._sel_box_item, self._sel_handle_item):
                if overlay is not None:
                    overlay.setTransform(transform)
        return True

    def _sel_reset_preview(self) -> None:
        drag = self._sel_drag
        if drag is None:
            return
        for sid in drag["strokes"]:
            if item := self._items.get(sid):
                item.setPos(0.0, 0.0)
                item.setTransform(QTransform())
        for tid, orig in drag["texts"].items():
            if titem := self._text_items.get(tid):
                titem.setPos(orig.x, orig.y)
        for iid, orig in drag.get("images", {}).items():
            if iitem := self._image_items.get(iid):
                iitem.setPos(orig.x, orig.y)
        for overlay in (self._sel_box_item, self._sel_handle_item):
            if overlay is not None:
                overlay.setPos(0.0, 0.0)
                overlay.setTransform(QTransform())

    def _sel_cancel(self) -> None:
        if self._sel_drag is None:
            return
        self._sel_reset_preview()
        self._sel_drag = None
        self._sync_selection_overlay()

    def _sel_release(self, point: Point | None = None, modifiers=None) -> bool:
        """Bake the drag into the model as one undo step. ``point=None``
        (tablet lost proximity / missed release) commits the last preview."""
        if self._sel_drag is None:
            return False
        if point is not None:
            self._sel_move(point, modifiers)
        drag = self._sel_drag
        self._sel_reset_preview()
        self._sel_drag = None
        if drag["moved"]:
            commands = []
            if drag["kind"] == "move":
                dx, dy = drag["dx"], drag["dy"]
                before = list(drag["strokes"].values())
                after = []
                for orig in before:
                    moved = orig.copy()
                    moved.points = translate_points(orig.points, dx, dy)
                    after.append(moved)
                if after:
                    commands.append(UpdateStrokesCommand(
                        self._page, before, after, self._on_stroke_changed,
                        "Move selection"))
                for orig in drag["texts"].values():
                    moved = orig.copy()
                    moved.x, moved.y = orig.x + dx, orig.y + dy
                    commands.append(UpdateTextCommand(
                        self._page, orig.copy(), moved, self._on_text_changed))
                for orig in drag.get("images", {}).values():
                    moved = orig.copy()
                    moved.x, moved.y = orig.x + dx, orig.y + dy
                    commands.append(UpdateImageCommand(
                        self._page, orig.copy(), moved, self._on_image_changed))
                label = "Move selection"
            else:
                cx, cy = drag["center"]
                before = list(drag["strokes"].values())
                after = []
                for orig in before:
                    rotated = orig.copy()
                    rotated.points = rotate_points(orig.points, cx, cy,
                                                   drag["angle"])
                    after.append(rotated)
                if after:
                    commands.append(UpdateStrokesCommand(
                        self._page, before, after, self._on_stroke_changed,
                        "Rotate selection"))
                label = "Rotate selection"
            if len(commands) == 1:
                self._undo_stack.push(commands[0])
            elif commands:
                stack = self._undo_stack
                stack.beginMacro(label)
                for cmd in commands:
                    stack.push(cmd)
                stack.endMacro()
        self._sync_selection_overlay()
        return True

    def _on_stroke_changed(self, stroke: Stroke) -> None:
        if item := self._items.get(stroke.id):
            item.rebuild()

    # ---------------------------------------------------------- nudge
    def _nudge_selection(self, dx: float, dy: float) -> None:
        """Move the current selection by (dx, dy), clamped to page bounds,
        and commit as one undo step."""
        if not self._selected:
            return

        page_rect = self._page_rect()

        # Compute overall bounds of the selection for clamping.
        bounds = None
        for s in self.selected_strokes():
            sb = points_bounds(s.points)
            if sb:
                bounds = (
                    sb
                    if bounds is None
                    else (
                        min(bounds[0], sb[0]),
                        min(bounds[1], sb[1]),
                        max(bounds[2], sb[2]),
                        max(bounds[3], sb[3]),
                    )
                )
        for t in self.selected_texts():
            item = self._text_items.get(t.id)
            if item is not None:
                r = item.sceneBoundingRect()
                tb = (r.left(), r.top(), r.right(), r.bottom())
                bounds = (
                    tb
                    if bounds is None
                    else (
                        min(bounds[0], tb[0]),
                        min(bounds[1], tb[1]),
                        max(bounds[2], tb[2]),
                        max(bounds[3], tb[3]),
                    )
                )
        for i in self.selected_images():
            item = self._image_items.get(i.id)
            if item is not None:
                r = item.sceneBoundingRect()
                ib = (r.left(), r.top(), r.right(), r.bottom())
                bounds = (
                    ib
                    if bounds is None
                    else (
                        min(bounds[0], ib[0]),
                        min(bounds[1], ib[1]),
                        max(bounds[2], ib[2]),
                        max(bounds[3], ib[3]),
                    )
                )

        if bounds is not None:
            min_x, min_y, max_x, max_y = bounds
            dx = max(page_rect.left() - min_x, min(dx, page_rect.right() - max_x))
            dy = max(page_rect.top() - min_y, min(dy, page_rect.bottom() - max_y))

        if dx == 0.0 and dy == 0.0:
            return

        stack = self._undo_stack
        commands = []

        # Strokes: translate points, reset visual offset so model drives position.
        before_strokes: list[Stroke] = []
        after_strokes: list[Stroke] = []
        for sid in sorted(self._selected):
            s = self._page.get_stroke(sid)
            if s is None:
                continue
            before_strokes.append(s)
            moved = s.copy()
            moved.points = translate_points(s.points, dx, dy)
            after_strokes.append(moved)
            if item := self._items.get(sid):
                item.setPos(0.0, 0.0)
        if after_strokes:
            commands.append(
                UpdateStrokesCommand(
                    self._page, before_strokes, after_strokes,
                    self._on_stroke_changed, "Nudge selection",
                )
            )

        # Texts: move block origin and visual item.
        for tid in sorted(self._selected):
            t = self._page.get_text(tid)
            if t is None:
                continue
            before = t.copy()
            after = t.copy()
            after.x += dx
            after.y += dy
            commands.append(
                UpdateTextCommand(
                    self._page, before, after, self._on_text_changed
                )
            )
            if titem := self._text_items.get(tid):
                titem.setPos(titem.pos().x() + dx, titem.pos().y() + dy)

        # Images: move block origin and visual item.
        for iid in sorted(self._selected):
            im = self._page.get_image(iid)
            if im is None:
                continue
            before = im.copy()
            after = im.copy()
            after.x += dx
            after.y += dy
            commands.append(
                UpdateImageCommand(
                    self._page, before, after, self._on_image_changed
                )
            )
            if iitem := self._image_items.get(iid):
                iitem.setPos(iitem.pos().x() + dx, iitem.pos().y() + dy)

        if commands:
            if len(commands) == 1:
                stack.push(commands[0])
            else:
                stack.beginMacro("Nudge selection")
                for cmd in commands:
                    stack.push(cmd)
                stack.endMacro()

        self._sync_selection_overlay()

    # ---------------------------------------------------------- copy/paste
    def _selection_payload(self) -> str:
        """Serialize the current selection to a JSON string."""
        payload: dict = {"strokes": [], "texts": [], "images": []}
        for s in self.selected_strokes():
            payload["strokes"].append(s.to_dict())
        for t in self.selected_texts():
            payload["texts"].append(t.to_dict())
        for i in self.selected_images():
            payload["images"].append(i.to_dict())
        return json.dumps(payload)

    @staticmethod
    def _offset_points(points: list[Point], dx: float, dy: float) -> list[Point]:
        return [Point(p.x + dx, p.y + dy, p.pressure, p.timestamp) for p in points]

    def paste_selection(self, offset: tuple[float, float] | None = None) -> None:
        """Paste a previously copied selection, offset by ``offset`` scene
        units, generating fresh IDs for everything. ``offset`` defaults to
        (20, 20) when called from a menu/shortcut (which passes a bool)."""
        if not isinstance(offset, (tuple, list)):
            offset = (20.0, 20.0)
        dx, dy = offset
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        if not mime or not mime.hasText():
            return
        try:
            payload = json.loads(mime.text())
        except (json.JSONDecodeError, ValueError):
            return

        stack = self._undo_stack
        commands = []

        # Strokes: new IDs, translated points.
        new_strokes = []
        for sd in payload.get("strokes", []):
            stroke = Stroke.from_dict(sd)
            stroke.id = uuid.uuid4().hex
            stroke.points = self._offset_points(stroke.points, dx, dy)
            new_strokes.append(stroke)
            self._page.add_stroke(stroke)
            commands.append(
                AddStrokeCommand(
                    self._page, stroke, self._on_stroke_added,
                    self._on_stroke_removed,
                )
            )

        # Texts: new IDs, translated origin.
        new_texts = []
        for td in payload.get("texts", []):
            block = TextBlock.from_dict(td)
            block.id = uuid.uuid4().hex
            block.x += dx
            block.y += dy
            new_texts.append(block)
            self._page.add_text(block)
            commands.append(
                AddTextCommand(
                    self._page, block, self._on_text_added,
                    self._on_text_removed,
                )
            )

        # Images: new IDs, translated origin.
        new_images = []
        for id_ in payload.get("images", []):
            block = ImageBlock.from_dict(id_)
            block.id = uuid.uuid4().hex
            block.x += dx
            block.y += dy
            new_images.append(block)
            self._page.add_image(block)
            commands.append(
                AddImageCommand(
                    self._page, block, self._on_image_added,
                    self._on_image_removed,
                )
            )

        if commands:
            if len(commands) == 1:
                stack.push(commands[0])
            else:
                stack.beginMacro("Paste selection")
                for cmd in commands:
                    stack.push(cmd)
                stack.endMacro()

        # Select the newly pasted content.
        new_ids = {s.id for s in new_strokes} | {t.id for t in new_texts} | {
            i.id for i in new_images
        }
        self._apply_selection(new_ids)
        self._dirty = True

    def copy_selection(self) -> None:
        """Copy the current selection to the clipboard as JSON."""
        if not self._selected:
            return
        QApplication.clipboard().setText(self._selection_payload())

    def cut_selection(self) -> None:
        """Copy the current selection to the clipboard, then delete it."""
        if not self._selected:
            return
        self.copy_selection()
        self.delete_selection()

    # ---------------------------------------------------------- edit strokes
    def recolor_selection(self, color: str) -> None:
        """Change the color of all selected strokes, as one undo step."""
        strokes = [self._page.get_stroke(sid) for sid in self._selected]
        strokes = [s for s in strokes if s is not None]
        if not strokes:
            return
        before = [s.copy() for s in strokes]
        after = []
        for s in strokes:
            moved = s.copy()
            moved.color = color
            after.append(moved)
        stack = self._undo_stack
        if len(after) == 1:
            stack.push(
                UpdateStrokesCommand(
                    self._page, before, after, self._on_stroke_changed,
                    "Recolor selection",
                )
            )
        else:
            stack.beginMacro("Recolor selection")
            for b, a in zip(before, after):
                stack.push(
                    UpdateStrokesCommand(
                        self._page, [b], [a], self._on_stroke_changed,
                        "Recolor selection",
                    )
                )
            stack.endMacro()
        self._dirty = True

    def resize_selection(self, base_width: float) -> None:
        """Change the base width of all selected strokes, as one undo step."""
        strokes = [self._page.get_stroke(sid) for sid in self._selected]
        strokes = [s for s in strokes if s is not None]
        if not strokes:
            return
        before = [s.copy() for s in strokes]
        after = []
        for s in strokes:
            moved = s.copy()
            moved.base_width = base_width
            after.append(moved)
        stack = self._undo_stack
        if len(after) == 1:
            stack.push(
                UpdateStrokesCommand(
                    self._page, before, after, self._on_stroke_changed,
                    "Resize selection",
                )
            )
        else:
            stack.beginMacro("Resize selection")
            for b, a in zip(before, after):
                stack.push(
                    UpdateStrokesCommand(
                        self._page, [b], [a], self._on_stroke_changed,
                        "Resize selection",
                    )
                )
            stack.endMacro()
        self._dirty = True

    def opacity_selection(self, opacity: float) -> None:
        """Change the opacity of all selected strokes, as one undo step."""
        strokes = [self._page.get_stroke(sid) for sid in self._selected]
        strokes = [s for s in strokes if s is not None]
        if not strokes:
            return
        before = [s.copy() for s in strokes]
        after = []
        for s in strokes:
            moved = s.copy()
            moved.opacity = opacity
            after.append(moved)
        stack = self._undo_stack
        if len(after) == 1:
            stack.push(
                UpdateStrokesCommand(
                    self._page, before, after, self._on_stroke_changed,
                    "Opacity selection",
                )
            )
        else:
            stack.beginMacro("Opacity selection")
            for b, a in zip(before, after):
                stack.push(
                    UpdateStrokesCommand(
                        self._page, [b], [a], self._on_stroke_changed,
                        "Opacity selection",
                    )
                )
            stack.endMacro()
        self._dirty = True

    def style_selection(self, style: str) -> None:
        """Change the line style of all selected strokes, as one undo step."""
        strokes = [self._page.get_stroke(sid) for sid in self._selected]
        strokes = [s for s in strokes if s is not None]
        if not strokes:
            return
        before = [s.copy() for s in strokes]
        after = []
        for s in strokes:
            moved = s.copy()
            moved.style = style
            after.append(moved)
        stack = self._undo_stack
        if len(after) == 1:
            stack.push(
                UpdateStrokesCommand(
                    self._page, before, after, self._on_stroke_changed,
                    "Style selection",
                )
            )
        else:
            stack.beginMacro("Style selection")
            for b, a in zip(before, after):
                stack.push(
                    UpdateStrokesCommand(
                        self._page, [b], [a], self._on_stroke_changed,
                        "Style selection",
                    )
                )
            stack.endMacro()
        self._dirty = True

    def duplicate_selection(self) -> None:
        """Duplicate the current selection with a small offset (Ctrl+D)."""
        if not self._selected:
            return
        self.copy_selection()
        self.paste_selection(offset=(20.0, 20.0))

    # ---------------------------------------------------------- alignment
    def _item_bounds(self, item_id: str) -> tuple[float, float, float, float] | None:
        """Bounding box (min_x, min_y, max_x, max_y) of a selected item."""
        s = self._page.get_stroke(item_id)
        if s is not None:
            return points_bounds(s.points)
        t = self._page.get_text(item_id)
        if t is not None:
            item = self._text_items.get(t.id)
            if item is not None:
                r = item.sceneBoundingRect()
                return (r.left(), r.top(), r.right(), r.bottom())
            return (t.x, t.y, t.x, t.y)
        im = self._page.get_image(item_id)
        if im is not None:
            return (im.x, im.y, im.x + im.width, im.y + im.height)
        return None

    def align_selection(self, mode: str) -> None:
        """Align selected items. mode in {left, center, right, top, middle, bottom}."""
        if not self._selected:
            return
        # Compute group bounds.
        all_bounds = [self._item_bounds(sid) for sid in self._selected]
        all_bounds = [b for b in all_bounds if b is not None]
        if not all_bounds:
            return
        group_min_x = min(b[0] for b in all_bounds)
        group_max_x = max(b[2] for b in all_bounds)
        group_min_y = min(b[1] for b in all_bounds)
        group_max_y = max(b[3] for b in all_bounds)
        group_cx = (group_min_x + group_max_x) / 2.0
        group_cy = (group_min_y + group_max_y) / 2.0

        stack = self._undo_stack
        commands = []

        for sid in sorted(self._selected):
            b = self._item_bounds(sid)
            if b is None:
                continue
            min_x, min_y, max_x, max_y = b
            cx = (min_x + max_x) / 2.0
            cy = (min_y + max_y) / 2.0

            if mode == "left":
                dx, dy = group_min_x - min_x, 0.0
            elif mode == "center":
                dx, dy = group_cx - cx, 0.0
            elif mode == "right":
                dx, dy = group_max_x - max_x, 0.0
            elif mode == "top":
                dx, dy = 0.0, group_min_y - min_y
            elif mode == "middle":
                dx, dy = 0.0, group_cy - cy
            elif mode == "bottom":
                dx, dy = 0.0, group_max_y - max_y
            else:
                continue

            # Apply to strokes.
            s = self._page.get_stroke(sid)
            if s is not None:
                before = s.copy()
                after = s.copy()
                after.points = translate_points(s.points, dx, dy)
                commands.append(
                    UpdateStrokesCommand(
                        self._page, [before], [after], self._on_stroke_changed,
                        f"Align {mode}",
                    )
                )
                if item := self._items.get(sid):
                    item.setPos(0.0, 0.0)
                continue

            # Apply to texts.
            t = self._page.get_text(sid)
            if t is not None:
                before = t.copy()
                after = t.copy()
                after.x += dx
                after.y += dy
                commands.append(
                    UpdateTextCommand(
                        self._page, before, after, self._on_text_changed
                    )
                )
                if titem := self._text_items.get(sid):
                    titem.setPos(titem.pos().x() + dx, titem.pos().y() + dy)
                continue

            # Apply to images.
            im = self._page.get_image(sid)
            if im is not None:
                before = im.copy()
                after = im.copy()
                after.x += dx
                after.y += dy
                commands.append(
                    UpdateImageCommand(
                        self._page, before, after, self._on_image_changed
                    )
                )
                if iitem := self._image_items.get(sid):
                    iitem.setPos(iitem.pos().x() + dx, iitem.pos().y() + dy)
                continue

        if commands:
            if len(commands) == 1:
                stack.push(commands[0])
            else:
                stack.beginMacro(f"Align {mode}")
                for cmd in commands:
                    stack.push(cmd)
                stack.endMacro()
        self._sync_selection_overlay()
        self._dirty = True

    def resize_image(self, image_id: str, width: float, height: float) -> None:
        """Resize an image block, as one undo step."""
        block = self._page.get_image(image_id)
        if block is None:
            return
        before = block.copy()
        after = block.copy()
        after.width = width
        after.height = height
        stack = self._undo_stack
        stack.push(
            UpdateImageCommand(
                self._page, before, after, self._on_image_changed
            )
        )
        self._dirty = True

    def rotate_image(self, image_id: str, angle: float) -> None:
        """Rotate an image block, as one undo step."""
        block = self._page.get_image(image_id)
        if block is None:
            return
        before = block.copy()
        after = block.copy()
        after.rotation = angle
        stack = self._undo_stack
        stack.push(
            UpdateImageCommand(
                self._page, before, after, self._on_image_changed
            )
        )
        self._dirty = True

    # Selection-level image operations
    def resize_selected_images(self, width: float, height: float) -> None:
        """Resize all selected images, as one undo step."""
        images = [self._page.get_image(iid) for iid in self._selected]
        images = [i for i in images if i is not None]
        if not images:
            return
        stack = self._undo_stack
        if len(images) == 1:
            stack.push(
                UpdateImageCommand(
                    self._page, images[0].copy(),
                    self._make_resized_image(images[0], width, height),
                    self._on_image_changed,
                )
            )
        else:
            stack.beginMacro("Resize images")
            for im in images:
                stack.push(
                    UpdateImageCommand(
                        self._page, im.copy(),
                        self._make_resized_image(im, width, height),
                        self._on_image_changed,
                    )
                )
            stack.endMacro()
        self._dirty = True

    def _make_resized_image(self, im: ImageBlock, width: float,
                            height: float) -> ImageBlock:
        after = im.copy()
        after.width = width
        after.height = height
        return after

    def rotate_selected_images(self, angle: float) -> None:
        """Rotate all selected images, as one undo step."""
        images = [self._page.get_image(iid) for iid in self._selected]
        images = [i for i in images if i is not None]
        if not images:
            return
        stack = self._undo_stack
        if len(images) == 1:
            stack.push(
                UpdateImageCommand(
                    self._page, images[0].copy(),
                    self._make_rotated_image(images[0], angle),
                    self._on_image_changed,
                )
            )
        else:
            stack.beginMacro("Rotate images")
            for im in images:
                stack.push(
                    UpdateImageCommand(
                        self._page, im.copy(),
                        self._make_rotated_image(im, angle),
                        self._on_image_changed,
                    )
                )
            stack.endMacro()
        self._dirty = True

    def _make_rotated_image(self, im: ImageBlock, angle: float) -> ImageBlock:
        after = im.copy()
        after.rotation = angle
        return after

    # ---------------------------------------------------------- typed text
    def _on_text_added(self, block: TextBlock) -> None:
        if item := self._text_items.get(block.id):
            item.sync_from_block()
            return
        item = TextItem(block, self._page.width,
                        highlighted=block.id in self._selected)
        item.setZValue(1)
        self._text_items[block.id] = item
        self._scene.addItem(item)

    def _on_text_removed(self, block: TextBlock) -> None:
        if item := self._text_items.pop(block.id, None):
            self._scene.removeItem(item)

    def _on_text_changed(self, block: TextBlock) -> None:
        if item := self._text_items.get(block.id):
            item.sync_from_block()

    def _on_image_added(self, block: ImageBlock) -> None:
        if item := self._image_items.get(block.id):
            item.sync_from_block()
            return
        item = ImageItem(block, highlighted=block.id in self._selected)
        item.setZValue(1)
        self._image_items[block.id] = item
        self._scene.addItem(item)

    def _on_image_removed(self, block: ImageBlock) -> None:
        if item := self._image_items.pop(block.id, None):
            self._scene.removeItem(item)

    def _on_image_changed(self, block: ImageBlock) -> None:
        if item := self._image_items.get(block.id):
            item._latex_key = None
            item.sync_from_block()

    def _image_at(self, point: Point) -> ImageItem | None:
        for item in reversed(list(self._image_items.values())):
            if item.sceneBoundingRect().contains(point.x, point.y):
                return item
        return None

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        scene_pos = self.mapToScene(event.pos())
        item = self._image_at(Point(scene_pos.x(), scene_pos.y()))
        if item is not None:
            self.image_edit_requested.emit(item.block_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _text_at(self, point: Point) -> TextItem | None:
        for item in reversed(list(self._text_items.values())):
            rect = item.sceneBoundingRect()
            if rect.contains(point.x, point.y) or (
                    rect.width() == 0 and rect.contains(point.x, point.y)):
                return item
        return None

    def _begin_text_edit(self, item: TextItem, is_new: bool) -> None:
        self._editing_item = item
        self._editing_is_new = is_new
        self._editing_before = item.block.copy()
        item.on_focus_lost = self._on_text_focus_lost
        item.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextEditorInteraction)
        item.setFocus(Qt.FocusReason.MouseFocusReason)
        self.text_editing_changed.emit(True)

    def _on_text_focus_lost(self, item: TextItem) -> None:
        if self._editing_item is item:
            self._commit_text_edit()

    def _commit_text_edit(self) -> None:
        item = self._editing_item
        if item is None:
            return
        self._editing_item = None
        is_new = self._editing_is_new
        before = self._editing_before
        self._editing_is_new = False
        self._editing_before = None
        item.setTextInteractionFlags(
            Qt.TextInteractionFlag.NoTextInteraction)
        if self._scene.focusItem() is item:
            item.clearFocus()
        self.text_editing_changed.emit(False)
        # The editor may have left its own (I-beam) cursor on the viewport;
        # re-assert the tool cursor now that editing is over.
        self._ensure_cursor(force=True, reason="text-commit")
        text = item.toPlainText()
        block = item.block
        if not text.strip():
            # Empty box: never enters the document (new) / deletes (existing).
            if is_new:
                self._scene.removeItem(item)
                self._text_items.pop(block.id, None)
            else:
                self._selected.discard(block.id)
                self._undo_stack.push(RemoveTextsCommand(
                    self._page, [block], self._on_text_added,
                    self._on_text_removed, "Delete text"))
            return
        block.text = text
        block.x, block.y = item.pos().x(), item.pos().y()
        if is_new:
            self._undo_stack.push(AddTextCommand(
                self._page, block, self._on_text_added, self._on_text_removed))
        elif before is not None and (
                before.text != block.text or before.x != block.x
                or before.y != block.y or before.color != block.color
                or before.font_size != block.font_size):
            self._undo_stack.push(UpdateTextCommand(
                self._page, before, block.copy(), self._on_text_changed))
        item.sync_from_block()
        self.selection_changed.emit(len(self._selected))

    def _text_press(self, point: Point, source: str) -> bool:
        """Text-tool press. Returns True if handled."""
        # Gate text creation to the page rect; ignore clicks in the grey area.
        if not self._page_contains(point):
            return False
        if self._editing_item is not None:
            if self._editing_item.sceneBoundingRect().contains(point.x, point.y):
                return False  # let the editor place the caret (super())
            self._commit_text_edit()
        item = self._text_at(point)
        if item is not None:
            self._text_drag = {
                "item": item, "source": source,
                "start": point, "ox": item.block.x, "oy": item.block.y,
                "moved": False,
            }
            return True
        # Empty area: create a block and start typing immediately.
        block = TextBlock(x=point.x, y=point.y, text="",
                          color=self._pen_color,
                          font_size=self._text_font_size)
        item = self._text_items.get(block.id) or TextItem(block, self._page.width)
        item.setZValue(1)
        self._text_items[block.id] = item
        if item.scene() is None:
            self._scene.addItem(item)
        self._apply_selection(self._selected - {block.id})
        self._begin_text_edit(item, is_new=True)
        return True

    def _text_move(self, point: Point) -> bool:
        drag = self._text_drag
        if drag is None:
            return False
        dx = point.x - drag["start"].x
        dy = point.y - drag["start"].y
        if not drag["moved"] and dx * dx + dy * dy < 16.0:
            return True
        drag["moved"] = True
        # Keep the text block within the page rect.
        rect = self._page_rect()
        item: TextItem = drag["item"]
        new_x = max(rect.left(), min(drag["ox"] + dx, rect.right()))
        new_y = max(rect.top(), min(drag["oy"] + dy, rect.bottom()))
        item.setPos(new_x, new_y)
        item: TextItem = drag["item"]
        item.setPos(drag["ox"] + dx, drag["oy"] + dy)
        return True

    def _text_release(self, point: Point) -> bool:
        drag = self._text_drag
        if drag is None:
            return False
        self._text_drag = None
        item: TextItem = drag["item"]
        if drag["moved"]:
            before = item.block.copy()
            before.x, before.y = drag["ox"], drag["oy"]
            item.block.x, item.block.y = item.pos().x(), item.pos().y()
            after = item.block.copy()
            if (before.x, before.y) != (after.x, after.y):
                self._undo_stack.push(UpdateTextCommand(
                    self._page, before, after, self._on_text_changed))
                item.sync_from_block()
        else:
            self._begin_text_edit(item, is_new=False)
        return True

    # ---------------------------------------------------------------- input
    def _scale(self) -> float:
        return self.transform().m11()

    def _to_point(self, pos: QPointF, pressure: float, timestamp: int) -> Point:
        # Preserve sub-pixel fractions: never round via toPoint() here — at
        # fit-to-page zoom (~0.21) one view pixel is ~5 scene units, and
        # integer snapping makes diagonals into staircases. PySide6's
        # mapToScene has no QPointF overload, but the inverted viewport
        # transform is exactly mapToScene for float points.
        scene_pos = self.viewportTransform().inverted()[0].map(pos)
        return Point(scene_pos.x(), scene_pos.y(), pressure, timestamp)

    def _far_enough(self, points: list[Point], point: Point) -> bool:
        if not points:
            return True
        last = points[-1]
        return (point.x - last.x) ** 2 + (point.y - last.y) ** 2 \
            >= self._settings.min_point_distance ** 2

    def _effective_tool(self, eraser_tip: bool, barrel_held: bool = False) -> Tool | None:
        """The eraser end — and the barrel button held while drawing — always
        erase, whatever the toolbar says. (Barrel button arrives as the right
        mouse button in QTabletEvent.buttons().)"""
        if eraser_tip or barrel_held:
            return Tool.ERASER
        if self._tool is Tool.PAN:
            return None
        return self._tool

    # -- stroke lifecycle --------------------------------------------------
    def _begin_pen(self, first: Point, mode: Tool = Tool.PEN) -> None:
        self._mode = mode  # PEN, or RECOGNIZE (drawing identical, snapped on lift)
        # Fresh filter state seeded from this pen-down's raw point, so no
        # state (or curve) can leak in from a previous stroke.
        self._input_filter.reset()
        self._pen_events_seen = 1  # the press sample itself
        self._dedup_dropped = 0
        self._resumed_after_barrel = False
        self._last_raw_point = first
        # Recognition runs on raw samples: the input filter cuts corners by
        # tens of units, which would defeat the fit thresholds.
        self._recognize_raw = [first] if mode is Tool.RECOGNIZE else []
        first = self._input_filter.filter(first)  # first point passes through
        self._building = Stroke(color=self._pen_color, base_width=self._pen_size, style=self._pen_style)
        self._building.points.append(first)
        self._live_item = StrokeItem(self._building, settings=self._settings,
                                    live=True)
        self._scene.addItem(self._live_item)
        self._live_item.append_point(first)

    def _begin_erase(self, point: Point, via_barrel: bool = False) -> None:
        self._commit_text_edit()
        self._mode = Tool.ERASER
        self._barrel_erasing = via_barrel
        self._erasing = {}
        self._erasing_texts = {}
        self._erasing_images = {}
        self._erase_at(point)

    def _discard_building(self) -> None:
        if self._live_item is not None:
            self._scene.removeItem(self._live_item)
        self._building = self._live_item = None

    def _commit_erase(self) -> None:
        touched = list((self._erasing or {}).values())
        touched_texts = list(self._erasing_texts.values())
        touched_images = list(self._erasing_images.values())
        self._erasing = None
        self._erasing_texts = {}
        self._erasing_images = {}
        if touched or touched_texts or touched_images:
            logger.debug("erase commit: touched=%d texts=%d via_barrel=%s source=%s",
                         len(touched), len(touched_texts),
                         self._barrel_erasing, self._input_source)
            commands = []
            if touched:
                commands.append(RemoveStrokesCommand(
                    self._page, touched, self._on_stroke_added,
                    self._on_stroke_removed, "Erase strokes"))
            if touched_texts:
                for block in touched_texts:
                    self._selected.discard(block.id)
                commands.append(RemoveTextsCommand(
                    self._page, touched_texts, self._on_text_added,
                    self._on_text_removed, "Erase text"))
            if touched_images:
                for block in touched_images:
                    self._selected.discard(block.id)
                commands.append(RemoveImagesCommand(
                    self._page, touched_images, self._on_image_added,
                    self._on_image_removed, "Erase image"))
            if len(commands) == 1:
                self._undo_stack.push(commands[0])
            else:
                stack = self._undo_stack
                stack.beginMacro("Erase")
                for cmd in commands:
                    stack.push(cmd)
                stack.endMacro()
            if touched_texts or touched_images:
                self.selection_changed.emit(len(self._selected))
        self._sync_selection_overlay()
        self._barrel_erasing = False

    def _begin(self, mode: Tool, source: str, first: Point,
               via_barrel: bool = False) -> None:
        self._mode, self._input_source = mode, source
        if mode in (Tool.PEN, Tool.RECOGNIZE):
            self._begin_pen(first, mode)
        elif mode is Tool.ERASER:
            self._begin_erase(first, via_barrel=via_barrel)
        elif mode is Tool.LASSO:
            self._lasso_points = [first]
            self._lasso_item = QGraphicsPolygonItem()
            lasso_color = QColor(0x1E90FF)
            fill_color = QColor(0x1E90FF)
            fill_color.setAlpha(40)
            self._lasso_item.setPen(QPen(lasso_color))
            self._lasso_item.setBrush(QBrush(fill_color))
            self._scene.addItem(self._lasso_item)
            self._update_lasso_item()
        elif mode in SELECT_TOOLS:  # rect / ellipse marquee
            self._select_anchor = first
            self._select_current = first
            if mode is Tool.RECT_SELECT:
                self._shape_item = QGraphicsRectItem()
            else:
                self._shape_item = QGraphicsEllipseItem()
            sel_color = QColor(0x1E90FF)
            fill_color = QColor(0x1E90FF)
            fill_color.setAlpha(40)
            self._shape_item.setPen(QPen(sel_color))
            self._shape_item.setBrush(QBrush(fill_color))
            self._shape_item.setZValue(4)
            self._scene.addItem(self._shape_item)
            self._update_shape_item(first)
        elif mode in SHAPE_TOOLS:
            self._shape_anchor = first
            self._shape_current = first
            pen_color = QColor(self._pen_color)
            if mode is Tool.RECT:
                self._shape_item = QGraphicsRectItem()
            elif mode is Tool.ELLIPSE:
                self._shape_item = QGraphicsEllipseItem()
            elif mode in (Tool.ARROW, Tool.AXES):
                self._shape_item = QGraphicsPathItem()  # true preview via shape_points
            else:
                self._shape_item = QGraphicsLineItem()
            self._shape_item.setPen(QPen(pen_color, self._pen_size))
            if mode is not Tool.LINE:  # QGraphicsLineItem has no brush
                self._shape_item.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            self._shape_item.setZValue(4)
            self._scene.addItem(self._shape_item)
            self._update_shape_item(first)

    def _continue(self, point: Point, constrain: bool = False) -> None:
        # Gate points to the page rect; ignore points outside while a tool mode is active.
        if not self._page_contains(point):
            # If the stroke was already started inside, just stop adding points;
            # the stroke may resume when the pen re-enters the page.
            if self._mode in (Tool.PEN, Tool.RECOGNIZE) and self._building is not None:
                return
            # For other modes, simply ignore the out-of-page point.
            # Shape drags are the exception: they clamp to the page edge.
            if self._mode in SHAPE_TOOLS:
                point = self._clamp_to_page(point)
            elif self._mode is Tool.ERASER or self._mode is Tool.LASSO or self._mode in SELECT_TOOLS:
                return
            # mode is None or something else — fall through (should not happen here)
        if self._mode in (Tool.PEN, Tool.RECOGNIZE) and self._building is not None:
            self._pen_events_seen += 1
            self._last_raw_point = point  # remember pre-filter sample for flush
            if self._mode is Tool.RECOGNIZE:
                self._recognize_raw.append(point)
            point = self._input_filter.filter(point)
            if self._far_enough(self._building.points, point):
                self._building.points.append(point)
                assert self._live_item is not None
                self._live_item.append_point(point)
            else:
                self._dedup_dropped += 1
        elif self._mode is Tool.ERASER:
            self._erase_at(point)
        elif self._mode is Tool.LASSO:
            if self._far_enough(self._lasso_points, point):
                self._lasso_points.append(point)
                self._update_lasso_item()
        elif self._mode in SELECT_TOOLS:  # rect / ellipse marquee drag
            self._select_current = point
            self._update_shape_item(point)
        elif self._mode in SHAPE_TOOLS:  # rect / ellipse / line drag
            if constrain and self._shape_anchor is not None:
                point = constrain_shape_point(
                    self._mode.value, self._shape_anchor, point)
                point = self._clamp_to_page(point)
            self._shape_current = point
            self._update_shape_item(point)

    def _log_stroke_stats(self, stroke: Stroke) -> None:
        """Enable with INKTOTEXT_DEBUG=1. Answers 'are points being dropped,
        and how far apart are they on fast strokes?'"""
        pts = stroke.points
        if len(pts) < 2:
            logger.debug("stroke source=%s points=%d events_seen=%d",
                         self._input_source, len(pts), self._pen_events_seen)
            return
        spacings = [
            ((b.x - a.x) ** 2 + (b.y - a.y) ** 2) ** 0.5
            for a, b in zip(pts, pts[1:])
        ]
        total = sum(spacings)
        logger.debug(
            "stroke source=%s raw_events=%d stored_points=%d dedup_dropped=%d "
            "length=%.1f avg_spacing=%.2f min_spacing=%.2f max_spacing=%.2f",
            self._input_source, self._pen_events_seen, len(pts),
            self._dedup_dropped, total,
            total / len(spacings), min(spacings), max(spacings))

    def _flush_endpoint(self, stroke: Stroke) -> None:
        """Make the stored stroke end exactly at the final raw sample:
        replace the last point if flush lands within dedupe range of it,
        otherwise append. Filter lag must not clip letter tails."""
        if self._last_raw_point is None or not stroke.points:
            return
        raw = self._input_filter.flush(self._last_raw_point)
        last = stroke.points[-1]
        dist = ((raw.x - last.x) ** 2 + (raw.y - last.y) ** 2) ** 0.5
        if dist < self._settings.render_dedupe_distance:
            stroke.points[-1] = raw
        elif dist > 1e-9:
            stroke.points.append(raw)

    def _finish(self) -> None:
        if self._mode in (Tool.PEN, Tool.RECOGNIZE) and self._building is not None:
            if self._live_item is not None:
                self._scene.removeItem(self._live_item)
            stroke, self._building, self._live_item = self._building, None, None
            if stroke.points:
                self._flush_endpoint(stroke)
                if self._resumed_after_barrel and len(stroke.points) < 2:
                    # Barrel released, nib lifted without moving: not a dot
                    # the user drew — committing it would steal the first
                    # Ctrl+Z from the erase that preceded it.
                    logger.debug("discard stray resumed-after-barrel point")
                else:
                    self._log_stroke_stats(stroke)
                    label = "Add stroke"
                    if self._mode is Tool.RECOGNIZE:
                        found = recognize_shape(
                            self._recognize_raw or stroke.points, stroke.base_width)
                        if found is not None:
                            kind, stroke.points = found
                            label = f"Recognize {kind}"
                    self._undo_stack.push(AddStrokeCommand(
                        self._page, stroke, self._on_stroke_added,
                        self._on_stroke_removed, label))
            self._resumed_after_barrel = False
            self._last_raw_point = None
            self._recognize_raw = []
        elif self._mode is Tool.ERASER:
            self._commit_erase()  # also clears _barrel_erasing
        elif self._mode in SELECT_TOOLS:
            self._remove_lasso_item()
            self._remove_shape_item()
            if self._mode is Tool.LASSO:
                polygon = self._lasso_points
            elif self._mode is Tool.RECT_SELECT:
                polygon = rect_polygon(self._select_anchor, self._select_current) \
                    if self._select_anchor is not None and self._select_current is not None else []
            else:
                polygon = ellipse_polygon(self._select_anchor, self._select_current) \
                    if self._select_anchor is not None and self._select_current is not None else []
            self._lasso_points = []
            self._select_anchor = self._select_current = None
            self._finish_selection(polygon)
        elif self._mode in SHAPE_TOOLS:
            self._remove_shape_item()
            anchor, current, mode = self._shape_anchor, self._shape_current, self._mode
            self._shape_anchor = self._shape_current = None
            if anchor is not None and current is not None:
                points = shape_points(mode.value, anchor, current, self._pen_size)
                if points:
                    stroke = Stroke(points=points, color=self._pen_color,
                                     base_width=self._pen_size, style=self._pen_style)
                    labels = {Tool.RECT: "Add rectangle",
                              Tool.ELLIPSE: "Add ellipse",
                              Tool.LINE: "Add line",
                              Tool.ARROW: "Add arrow",
                              Tool.AXES: "Add axes"}
                    self._undo_stack.push(AddStrokeCommand(
                        self._page, stroke, self._on_stroke_added,
                        self._on_stroke_removed, labels[mode]))
        self._mode, self._input_source = None, None

    def _cancel_in_progress(self) -> None:
        self._commit_text_edit()
        self._sel_cancel()
        self._text_drag = None
        if self._live_item is not None:
            self._scene.removeItem(self._live_item)
        self._remove_lasso_item()
        self._remove_shape_item()
        self._building = self._live_item = None
        self._erasing = None
        self._erasing_texts = {}
        self._erasing_images = {}
        self._barrel_erasing = False
        self._resumed_after_barrel = False
        self._last_raw_point = None
        self._recognize_raw = []
        self._lasso_points = []
        self._select_anchor = self._select_current = None
        self._shape_anchor = self._shape_current = None
        self._mode = self._input_source = None
        self._panning = False

    def _spatial_index(self) -> StrokeSpatialIndex:
        """Grid index over the page's strokes, rebuilt when the page's
        stroke set or any stroke's points object/length changes (covers
        add/remove, undo snapshot restores, move/rotate rebinding, and
        live-stroke growth). Key computation is O(strokes), not O(points)."""
        key = (id(self._page), tuple(
            (s.id, id(s.points), len(s.points)) for s in self._page.strokes))
        if self._stroke_index is None or key != self._stroke_index_key:
            self._stroke_index = StrokeSpatialIndex(self._page.strokes)
            self._stroke_index_key = key
        return self._stroke_index

    def _finish_selection(self, polygon: list[Point]) -> None:
        """Apply a marquee polygon (lasso / rect / ellipse) as the selection:
        strokes by the >50%-points rule, texts/images by centre inside."""
        pb = points_bounds(polygon)
        candidates = (self._spatial_index().candidates_in_rect(*pb)
                      if pb is not None else [])
        selected = {s.id for s in strokes_inside_polygon(
            self._page, polygon, strokes=candidates)}
        for block in self._page.texts:
            item = self._text_items.get(block.id)
            if item is None:
                continue
            center = item.sceneBoundingRect().center()
            if point_in_polygon(Point(center.x(), center.y()), polygon):
                selected.add(block.id)
        for block in self._page.images:
            item = self._image_items.get(block.id)
            if item is None:
                continue
            center = item.sceneBoundingRect().center()
            if point_in_polygon(Point(center.x(), center.y()), polygon):
                selected.add(block.id)
        self._apply_selection(selected)

    def _update_shape_item(self, point: Point) -> None:
        # Anchor is the marquee start for select tools, the drag start for
        # shape tools. A press with no drag yields a zero-size preview; it
        # grows as the pointer moves (any direction, via normalized()).
        anchor = self._shape_anchor if self._mode in SHAPE_TOOLS else self._select_anchor
        if self._shape_item is None or anchor is None:
            return
        if isinstance(self._shape_item, QGraphicsPathItem):
            pts = shape_points(self._mode.value, anchor, point, self._pen_size) \
                if self._mode in SHAPE_TOOLS else []
            path = QPainterPath()
            if pts:
                path.moveTo(pts[0].x, pts[0].y)
                for p in pts[1:]:
                    path.lineTo(p.x, p.y)
            self._shape_item.setPath(path)
            return
        if isinstance(self._shape_item, QGraphicsLineItem):
            self._shape_item.setLine(anchor.x, anchor.y, point.x, point.y)
            return
        rect = QRectF(
            QPointF(anchor.x, anchor.y),
            QPointF(point.x, point.y),
        ).normalized()
        self._shape_item.setRect(rect)

    def _remove_shape_item(self) -> None:
        if self._shape_item is not None:
            if self._shape_item.scene() is not None:
                self._scene.removeItem(self._shape_item)
            self._shape_item = None

    def _update_lasso_item(self) -> None:
        if self._lasso_item is None:
            return
        self._lasso_item.setPolygon(QPolygonF(
            [QPointF(p.x, p.y) for p in self._lasso_points]))

    def _remove_lasso_item(self) -> None:
        if self._lasso_item is not None:
            self._scene.removeItem(self._lasso_item)
            self._lasso_item = None

    def _erase_at(self, point: Point) -> None:
        assert self._erasing is not None
        radius = min(200.0, max(2.0, ERASER_RADIUS_PX / max(self._scale(), 1e-6)))
        for stroke in self._spatial_index().candidates_at(point.x, point.y, radius):
            if stroke.id in self._erasing:
                continue
            if stroke_hit_by_eraser(stroke, point, radius):
                self._erasing[stroke.id] = stroke
                self._on_stroke_removed(stroke)  # visual only; page updated on commit
        for block in list(self._page.texts):
            if block.id in self._erasing_texts:
                continue
            item = self._text_items.get(block.id)
            if item is None:
                continue
            rect = item.sceneBoundingRect()
            if point_in_rect_expanded(point, rect.center().x(), rect.center().y(),
                                      rect.width() / 2.0, rect.height() / 2.0,
                                      radius):
                self._erasing_texts[block.id] = block
                self._on_text_removed(block)  # visual only; committed on release
        for block in list(self._page.images):
            if block.id in self._erasing_images:
                continue
            item = self._image_items.get(block.id)
            if item is None:
                continue
            rect = item.sceneBoundingRect()
            if point_in_rect_expanded(point, rect.center().x(), rect.center().y(),
                                      rect.width() / 2.0, rect.height() / 2.0,
                                      radius):
                self._erasing_images[block.id] = block
                self._on_image_removed(block)  # visual only; committed on release

    # -- panning ------------------------------------------------------------
    def _begin_pan(self, view_pos: QPointF) -> None:
        self._panning = True
        self._pan_last = view_pos
        self._apply_cursor(QCursor(Qt.CursorShape.ClosedHandCursor))

    def _continue_pan(self, view_pos: QPointF) -> None:
        if self._pan_last is None:
            return
        delta = view_pos - self._pan_last
        self._pan_last = view_pos
        h_bar, v_bar = self.horizontalScrollBar(), self.verticalScrollBar()
        h_bar.setValue(h_bar.value() - round(delta.x()))
        v_bar.setValue(v_bar.value() - round(delta.y()))

    def _end_pan(self) -> None:
        self._panning = False
        self._pan_last = None
        self.set_tool(self._tool)  # restore tool cursor

    # ------------------------------------------------------------ Qt events
    def tabletEvent(self, event: QTabletEvent) -> None:  # noqa: N802 (Qt name)
        now = time.monotonic()
        # A long silence means tablet events were going to another surface
        # in between (pen outside this window): the window crossing fires
        # no enterEvent (pointer-only) and may fire no proximity-enter
        # either, so treat the first event after a gap as surface entry.
        # Continuous hover/move events arrive milliseconds apart.
        gap = 0.0 if self._last_tablet_at == 0.0 else now - self._last_tablet_at
        pen_entered = self._last_tablet_at == 0.0 or gap > TABLET_ENTRY_GAP_S
        self._last_tablet_at = now
        if pen_entered:
            logger.debug("tablet (re)entry detected type=%s gap=%.2fs",
                         event.type(), gap)
        if event.type() == event.Type.TabletEnterProximity:
            # Wayland: the compositor drops our custom cursor to the arrow
            # when proximity is lost and Qt does not restore it on re-entry.
            # Force: the widget cursor property may still claim Bitmap
            # while the tablet device displays the arrow.
            logger.debug("tablet entered proximity; restoring cursor")
            self._tablet_entry_cursor(self._event_global_pos(event))
            event.accept()
            return
        if event.type() == event.Type.TabletLeaveProximity:
            logger.debug("tablet left proximity (mode=%s)", self._mode)
            self._cursor_force_pending = True
            if self._panning:
                self._end_pan()
            elif self._sel_drag is not None and self._sel_drag["source"] == "tablet":
                self._sel_release()  # bake last preview; no release event
            elif self._mode is not None and self._input_source == "tablet":
                self._finish()  # contact ended without a release event
            event.accept()
            return
        # The PointerType enum moved between PySide6 versions (QTabletEvent ->
        # QPointingDevice), so match on the member name ("Pen"/"Eraser"/...)
        # rather than a specific enum class.
        ptype = event.pointerType()
        ptype_name = getattr(ptype, "name", None) or str(ptype).rsplit(".", 1)[-1]
        if ptype_name not in ("Pen", "Eraser"):  # e.g. tablet mouse/puck: let Qt handle it
            super().tabletEvent(event)
            return
        event.accept()
        # Repair a visible (widget-level) cursor reset on every pen event,
        # including mid-stroke / mid-drag moves below, which previously
        # skipped _ensure_cursor entirely.
        self._ensure_cursor()
        eraser_tip = ptype_name == "Eraser"
        # Pen barrel (side) button, reported as the right mouse button.
        barrel_held = bool(event.buttons() & Qt.MouseButton.RightButton)
        point = self._to_point(event.position(), event.pressure(), int(event.timestamp()))
        if (event.type() == event.Type.TabletPress and self._sel_drag is not None
                and self._sel_drag["source"] == "tablet" and not barrel_held
                and not self._panning):
            # Missed release: bake the previous selection drag, not this point.
            self._sel_release()
        if (event.type() == event.Type.TabletPress and self._mode is not None
                and self._input_source == "tablet" and not barrel_held
                and not self._panning):
            # Pen-down with no barrel button while a stroke is active means a
            # release was missed; finish the old stroke instead of leaking it.
            logger.debug("tablet press while stroke active; finishing previous stroke")
            self._finish()
        if event.type() == event.Type.TabletPress and self._mode is None and not self._panning:
            if pen_entered:  # pen touched down right after (re)entering
                self._tablet_entry_cursor(self._event_global_pos(event))
            # Gate pen/eraser/text/selection to the page rect; ignore presses outside.
            if self._tool is not Tool.PAN and not self._page_contains(point):
                event.accept()
                return
            if not eraser_tip and not barrel_held and self._tool in SELECT_TOOLS \
                    and self._sel_press(point, "tablet", event.modifiers()):
                pass  # selection move/rotate drag started; moves follow below
            elif self._tool is Tool.PAN:
                self._begin_pan(event.position())
            elif self._effective_tool(eraser_tip, barrel_held) is Tool.TEXT:
                self._text_press(point, "tablet")
            elif (mode := self._effective_tool(eraser_tip, barrel_held)) is not None:
                # Barrel sessions auto-resume pen drawing on release only when
                # the Pen tool is the active toolbar tool.
                via_barrel = barrel_held and not eraser_tip and self._tool is Tool.PEN
                self._begin(mode, "tablet", point, via_barrel=via_barrel)
        elif event.type() in (event.Type.TabletMove, event.Type.TabletPress):
            # A TabletPress while a stroke is active is a barrel-button press.
            if self._panning:
                self._continue_pan(event.position())
            elif self._text_drag is not None and self._text_drag["source"] == "tablet":
                self._text_move(point)
            elif self._sel_drag is not None and self._sel_drag["source"] == "tablet":
                self._sel_move(point, event.modifiers())
            elif self._mode is not None and self._input_source == "tablet":
                self._continue_tablet(point, barrel_held, eraser_tip,
                                      constrain=bool(event.modifiers()
                                                     & Qt.KeyboardModifier.ShiftModifier))
            elif self._mode is None:
                # Hovering: reclaim cursor if Wayland reset it; force the
                # re-send (throttled) because a compositor-side tablet
                # reset is invisible to the widget shape check. A long
                # event gap means the pen just (re)entered this surface —
                # always force then, plus the entry-specific fallbacks.
                if pen_entered:
                    self._tablet_entry_cursor(self._event_global_pos(event))
                else:
                    self._maybe_force_cursor()
        elif event.type() == event.Type.TabletRelease:
            if self._panning:
                self._end_pan()
            elif self._text_drag is not None and self._text_drag["source"] == "tablet":
                self._text_release(point)
            elif self._sel_drag is not None and self._sel_drag["source"] == "tablet":
                self._sel_release(point, event.modifiers())
            elif self._mode is not None and self._input_source == "tablet":
                self._finish()

    def _continue_tablet(self, point: Point, barrel_held: bool, eraser_tip: bool,
                         constrain: bool = False) -> None:
        """Tablet move with possible barrel-button transitions mid-contact."""
        if self._mode is Tool.PEN and barrel_held and not eraser_tip:
            # Barrel pressed mid-stroke: throw the ink away, start erasing.
            self._discard_building()
            self._begin_erase(point, via_barrel=True)
        elif self._mode is Tool.ERASER and self._barrel_erasing and not barrel_held:
            # Barrel released, nib still down: commit the scrub as one undo
            # step and resume drawing a fresh stroke from here.
            self._commit_erase()
            self._begin_pen(point)
            self._resumed_after_barrel = True
        else:
            self._continue(point, constrain=constrain)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802
        # Right-click (or Menu key) in any tool: hit-test, select the
        # object if needed, and let MainWindow show the menu with its
        # shared actions. Suppress while busy or editing text (the text
        # editor owns its own context menu), and never clear the
        # selection for a click on empty canvas.
        if time.monotonic() - self._last_tablet_at < 0.05:
            return  # synthesized echo of a tablet (barrel-button) press
        if (self._editing_item is not None or self._mode is not None
                or self._panning or self._sel_drag is not None
                or self._text_drag is not None):
            event.ignore()
            return
        point = self._to_point(event.pos(), MOUSE_PRESSURE, int(event.timestamp()))
        hit_id = self._object_at(point) if self._page_contains(point) else None
        if hit_id is not None and hit_id not in self._selected:
            self._apply_selection({hit_id})
        self.context_menu_requested.emit(event.globalPos(), hit_id is not None)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if time.monotonic() - self._last_tablet_at < 0.05:
            return  # synthesized echo of a tablet press; already handled
        if event.button() == Qt.MouseButton.MiddleButton or (
                event.button() == Qt.MouseButton.LeftButton and self._space_down):
            self._begin_pan(event.position())
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        if self._tool is Tool.PAN and not self.is_text_editing:
            self._begin_pan(event.position())
            event.accept()
            return
        point = self._to_point(event.position(), MOUSE_PRESSURE, int(event.timestamp()))
        # Gate pen/eraser/text/selection to the page rect; ignore presses outside.
        if self._tool is not Tool.PAN and not self._page_contains(point):
            event.accept()
            return
        if self._tool is Tool.TEXT:
            if not self._text_press(point, "mouse"):
                super().mousePressEvent(event)  # caret placement in editor
            else:
                event.accept()
            return
        if self._tool in SELECT_TOOLS and self._sel_press(point, "mouse", event.modifiers()):
            event.accept()
            return
        self._begin(self._tool, "mouse", point)
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        # Repair a visible cursor reset in every branch (pan/text/selection
        # drags and mouse strokes previously skipped this).
        self._ensure_cursor()
        if self._panning:
            self._continue_pan(event.position())
            event.accept()
        elif self._text_drag is not None and self._text_drag["source"] == "mouse":
            self._text_move(self._to_point(
                event.position(), MOUSE_PRESSURE, int(event.timestamp())))
            event.accept()
        elif self._sel_drag is not None and self._sel_drag["source"] == "mouse":
            self._sel_move(self._to_point(
                event.position(), MOUSE_PRESSURE, int(event.timestamp())),
                event.modifiers())
            event.accept()
        elif self._mode is not None and self._input_source == "mouse":
            self._continue(self._to_point(
                event.position(), MOUSE_PRESSURE, int(event.timestamp())),
                constrain=bool(event.modifiers()
                               & Qt.KeyboardModifier.ShiftModifier))
            event.accept()
        else:
            self._ensure_cursor()
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._panning:
            self._end_pan()
            event.accept()
        elif self._text_drag is not None and self._text_drag["source"] == "mouse":
            self._text_release(self._to_point(
                event.position(), MOUSE_PRESSURE, int(event.timestamp())))
            event.accept()
        elif self._sel_drag is not None and self._sel_drag["source"] == "mouse":
            self._sel_release(self._to_point(
                event.position(), MOUSE_PRESSURE, int(event.timestamp())),
                event.modifiers())
            event.accept()
        elif self._mode is not None and self._input_source == "mouse":
            self._finish()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def _wheel_pan_horizontal(self, event: QWheelEvent) -> None:
        """Shift+wheel pans left/right with the same per-notch travel Qt
        gives the vertical scrollbar (wheelScrollLines x singleStep).
        Wheel up (positive delta) pans left, like vertical scroll-up."""
        event.accept()
        bar = self.horizontalScrollBar()
        pixels = event.pixelDelta()
        if pixels.y() != 0 or pixels.x() != 0:
            amount = float(pixels.y() if pixels.y() != 0 else pixels.x())
        else:
            angle = event.angleDelta()
            delta = float(angle.x() if angle.y() == 0 else angle.y())
            app = QApplication.instance()
            lines = app.wheelScrollLines() if app is not None else 3
            amount = delta / 120.0 * lines * bar.singleStep()
        if event.isInverted():
            amount = -amount
        bar.setValue(bar.value() - int(round(amount)))

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        modifiers = event.modifiers()
        if not modifiers & Qt.KeyboardModifier.ControlModifier:
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                self._wheel_pan_horizontal(event)
            else:
                super().wheelEvent(event)
            return
        event.accept()
        factor = 1.0015 ** event.angleDelta().y()
        new_scale = min(ZOOM_MAX, max(ZOOM_MIN, self._scale() * factor))
        effective = new_scale / self._scale()
        if effective != 1.0:
            self.scale(effective, effective)
            self.zoom_changed.emit(new_scale)
            self._refresh_pen_cursor()
            self._sync_selection_overlay()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self._editing_item is not None:
            if event.key() in (Qt.Key.Key_Escape,):
                self._commit_text_edit()
                event.accept()
                return
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                    and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self._commit_text_edit()
                event.accept()
                return
            # Focused text item normally consumes keys first; if the view
            # sees them anyway, forward so typing still works.
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Escape and self._mode in SHAPE_TOOLS:
            self._cancel_in_progress()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self._sel_drag is not None:
            self._sel_cancel()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Space:
            self._space_down = True
            event.accept()
            return
        # Arrow keys nudge the current selection (when not mid-drag).
        if (
            self._selected
            and not self._sel_drag
            and not self._editing_item
            and event.key()
            in (
                Qt.Key.Key_Left,
                Qt.Key.Key_Right,
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
            )
        ):
            step = 25.0 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 5.0
            dx, dy = 0.0, 0.0
            if event.key() == Qt.Key.Key_Left:
                dx = -step
            elif event.key() == Qt.Key.Key_Right:
                dx = step
            elif event.key() == Qt.Key.Key_Up:
                dy = -step
            elif event.key() == Qt.Key.Key_Down:
                dy = step
            self._nudge_selection(dx, dy)
            event.accept()
            return
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Space:
            self._space_down = False
            event.accept()
        else:
            super().keyReleaseEvent(event)
