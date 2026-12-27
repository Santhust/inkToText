from pathlib import Path

import pytest

from inktotext.io.page_io import (
    CorruptDocumentError, backup_path, clear_recovery, load_document,
    load_page, load_recovery, save_document, save_page, save_recovery,
)
from inktotext.model import Document, Page, Point, Stroke


def sample_page() -> Page:
    return Page(strokes=[
        Stroke(
            points=[Point(10.5, 20.25, 0.0, 1000), Point(30, 40, 0.75, 1016),
                    Point(50, 60, 1.0, 1032)],
            color="#ff0000", base_width=5.0),
        Stroke(points=[Point(1, 1, 0.5, 0)]),  # a tap-dot
        Stroke(points=[]),                     # empty stroke survives too
    ])


def test_json_round_trip(tmp_path):
    original = sample_page()
    path = tmp_path / "page.json"
    save_page(original, path)
    loaded = load_page(path)
    assert loaded == original
    assert loaded.strokes[0].points[1] == Point(30, 40, 0.75, 1016)


def test_dict_round_trip():
    page = sample_page()
    assert Page.from_dict(page.to_dict()) == page


def test_unknown_version_rejected():
    with pytest.raises(ValueError):
        Page.from_dict({"version": 999, "strokes": []})
    with pytest.raises(ValueError):
        Document.from_dict({"version": 999, "pages": []})


def test_document_round_trip(tmp_path):
    doc = Document(pages=[
        sample_page(),
        Page(strokes=[Stroke(points=[Point(9, 9, 0.25, 42)], color="#1d4ed8")]),
    ], current_index=1)
    path = tmp_path / "doc.json"
    save_document(doc, path)
    assert load_document(path) == doc


def test_legacy_single_page_file_loads_as_document(tmp_path):
    page = sample_page()
    path = tmp_path / "legacy.json"
    save_page(page, path)  # version-1 single-page format
    doc = load_document(path)
    assert doc.pages == [page] and doc.current_index == 0


def test_second_save_keeps_backup_of_first(tmp_path):
    path = tmp_path / "doc.json"
    first = Document(pages=[sample_page()])
    save_document(first, path)
    assert not backup_path(path).exists()
    save_document(Document(pages=[Page()]), path)
    assert load_document(backup_path(path)) == first
    assert not list(tmp_path.glob("*.tmp"))  # no temp files left behind


def test_corrupt_file_raises_friendly_error_and_backup_survives(tmp_path):
    path = tmp_path / "doc.json"
    save_document(Document(pages=[sample_page()]), path)
    save_document(Document(pages=[sample_page()]), path)  # creates .bak
    path.write_text("{not json")
    with pytest.raises(CorruptDocumentError, match="doc.json"):
        load_document(path)
    assert issubclass(CorruptDocumentError, ValueError)  # old excepts still work
    assert load_document(backup_path(path)).pages[0].strokes


def test_recovery_round_trip_and_clear(tmp_path):
    rec = tmp_path / "recovery.json"
    assert load_recovery(rec) is None
    doc = Document(pages=[sample_page()])
    save_recovery(doc, tmp_path / "notes.json", rec)
    loaded, source, saved_at = load_recovery(rec)
    assert loaded == doc and source.endswith("notes.json") and saved_at
    save_recovery(doc, Path("Untitled"), rec)
    assert load_recovery(rec)[1] is None  # Untitled has no source path
    clear_recovery(rec)
    assert load_recovery(rec) is None


def test_missing_fields_get_defaults(tmp_path):
    path = tmp_path / "minimal.json"
    path.write_text('{"version": 1, "strokes": [{"points": [[0, 0, 0.5, 7]]}]}')
    page = load_page(path)
    assert page.width == 2480 and page.height == 3508
    assert page.strokes[0].points[0] == Point(0, 0, 0.5, 7)
