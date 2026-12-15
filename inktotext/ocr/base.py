"""Provider abstraction for OCR backends. No Qt, no SDK imports here."""
from __future__ import annotations

from abc import ABC, abstractmethod

OCR_PROMPT = (
    "Transcribe the handwriting in this image exactly. "
    "Return only the text, preserving line breaks. Do not add commentary."
)


class OCRProviderError(Exception):
    """User-safe OCR failure; str(exc) is shown verbatim in the UI."""


class MissingAPIKeyError(OCRProviderError):
    pass


class ModelNotConfiguredError(OCRProviderError):
    pass


class OCRTimeoutError(OCRProviderError):
    pass


class OCRNetworkError(OCRProviderError):
    pass


class OCRServiceError(OCRProviderError):
    pass


class OCRProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """Short display name, e.g. 'Gemini'."""

    @property
    def model_name(self) -> str:
        return ""

    @abstractmethod
    def transcribe(self, png_bytes: bytes) -> str:
        """Transcribe a PNG image of handwriting. Raises OCRProviderError subclasses."""
