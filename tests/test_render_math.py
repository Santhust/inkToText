"""render_latex: PNG bytes for valid LaTeX, None for anything else."""
import io

import pytest
from PIL import Image

pytest.importorskip("matplotlib")

from inktotext.render.math import render_latex  # noqa: E402


def _size(png: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(png)).size


def test_valid_latex_renders_png():
    png = render_latex(r"\frac{a+b}{2}")
    assert png is not None
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = _size(png)
    assert width > 8 and height > 8


def test_delimiters_are_stripped():
    assert render_latex(r"$x^2$") == render_latex(r"x^2")
    assert render_latex(r"$$x^2$$") == render_latex(r"x^2")
    assert render_latex(r"$$\frac{1}{2}$$") is not None


def test_display_renders_larger():
    inline = render_latex(r"\frac{a}{b}")
    display = render_latex(r"\frac{a}{b}", display=True)
    assert inline is not None and display is not None
    assert _size(display)[1] > _size(inline)[1]
    assert _size(display)[0] > _size(inline)[0]


@pytest.mark.parametrize("bad", ["", "   ", "$$ $$", r"\frac{1}{", r"\nope{1}", r"\begin{aligned}x\end{aligned}"])
def test_unrenderable_returns_none(bad):
    assert render_latex(bad) is None


def test_color_is_applied():
    png = render_latex("x", color="#ff0000")
    assert png is not None
    image = Image.open(io.BytesIO(png)).convert("RGBA")
    reds = [p for p in image.getdata() if p[3] > 128]
    assert reds and all(p[0] > 200 and p[1] < 80 and p[2] < 80 for p in reds[:20])
