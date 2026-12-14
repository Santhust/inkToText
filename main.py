#!/usr/bin/env python3
"""Entry point: python main.py"""
import logging
import os
import sys

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication

from inktotext.ui.main_window import MainWindow

# Deliver every high-frequency tablet/mouse move sample instead of letting
# Qt coalesce them (coalescing thins points on fast strokes). Must be set
# before the QApplication is created.
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_CompressHighFrequencyEvents, False)

if os.environ.get("INKTOTEXT_DEBUG"):
    logging.basicConfig(level=logging.DEBUG,
                        format="%(levelname)s %(name)s: %(message)s")


def main() -> int:
    app = QApplication(sys.argv)
    app.setOrganizationName("inkToText")
    app.setApplicationName("inkToText")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
