"""Rect/ellipse marquee select tools (offscreen Qt, subprocess).

Runs in a subprocess like test_cursor_recovery: the import-purity
tests assert the main test process never imports PySide6.

Drives the canvas through its internal begin/continue/finish select
lifecycle (the same calls the mouse/tablet handlers make).
"""
import os
import subprocess
import sys
import textwrap

_SCRIPT = textwrap.dedent(
    """
    from PySide6.QtGui import QUndoStack
    from PySide6.QtWidgets import QApplication
    from inktotext.model.types import Page, Point, Stroke, TextBlock, ImageBlock
    from inktotext.ui.canvas import CanvasView, Tool

    app = QApplication([])


    def make(strokes, texts=(), images=()):
        stack = QUndoStack()
        view = CanvasView(stack)
        page = Page(strokes=list(strokes), texts=list(texts), images=list(images))
        view.set_page(page)
        view.show(); app.processEvents()
        return view, stack, page


    def marquee(view, tool, a, b):
        view.set_tool(tool)
        view._begin(tool, "mouse", Point(*a))
        view._continue(Point(*b))
        view._finish()


    def click(view, tool, pt, modifiers=None):
        # Simulate the real mouse path: _sel_press gets first chance.
        view.set_tool(tool)
        p = Point(*pt)
        if view._sel_press(p, "mouse", modifiers):
            view._sel_release(p)
            return
        view._begin(tool, "mouse", p)
        view._continue(p)
        view._finish()


    # --- Rect select: stroke centre rule via polygon, text/image by centre
    inside = Stroke(points=[Point(10, 10), Point(20, 20)])
    outside = Stroke(points=[Point(500, 500), Point(510, 510)])
    text_in = TextBlock(x=40, y=40, text="hi")
    image_out = ImageBlock(x=400, y=400, width=50, height=50)
    v, stack, page = make([inside, outside], [text_in], [image_out])
    marquee(v, Tool.RECT_SELECT, (0, 0), (100, 100))
    assert [s.id for s in v.selected_strokes()] == [inside.id], "rect strokes"
    assert [t.id for t in v.selected_texts()] == [text_in.id], "rect texts"
    assert v.selected_images() == [], "rect images"
    assert v._shape_item is None and v._select_anchor is None, "rect state cleaned"

    # --- Dragging up-left (reversed corners) selects the same region
    marquee(v, Tool.RECT_SELECT, (100, 100), (0, 0))
    assert [s.id for s in v.selected_strokes()] == [inside.id], "reversed rect"

    # --- Ellipse select: bbox corner is outside the ellipse
    corner = Stroke(points=[Point(8, 8), Point(12, 12)])
    centre = Stroke(points=[Point(50, 45), Point(50, 55)])
    v, stack, page = make([corner, centre])
    marquee(v, Tool.ELLIPSE_SELECT, (0, 0), (100, 100))
    assert [s.id for s in v.selected_strokes()] == [centre.id], "ellipse strokes"
    assert v._shape_item is None, "ellipse state cleaned"

    # --- Degenerate click (no drag) clears the selection
    marquee(v, Tool.ELLIPSE_SELECT, (50, 50), (50, 50))
    assert v.selected_strokes() == [], "degenerate ellipse clears"
    marquee(v, Tool.RECT_SELECT, (0, 0), (100, 100))
    assert [s.id for s in v.selected_strokes()] == [corner.id, centre.id], \\
        "rect includes bbox corner that ellipse excluded"
    marquee(v, Tool.RECT_SELECT, (50, 50), (50, 50))
    assert v.selected_strokes() == [], "degenerate rect clears"

    # --- Move drag works under a non-lasso select tool
    v, stack, page = make([inside])
    marquee(v, Tool.RECT_SELECT, (0, 0), (100, 100))
    # selection box hugs the ink bounds (~(0,0)-(30,30) here), not the marquee
    assert v._sel_press(Point(15, 15), "mouse"), "move press under rect tool"
    v._sel_move(Point(35, 25))
    v._sel_release(Point(35, 25))
    moved = page.get_stroke(inside.id)
    assert moved.points[0].x == 30 and moved.points[0].y == 20, "moved by (20,10)"
    stack.undo()
    assert page.get_stroke(inside.id).points[0].x == 10, "undo move"

    # --- Selection overlay is drawn for rect tool, hidden for pen tool
    marquee(v, Tool.RECT_SELECT, (0, 0), (100, 100))
    assert v._sel_box_item is not None, "overlay under rect tool"
    v.set_tool(Tool.PEN)
    assert v._sel_box_item is None, "overlay hidden under pen tool"

    # --- Click-to-select: object click selects it alone, empty click clears
    from PySide6.QtCore import Qt
    s1 = Stroke(points=[Point(10, 10), Point(110, 10)])
    s2 = Stroke(points=[Point(10, 110), Point(110, 110)])
    t1 = TextBlock(x=200, y=200, text="hello")
    i1 = ImageBlock(x=300, y=300, width=60, height=40)
    v, stack, page = make([s1, s2], [t1], [i1])
    click(v, Tool.LASSO, (60, 10))
    assert [s.id for s in v.selected_strokes()] == [s1.id], "click selects stroke"
    assert v._sel_box_item is not None, "overlay after click"
    click(v, Tool.RECT_SELECT, (60, 110), Qt.KeyboardModifier.ShiftModifier)
    assert [s.id for s in v.selected_strokes()] == [s1.id, s2.id], "Shift-click adds"
    click(v, Tool.LASSO, (60, 10), Qt.KeyboardModifier.ControlModifier)
    assert [s.id for s in v.selected_strokes()] == [s2.id], "Ctrl-click toggles off"
    assert v._sel_drag is None, "toggle-off starts no drag"
    click(v, Tool.LASSO, (60, 10))
    assert [s.id for s in v.selected_strokes()] == [s1.id], "plain click replaces"
    tc = v._text_items[t1.id].sceneBoundingRect().center()
    click(v, Tool.ELLIPSE_SELECT, (tc.x(), tc.y()))
    assert [t.id for t in v.selected_texts()] == [t1.id], "click selects text"
    assert v.selected_strokes() == []
    ic = v._image_items[i1.id].sceneBoundingRect().center()
    click(v, Tool.LASSO, (ic.x(), ic.y()))
    assert [i.id for i in v.selected_images()] == [i1.id], "click selects image"
    click(v, Tool.LASSO, (500, 500))
    assert v._selected == set(), "empty click clears"

    # --- Click then drag moves the clicked object (no prior marquee needed)
    v, stack, page = make([s1])
    click(v, Tool.RECT_SELECT, (60, 10))
    assert [s.id for s in v.selected_strokes()] == [s1.id]
    v2s = page.get_stroke(s1.id)
    # click() already released; press again (now selected) and drag
    assert v._sel_press(Point(60, 10), "mouse")
    v._sel_move(Point(80, 30))
    v._sel_release(Point(80, 30))
    assert page.get_stroke(s1.id).points[0].x == 30, "click-drag moved"
    assert page.get_stroke(s1.id).points[0].y == 30, "click-drag moved y"

    # --- Topmost stroke wins; plain click on a selected stroke keeps group
    low = Stroke(points=[Point(10, 300), Point(110, 300)])
    high = Stroke(points=[Point(60, 280), Point(60, 320)])
    v, stack, page = make([low, high])
    click(v, Tool.LASSO, (60, 300))
    assert [s.id for s in v.selected_strokes()] == [high.id], "topmost wins"
    marquee(v, Tool.RECT_SELECT, (0, 250), (200, 350))
    assert {s.id for s in v.selected_strokes()} == {low.id, high.id}
    click(v, Tool.LASSO, (60, 300))
    assert {s.id for s in v.selected_strokes()} == {low.id, high.id}, \\
        "plain click inside group keeps multi-selection"

    print("OK")
    """
)


def test_rect_and_ellipse_select_tools():
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        capture_output=True, text=True, env=env, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout
