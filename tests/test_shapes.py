"""Shape geometry (pure) + shape-tool canvas lifecycle (offscreen Qt,
subprocess like test_select_tools: the import-purity tests assert the
main test process never imports PySide6)."""
import math
import os
import subprocess
import sys
import textwrap

from inktotext.model.geometry import (
    constrain_shape_point,
    points_bounds,
    shape_points,
)
from inktotext.model.types import Point


def test_rect_points_closed_with_corners():
    pts = shape_points("rect", Point(10, 20), Point(110, 80))
    assert pts[0] == pts[-1], "closed: first point repeated"
    assert all(p.pressure == 0.5 for p in pts), "uniform mid pressure"
    assert points_bounds(pts) == (10.0, 20.0, 110.0, 80.0)
    corners = {(10.0, 20.0), (110.0, 20.0), (110.0, 80.0), (10.0, 80.0)}
    assert corners <= {(p.x, p.y) for p in pts}, "all four corners present"


def test_rect_points_reversed_drag_same_bounds():
    fwd = shape_points("rect", Point(10, 20), Point(110, 80))
    rev = shape_points("rect", Point(110, 80), Point(10, 20))
    assert points_bounds(fwd) == points_bounds(rev)


def test_rect_degenerate():
    assert shape_points("rect", Point(10, 10), Point(10, 50)) == []
    assert shape_points("rect", Point(10, 10), Point(50, 10)) == []
    assert shape_points("rect", Point(10, 10), Point(10, 10)) == []


def test_ellipse_points_on_ellipse_and_closed():
    pts = shape_points("ellipse", Point(0, 0), Point(200, 100))
    assert pts[0] == pts[-1]
    assert len(pts) > 48
    for p in pts:
        v = ((p.x - 100) / 100) ** 2 + ((p.y - 50) / 50) ** 2
        assert abs(v - 1.0) < 1e-9, p
    assert shape_points("ellipse", Point(0, 0), Point(0, 100)) == []


def test_line_points():
    pts = shape_points("line", Point(3, 4), Point(30, 40))
    assert [(p.x, p.y) for p in pts] == [(3.0, 4.0), (30.0, 40.0)]
    assert shape_points("line", Point(3, 4), Point(3, 4)) == []
    assert shape_points("bogus", Point(0, 0), Point(9, 9)) == []


def test_constrain_square_and_circle():
    for kind in ("rect", "ellipse"):
        p = constrain_shape_point(kind, Point(100, 100), Point(160, 130))
        assert (p.x, p.y) == (160.0, 160.0), kind
        p = constrain_shape_point(kind, Point(100, 100), Point(40, 180))
        assert (p.x, p.y) == (20.0, 180.0), kind  # signs preserved


def test_constrain_line_snaps_45_preserving_length():
    p = constrain_shape_point("line", Point(0, 0), Point(100, 60))  # ~31° -> 45°
    assert abs(math.hypot(p.x, p.y) - math.hypot(100, 60)) < 1e-9
    assert abs(p.x - p.y) < 1e-9, "snapped to 45 degrees"
    assert constrain_shape_point("bogus", Point(0, 0), Point(9, 9)).x == 9


_SCRIPT = textwrap.dedent(
    """
    from PySide6.QtGui import QUndoStack
    from PySide6.QtWidgets import QApplication
    from inktotext.model.geometry import points_bounds
    from inktotext.model.types import Page, Point
    from inktotext.ui.canvas import CanvasView, Tool

    app = QApplication([])


    def make():
        stack = QUndoStack()
        view = CanvasView(stack)
        page = Page()
        view.set_page(page)
        view.show(); app.processEvents()
        return view, stack, page


    def draw(view, tool, a, b, constrain=False):
        view.set_tool(tool)
        view._begin(tool, "mouse", Point(*a))
        view._continue(Point(*b), constrain=constrain)
        view._finish()


    # --- Rectangle becomes a committed, undoable stroke in pen color/size
    v, stack, page = make()
    v.set_pen_color("#b91c1c")
    v.set_pen_size(7.5)
    draw(v, Tool.RECT, (10, 10), (110, 60))
    assert len(page.strokes) == 1, "rect committed"
    s = page.strokes[0]
    assert s.color == "#b91c1c" and s.base_width == 7.5, "color/size snapshot"
    assert s.points[0] == s.points[-1], "closed outline"
    assert points_bounds(s.points) == (10.0, 10.0, 110.0, 60.0)
    assert v._shape_item is None and v._shape_anchor is None, "state cleaned"
    stack.undo()
    assert page.strokes == [], "undo removes shape"
    stack.redo()
    assert len(page.strokes) == 1, "redo restores shape"

    # --- Ellipse and line
    draw(v, Tool.ELLIPSE, (200, 200), (400, 300))
    assert len(page.strokes) == 2, "ellipse committed"
    e = page.strokes[-1]
    assert e.points[0] == e.points[-1] and len(e.points) > 48, "closed ellipse"
    draw(v, Tool.LINE, (0, 500), (300, 500))
    assert len(page.strokes) == 3, "line committed"
    assert [(p.x, p.y) for p in page.strokes[-1].points] == [(0.0, 500.0), (300.0, 500.0)]

    # --- Degenerate clicks add nothing
    n = len(page.strokes)
    draw(v, Tool.RECT, (50, 50), (50, 50))
    draw(v, Tool.LINE, (50, 50), (50, 50))
    draw(v, Tool.ELLIPSE, (50, 50), (50, 50))
    assert len(page.strokes) == n, "no degenerate shapes"

    # --- Shift-drag constrains to a square
    v.set_tool(Tool.RECT)
    v._begin(Tool.RECT, "mouse", Point(100, 100))
    v._continue(Point(190, 130), constrain=True)
    assert (v._shape_current.x, v._shape_current.y) == (190.0, 190.0), "square"
    v._finish()
    assert points_bounds(page.strokes[-1].points) == (100.0, 100.0, 190.0, 190.0)

    # --- Dragging past the page edge clamps to the edge
    v.set_tool(Tool.LINE)
    v._begin(Tool.LINE, "mouse", Point(0, 0))
    v._continue(Point(99999, 99999))
    assert (v._shape_current.x, v._shape_current.y) == (page.width, page.height)
    v._finish()

    # --- Cancel mid-drag discards the preview
    v.set_tool(Tool.ELLIPSE)
    v._begin(Tool.ELLIPSE, "mouse", Point(10, 10))
    v._continue(Point(90, 90))
    n = len(page.strokes)
    v._cancel_in_progress()
    assert len(page.strokes) == n and v._shape_item is None, "cancel discards"
    assert v._shape_anchor is None and v._mode is None

    # --- Shapes survive a save/load round-trip as plain strokes
    restored = Page.from_page_dict(page.to_page_dict())
    assert len(restored.strokes) == len(page.strokes), "round-trip count"
    assert restored.strokes[0].points == page.strokes[0].points
    assert restored.strokes[0].color == "#b91c1c"

    print("OK")
    """
)


def test_shape_tools_canvas():
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        capture_output=True, text=True, env=env, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout
