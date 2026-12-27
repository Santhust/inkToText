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
    recognize_shape,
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


def _has_point(pts, x, y):
    return any(abs(p.x - x) < 1e-9 and abs(p.y - y) < 1e-9 for p in pts)


def test_arrow_points_shaft_and_head():
    # Width 7.5 on a 1000-unit shaft: head = 8 * 7.5 = 60 (cap 350 unused).
    pts = shape_points("arrow", Point(0, 0), Point(1000, 0), stroke_width=7.5)
    coords = {(p.x, p.y) for p in pts}
    assert (0.0, 0.0) in coords and (1000.0, 0.0) in coords  # tail & tip
    head = 60.0
    barb_y = head * math.sin(math.radians(28))
    barb_x = 1000.0 - head * math.cos(math.radians(28))
    for sign in (1, -1):
        assert _has_point(pts, barb_x, sign * barb_y)
    assert abs(points_bounds(pts)[1] + barb_y) < 1e-9  # symmetric splay
    assert shape_points("arrow", Point(3, 4), Point(3, 4)) == []
    # Reversed drag: head lands at the new endpoint.
    rev = shape_points("arrow", Point(100, 0), Point(0, 0))
    assert (0.0, 0.0) in {(p.x, p.y) for p in rev}


def test_arrow_head_width_driven_with_floor_and_cap():
    s28, c28 = math.sin(math.radians(28)), math.cos(math.radians(28))
    # Same width, very different lengths -> identical head (60 at width 7.5).
    for tip_x in (500, 2000):
        pts = shape_points("arrow", Point(0, 0), Point(tip_x, 0), stroke_width=7.5)
        assert _has_point(pts, tip_x - 60 * c28, 60 * s28), tip_x
    # Floor: thin pen still gets an 18-unit head.
    pts = shape_points("arrow", Point(0, 0), Point(1000, 0), stroke_width=0.5)
    assert _has_point(pts, 1000 - 18 * c28, 18 * s28)
    # Cap: thick pen on a short shaft is limited to 35% of the shaft.
    pts = shape_points("arrow", Point(0, 0), Point(100, 0), stroke_width=20.0)
    assert _has_point(pts, 100 - 35 * c28, 35 * s28)


def test_axes_points_origin_tips_and_heads():
    pts = shape_points("axes", Point(100, 100), Point(300, 250))
    coords = {(p.x, p.y) for p in pts}
    assert {(100.0, 100.0), (300.0, 100.0), (100.0, 250.0)} <= coords  # origin, x-tip, y-tip
    assert all(p.pressure == 0.5 for p in pts)
    # Barb ends sit behind each tip, splayed off the axis.
    xtip_barbs = [p for p in pts if p.x > 200 and abs(p.y - 100) > 1]
    assert xtip_barbs and all(p.x < 300 for p in xtip_barbs)
    # Same pen width -> equal x/y heads (60 at width 7.5), uncapped here.
    s28, c28 = math.sin(math.radians(28)), math.cos(math.radians(28))
    eq = shape_points("axes", Point(100, 100), Point(500, 400), stroke_width=7.5)
    assert _has_point(eq, 500 - 60 * c28, 100 + 60 * s28)  # x barb
    assert _has_point(eq, 100 + 60 * s28, 400 - 60 * c28)  # y barb
    assert shape_points("axes", Point(0, 0), Point(100, 0)) == []
    assert shape_points("axes", Point(0, 0), Point(0, 100)) == []
    # Drag up-left: origin still first, tips at (100, 250) / (300, 100).
    up = {(p.x, p.y) for p in shape_points("axes", Point(300, 250), Point(100, 100))}
    assert {(300.0, 250.0), (100.0, 250.0), (300.0, 100.0)} <= up


def test_constrain_arrow_snaps_and_axes_equalize():
    p = constrain_shape_point("arrow", Point(0, 0), Point(100, 60))
    assert abs(p.x - p.y) < 1e-9, "arrow snaps to 45° like line"
    p = constrain_shape_point("axes", Point(100, 100), Point(160, 130))
    assert (p.x, p.y) == (160.0, 160.0), "axes equalize like square"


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


def _freehand(seq):
    """Points with small deterministic wobble, like a real pen stroke."""
    return [Point(x + ((i * 7) % 3 - 1) * 1.5, y + ((i * 11) % 3 - 1) * 1.5,
                  0.6, i * 0.01)
            for i, (x, y) in enumerate(seq)]


def _along(corners, step=25.0, close=False):
    pts = []
    ring = corners + [corners[0]] if close else corners
    for (x0, y0), (x1, y1) in zip(ring, ring[1:]):
        n = max(2, round(math.hypot(x1 - x0, y1 - y0) / step))
        pts.extend((x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n)
                   for i in range(n))
    pts.append(ring[-1])
    return pts


def _near(pts, x, y, tol=5.0):
    return any(math.hypot(p.x - x, p.y - y) < tol for p in pts)


def test_recognize_wobbly_line():
    pts = _freehand([(i * 10, i * 3) for i in range(41)])
    found = recognize_shape(pts)
    assert found is not None and found[0] == "line"
    assert len(found[1]) == 2
    assert _near(found[1], 0, 0) and _near(found[1], 400, 120)


def test_recognize_wobbly_rect_ellipse_triangle():
    rect = _freehand(_along([(100, 100), (500, 100), (500, 400), (100, 400)],
                             close=True))
    found = recognize_shape(rect)
    assert found is not None and found[0] == "rect"
    assert found[1][0] == found[1][-1], "closed"
    for got, want in zip(points_bounds(found[1]), (100, 100, 500, 400)):
        assert abs(got - want) < 5

    ellipse = _freehand([(300 + 200 * math.cos(2 * math.pi * i / 72),
                          250 + 150 * math.sin(2 * math.pi * i / 72))
                         for i in range(73)])
    found = recognize_shape(ellipse)
    assert found is not None and found[0] == "ellipse"
    assert found[1][0] == found[1][-1]
    for got, want in zip(points_bounds(found[1]), (100, 100, 500, 400)):
        assert abs(got - want) < 5

    tri = _freehand(_along([(100, 400), (500, 400), (300, 100)], close=True))
    found = recognize_shape(tri)
    assert found is not None and found[0] == "triangle"
    assert found[1][0] == found[1][-1]
    for corner in ((100, 400), (500, 400), (300, 100)):
        assert _near(found[1], *corner), corner


def test_recognize_arrow_single_stroke():
    shaft = [(i * 12.5, 0) for i in range(33)]  # tail -> tip (400, 0)
    head = [(360, -40), (400, 0), (360, 40)]    # tip -> barb -> tip -> barb
    found = recognize_shape(_freehand(shaft + head), stroke_width=7.5)
    assert found is not None and found[0] == "arrow"
    assert _near(found[1], 400, 0), "tip preserved"
    # Regenerated head: width-based 60-unit head, ±28° barbs.
    s28, c28 = math.sin(math.radians(28)), math.cos(math.radians(28))
    assert _near(found[1], 400 - 60 * c28, 60 * s28)


def test_recognize_rejects_unconfident_strokes():
    sine = _freehand([(100 + 8 * i, 200 + 60 * math.sin(i / 6))
                      for i in range(51)])
    assert recognize_shape(sine) is None
    hooked = _freehand(_along([(0, 0), (300, 0), (310, 60)]))
    assert recognize_shape(hooked) is None
    open_u = _freehand(_along([(100, 100), (500, 100), (500, 400), (100, 400)]))
    assert recognize_shape(open_u) is None
    assert recognize_shape(_freehand([(0, 0), (20, 6)])) is None  # too small
    assert recognize_shape([]) is None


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

    # --- Arrow and X-Y axes
    draw(v, Tool.ARROW, (0, 600), (300, 600))
    assert len(page.strokes) == 4, "arrow committed"
    assert (300.0, 600.0) in {(p.x, p.y) for p in page.strokes[-1].points}, "arrow tip"
    ab = points_bounds(page.strokes[-1].points)
    assert 570 < ab[1] < 573 and 627 < ab[3] < 630, f"width-7.5 head ~60 units: {ab}"
    draw(v, Tool.AXES, (100, 800), (400, 1100))
    assert len(page.strokes) == 5, "axes committed"
    coords = {(p.x, p.y) for p in page.strokes[-1].points}
    assert {(100.0, 800.0), (400.0, 800.0), (100.0, 1100.0)} <= coords, "origin + tips"
    stack.undo(); assert len(page.strokes) == 4, "undo removes axes"
    stack.redo(); assert len(page.strokes) == 5, "redo restores axes"

    # --- Recognize freehand: wobbly rect snaps perfect, squiggle kept as-is
    import math as _m

    def freehand(tool, pts):
        v.set_tool(tool)
        v._begin(tool, "mouse", pts[0])
        for p in pts[1:]:
            v._continue(p)
        v._finish()

    def wobble(seq):
        return [Point(x + ((i * 7) % 3 - 1) * 1.5, y + ((i * 11) % 3 - 1) * 1.5)
                for i, (x, y) in enumerate(seq)]

    def along(corners):
        out = []
        for (x0, y0), (x1, y1) in zip(corners, corners[1:]):
            n = max(2, round(_m.hypot(x1 - x0, y1 - y0) / 25))
            out.extend(Point(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n)
                       for i in range(n))
        out.append(Point(*corners[-1]))
        return out

    rect_pts = wobble([(p.x, p.y) for p in along(
        [(600, 100), (1000, 100), (1000, 400), (600, 400), (600, 100)])])
    freehand(Tool.RECOGNIZE, rect_pts)
    s = page.strokes[-1]
    assert s.points[0] == s.points[-1], "recognized rect closed"
    assert len(s.points) < len(rect_pts), "snapped, not the raw wobble"
    assert s.color == "#b91c1c" and s.base_width == 7.5, "pen snapshot kept"
    rb = points_bounds(s.points)
    assert abs(rb[0] - 600) < 5 and abs(rb[2] - 1000) < 5, rb
    stack.undo(); stack.redo()
    assert page.strokes[-1].points[0] == page.strokes[-1].points[-1], "undo/redo keep snap"

    sine_pts = wobble([(600 + 8 * i, 600 + 60 * __import__("math").sin(i / 6))
                       for i in range(51)])
    freehand(Tool.RECOGNIZE, sine_pts)
    s = page.strokes[-1]
    assert s.points[0] != s.points[-1] and len(s.points) > 20, "squiggle kept as drawn"

    # Plain pen never recognizes, even a perfect-looking wobble rect.
    freehand(Tool.PEN, rect_pts)
    s = page.strokes[-1]
    assert len(s.points) >= len(rect_pts) - 2, "pen stroke untouched"

    # --- Degenerate clicks add nothing
    n = len(page.strokes)
    draw(v, Tool.RECT, (50, 50), (50, 50))
    draw(v, Tool.LINE, (50, 50), (50, 50))
    draw(v, Tool.ELLIPSE, (50, 50), (50, 50))
    draw(v, Tool.ARROW, (50, 50), (50, 50))
    draw(v, Tool.AXES, (50, 50), (150, 50))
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
