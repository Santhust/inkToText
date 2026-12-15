import io

import pytest
from PIL import Image

from inktotext.model import Point, Stroke
from inktotext.ocr.rasterize import rasterize_strokes


def test_valid_png_and_exact_size():
    strokes = [Stroke(points=[Point(10, 10), Point(110, 60)])]  # 100x50 bbox
    png = rasterize_strokes(strokes, scale=2.0, padding=20)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    img = Image.open(io.BytesIO(png))
    assert img.format == "PNG"
    assert img.size == (240, 140)  # 100*2+40, 50*2+40
    assert img.mode == "RGB"
    # white background in a corner, black ink at the stroke start
    assert img.getpixel((0, 0)) == (255, 255, 255)
    assert img.getpixel((21, 21)) == (0, 0, 0)  # endpoint center (cap corner is outside)


def test_single_point_dot():
    png = rasterize_strokes([Stroke(points=[Point(5, 5)])], scale=2.0, padding=10)
    img = Image.open(io.BytesIO(png))
    assert img.size == (20, 20)
    assert img.getpixel((10, 10)) == (0, 0, 0)


def test_constant_width_ignores_pressure_and_color():
    low = Stroke(points=[Point(0, 0, 0.0), Point(100, 0, 0.0)], color="#ff0000")
    high = Stroke(points=[Point(0, 0, 1.0), Point(100, 0, 1.0)], color="#0000ff")
    imgs = [Image.open(io.BytesIO(rasterize_strokes([s]))) for s in (low, high)]
    assert [im.tobytes() for im in imgs][0] == [im.tobytes() for im in imgs][1]


def test_empty_strokes_raise():
    with pytest.raises(ValueError):
        rasterize_strokes([])
    with pytest.raises(ValueError):
        rasterize_strokes([Stroke(points=[])])


def test_bad_params_raise():
    strokes = [Stroke(points=[Point(0, 0), Point(1, 1)])]
    with pytest.raises(ValueError):
        rasterize_strokes(strokes, scale=0)
    with pytest.raises(ValueError):
        rasterize_strokes(strokes, padding=-1)
    with pytest.raises(ValueError):
        rasterize_strokes(strokes, stroke_width=0)
