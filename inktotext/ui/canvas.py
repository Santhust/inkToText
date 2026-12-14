"""CanvasView: input translation + scene. All Qt event handling lives here;
it converts events into model Points and hands finished Strokes to undo
commands. It never builds model objects from rendered items.
"""
from __future__ import annotations

import time
from enum import Enum

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QMouseEvent, QPainter, QPen, QPolygonF, QTabletEvent, QUndoStack, QWheelEvent,
)
from PySide6.QtWidgets import (
    QGraphicsPolygonItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView,
)

from inktotext.io.png_export import export_png as render_png_to_file
from inktotext.model.geometry import stroke_hit_by_eraser, strokes_inside_polygon
from inktotext.model.types import Page, Point, Stroke
from inktotext.ui.commands import AddStrokeCommand, RemoveStrokesCommand
from inktotext.ui.stroke_item import StrokeItem

MOUSE_PRESSURE = 0.5       # fallback pressure for plain mouse input
MIN_POINT_DISTANCE = 0.75  # scene units; drops duplicate samples
ERASER_RADIUS_PX = 14.0    # on-screen brush radius, converted to scene units
ZOOM_MIN, ZOOM_MAX = 0.05, 16.0


class Tool(Enum):
    PEN = "pen"
    ERASER = "eraser"
    LASSO = "lasso"
    PAN = "pan"


class CanvasView(QGraphicsView):
    zoom_changed = Signal(float)

    def __init__(self, undo_stack: QUndoStack, parent=None) -> None:
        super().__init__(parent)
        self._undo_stack = undo_stack
        self._page = Page()
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setBackgroundBrush(QBrush(QColor(0x5A5A5A)))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)  # panning handled manually

        self._tool = Tool.PEN
        self._items: dict[str, StrokeItem] = {}
        self._selected: set[str] = set()

        # in-progress stroke state (exactly one of these modes is active)
        self._mode: Tool | None = None
        self._input_source: str | None = None  # "tablet" | "mouse"
        self._building: Stroke | None = None
        self._live_item: StrokeItem | None = None
        self._erasing: dict[str, Stroke] | None = None
        self._barrel_erasing = False  # erase session started via pen barrel button
        self._lasso_points: list[Point] = []
        self._lasso_item: QGraphicsPolygonItem | None = None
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

    def set_tool(self, tool: Tool) -> None:
        self._tool = tool
        cursors = {
            Tool.PEN: Qt.CursorShape.CrossCursor,
            Tool.ERASER: Qt.CursorShape.CrossCursor,
            Tool.LASSO: Qt.CursorShape.CrossCursor,
            Tool.PAN: Qt.CursorShape.OpenHandCursor,
        }
        self.setCursor(cursors[tool])

    def set_page(self, page: Page) -> None:
        self._selected.clear()
        self._cancel_in_progress()
        self._page = page
        self._rebuild_scene()

    def fit_page(self) -> None:
        self.fitInView(self._page_rect(), Qt.AspectRatioMode.KeepAspectRatio)
        self.zoom_changed.emit(self._scale())

    def delete_selection(self) -> None:
        strokes = [self._page.get_stroke(sid) for sid in self._selected]
        strokes = [s for s in strokes if s is not None]
        if not strokes:
            return
        self._selected.clear()
        self._undo_stack.push(RemoveStrokesCommand(
            self._page, strokes, self._on_stroke_added, self._on_stroke_removed,
            "Delete selection"))

    def export_png(self, path: str) -> None:
        was_selected = set(self._selected)
        for sid in was_selected:  # highlights must not leak into the export
            if item := self._items.get(sid):
                item.set_highlighted(False)
        try:
            render_png_to_file(self._scene, self._page_rect(), path, scale=2.0)
        finally:
            for sid in was_selected:
                if item := self._items.get(sid):
                    item.set_highlighted(True)

    # ------------------------------------------------------- scene syncing
    def _page_rect(self) -> QRectF:
        return QRectF(0, 0, self._page.width, self._page.height)

    def _rebuild_scene(self) -> None:
        self._scene.clear()
        self._items.clear()
        rect = QGraphicsRectItem(self._page_rect())
        rect.setBrush(QBrush(QColor("white")))
        pen = QPen(QColor(0x333333))
        pen.setCosmetic(True)
        rect.setPen(pen)
        rect.setZValue(-1)
        self._scene.addItem(rect)
        for stroke in self._page.strokes:
            self._on_stroke_added(stroke)

    def _on_stroke_added(self, stroke: Stroke) -> None:
        if stroke.id in self._items:
            return
        item = StrokeItem(stroke, highlighted=stroke.id in self._selected)
        self._items[stroke.id] = item
        self._scene.addItem(item)

    def _on_stroke_removed(self, stroke: Stroke) -> None:
        if item := self._items.pop(stroke.id, None):
            self._scene.removeItem(item)

    def _apply_selection(self, new_selected: set[str]) -> None:
        for sid in self._selected - new_selected:
            if item := self._items.get(sid):
                item.set_highlighted(False)
        self._selected = set(new_selected)
        for sid in self._selected:
            if item := self._items.get(sid):
                item.set_highlighted(True)

    # ---------------------------------------------------------------- input
    def _scale(self) -> float:
        return self.transform().m11()

    def _to_point(self, pos: QPointF, pressure: float, timestamp: int) -> Point:
        scene_pos = self.mapToScene(pos.toPoint())
        return Point(scene_pos.x(), scene_pos.y(), pressure, timestamp)

    @staticmethod
    def _far_enough(points: list[Point], point: Point) -> bool:
        if not points:
            return True
        last = points[-1]
        return (point.x - last.x) ** 2 + (point.y - last.y) ** 2 >= MIN_POINT_DISTANCE ** 2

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
    def _begin_pen(self, first: Point) -> None:
        self._mode = Tool.PEN
        self._building = Stroke()
        self._building.points.append(first)
        self._live_item = StrokeItem(self._building)
        self._scene.addItem(self._live_item)
        self._live_item.append_point(first)

    def _begin_erase(self, point: Point, via_barrel: bool = False) -> None:
        self._mode = Tool.ERASER
        self._barrel_erasing = via_barrel
        self._erasing = {}
        self._erase_at(point)

    def _discard_building(self) -> None:
        if self._live_item is not None:
            self._scene.removeItem(self._live_item)
        self._building = self._live_item = None

    def _commit_erase(self) -> None:
        if self._erasing:
            touched = list(self._erasing.values())
            self._erasing = None
            self._undo_stack.push(RemoveStrokesCommand(
                self._page, touched, self._on_stroke_added, self._on_stroke_removed,
                "Erase strokes"))
        self._barrel_erasing = False

    def _begin(self, mode: Tool, source: str, first: Point,
               via_barrel: bool = False) -> None:
        self._mode, self._input_source = mode, source
        if mode is Tool.PEN:
            self._begin_pen(first)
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

    def _continue(self, point: Point) -> None:
        if self._mode is Tool.PEN and self._building is not None:
            if self._far_enough(self._building.points, point):
                self._building.points.append(point)
                assert self._live_item is not None
                self._live_item.append_point(point)
        elif self._mode is Tool.ERASER:
            self._erase_at(point)
        elif self._mode is Tool.LASSO:
            if self._far_enough(self._lasso_points, point):
                self._lasso_points.append(point)
                self._update_lasso_item()

    def _finish(self) -> None:
        if self._mode is Tool.PEN and self._building is not None:
            if self._live_item is not None:
                self._scene.removeItem(self._live_item)
            stroke, self._building, self._live_item = self._building, None, None
            if stroke.points:
                self._undo_stack.push(AddStrokeCommand(
                    self._page, stroke, self._on_stroke_added, self._on_stroke_removed))
        elif self._mode is Tool.ERASER:
            self._commit_erase()  # also clears _barrel_erasing
        elif self._mode is Tool.LASSO:
            self._remove_lasso_item()
            selected = {s.id for s in strokes_inside_polygon(self._page, self._lasso_points)}
            self._lasso_points = []
            self._apply_selection(selected)
        self._mode, self._input_source = None, None

    def _cancel_in_progress(self) -> None:
        if self._live_item is not None:
            self._scene.removeItem(self._live_item)
        self._remove_lasso_item()
        self._building = self._live_item = None
        self._erasing = None
        self._barrel_erasing = False
        self._lasso_points = []
        self._mode = self._input_source = None
        self._panning = False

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
        for stroke in list(self._page.strokes):
            if stroke.id in self._erasing:
                continue
            if stroke_hit_by_eraser(stroke, point, radius):
                self._erasing[stroke.id] = stroke
                self._on_stroke_removed(stroke)  # visual only; page updated on commit

    # -- panning ------------------------------------------------------------
    def _begin_pan(self, view_pos: QPointF) -> None:
        self._panning = True
        self._pan_last = view_pos
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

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
        self._last_tablet_at = time.monotonic()
        # The PointerType enum moved between PySide6 versions (QTabletEvent ->
        # QPointingDevice), so match on the member name ("Pen"/"Eraser"/...)
        # rather than a specific enum class.
        ptype = event.pointerType()
        ptype_name = getattr(ptype, "name", None) or str(ptype).rsplit(".", 1)[-1]
        if ptype_name not in ("Pen", "Eraser"):  # e.g. tablet mouse/puck: let Qt handle it
            super().tabletEvent(event)
            return
        event.accept()
        eraser_tip = ptype_name == "Eraser"
        # Pen barrel (side) button, reported as the right mouse button.
        barrel_held = bool(event.buttons() & Qt.MouseButton.RightButton)
        point = self._to_point(event.position(), event.pressure(), int(event.timestamp()))
        if event.type() == event.Type.TabletPress and self._mode is None and not self._panning:
            if self._tool is Tool.PAN:
                self._begin_pan(event.position())
            elif (mode := self._effective_tool(eraser_tip, barrel_held)) is not None:
                # Barrel sessions auto-resume pen drawing on release only when
                # the Pen tool is the active toolbar tool.
                via_barrel = barrel_held and not eraser_tip and self._tool is Tool.PEN
                self._begin(mode, "tablet", point, via_barrel=via_barrel)
        elif event.type() in (event.Type.TabletMove, event.Type.TabletPress):
            # A TabletPress while a stroke is active is a barrel-button press.
            if self._panning:
                self._continue_pan(event.position())
            elif self._mode is not None and self._input_source == "tablet":
                self._continue_tablet(point, barrel_held, eraser_tip)
        elif event.type() == event.Type.TabletRelease:
            if self._panning:
                self._end_pan()
            elif self._mode is not None and self._input_source == "tablet":
                self._finish()

    def _continue_tablet(self, point: Point, barrel_held: bool, eraser_tip: bool) -> None:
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
        else:
            self._continue(point)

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
        if self._tool is Tool.PAN:
            self._begin_pan(event.position())
            event.accept()
            return
        point = self._to_point(event.position(), MOUSE_PRESSURE, int(event.timestamp()))
        self._begin(self._tool, "mouse", point)
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._panning:
            self._continue_pan(event.position())
            event.accept()
        elif self._mode is not None and self._input_source == "mouse":
            self._continue(self._to_point(
                event.position(), MOUSE_PRESSURE, int(event.timestamp())))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._panning:
            self._end_pan()
            event.accept()
        elif self._mode is not None and self._input_source == "mouse":
            self._finish()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            super().wheelEvent(event)
            return
        event.accept()
        factor = 1.0015 ** event.angleDelta().y()
        new_scale = min(ZOOM_MAX, max(ZOOM_MIN, self._scale() * factor))
        effective = new_scale / self._scale()
        if effective != 1.0:
            self.scale(effective, effective)
            self.zoom_changed.emit(new_scale)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Space:
            self._space_down = True
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Space:
            self._space_down = False
            event.accept()
        else:
            super().keyReleaseEvent(event)
