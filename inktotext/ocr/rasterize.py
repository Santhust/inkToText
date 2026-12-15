"""Rasterize selected strokes to PNG bytes. Pure: model in, bytes out, no GUI.

Black ink on white, per-stroke constant width from each stroke's
base_width (color/pressure ignored; ``stroke_width`` is the fallback for a
stroke with no usable base_width), cropped to the strokes' bounding box
plus padding (in output pixels).
"""
from __future__ import annotations

import io

from PIL import Image, ImageDraw

from inktotext.model.types import Stroke
from inktotext.ui.path_builder import flatten

INK = (0, 0, 0)
PAPER = (255, 255, 255)


def rasterize_strokes(
    strokes: list[Stroke],
    scale: float = 2.0,
    padding: int = 20,
    stroke_width: float = 4.0,
) -> bytes:
    strokes = [s for s in strokes if s.points]
    if not strokes:
        raise ValueError("no strokes to rasterize")
    if scale <= 0:
        raise ValueError("scale must be positive")
    if padding < 0:
        raise ValueError("padding must be non-negative")
    if stroke_width <= 0:
        raise ValueError("stroke_width must be positive")

    pts = [p for s in strokes for p in s.points]
    min_x = min(p.x for p in pts)
    max_x = max(p.x for p in pts)
    min_y = min(p.y for p in pts)
    max_y = max(p.y for p in pts)

    width = max(1, round((max_x - min_x) * scale) + 2 * padding)
    height = max(1, round((max_y - min_y) * scale) + 2 * padding)

    image = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(image)
    for stroke in strokes:
        own = stroke.base_width or stroke_width
        line_w = max(1, round(own * scale))
        # flatten() yields nothing for a single point; fall back to raw points
        samples = flatten(stroke.points) or stroke.points
        coords = [((s.x - min_x) * scale + padding,
                   (s.y - min_y) * scale + padding) for s in samples]
        if len(coords) == 1:
            x, y = coords[0]
            r = line_w / 2.0
            draw.ellipse([x - r, y - r, x + r, y + r], fill=INK)
        elif coords:
            draw.line(coords, fill=INK, width=line_w, joint="curve")

    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()
