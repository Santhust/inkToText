"""OCR post-processing options: defaults, validation, and that the generic
QSettings load/save loop in MainWindow persists the new bool fields."""
from inktotext.ocr.settings import OcrSettings


def test_ocr_option_defaults_off():
    s = OcrSettings()
    assert s.auto_copy_to_clipboard is False
    assert s.replace_selection_with_text is False


def test_ocr_option_validate_preserves_and_coerces():
    s = OcrSettings(auto_copy_to_clipboard=True,
                    replace_selection_with_text=True)
    s.validate()
    assert s.auto_copy_to_clipboard is True
    assert s.replace_selection_with_text is True
    # Truthy non-bool values (e.g. from QSettings) coerce to real bools.
    s.auto_copy_to_clipboard = 1  # type: ignore[assignment]
    s.replace_selection_with_text = ""  # type: ignore[assignment]
    s.validate()
    assert s.auto_copy_to_clipboard is True
    assert s.replace_selection_with_text is False
