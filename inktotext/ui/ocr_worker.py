"""OCR worker: runs one provider call off the GUI thread."""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal, Slot

from inktotext.ocr.base import OCRProvider, OCRProviderError

logger = logging.getLogger(__name__)


class OCRWorker(QObject):
    finished = Signal(list)
    failed = Signal(str)

    def __init__(self, provider: OCRProvider, png_bytes: bytes,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._provider = provider
        self._png_bytes = png_bytes

    @Slot()
    def run(self) -> None:
        try:
            blocks = self._provider.transcribe(self._png_bytes)
        except OCRProviderError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # safety net: never crash the UI thread
            logger.exception("OCR worker failed unexpectedly")
            self.failed.emit(f"OCR failed unexpectedly: {exc}")
        else:
            self.finished.emit(blocks)
