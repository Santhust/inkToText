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


@dataclass
class StrokeSettings:
    # Pressure -> width mapping (scene units, A4 page). Mouse pressure is 0.5.
    min_width: float = 1.6
    max_width: float = 8.0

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

    # Pen pointer shape/size (screen pixels).
    pointer_shape: str = "dot_circle"  # "dot_circle"|"crosshair"|"dot"|"circle"
    pointer_size_px: int = 24

    # Last-used pen color (hex), applied to new strokes.
    pen_color: str = "#111111"

    # Default font size for new typed text blocks (scene units).
    text_font_size: float = 48.0

    def validate(self) -> None:
        """Clamp everything to sane ranges; unknown enums fall back."""
        self.min_width = min(50.0, max(0.1, float(self.min_width)))
        self.max_width = max(self.min_width, min(100.0, float(self.max_width)))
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
        if self.input_filter_kind not in FILTER_KINDS:
            self.input_filter_kind = "one_euro"
        if self.pointer_shape not in POINTER_SHAPES:
            self.pointer_shape = "dot_circle"
        if not _HEX_COLOR.match(self.pen_color or ""):
            self.pen_color = "#111111"
        else:
            self.pen_color = self.pen_color.lower()

    def width_at(self, pressure: float) -> float:
        p = pressure if pressure > 0 else self.default_pressure
        p = min(1.0, max(0.0, p))
        return self.min_width + (self.max_width - self.min_width) * p
