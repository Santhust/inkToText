"""Gemini OCR via the google-genai SDK (lazy-imported)."""
from __future__ import annotations

import logging

from inktotext.ocr.base import (
    OCR_BLOCK_SCHEMA,
    OCR_PROMPT,
    MissingAPIKeyError,
    OCRBlock,
    OCRNetworkError,
    OCRProvider,
    OCRServiceError,
    OCRTimeoutError,
    parse_blocks,
)
from inktotext.ocr.settings import OcrSettings, gemini_api_key, resolve_gemini_model

logger = logging.getLogger(__name__)


class GeminiProvider(OCRProvider):
    def __init__(self, settings: OcrSettings | None = None) -> None:
        self._settings = settings or OcrSettings()
        self._model = resolve_gemini_model(self._settings)

    @property
    def name(self) -> str:
        return "Gemini"

    @property
    def model_name(self) -> str:
        return self._model

    def transcribe(self, png_bytes: bytes) -> list[OCRBlock]:
        api_key = gemini_api_key()
        if not api_key:
            raise MissingAPIKeyError(
                "GEMINI_API_KEY is not set. Set it in your environment "
                "(e.g. export GEMINI_API_KEY=...) and restart inkToText.")
        try:
            from google import genai
            from google.genai import errors, types
        except ImportError as exc:
            raise OCRServiceError(
                "The google-genai package is not installed. "
                "Run: pip install google-genai") from exc

        timeout_ms = int(self._settings.timeout_s * 1000)
        try:
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=timeout_ms))
            response = client.models.generate_content(
                model=self._model,
                contents=[OCR_PROMPT,
                          types.Part.from_bytes(data=png_bytes, mime_type="image/png")],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=OCR_BLOCK_SCHEMA))
        except Exception as exc:  # mapped below; never leak the key
            raise _map_error(exc, errors, self._model) from exc
        text = (getattr(response, "text", None) or "").strip()
        blocks = parse_blocks(text)
        if blocks is not None:
            return blocks
        logger.debug("Gemini structured parse failed; falling back to plain text")
        return [OCRBlock(type="text", content=text)] if text else []


def _map_error(exc: Exception, errors, model: str):
    name = type(exc).__name__
    msg = str(exc)
    low = (name + " " + msg).lower()
    if isinstance(exc, errors.APIError):
        status = getattr(exc, "code", "?")
        if status == 429 or "rate" in low:
            return OCRServiceError(
                f"Gemini rate-limited the request (HTTP {status}). Try again shortly.")
        return OCRServiceError(
            f"Gemini request failed (HTTP {status}): {msg[:200]}. "
            f"Check that model '{model}' exists and the API key is valid.")
    if "timeout" in low or "timed out" in low:
        return OCRTimeoutError(
            "Gemini request timed out. Check your connection and try again.")
    if any(k in low for k in ("connect", "network", "dns", "unreachable")):
        return OCRNetworkError(
            f"Could not reach Gemini ({msg[:160]}). Check your connection.")
    logger.exception("Gemini OCR failed")
    return OCRServiceError(f"Gemini request failed: {msg[:200]}")
