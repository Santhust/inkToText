"""All hand-tuning knobs for ink smoothing and the pen pointer live here.

Values are edited in the Preferences dialog (Edit → Preferences) and
persisted via QSettings; the defaults below apply on first run and are
the fallback for anything missing/corrupt in storage.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

FILTER_KINDS = ("off", "ema", "one_euro")
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
POINTER_SHAPES = ("dot_circle", "crosshair", "dot", "circle")

PEN_RING_MIN_PX = 10
PEN_RING_MAX_PX = 64


def pen_ring_diameter_px(pen_size: float, scale: float) -> int:
    """Ring diameter for the pen cursor, in screen pixels.

    Deliberately exaggerated relative to the true on-screen footprint
    (``pen_size * scale``): at fit-to-window zoom (~0.2) the real
    footprint is 1-4px for every usable pen size, which clamped to a
    fixed floor and made the ring look unresponsive. The factor of 2
    makes size changes obvious at any zoom; below 100% zoom the ring
    holds its 100% size (``max(scale, 1.0)``) instead of shrinking
    invisibly, and above 100% it keeps growing with zoom, capped.
    The 16px base keeps even the thinnest pens comfortably visible:
    thickness 1 draws an 18px ring (what thickness 5 drew before the
    base was raised).
    """
    diameter = round(16 + 2.0 * pen_size * max(scale, 1.0))
    return min(PEN_RING_MAX_PX, max(PEN_RING_MIN_PX, diameter))


@dataclass
class StrokeSettings:
    # Pressure -> width mapping (scene units, A4 page). Mouse pressure is 0.5.
    # These set the curve *shape*; each stroke's own base_width (snapshot of
    # pen_size at pen-down) sets where on the curve it sits at mid pressure.
    min_width: float = 1.6
    max_width: float = 8.0

    # Pen size for NEW strokes: width in scene units at pressure ~0.5.
    # 4.8 is the old curve midpoint, so default ink looks unchanged.
    pen_size: float = 4.8

    # Render-time smoothing (never alters stored points).
    render_smoothing: bool = True
    flatten_subdivisions: int = 8   # samples per Bézier segment when flattening

    # Input-time filter (when on, filtered points are what gets stored).
    # input_filter_enabled is the master switch (View menu); *_kind picks
    # the algorithm. "off" kind always passes through.
    input_filter_enabled: bool = True
    input_filter_kind: str = "one_euro"   # "off" | "ema" | "one_euro"
    one_euro_min_cutoff: float = 2.0    # Hz; lower = smoother but laggier
    one_euro_beta: float = 0.007        # higher = less smoothing at speed
    one_euro_d_cutoff: float = 1.0      # Hz, derivative low-pass
    ema_alpha: float = 0.35             # EMA weight of the newest sample

    # Samples closer than this (scene units) to the last kept point are dropped.
    min_point_distance: float = 0.75

    # Render-time only: consecutive points closer than this are collapsed
    # before drawing (old strokes recorded on an integer grid have many
    # duplicates; they manufacture self-intersecting outlines). Stored raw
    # points are never modified.
    render_dedupe_distance: float = 0.5

    # Pressure <= 0 (missing/legacy data) renders at this pressure.
    default_pressure: float = 0.5

    # Pen pointer shape. The cursor ring tracks pen size (exaggerated,
    # see pen_ring_diameter_px above), not a fixed pixel size;
    # pointer_size_px is retained only for settings compatibility.
    pointer_shape: str = "dot_circle"  # "dot_circle"|"crosshair"|"dot"|"circle"
    pointer_size_px: int = 24

    # Last-used pen color (hex), applied to new strokes.
    pen_color: str = "#111111"

    # Last-used pen stroke style, applied to new strokes.
    pen_style: str = "solid"  # solid | dashed | dotted | dash_dot

    # Default font size for new typed text blocks (scene units).
    text_font_size: float = 48.0

    # Reopen the most recently opened/saved file on startup when set.
    restore_last_file_on_startup: bool = True

    def validate(self) -> None:
        """Clamp everything to sane ranges; unknown enums fall back."""
        self.min_width = min(50.0, max(0.1, float(self.min_width)))
        self.max_width = max(self.min_width, min(100.0, float(self.max_width)))
        self.pen_size = min(20.0, max(0.5, float(self.pen_size)))
        self.flatten_subdivisions = max(1, min(64, int(self.flatten_subdivisions)))
        self.one_euro_min_cutoff = max(0.05, float(self.one_euro_min_cutoff))
        self.one_euro_beta = max(0.0, float(self.one_euro_beta))
        self.one_euro_d_cutoff = max(0.05, float(self.one_euro_d_cutoff))
        self.ema_alpha = min(1.0, max(0.01, float(self.ema_alpha)))
        self.min_point_distance = max(0.0, float(self.min_point_distance))
        self.render_dedupe_distance = max(0.0, float(self.render_dedupe_distance))
        self.default_pressure = min(1.0, max(0.0, float(self.default_pressure)))
        self.pointer_size_px = max(10, min(64, int(self.pointer_size_px)))
        self.text_font_size = min(200.0, max(8.0, float(self.text_font_size)))
        self.restore_last_file_on_startup = bool(
            self.restore_last_file_on_startup)
        if self.input_filter_kind not in FILTER_KINDS:
            self.input_filter_kind = "one_euro"
        if self.pointer_shape not in POINTER_SHAPES:
            self.pointer_shape = "dot_circle"
        if not _HEX_COLOR.match(self.pen_color or ""):
            self.pen_color = "#111111"
        else:
            self.pen_color = self.pen_color.lower()
        if self.pen_style not in ("solid", "dashed", "dotted", "dash_dot"):
            self.pen_style = "solid"

    def effective_range(self, base_width: float | None = None) -> tuple[float, float]:
        """(min, max) widths for a stroke whose mid-pressure width is
        ``base_width``. The global curve is scaled so its midpoint lands on
        ``base_width``; None keeps the unscaled curve."""
        if base_width is None:
            return self.min_width, self.max_width
        mid = (self.min_width + self.max_width) / 2.0
        if mid <= 0:
            base_width = float(base_width)
            return base_width, base_width
        factor = float(base_width) / mid
        return self.min_width * factor, self.max_width * factor

    def width_at(self, pressure: float, base_width: float | None = None) -> float:
        p = pressure if pressure > 0 else self.default_pressure
        p = min(1.0, max(0.0, p))
        lo, hi = self.effective_range(base_width)
        return lo + (hi - lo) * p
