import sys

from inktotext.log_filter import SUPPRESSED_MESSAGE, is_suppressed_tablet_warning


def test_import_does_not_pull_qt():
    assert not any(m.startswith("PySide6") for m in sys.modules)


def test_exact_warning_is_suppressed():
    assert is_suppressed_tablet_warning("qt.qpa.wayland", SUPPRESSED_MESSAGE)
    assert is_suppressed_tablet_warning(
        "qt.qpa.wayland", f"  {SUPPRESSED_MESSAGE}  ")  # surrounding space ok


def test_other_messages_pass_through():
    assert not is_suppressed_tablet_warning("qt.qpa.wayland", "some other warning")
    assert not is_suppressed_tablet_warning("qt.other", SUPPRESSED_MESSAGE)
    assert not is_suppressed_tablet_warning(None, SUPPRESSED_MESSAGE)
    assert not is_suppressed_tablet_warning("qt.qpa.wayland", SUPPRESSED_MESSAGE + "!")


def test_similar_but_different_wayland_warnings_pass():
    # Legit warnings in the same category must survive the filter.
    for msg in (
        "No buffer for bitmap cursor, can't set cursor",
        "Unable to change to cursor 0",
        "Cursor theme does not support the arrow cursor",
    ):
        assert not is_suppressed_tablet_warning("qt.qpa.wayland", msg)
