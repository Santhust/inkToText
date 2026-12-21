"""Provider abstraction for OCR backends. No Qt, no SDK imports here."""
from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

OCR_PROMPT = (
    "Transcribe the handwriting. Use type 'math' with valid LaTeX for "
    "any equation or formula, 'text' for ordinary prose, and 'table' "
    "for tables. Do not solve or explain anything."
)

BLOCK_TYPES = ("text", "math", "table")


@dataclass
class OCRBlock:
    """One transcribed block: prose, a math expression, or a table.

    ``content`` is used by text blocks, ``latex`` by math blocks and
    ``rows`` by table blocks; the other fields stay at their defaults.
    Mutable so the result panel can edit blocks in place.
    """
    type: str
    content: str = ""
    latex: str = ""
    rows: list[list[str]] = field(default_factory=list)
    display: bool = False

    def __post_init__(self) -> None:
        if self.type not in BLOCK_TYPES:
            self.type = "text"
        self.content = self.content or ""
        self.latex = (self.latex or "").strip()
        self.rows = [[str(cell) for cell in row] for row in (self.rows or [])]
        self.display = bool(self.display)


# JSON schema handed to Gemini's structured output (and described to
# OpenAI-compatible endpoints in the prompt). Every field is always
# present; unused ones are empty/false.
OCR_BLOCK_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": list(BLOCK_TYPES)},
                    "content": {"type": "string"},
                    "latex": {"type": "string"},
                    "rows": {
                        "type": "array",
                        "items": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                    "display": {"type": "boolean"},
                },
                "required": ["type", "content", "latex", "rows", "display"],
            },
        }
    },
    "required": ["blocks"],
}


def parse_blocks(raw: str) -> list[OCRBlock] | None:
    """Parse a structured-OCR JSON response into blocks.

    Returns None when *raw* is not usable structured output (caller
    falls back to a plain-text block); empty blocks are dropped.
    """
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict) and isinstance(data.get("blocks"), list):
        items = data["blocks"]
    else:
        return None
    blocks: list[OCRBlock] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        btype = item.get("type")
        if btype not in BLOCK_TYPES:
            btype = "text"
        content = item.get("content")
        latex = item.get("latex")
        rows = item.get("rows")
        block = OCRBlock(
            type=btype,
            content=content if isinstance(content, str) else "",
            latex=latex if isinstance(latex, str) else "",
            rows=rows if isinstance(rows, list) else [],
            display=item.get("display", False),
        )
        if btype == "text" and not block.content.strip():
            continue
        if btype == "math" and not block.latex:
            continue
        if btype == "table" and not any(any(c.strip() for c in r) for r in block.rows):
            continue
        blocks.append(block)
    return blocks or None


def blocks_to_plain_text(blocks: list[OCRBlock]) -> str:
    """Clipboard/plain-text serialization of OCR blocks."""
    parts: list[str] = []
    for block in blocks:
        if block.type == "math":
            latex = block.latex.strip().strip("$").strip()
            parts.append(f"$${latex}$$" if block.display else f"${latex}$")
        elif block.type == "table":
            parts.append("\n".join("\t".join(row) for row in block.rows))
        elif block.content.strip():
            parts.append(block.content)
    return "\n".join(p for p in parts if p != "")


class OCRProviderError(Exception):
    """User-safe OCR failure; str(exc) is shown verbatim in the UI."""


class MissingAPIKeyError(OCRProviderError):
    pass


class ModelNotConfiguredError(OCRProviderError):
    pass


class OCRTimeoutError(OCRProviderError):
    pass


class OCRNetworkError(OCRProviderError):
    pass


class OCRServiceError(OCRProviderError):
    pass


class OCRProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """Short display name, e.g. 'Gemini'."""

    @property
    def model_name(self) -> str:
        return ""

    @abstractmethod
    def transcribe(self, png_bytes: bytes) -> list[OCRBlock]:
        """Transcribe a PNG of handwriting into ordered blocks.
        Raises OCRProviderError subclasses."""
