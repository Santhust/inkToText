"""OCR provider abstraction + factory. Qt-free; SDKs are lazy-imported
by the provider modules, so importing this package never fails."""
from inktotext.ocr.base import (
    OCR_PROMPT,
    MissingAPIKeyError,
    ModelNotConfiguredError,
    OCRNetworkError,
    OCRProvider,
    OCRProviderError,
    OCRServiceError,
    OCRTimeoutError,
)
from inktotext.ocr.settings import OcrSettings

__all__ = [
    "OCR_PROMPT", "OCRProvider", "OCRProviderError", "MissingAPIKeyError",
    "ModelNotConfiguredError", "OCRNetworkError", "OCRServiceError",
    "OCRTimeoutError", "OcrSettings", "create_provider",
]


def create_provider(settings: OcrSettings | None = None):
    """Build the provider for settings.provider. Never raises for missing
    keys/models — transcribe() reports those."""
    settings = settings or OcrSettings()
    if settings.provider == "openai-compatible":
        from inktotext.ocr.openai_compat import OpenAICompatibleProvider
        return OpenAICompatibleProvider(settings)
    from inktotext.ocr.gemini import GeminiProvider
    return GeminiProvider(settings)
