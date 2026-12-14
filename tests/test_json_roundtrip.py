import pytest

from inktotext.io.page_io import load_page, save_page
from inktotext.model import Page, Point, Stroke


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


def test_missing_fields_get_defaults(tmp_path):
    path = tmp_path / "minimal.json"
    path.write_text('{"version": 1, "strokes": [{"points": [[0, 0, 0.5, 7]]}]}')
    page = load_page(path)
    assert page.width == 2480 and page.height == 3508
    assert page.strokes[0].points[0] == Point(0, 0, 0.5, 7)
