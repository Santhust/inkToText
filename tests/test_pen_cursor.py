"""Pen ring diameter mapping: always responsive to pen size, capped."""
import pytest

from inktotext.ui.tuning import (PEN_RING_MAX_PX, PEN_RING_MIN_PX,
                                 pen_ring_diameter_px)


def test_fit_zoom_sizes_are_distinguishable():
    # The old mapping (pen_size * scale, floor 10) collapsed every size
    # to 10px at fit zoom (~0.2); each step here must move the ring.
    sizes = [1.0, 2.0, 4.8, 10.0, 20.0]
    diameters = [pen_ring_diameter_px(s, 0.2) for s in sizes]
    assert diameters == sorted(diameters)
    assert len(set(diameters)) == len(diameters), diameters
    assert diameters == [18, 20, 26, 36, 56]


def test_below_100_percent_holds_100_percent_size():
    for size in (2.0, 4.8, 20.0):
        assert pen_ring_diameter_px(size, 0.05) == \
            pen_ring_diameter_px(size, 1.0)


def test_above_100_percent_grows_with_zoom():
    assert pen_ring_diameter_px(4.8, 1.0) == 26
    assert pen_ring_diameter_px(4.8, 2.0) == 35
    assert pen_ring_diameter_px(4.8, 4.0) == 54


def test_thinnest_pens_stay_visible():
    # Base raised so thickness 1 gets the 18px ring thickness 5 used to
    # have; even the 0.5 minimum is a comfortable 17px.
    assert pen_ring_diameter_px(1.0, 0.2) == 18
    assert pen_ring_diameter_px(0.5, 0.2) == 17
    assert pen_ring_diameter_px(0.5, 1.0) == 17


def test_cap():
    assert pen_ring_diameter_px(20.0, 16.0) == PEN_RING_MAX_PX
    assert pen_ring_diameter_px(20.0, 2.0) == PEN_RING_MAX_PX


def test_monotonic_in_size_at_every_zoom():
    for scale in (0.05, 0.2, 1.0, 3.0):
        diameters = [pen_ring_diameter_px(s, scale)
                     for s in (0.5, 1.0, 2.0, 5.0, 10.0, 20.0)]
        assert diameters == sorted(diameters), (scale, diameters)


@pytest.mark.parametrize("size,scale", [(0.0, 0.0), (-5.0, -1.0), (4.8, 0.0)])
def test_degenerate_inputs_clamped(size, scale):
    d = pen_ring_diameter_px(size, scale)
    assert PEN_RING_MIN_PX <= d <= PEN_RING_MAX_PX
