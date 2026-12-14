from inktotext.model import Page, Point, Stroke
from inktotext.model.geometry import point_in_polygon, strokes_inside_polygon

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
