"""Render a LaTeX math string to PNG bytes via matplotlib mathtext.

Pure function module: no Qt, no GUI/global figure state. Returns None
on any parse/render failure so callers can show the raw LaTeX instead.
"""
from __future__ import annotations

import io
import logging

logger = logging.getLogger(__name__)

_cache: dict[tuple, bytes | None] = {}


def _strip_delimiters(latex: str) -> str:
    s = latex.strip()
    if s.startswith("$$") and s.endswith("$$") and len(s) >= 4:
        s = s[2:-2]
    elif s.startswith("$") and s.endswith("$") and len(s) >= 2:
        s = s[1:-1]
    return s.strip()


def render_latex(latex: str, display: bool = False, *,
                 color: str = "#111111", fontsize: float = 32.0,
                 dpi: int = 300) -> bytes | None:
    """Render *latex* (with or without $…$ wrappers) to PNG bytes.

    ``display`` renders larger, for standalone equations. Returns None
    for empty input or anything mathtext cannot parse.
    """
    if not latex:
        return None
    body = _strip_delimiters(latex)
    if not body:
        return None
    size = float(fontsize) * (1.3 if display else 1.0)
    key = (body, bool(display), color, size, int(dpi))
    if key in _cache:
        return _cache[key]
    result = _render(body, color, size, int(dpi))
    _cache[key] = result
    return result


def _render(body: str, color_hex: str, fontsize: float, dpi: int) -> bytes | None:
    try:
        import matplotlib
        matplotlib.use("Agg", force=False)
        from matplotlib.font_manager import FontProperties
        from matplotlib.mathtext import MathTextParser
        from PIL import Image

        parser = MathTextParser("agg")
        parsed = parser.parse(f"${body}$", dpi=dpi,
                              prop=FontProperties(size=fontsize))
        alpha = parsed.image  # 2-D uint8 alpha mask (0 = transparent)
        if alpha is None or alpha.size == 0:
            return None
        try:
            rgb = tuple(int(color_hex.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        except (ValueError, IndexError):
            rgb = (17, 17, 17)
        height, width = alpha.shape
        rgba = Image.new("RGBA", (width, height))
        solid = Image.new("RGBA", (width, height), rgb + (255,))
        rgba.paste(solid, (0, 0), Image.fromarray(alpha, mode="L"))
        # Small padding so glyphs don't touch the pixmap edge.
        padded = Image.new("RGBA", (width + 8, height + 8), (0, 0, 0, 0))
        padded.paste(rgba, (4, 4))
        buf = io.BytesIO()
        padded.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:  # mathtext ParseFatalException and friends
        logger.debug("LaTeX render failed for %r", body[:80], exc_info=True)
        return None
