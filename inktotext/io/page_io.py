"""JSON save/load for a Page. Pure Python — no Qt."""
from __future__ import annotations

import json
from pathlib import Path

from inktotext.model.types import Page


def save_page(page: Page, path: str | Path) -> None:
    Path(path).write_text(json.dumps(page.to_dict(), indent=2), encoding="utf-8")


def load_page(path: str | Path) -> Page:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Page.from_dict(data)
