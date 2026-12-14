"""Preferences dialog: input/render smoothing, widths, pen pointer shape.

Edits a working copy of the widgets only; values are written back to the
shared StrokeSettings on accept(). The main window persists them to
QSettings and tells the canvas to apply them live.
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QGroupBox, QSpinBox, QVBoxLayout, QWidget,
)

from inktotext.ui.tuning import StrokeSettings

_FILTER_LABELS = {"off": "Off", "ema": "EMA (light, low lag)",
                  "one_euro": "One Euro (smooth, more lag)"}
_POINTER_LABELS = {"dot_circle": "Dot + circle", "crosshair": "Crosshair (+)",
                   "dot": "Dot only", "circle": "Circle only"}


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
    def __init__(self, settings: StrokeSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self._settings = settings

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
        self._pointer_size = QSpinBox()
        self._pointer_size.setObjectName("pointer_size_spin")
        self._pointer_size.setRange(10, 64)
        self._pointer_size.setSuffix(" px")
        self._pointer_size.setValue(settings.pointer_size_px)
        pointer_form.addRow("Size", self._pointer_size)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(input_group)
        layout.addWidget(render_group)
        layout.addWidget(pointer_group)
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
        s.pointer_size_px = self._pointer_size.value()
        s.validate()
        super().accept()
