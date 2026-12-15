"""Startup restore preference: default on, validate() coerces to bool."""
from inktotext.ui.tuning import StrokeSettings


def test_restore_last_file_defaults_on():
    assert StrokeSettings().restore_last_file_on_startup is True


def test_restore_last_file_validate_coerces():
    s = StrokeSettings(restore_last_file_on_startup=False)
    s.validate()
    assert s.restore_last_file_on_startup is False
    s.restore_last_file_on_startup = 1  # type: ignore[assignment]
    s.validate()
    assert s.restore_last_file_on_startup is True
    s.restore_last_file_on_startup = ""  # type: ignore[assignment]
    s.validate()
    assert s.restore_last_file_on_startup is False
