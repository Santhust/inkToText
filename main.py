#!/usr/bin/env python3
"""Entry point: python main.py"""
import sys

from PySide6.QtWidgets import QApplication

from inktotext.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
