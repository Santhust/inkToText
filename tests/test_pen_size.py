"""Per-stroke pen size: width derivation, legacy migration, rasterization."""
import io

import pytest
from PIL import Image

from inktotext.model.types import Document, Page, Point, Stroke
from inktotext.ocr.rasterize import rasterize_strokes
from inktotext.ui.path_builder import outline_polygon
from inktotext.ui.tuning import StrokeSettings


def _pts(pressure=0.5):
    return [Point(0, 100, pressure, 0), Point(200, 100, pressure, 16)]


# --- width derivation -------------------------------------------------------

def test_default_pen_size_renders_like_old_curve():
    s = StrokeSettings()
    assert s.pen_size == 4.8
    assert s.width_at(0.0) == pytest.approx(4.8)   # missing pressure -> default
    assert s.width_at(0.5) == pytest.approx(4.8)
    assert s.width_at(1.0) == pytest.approx(8.0)
    assert s.effective_range() == (1.6, 8.0)
    assert s.effective_range(4.8) == pytest.approx((1.6, 8.0))


def test_width_scales_around_mid_pressure():
    s = StrokeSettings()
    # Mid pressure is exactly the chosen size; light/firm keep curve shape.
    assert s.width_at(0.5, 2.0) == pytest.approx(2.0)
    assert s.width_at(1.0, 2.0) == pytest.approx(2.0 * 8.0 / 4.8)
    lo, hi = s.effective_range(2.0)
    assert lo == pytest.approx(1.6 * 2.0 / 4.8)
    assert hi == pytest.approx(8.0 * 2.0 / 4.8)
    # None base width leaves the global curve untouched.
    assert s.width_at(0.5, None) == pytest.approx(4.8)


def test_outline_height_follows_base_width():
    s = StrokeSettings()
    for base, expected in ((2.0, 2.0), (9.6, 9.6)):
        lo, hi = s.effective_range(base)
        poly = outline_polygon(_pts(0.5), lo, hi)
        ys = [y for _, y in poly]
        assert max(ys) - min(ys) == pytest.approx(expected, abs=0.3)


def test_pen_size_setting_clamped():
    s = StrokeSettings(pen_size=999.0)
    s.validate()
    assert s.pen_size == 20.0
    s = StrokeSettings(pen_size=0.0)
    s.validate()
    assert s.pen_size == 0.5


# --- legacy migration (schema bump page 2->3 / document 3->4) ---------------

def test_legacy_base_width_migrated_to_rendered_midpoint():
    page = Page.from_dict({
        "version": 2,
        "strokes": [
            {"base_width": 4.0, "points": [[0, 0, 0.5, 0]]},
            {"points": [[0, 0, 0.5, 0]]},  # missing entirely
            {"base_width": 7.5, "points": [[0, 0, 0.5, 0]]},
        ],
    })
    assert [s.base_width for s in page.strokes] == [4.8, 4.8, 7.5]

    doc = Document.from_dict({
        "version": 3, "current_index": 0,
        "pages": [{"strokes": [{"base_width": 4.0, "points": [[0, 0, 0.5, 0]]}]}],
    })
    assert doc.pages[0].strokes[0].base_width == 4.8


def test_new_files_keep_deliberate_size_including_4():
    page = Page(strokes=[Stroke(points=_pts(), base_width=4.0)])
    assert Page.from_dict(page.to_dict()) == page

    doc = Document.from_dict({
        "version": 4, "current_index": 0,
        "pages": [{"strokes": [{"base_width": 4.0, "points": [[0, 0, 0.5, 0]]}]}],
    })
    assert doc.pages[0].strokes[0].base_width == 4.0
    assert page.to_dict()["version"] == 4
    assert doc.to_dict()["version"] == 5


def test_stroke_base_width_clamped():
    assert Stroke(base_width=0.0).base_width == 0.1
    assert Stroke(base_width=10_000.0).base_width == 100.0
    assert Stroke().base_width == 4.8


# --- OCR rasterization follows per-stroke size ------------------------------

def _ink_pixels(stroke):
    img = Image.open(io.BytesIO(rasterize_strokes([stroke], scale=2.0)))
    return sum(1 for px in img.convert("L").getdata() if px < 128)


def test_rasterize_uses_per_stroke_base_width():
    thin = Stroke(points=_pts(), base_width=1.0)
    thick = Stroke(points=_pts(), base_width=12.0)
    assert _ink_pixels(thick) > _ink_pixels(thin) * 4
