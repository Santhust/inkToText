#!/usr/bin/env python3
"""Entry point: python main.py"""
import logging
import os
import sys

from PySide6.QtCore import QCoreApplication, Qt, qInstallMessageHandler
from PySide6.QtWidgets import QApplication

from inktotext.log_filter import is_suppressed_tablet_warning
from inktotext.ui.main_window import MainWindow

_logger = logging.getLogger(__name__)

# Deliver every high-frequency tablet/mouse move sample instead of letting
# Qt coalesce them (coalescing thins points on fast strokes). Must be set
# before the QApplication is created.
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_CompressHighFrequencyEvents, False)

if os.environ.get("INKTOTEXT_DEBUG"):
    logging.basicConfig(level=logging.DEBUG,
                        format="%(levelname)s %(name)s: %(message)s")

_suppressed_tablet_warning_seen = False


def _filter_noisy_qt_warnings(mode, context, message) -> None:
    """Drop the Wayland tablet plugin's per-frame 'no proximity surface'
    warning (compositor keeps sending frames after proximity_out; Qt
    discards them before they reach us). Everything else is forwarded to
    the previously installed handler (or stderr)."""
    global _suppressed_tablet_warning_seen
    category = context.category if context is not None else None
    if is_suppressed_tablet_warning(category, message):
        if not _suppressed_tablet_warning_seen:
            _suppressed_tablet_warning_seen = True
            _logger.debug("suppressing Qt Wayland tablet-no-proximity warning spam")
        return
    previous = _filter_noisy_qt_warnings.previous
    if previous is not None:
        previous(mode, context, message)
    else:
        label = f"{category}: " if category else ""
        print(f"{label}{message}", file=sys.stderr)


def _install_log_filter() -> None:
    _filter_noisy_qt_warnings.previous = qInstallMessageHandler(_filter_noisy_qt_warnings)


def main() -> int:
    _install_log_filter()
    app = QApplication(sys.argv)
    app.setOrganizationName("inkToText")
    app.setApplicationName("inkToText")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
