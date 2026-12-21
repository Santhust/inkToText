import sys

import pytest

from inktotext.io.page_io import load_document, load_page, save_document, save_page
from inktotext.model import Document, ImageBlock, Page, Point, Stroke, TextBlock
from inktotext.model.geometry import point_in_polygon, point_in_rect_expanded


def test_model_import_does_not_pull_qt():
    assert not any(m.startswith("PySide6") for m in sys.modules)


def test_textblock_defaults_and_clamping():
    block = TextBlock()
    assert block.text == "" and block.color == "#111111"
    assert block.font_size == 48.0 and block.id
    assert TextBlock(font_size=0).font_size == 1.0
    assert TextBlock(font_size=9999).font_size == 500.0


def test_page_add_get_remove_text_by_id():
    page = Page()
    block = TextBlock(x=10, y=20, text="hi")
    page.add_text(block)
    page.add_text(block)  # duplicate id is a no-op
    assert page.get_text(block.id) is block
    assert len(page.texts) == 1 and page.element_count() == 1
    assert page.remove_text(block.id) is block
    assert page.remove_text(block.id) is None
    assert page.texts == []


def test_text_dict_round_trip_and_defaults():
    block = TextBlock(x=1.5, y=2.5, text="a\nb", color="#b91c1c", font_size=72)
    assert TextBlock.from_dict(block.to_dict()) == block
    minimal = TextBlock.from_dict({"x": 3})
    assert minimal.y == 0.0 and minimal.text == "" and minimal.font_size == 48.0


def sample_page_with_text() -> Page:
    return Page(
        strokes=[Stroke(points=[Point(1, 1, 0.5, 7)])],
        texts=[TextBlock(x=100, y=200, text="hello\nworld", font_size=60)],
    )


def test_page_json_round_trip_with_text(tmp_path):
    page = sample_page_with_text()
    path = tmp_path / "page.json"
    save_page(page, path)
    assert load_page(path) == page


def test_document_json_round_trip_with_text(tmp_path):
    doc = Document(pages=[sample_page_with_text(), Page()], current_index=1)
    path = tmp_path / "doc.json"
    save_document(doc, path)
    assert load_document(path) == doc


def test_legacy_files_without_texts_load_empty(tmp_path):
    path = tmp_path / "legacy.json"
    path.write_text('{"version": 1, "strokes": [{"points": [[0, 0, 0.5, 7]]}]}')
    assert load_page(path).texts == []

    doc_path = tmp_path / "legacy_doc.json"
    doc_path.write_text(
        '{"version": 2, "current_index": 0, "pages": '
        '[{"width": 100, "height": 100, "strokes": []}]}')
    assert load_document(doc_path).pages[0].texts == []


def test_unknown_versions_still_rejected():
    with pytest.raises(ValueError):
        Page.from_dict({"version": 999, "strokes": [], "texts": []})
    with pytest.raises(ValueError):
        Document.from_dict({"version": 999, "pages": []})


def test_eraser_rect_expanded_hit():
    # Rect centred (100, 100), half-extents 40x10.
    assert point_in_rect_expanded(Point(100, 100), 100, 100, 40, 10, 5)
    assert point_in_rect_expanded(Point(143, 100), 100, 100, 40, 10, 5)  # within radius
    assert not point_in_rect_expanded(Point(150, 100), 100, 100, 40, 10, 5)
    assert point_in_rect_expanded(Point(100, 114, ), 100, 100, 40, 10, 5)
    assert not point_in_rect_expanded(Point(100, 130), 100, 100, 40, 10, 5)
    # Corner: Chebyshev-style growth would hit, Euclidean must not.
    assert not point_in_rect_expanded(Point(144, 114), 100, 100, 40, 10, 5)


def test_imageblock_round_trip_with_latex_metadata(tmp_path):
    block = ImageBlock(x=10, y=20, width=300, height=80,
                       metadata={"latex": r"\frac{1}{2}", "display": True})
    assert ImageBlock.from_dict(block.to_dict()) == block
    page = Page(images=[block])
    path = tmp_path / "img.json"
    save_page(page, path)
    loaded = load_page(path)
    assert loaded == page
    assert loaded.images[0].metadata["latex"] == r"\frac{1}{2}"
    assert loaded.images[0].metadata["display"] is True
    # metadata copies are independent
    clone = block.copy()
    clone.metadata["latex"] = "x"
    assert block.metadata["latex"] == r"\frac{1}{2}"


def test_legacy_files_without_images_load_empty(tmp_path):
    path = tmp_path / "legacy3.json"
    path.write_text('{"version": 3, "strokes": [], "texts": '
                    '[{"id": "t1", "x": 1, "y": 2, "text": "old"}]}')
    page = load_page(path)
    assert page.images == [] and page.texts[0].text == "old"


def test_lasso_center_rule_for_text():
    polygon = [Point(50, 50), Point(200, 50), Point(200, 200), Point(50, 200)]
    assert point_in_polygon(Point(125, 125), polygon)
    assert not point_in_polygon(Point(300, 125), polygon)
