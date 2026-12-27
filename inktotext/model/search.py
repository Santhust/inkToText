"""Text search over a Document's typed text blocks (which includes
inserted OCR text) and free-standing strings (pending OCR results).
Pure Python, no Qt."""
from __future__ import annotations

from dataclasses import dataclass

from inktotext.model.types import Document


@dataclass(frozen=True)
class SearchHit:
    page_index: int          # -1 for free-standing (not-yet-inserted OCR) text
    kind: str                # "text" | "ocr"
    element_id: str          # TextBlock id, or "" for "ocr"
    snippet: str
    match_start: int         # offset of the match inside the source text


def make_snippet(text: str, start: int, length: int, context: int = 40) -> str:
    lo = max(0, start - context)
    hi = min(len(text), start + length + context)
    prefix = "…" if lo > 0 else ""
    suffix = "…" if hi < len(text) else ""
    return prefix + " ".join(text[lo:hi].split()) + suffix


def find_in_text(text: str, query: str, page_index: int, kind: str,
                 element_id: str) -> list[SearchHit]:
    """All case-insensitive occurrences of query in one string."""
    q = query.strip().casefold()
    if not q:
        return []
    haystack = text.casefold()
    hits = []
    pos = haystack.find(q)
    while pos != -1:
        hits.append(SearchHit(page_index, kind, element_id,
                              make_snippet(text, pos, len(q)), pos))
        pos = haystack.find(q, pos + max(1, len(q)))
    return hits


def search_document(document: Document, query: str) -> list[SearchHit]:
    """Hits in every page's typed text blocks, in page order."""
    hits: list[SearchHit] = []
    for index, page in enumerate(document.pages):
        for block in page.texts:
            hits.extend(find_in_text(block.text, query, index, "text", block.id))
    return hits
