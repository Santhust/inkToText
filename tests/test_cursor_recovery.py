"""Cursor recovery after a Wayland/compositor reset (offscreen Qt).

Regression context: on KDE/Wayland the pen could be left showing the
default arrow in every tool while the widget cursor property still
reported our bitmap cursor, so the shape check in _ensure_cursor()
passed and nothing re-applied the cursor. Proximity-enter / hover must
force a re-assert (Arrow toggle defeats Qt's identical-cursor dedup),
and a viewport-only divergence must be detected via the viewport.

Runs in a subprocess: the import-purity tests (test_model et al.)
assert this process never imports PySide6, so Qt must not leak in here.
"""
import os
import subprocess
import sys
import textwrap

_SCRIPT = textwrap.dedent(
    """
    import time
    from types import SimpleNamespace
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QCursor, QTabletEvent, QUndoStack
    from PySide6.QtWidgets import QApplication
    from inktotext.ui.canvas import CanvasView, Tool

    app = QApplication([])
    ARROW = Qt.CursorShape.ArrowCursor
    BITMAP = Qt.CursorShape.BitmapCursor


    class StubTabletEvent:
        Type = QTabletEvent.Type
        def __init__(self, type_):
            self._type = type_; self.accepted = False
        def type(self): return self._type
        def pointerType(self): return SimpleNamespace(name="Pen")
        def position(self): return QPointF(10, 10)
        def globalPosition(self): return QPointF(15, 15)
        def pressure(self): return 0.0
        def timestamp(self): return 0
        def modifiers(self): return Qt.KeyboardModifier.NoModifier
        def buttons(self): return Qt.MouseButton.NoButton
        def accept(self): self.accepted = True


    def fresh(tool=Tool.PEN):
        view = CanvasView(QUndoStack())
        view.set_tool(tool)
        view.show(); app.processEvents()
        return view


    def spy_apply(view, calls):
        orig = view._apply_cursor
        def spy(cursor, reassert=False):
            calls.append(reassert)
            orig(cursor, reassert=reassert)
        view._apply_cursor = spy


    # 1. Viewport-only divergence repaired via the viewport check.
    v = fresh()
    assert v.viewport().cursor().shape() == BITMAP
    v.viewport().setCursor(QCursor(ARROW))
    assert v.cursor().shape() == BITMAP  # the view still looks right
    v._ensure_cursor()
    assert v.viewport().cursor().shape() == BITMAP, "viewport divergence"
    v.close()

    # 2. Plain widget cursor reset repaired.
    v = fresh()
    v.setCursor(QCursor(ARROW)); v.viewport().setCursor(QCursor(ARROW))
    v._ensure_cursor()
    assert v.cursor().shape() == BITMAP and v.viewport().cursor().shape() == BITMAP
    v.close()

    # 3. Proximity-enter forces a re-assert even when shapes already match
    #    (compositor-side tablet reset is invisible to the shape check).
    v = fresh()
    calls = []; spy_apply(v, calls)
    ev = StubTabletEvent(QTabletEvent.Type.TabletEnterProximity)
    v.tabletEvent(ev)
    assert ev.accepted and calls == [True], calls
    assert v.viewport().cursor().shape() == BITMAP
    v.close()

    # 4. Tablet hover forces only when a loss was flagged / none recent.
    v = fresh()
    calls = []; spy_apply(v, calls)
    v._last_cursor_force_at = 1e18
    v._last_tablet_at = time.monotonic()  # continuous hover, not an entry
    v.tabletEvent(StubTabletEvent(QTabletEvent.Type.TabletMove))
    assert calls == [], calls
    v._cursor_force_pending = True
    v.tabletEvent(StubTabletEvent(QTabletEvent.Type.TabletMove))
    assert calls == [True] and v._cursor_force_pending is False, calls
    v.close()

    # 5. Proximity loss mid-pan ends the pan and restores the tool cursor.
    v = fresh(Tool.PAN)
    assert v.cursor().shape() == Qt.CursorShape.OpenHandCursor
    v._begin_pan(QPointF(1, 1))
    assert v.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    v.tabletEvent(StubTabletEvent(QTabletEvent.Type.TabletLeaveProximity))
    assert v.cursor().shape() == Qt.CursorShape.OpenHandCursor
    assert v._panning is False and v._cursor_force_pending is True
    v.close()

    # 6. Pen (re)entering the surface: a long tablet-event gap forces a
    #    re-assert (plus pointer warp) on the first hover move, despite a
    #    recent force; the next continuous move does not force again.
    v = fresh()
    calls = []; spy_apply(v, calls)
    warped = []; v._warp_pointer_to_pen = lambda p: warped.append(p)
    v._last_cursor_force_at = time.monotonic(); v._cursor_force_pending = False
    v._last_tablet_at = time.monotonic() - 10.0
    v.tabletEvent(StubTabletEvent(QTabletEvent.Type.TabletMove))
    assert calls == [True] and len(warped) == 1, (calls, warped)
    v.tabletEvent(StubTabletEvent(QTabletEvent.Type.TabletMove))
    assert calls == [True] and len(warped) == 1, (calls, warped)
    v.close()

    # 7. Press right after entry forces before the stroke begins.
    v = fresh()
    calls = []; spy_apply(v, calls)
    v._last_tablet_at = time.monotonic() - 10.0
    v.tabletEvent(StubTabletEvent(QTabletEvent.Type.TabletPress))
    assert calls == [True] and v._mode is Tool.PEN, calls
    v.close()

    # 8. Gap-entry diagnostics: (re)entry + warp-check lines are logged.
    import logging
    records = []
    class _Capture(logging.Handler):
        def emit(self, record): records.append(record.getMessage())
    clog = logging.getLogger("inktotext.ui.canvas")
    clog.addHandler(_Capture()); clog.setLevel(logging.DEBUG)
    v = fresh()
    v._last_tablet_at = time.monotonic() - 10.0
    v.tabletEvent(StubTabletEvent(QTabletEvent.Type.TabletMove))
    app.processEvents()
    assert any("(re)entry detected" in m for m in records), records
    assert any("tablet-entry warp check" in m for m in records), records
    assert any("reason=tablet-entry" in m for m in records), records
    v.close()
    print("cursor recovery scenarios ok")
    """
)


def test_cursor_recovery_scenarios():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=root, env=env, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert "ok" in proc.stdout
