"""Line-style rendering (offscreen Qt, subprocess like test_select_tools:
the import-purity tests assert the main test process never imports
PySide6).

Regression: dashed/dotted/dash_dot used to render solid — the smoothed
filled-outline path ignored stroke.style, and per-segment pens restart
the dash pattern at every segment.
"""
import os
import subprocess
import sys
import textwrap

_SCRIPT = textwrap.dedent(
    """
    import math
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QUndoStack
    from PySide6.QtWidgets import QApplication, QGraphicsPathItem, QGraphicsScene
    from inktotext.model.types import Page, Point, Stroke
    from inktotext.ui.canvas import CanvasView, Tool
    from inktotext.ui.stroke_item import StrokeItem

    app = QApplication([])


    def centerline_runs(style, base_width=4.8):
        \"\"\"Dark/light run lengths along the centreline of a rendered
        straight stroke.\"\"\"
        scene = QGraphicsScene()
        pts = [Point(x, 100, 0.5) for x in range(0, 501, 5)]
        scene.addItem(StrokeItem(Stroke(points=pts, style=style,
                                        base_width=base_width)))
        img = QImage(500, 200, QImage.Format.Format_ARGB32)
        img.fill(QColor("white"))
        painter = QPainter(img)
        scene.render(painter, QRectF(0, 0, 500, 200), QRectF(0, 0, 500, 200))
        painter.end()
        dark = [img.pixelColor(x, 100).red() < 200 for x in range(500)]
        runs, last, n = [], dark[0], 1
        for d in dark[1:]:
            if d == last:
                n += 1
            else:
                runs.append((last, n)); last, n = d, 1
        runs.append((last, n))
        return runs


    # --- Each style renders with real gaps (not solid)
    solid = centerline_runs("solid")
    assert sum(n for d, n in solid if d) / 500 > 0.95, "solid coverage"
    dashed = centerline_runs("dashed")
    dark_runs = [n for d, n in dashed if d]
    light_runs = [n for d, n in dashed if not d]
    assert len(dark_runs) > 5 and max(light_runs) >= 5, "dashed has gaps"
    assert all(n < 40 for n in dark_runs), "dashes are short"
    dotted = centerline_runs("dotted")
    dot_runs = [n for d, n in dotted if d]
    assert len(dot_runs) > 20 and max(dot_runs) <= 8, "dotted = many tiny dots"
    dash_dot = centerline_runs("dash_dot")
    dd_runs = [n for d, n in dash_dot if d]
    assert max(dd_runs) >= 20 and min(dd_runs) <= 8, "dash_dot mixes long/short"

    # --- End to end: draw a curve, select it, Style > dashed actually applies
    stack = QUndoStack()
    view = CanvasView(stack)
    view.set_page(Page())
    view.show(); app.processEvents()
    view.set_tool(Tool.PEN)
    view._begin(Tool.PEN, "mouse", Point(20, 200))
    for i in range(1, 40):
        view._continue(Point(20 + i * 12.0, 200 + 50 * math.sin(i / 5.0)))
    view._finish()
    assert view.page.strokes[0].style == "solid"
    view.set_tool(Tool.RECT_SELECT)
    view._begin(Tool.RECT_SELECT, "mouse", Point(0, 100))
    view._continue(Point(580, 300))
    view._finish()
    assert len(view.selected_strokes()) == 1, "curve selected"
    view.style_selection("dashed")
    stroke = view.page.strokes[0]
    assert stroke.style == "dashed", "model style updated"
    item = view._items[stroke.id]
    paths = [c for c in item.childItems() if isinstance(c, QGraphicsPathItem)]
    assert len(paths) == 2, "highlight + normal path items, got %r" % (item.childItems(),)
    for p in paths:
        assert p.pen().style() == Qt.PenStyle.CustomDashLine, "custom dash pen"
    # nominal width 4.8 -> on 16.8/off 9.6 absolute -> pattern [3.5, 2.0]
    # (highlight pass divides by its wider pen, phase/lengths unchanged)
    pattern = paths[-1].pen().dashPattern()
    assert abs(pattern[0] - 3.5) < 0.01 and abs(pattern[1] - 2.0) < 0.01, pattern
    stack.undo()
    assert view.page.strokes[0].style == "solid", "undo restores solid"

    print("OK")
    """
)


def test_stroke_styles_render_dashed():
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        capture_output=True, text=True, env=env, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout
