"""Pure-Python model: Page, Stroke, Point. No Qt imports allowed here."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

SCHEMA_VERSION = 1
DEFAULT_PAGE_WIDTH = 2480   # A4 portrait at ~150 DPI (scene units)
DEFAULT_PAGE_HEIGHT = 3508


@dataclass(frozen=True)
class Point:
    x: float
    y: float
    pressure: float = 0.5    # 0.0–1.0 (mouse fallback uses 0.5)
    timestamp: int = 0       # ms, from the input event

    def __post_init__(self) -> None:
        object.__setattr__(self, "pressure", min(1.0, max(0.0, float(self.pressure))))

    def to_list(self) -> list:
        return [self.x, self.y, self.pressure, self.timestamp]

    @classmethod
    def from_list(cls, data) -> "Point":
        x, y, pressure, timestamp = data
        return cls(float(x), float(y), float(pressure), int(timestamp))


@dataclass
class Stroke:
    points: list[Point] = field(default_factory=list)
    color: str = "#111111"
    base_width: float = 4.0          # scene units at pressure ~0.5
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "color": self.color,
            "base_width": self.base_width,
            "points": [p.to_list() for p in self.points],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Stroke":
        return cls(
            points=[Point.from_list(p) for p in data.get("points", [])],
            color=data.get("color", "#111111"),
            base_width=float(data.get("base_width", 4.0)),
            id=data.get("id") or uuid.uuid4().hex,
        )


@dataclass
class Page:
    width: float = DEFAULT_PAGE_WIDTH
    height: float = DEFAULT_PAGE_HEIGHT
    strokes: list[Stroke] = field(default_factory=list)

    # --- mutation (called by undo commands, which own undo/redo) ---
    def add_stroke(self, stroke: Stroke) -> None:
        if not any(s.id == stroke.id for s in self.strokes):
            self.strokes.append(stroke)

    def remove_stroke(self, stroke_id: str) -> Stroke | None:
        for i, stroke in enumerate(self.strokes):
            if stroke.id == stroke_id:
                return self.strokes.pop(i)
        return None

    def get_stroke(self, stroke_id: str) -> Stroke | None:
        return next((s for s in self.strokes if s.id == stroke_id), None)

    # --- serialization ---
    def to_dict(self) -> dict:
        return {
            "version": SCHEMA_VERSION,
            "width": self.width,
            "height": self.height,
            "strokes": [s.to_dict() for s in self.strokes],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Page":
        if data.get("version") != SCHEMA_VERSION:
            raise ValueError(f"unsupported page version: {data.get('version')!r}")
        return cls(
            width=float(data.get("width", DEFAULT_PAGE_WIDTH)),
            height=float(data.get("height", DEFAULT_PAGE_HEIGHT)),
            strokes=[Stroke.from_dict(s) for s in data.get("strokes", [])],
        )
