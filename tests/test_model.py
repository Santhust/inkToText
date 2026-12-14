import sys

from inktotext.model import Page, Point, Stroke
from inktotext.model.geometry import stroke_hit_by_eraser


def test_model_import_does_not_pull_qt():
    assert not any(m.startswith("PySide6") for m in sys.modules)


def test_pressure_is_clamped():
    assert Point(0, 0, 2.5).pressure == 1.0
    assert Point(0, 0, -1.0).pressure == 0.0


def test_add_get_remove_stroke_by_id():
    page = Page()
    stroke = Stroke(points=[Point(1, 2, 0.5, 100)])
    page.add_stroke(stroke)
    page.add_stroke(stroke)  # duplicate id is a no-op
    assert page.get_stroke(stroke.id) is stroke
    assert len(page.strokes) == 1
    assert page.remove_stroke(stroke.id) is stroke
    assert page.remove_stroke(stroke.id) is None
    assert page.strokes == []


def test_eraser_hit_testing():
    stroke = Stroke(points=[Point(0, 0), Point(100, 0)])
    assert stroke_hit_by_eraser(stroke, Point(50, 5), radius=10)    # near segment
    assert stroke_hit_by_eraser(stroke, Point(105, 0), radius=10)   # near endpoint
    assert not stroke_hit_by_eraser(stroke, Point(50, 50), radius=10)
    assert not stroke_hit_by_eraser(Stroke(), Point(0, 0), radius=10)


def test_single_point_stroke_hit():
    dot = Stroke(points=[Point(10, 10)])
    assert stroke_hit_by_eraser(dot, Point(12, 12), radius=5)
    assert not stroke_hit_by_eraser(dot, Point(50, 50), radius=5)
