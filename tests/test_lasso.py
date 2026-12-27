import pytest

from inktotext.model import Page, Point, Stroke
from inktotext.model.geometry import (
    StrokeSpatialIndex,
    ellipse_polygon,
    point_in_polygon,
    points_bounds,
    rect_polygon,
    strokes_inside_polygon,
)

SQUARE = [Point(0, 0), Point(100, 0), Point(100, 100), Point(0, 100)]


def test_point_in_polygon():
    assert point_in_polygon(Point(50, 50), SQUARE)
    assert not point_in_polygon(Point(150, 50), SQUARE)
    assert not point_in_polygon(Point(-1, 50), SQUARE)
    assert point_in_polygon(Point(0, 50), SQUARE)    # on the edge counts as inside
    assert point_in_polygon(Point(100, 100), SQUARE)  # corner counts as inside


def test_point_in_concave_polygon():
    # L-shape: the top-right notch is outside
    poly = [Point(0, 0), Point(100, 0), Point(100, 50),
            Point(50, 50), Point(50, 100), Point(0, 100)]
    assert point_in_polygon(Point(25, 75), poly)
    assert not point_in_polygon(Point(75, 75), poly)


def test_majority_rule():
    page = Page(strokes=[
        Stroke(points=[Point(10, 10), Point(20, 20), Point(30, 30)]),   # all in
        Stroke(points=[Point(10, 10), Point(200, 200), Point(300, 300)]),  # 1/3 in
        Stroke(points=[Point(10, 10), Point(20, 20), Point(300, 300)]),  # 2/3 in
        Stroke(points=[Point(50, 50)]),                                  # single dot in
        Stroke(points=[Point(500, 500)]),                                # single dot out
        Stroke(points=[]),                                               # empty
    ])
    selected = strokes_inside_polygon(page, SQUARE)
    assert [s.points[0] for s in selected] == [
        Point(10, 10), Point(10, 10), Point(50, 50)]


def test_exactly_half_is_not_selected():
    page = Page(strokes=[Stroke(points=[Point(10, 10), Point(500, 500)])])
    assert strokes_inside_polygon(page, SQUARE) == []


def test_degenerate_polygon_selects_nothing():
    page = Page(strokes=[Stroke(points=[Point(10, 10)])])
    assert strokes_inside_polygon(page, [Point(0, 0), Point(5, 5)]) == []


def test_rect_polygon_normalizes_any_drag_direction():
    expected = [Point(0, 0), Point(100, 0), Point(100, 100), Point(0, 100)]
    assert rect_polygon(Point(0, 0), Point(100, 100)) == expected
    assert rect_polygon(Point(100, 100), Point(0, 0)) == expected
    assert rect_polygon(Point(100, 0), Point(0, 100)) == expected
    assert strokes_inside_polygon(
        Page(strokes=[Stroke(points=[Point(50, 50)])]), expected)


def test_ellipse_polygon_points_lie_on_curve():
    poly = ellipse_polygon(Point(0, 0), Point(200, 100))
    assert len(poly) == 48
    for p in poly:
        value = ((p.x - 100) / 100) ** 2 + ((p.y - 50) / 50) ** 2
        assert value == pytest.approx(1.0)
    assert point_in_polygon(Point(100, 50), poly)
    assert not point_in_polygon(Point(5, 5), poly)  # inside bbox corner, outside ellipse
    # drag direction does not matter
    assert ellipse_polygon(Point(200, 100), Point(0, 0)) == poly


def test_spatial_index_candidates_match_full_scan():
    page = Page(strokes=[
        Stroke(points=[Point(10, 10), Point(20, 20)]),        # in square
        Stroke(points=[Point(500, 500), Point(600, 600)]),    # far away
        Stroke(points=[Point(50, 50), Point(900, 900)]),      # spans many cells
        Stroke(points=[]),                                    # empty
    ])
    index = StrokeSpatialIndex(page.strokes, cell_size=64.0)
    near = {s.id for s in index.candidates_at(15, 15, 10)}
    assert page.strokes[0].id in near
    assert page.strokes[1].id not in near   # far stroke pruned
    assert page.strokes[2].id in near       # large stroke always checked
    # lasso over index candidates gives the full-scan result
    via_index = {s.id for s in strokes_inside_polygon(
        page, SQUARE,
        strokes=index.candidates_in_rect(*points_bounds(SQUARE)))}
    assert via_index == {s.id for s in strokes_inside_polygon(page, SQUARE)}


def test_ellipse_polygon_degenerate_is_empty():
    assert ellipse_polygon(Point(10, 10), Point(10, 10)) == []
    assert ellipse_polygon(Point(0, 0), Point(0, 100)) == []
    assert ellipse_polygon(Point(0, 0), Point(100, 0)) == []
