"""Pure-Python model: Page, Stroke, Point. No Qt imports allowed here."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

SCHEMA_VERSION = 4        # single-page files (2 adds typed text blocks;
                          # 3 makes Stroke.base_width the real per-stroke pen size;
                          # 4 adds ImageBlocks with metadata, e.g. math LaTeX)
DOCUMENT_SCHEMA_VERSION = 5  # multi-page files
DEFAULT_PAGE_WIDTH = 2480   # A4 portrait at ~150 DPI (scene units)
DEFAULT_PAGE_HEIGHT = 3508
DEFAULT_TEXT_FONT_SIZE = 48.0  # scene units (~12pt at 150 DPI)
DEFAULT_BASE_WIDTH = 4.8    # scene units at pressure ~0.5 (matches the
                            # default min/max width curve's midpoint)
LEGACY_BASE_WIDTH = 4.0     # pre-v3 files always stored this unused default
SCENE_UNITS_PER_INCH = 300.0
# Page-size presets in scene units (300/inch): A4 and Letter at that scale.
PAGE_SIZES = {
    "A4": (2480.0, 3508.0),
    "Letter": (2550.0, 3300.0),
    "A5": (1748.0, 2480.0),
    "16:9 slide": (4224.0, 2376.0),
}
PAGE_TEMPLATES = ("blank", "ruled", "grid", "dotted")


def mm_to_scene(mm: float) -> float:
    return float(mm) / 25.4 * SCENE_UNITS_PER_INCH


def scene_to_mm(scene: float) -> float:
    return float(scene) / SCENE_UNITS_PER_INCH * 25.4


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
    base_width: float = DEFAULT_BASE_WIDTH  # scene units at pressure ~0.5
    opacity: float = 1.0  # 0.0-1.0
    style: str = "solid"  # solid, dashed, dotted, dash_dot
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        self.base_width = min(100.0, max(0.1, float(self.base_width)))
        self.opacity = min(1.0, max(0.0, float(self.opacity)))
        if self.style not in ("solid", "dashed", "dotted", "dash_dot"):
            self.style = "solid"

    def copy(self) -> "Stroke":
        """Snapshot with the same id (Points are immutable, list is not)."""
        return Stroke(points=list(self.points), color=self.color,
                      base_width=self.base_width, opacity=self.opacity,
                      style=self.style, id=self.id)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "color": self.color,
            "base_width": self.base_width,
            "opacity": self.opacity,
            "style": self.style,
            "points": [p.to_list() for p in self.points],
        }

    @classmethod
    def from_dict(cls, data: dict, legacy: bool = False) -> "Stroke":
        raw = data.get("base_width")
        if raw is None:
            base_width = DEFAULT_BASE_WIDTH
        else:
            base_width = float(raw)
            # Pre-v3 files stored 4.0 for every stroke although the renderer
            # ignored it and drew the 4.8 midpoint width; migrate that exact
            # legacy default so old ink keeps its on-paper look. (New files
            # may legitimately choose 4.0, hence the version-gated flag.)
            if legacy and base_width == LEGACY_BASE_WIDTH:
                base_width = DEFAULT_BASE_WIDTH
        return cls(
            points=[Point.from_list(p) for p in data.get("points", [])],
            color=data.get("color", "#111111"),
            base_width=base_width,
            opacity=float(data.get("opacity", 1.0)),
            style=data.get("style", "solid"),
            id=data.get("id") or uuid.uuid4().hex,
        )


@dataclass
class TextBlock:
    """A typed text box placed on the page. x/y is its top-left origin in
    scene units; width/height are derived at render time (font metrics live
    in the UI layer, so the model stores no size)."""
    x: float = 0.0
    y: float = 0.0
    text: str = ""
    color: str = "#111111"
    font_size: float = DEFAULT_TEXT_FONT_SIZE
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        object.__setattr__(self, "font_size",
                           min(500.0, max(1.0, float(self.font_size))))
        object.__setattr__(self, "x", float(self.x))
        object.__setattr__(self, "y", float(self.y))

    def copy(self) -> "TextBlock":
        return TextBlock(x=self.x, y=self.y, text=self.text, color=self.color,
                         font_size=self.font_size, id=self.id)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "x": self.x,
            "y": self.y,
            "text": self.text,
            "color": self.color,
            "font_size": self.font_size,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "TextBlock":
        return cls(
            x=float(data.get("x", 0.0)),
            y=float(data.get("y", 0.0)),
            text=str(data.get("text", "")),
            color=data.get("color", "#111111"),
            font_size=float(data.get("font_size", DEFAULT_TEXT_FONT_SIZE)),
            id=data.get("id") or uuid.uuid4().hex,
        )


@dataclass
class ImageBlock:
    """An image placed on the page (e.g. rendered math). x/y is its
    top-left origin and width/height its size, in scene units. The
    image bytes are NOT stored: the item is re-rendered from
    ``metadata`` on load — for math, ``metadata["latex"]`` (and
    ``metadata["display"]``) let it be re-edited and re-rendered."""
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    rotation: float = 0.0
    metadata: dict = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        for name in ("x", "y", "width", "height"):
            object.__setattr__(self, name, max(0.0, float(getattr(self, name))))
        self.rotation = float(self.rotation) % 360.0
        if not isinstance(self.metadata, dict):
            self.metadata = {}

    def copy(self) -> "ImageBlock":
        return ImageBlock(x=self.x, y=self.y, width=self.width,
                          height=self.height, rotation=self.rotation,
                          metadata=dict(self.metadata), id=self.id)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "rotation": self.rotation,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ImageBlock":
        meta = data.get("metadata")
        return cls(
            x=float(data.get("x", 0.0)),
            y=float(data.get("y", 0.0)),
            width=float(data.get("width", 0.0)),
            height=float(data.get("height", 0.0)),
            rotation=float(data.get("rotation", 0.0)),
            metadata=dict(meta) if isinstance(meta, dict) else {},
            id=data.get("id") or uuid.uuid4().hex,
        )


@dataclass
class Page:
    width: float = DEFAULT_PAGE_WIDTH
    height: float = DEFAULT_PAGE_HEIGHT
    strokes: list[Stroke] = field(default_factory=list)
    texts: list[TextBlock] = field(default_factory=list)
    images: list[ImageBlock] = field(default_factory=list)
    template: str = "blank"          # blank | ruled | grid | dotted
    background_b64: str = ""         # base64 PNG full-page background, "" = none

    def __post_init__(self) -> None:
        if self.template not in PAGE_TEMPLATES:
            self.template = "blank"
        if not isinstance(self.background_b64, str):
            self.background_b64 = ""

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

    def add_text(self, block: TextBlock) -> None:
        if not any(t.id == block.id for t in self.texts):
            self.texts.append(block)

    def remove_text(self, text_id: str) -> TextBlock | None:
        for i, block in enumerate(self.texts):
            if block.id == text_id:
                return self.texts.pop(i)
        return None

    def get_text(self, text_id: str) -> TextBlock | None:
        return next((t for t in self.texts if t.id == text_id), None)

    def add_image(self, block: ImageBlock) -> None:
        if not any(i.id == block.id for i in self.images):
            self.images.append(block)

    def remove_image(self, image_id: str) -> ImageBlock | None:
        for i, block in enumerate(self.images):
            if block.id == image_id:
                return self.images.pop(i)
        return None

    def get_image(self, image_id: str) -> ImageBlock | None:
        return next((i for i in self.images if i.id == image_id), None)

    def element_count(self) -> int:
        return len(self.strokes) + len(self.texts) + len(self.images)

    # --- serialization ---
    def to_page_dict(self) -> dict:
        """Page content without a schema version (embedded in documents)."""
        return {
            "width": self.width,
            "height": self.height,
            "strokes": [s.to_dict() for s in self.strokes],
            "texts": [t.to_dict() for t in self.texts],
            "images": [i.to_dict() for i in self.images],
            "template": self.template,
            "background_b64": self.background_b64,
        }

    @classmethod
    def from_page_dict(cls, data: dict, legacy: bool = False) -> "Page":
        return cls(
            width=float(data.get("width", DEFAULT_PAGE_WIDTH)),
            height=float(data.get("height", DEFAULT_PAGE_HEIGHT)),
            strokes=[Stroke.from_dict(s, legacy=legacy)
                     for s in data.get("strokes", [])],
            texts=[TextBlock.from_dict(t) for t in data.get("texts", [])],
            images=[ImageBlock.from_dict(i) for i in data.get("images", [])],
            template=str(data.get("template") or "blank"),
            background_b64=str(data.get("background_b64") or ""),
        )

    def to_dict(self) -> dict:
        return {"version": SCHEMA_VERSION, **self.to_page_dict()}

    @classmethod
    def from_dict(cls, data: dict) -> "Page":
        if data.get("version") not in (1, 2, 3, SCHEMA_VERSION):
            raise ValueError(f"unsupported page version: {data.get('version')!r}")
        # Pre-v3 files stored a meaningless 4.0 base_width (see Stroke);
        # v3+ files' widths are deliberate and must be kept as-is.
        return cls.from_page_dict(data, legacy=(data.get("version") or 0) < 3)


@dataclass
class Document:
    """A multi-page notebook: ordered pages plus the current one."""
    pages: list[Page] = field(default_factory=lambda: [Page()])
    current_index: int = 0

    def __post_init__(self) -> None:
        if not self.pages:
            self.pages = [Page()]
        self.current_index = max(0, min(self.current_index, len(self.pages) - 1))

    @property
    def current_page(self) -> Page:
        return self.pages[self.current_index]

    def add_page(self) -> Page:
        """Insert a blank page after the current one and select it."""
        current = self.current_page
        page = Page(width=current.width, height=current.height,
                    template=current.template)
        self.pages.insert(self.current_index + 1, page)
        self.current_index += 1
        return page

    def delete_current_page(self) -> bool:
        """Remove the current page; always keeps at least one page."""
        if len(self.pages) <= 1:
            return False
        del self.pages[self.current_index]
        self.current_index = min(self.current_index, len(self.pages) - 1)
        return True

    def to_dict(self) -> dict:
        return {
            "version": DOCUMENT_SCHEMA_VERSION,
            "current_index": self.current_index,
            "pages": [p.to_page_dict() for p in self.pages],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Document":
        version = data.get("version")
        if version in (2, 3, 4, DOCUMENT_SCHEMA_VERSION) and "pages" in data:
            return cls(
                pages=[Page.from_page_dict(
                    p, legacy=version < 4)
                    for p in data.get("pages", [])],
                current_index=int(data.get("current_index", 0)),
            )
        if version in (1, 2, 3, SCHEMA_VERSION):  # legacy single-page file
            return cls(pages=[Page.from_dict(data)])
        raise ValueError(f"unsupported document version: {version!r}")
