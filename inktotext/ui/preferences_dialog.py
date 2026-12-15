"""Preferences dialog: input/render smoothing, widths, pen pointer shape.

Edits a working copy of the widgets only; values are written back to the
shared StrokeSettings on accept(). The main window persists them to
QSettings and tells the canvas to apply them live.
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QGroupBox, QLabel, QLineEdit, QSpinBox, QVBoxLayout, QWidget,
)

from inktotext.ocr.settings import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OPENAI_BASE_URL,
    OcrSettings,
)
from inktotext.ui.tuning import StrokeSettings

_FILTER_LABELS = {"off": "Off", "ema": "EMA (light, low lag)",
                  "one_euro": "One Euro (smooth, more lag)"}
_POINTER_LABELS = {"dot_circle": "Dot + circle", "crosshair": "Crosshair (+)",
                   "dot": "Dot only", "circle": "Circle only"}
_PROVIDER_LABELS = {"gemini": "Gemini", "openai-compatible": "OpenAI-compatible"}


def _double(name: str, value: float, lo: float, hi: float, step: float,
            decimals: int = 3, suffix: str = "") -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setObjectName(name)
    spin.setRange(lo, hi)
    spin.setSingleStep(step)
    spin.setDecimals(decimals)
    spin.setValue(value)
    if suffix:
        spin.setSuffix(suffix)
    return spin


def _combo(name: str, items: dict[str, str], current: str) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(name)
    for value, label in items.items():
        combo.addItem(label, value)
    index = combo.findData(current)
    combo.setCurrentIndex(index if index >= 0 else 0)
    return combo


class PreferencesDialog(QDialog):
    def __init__(self, settings: StrokeSettings,
                 ocr_settings: OcrSettings | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self._settings = settings
        self._ocr = ocr_settings or OcrSettings()

        # --- input smoothing ---------------------------------------------
        input_group = QGroupBox("Input smoothing (pen sampling)")
        input_form = QFormLayout(input_group)
        self._input_enabled = QCheckBox("Enable input smoothing")
        self._input_enabled.setObjectName("input_enabled_check")
        self._input_enabled.setChecked(settings.input_filter_enabled)
        input_form.addRow(self._input_enabled)
        self._filter_kind = _combo("filter_kind_combo", _FILTER_LABELS,
                                   settings.input_filter_kind)
        input_form.addRow("Filter type", self._filter_kind)
        self._min_cutoff = _double("min_cutoff_spin", settings.one_euro_min_cutoff,
                                   0.1, 10.0, 0.1, 2, " Hz")
        input_form.addRow("One Euro min cutoff", self._min_cutoff)
        self._beta = _double("beta_spin", settings.one_euro_beta, 0.0, 0.1, 0.001, 3)
        input_form.addRow("One Euro beta", self._beta)
        self._d_cutoff = _double("d_cutoff_spin", settings.one_euro_d_cutoff,
                                 0.1, 10.0, 0.1, 2, " Hz")
        input_form.addRow("One Euro derivative cutoff", self._d_cutoff)
        self._ema_alpha = _double("ema_alpha_spin", settings.ema_alpha, 0.01, 1.0, 0.05, 2)
        input_form.addRow("EMA alpha (higher = less lag)", self._ema_alpha)
        self._filter_kind.currentIndexChanged.connect(self._sync_param_states)

        # --- render smoothing ---------------------------------------------
        render_group = QGroupBox("Render smoothing & width")
        render_form = QFormLayout(render_group)
        self._render_enabled = QCheckBox("Smooth stroke rendering")
        self._render_enabled.setObjectName("render_enabled_check")
        self._render_enabled.setChecked(settings.render_smoothing)
        render_form.addRow(self._render_enabled)
        self._min_width = _double("min_width_spin", settings.min_width, 0.5, 10.0, 0.1, 2)
        render_form.addRow("Min width (light pressure)", self._min_width)
        self._max_width = _double("max_width_spin", settings.max_width, 0.5, 20.0, 0.1, 2)
        render_form.addRow("Max width (firm pressure)", self._max_width)
        self._subdivisions = QSpinBox()
        self._subdivisions.setObjectName("subdivisions_spin")
        self._subdivisions.setRange(2, 32)
        self._subdivisions.setValue(settings.flatten_subdivisions)
        render_form.addRow("Curve subdivisions", self._subdivisions)

        # --- pointer --------------------------------------------------------
        pointer_group = QGroupBox("Pen pointer")
        pointer_form = QFormLayout(pointer_group)
        self._pointer_shape = _combo("pointer_shape_combo", _POINTER_LABELS,
                                     settings.pointer_shape)
        pointer_form.addRow("Shape", self._pointer_shape)
        # No size row: the pen ring now matches the stroke's on-screen
        # footprint (pen size x zoom), so a fixed pixel size would lie.
        pointer_form.addRow(QLabel(
            "Ring size follows pen size and zoom automatically."))

        # --- typed text -----------------------------------------------------
        text_group = QGroupBox("Typed text")
        text_form = QFormLayout(text_group)
        self._text_size = _double("text_size_spin", settings.text_font_size,
                                  8.0, 200.0, 1.0, 0)
        text_form.addRow("Default font size (new text boxes)", self._text_size)

        # --- startup --------------------------------------------------------
        startup_group = QGroupBox("Startup")
        startup_form = QFormLayout(startup_group)
        self._restore_last = QCheckBox(
            "Reopen the last opened file on startup")
        self._restore_last.setObjectName("restore_last_check")
        self._restore_last.setChecked(settings.restore_last_file_on_startup)
        startup_form.addRow(self._restore_last)

        # --- OCR ----------------------------------------------------------
        ocr = self._ocr
        ocr_group = QGroupBox("OCR (Convert to text)")
        ocr_form = QFormLayout(ocr_group)
        self._ocr_provider = _combo("ocr_provider_combo", _PROVIDER_LABELS,
                                    ocr.provider)
        ocr_form.addRow("Provider", self._ocr_provider)
        self._gemini_model = QLineEdit(ocr.gemini_model)
        self._gemini_model.setObjectName("ocr_gemini_model_edit")
        self._gemini_model.setPlaceholderText(
            f"or INKTOTEXT_GEMINI_MODEL (default: {DEFAULT_GEMINI_MODEL})")
        ocr_form.addRow("Gemini model", self._gemini_model)
        self._openai_model = QLineEdit(ocr.openai_model)
        self._openai_model.setObjectName("ocr_openai_model_edit")
        self._openai_model.setPlaceholderText("or OPENAI_MODEL env var")
        ocr_form.addRow("OpenAI-compatible model", self._openai_model)
        self._openai_base_url = QLineEdit(ocr.openai_base_url)
        self._openai_base_url.setObjectName("ocr_openai_base_url_edit")
        self._openai_base_url.setPlaceholderText(
            f"or OPENAI_BASE_URL (default: {DEFAULT_OPENAI_BASE_URL})")
        ocr_form.addRow("OpenAI-compatible base URL", self._openai_base_url)
        self._ocr_timeout = _double("ocr_timeout_spin", ocr.timeout_s,
                                    5.0, 300.0, 5.0, 0, " s")
        ocr_form.addRow("Request timeout", self._ocr_timeout)
        self._ocr_debug = QCheckBox("Save rasterized PNG sent to the model (debug)")
        self._ocr_debug.setObjectName("ocr_debug_check")
        self._ocr_debug.setChecked(ocr.debug_save_png)
        ocr_form.addRow(self._ocr_debug)
        self._ocr_auto_copy = QCheckBox(
            "Copy recognized text to the clipboard automatically")
        self._ocr_auto_copy.setObjectName("ocr_auto_copy_check")
        self._ocr_auto_copy.setChecked(ocr.auto_copy_to_clipboard)
        ocr_form.addRow(self._ocr_auto_copy)
        self._ocr_replace = QCheckBox(
            "Replace the selected handwriting with the recognized text (undoable)")
        self._ocr_replace.setObjectName("ocr_replace_check")
        self._ocr_replace.setChecked(ocr.replace_selection_with_text)
        ocr_form.addRow(self._ocr_replace)
        hint = QLabel("API keys come from the environment only: "
                      "GEMINI_API_KEY / OPENAI_API_KEY. "
                      "INKTOTEXT_OCR_DEBUG_DIR overrides the debug PNG folder.")
        hint.setWordWrap(True)
        ocr_form.addRow(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(input_group)
        layout.addWidget(render_group)
        layout.addWidget(pointer_group)
        layout.addWidget(text_group)
        layout.addWidget(startup_group)
        layout.addWidget(ocr_group)
        layout.addWidget(buttons)
        self._sync_param_states()

    def _sync_param_states(self) -> None:
        kind = self._filter_kind.currentData()
        self._min_cutoff.setEnabled(kind == "one_euro")
        self._beta.setEnabled(kind == "one_euro")
        self._d_cutoff.setEnabled(kind == "one_euro")
        self._ema_alpha.setEnabled(kind == "ema")

    def accept(self) -> None:
        s = self._settings
        s.input_filter_enabled = self._input_enabled.isChecked()
        s.input_filter_kind = self._filter_kind.currentData()
        s.one_euro_min_cutoff = self._min_cutoff.value()
        s.one_euro_beta = self._beta.value()
        s.one_euro_d_cutoff = self._d_cutoff.value()
        s.ema_alpha = self._ema_alpha.value()
        s.render_smoothing = self._render_enabled.isChecked()
        s.min_width = self._min_width.value()
        s.max_width = self._max_width.value()
        s.flatten_subdivisions = self._subdivisions.value()
        s.pointer_shape = self._pointer_shape.currentData()
        s.text_font_size = self._text_size.value()
        s.restore_last_file_on_startup = self._restore_last.isChecked()
        s.validate()
        o = self._ocr
        o.provider = self._ocr_provider.currentData()
        o.gemini_model = self._gemini_model.text()
        o.openai_model = self._openai_model.text()
        o.openai_base_url = self._openai_base_url.text()
        o.timeout_s = self._ocr_timeout.value()
        o.debug_save_png = self._ocr_debug.isChecked()
        o.auto_copy_to_clipboard = self._ocr_auto_copy.isChecked()
        o.replace_selection_with_text = self._ocr_replace.isChecked()
        o.validate()
        super().accept()
