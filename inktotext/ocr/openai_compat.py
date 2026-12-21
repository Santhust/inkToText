"""OpenAI-compatible OCR via the openai SDK (lazy-imported).

Works with any chat-completions endpoint that accepts base64 image_url
content (OpenAI, OpenRouter, local servers such as llama.cpp / LM Studio).
"""
from __future__ import annotations

import base64
import json
import logging

from inktotext.ocr.base import (
    OCR_BLOCK_SCHEMA,
    OCR_PROMPT,
    MissingAPIKeyError,
    ModelNotConfiguredError,
    OCRBlock,
    OCRNetworkError,
    OCRProvider,
    OCRServiceError,
    OCRTimeoutError,
    parse_blocks,
)

_PROMPT_WITH_SCHEMA = (
    OCR_PROMPT
    + "\nReturn only a JSON object matching this schema (no markdown fences): "
    + json.dumps(OCR_BLOCK_SCHEMA)
)

from inktotext.ocr.settings import (
    OcrSettings,
    openai_api_key,
    resolve_openai_base_url,
    resolve_openai_model,
)

logger = logging.getLogger(__name__)


class OpenAICompatibleProvider(OCRProvider):
    def __init__(self, settings: OcrSettings | None = None) -> None:
        self._settings = settings or OcrSettings()
        self._model = resolve_openai_model(self._settings)
        self._base_url = resolve_openai_base_url(self._settings)

    @property
    def name(self) -> str:
        return "OpenAI-compatible"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def base_url(self) -> str:
        return self._base_url

    def transcribe(self, png_bytes: bytes) -> list[OCRBlock]:
        if not self._model:
            raise ModelNotConfiguredError(
                "No model configured for the OpenAI-compatible provider. "
                "Set OPENAI_MODEL or enter a model in Edit → Preferences → OCR.")
        api_key = openai_api_key()
        if not api_key:
            raise MissingAPIKeyError(
                "OPENAI_API_KEY is not set. Set it in your environment "
                "(e.g. export OPENAI_API_KEY=...) and restart inkToText.")
        try:
            import openai
        except ImportError as exc:
            raise OCRServiceError(
                "The openai package is not installed. Run: pip install openai") from exc

        data_uri = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
        try:
            client = openai.OpenAI(api_key=api_key, base_url=self._base_url,
                                   timeout=self._settings.timeout_s)
            response = client.chat.completions.create(
                model=self._model,
                messages=[{"role": "user", "content": [
                    {"type": "text", "text": _PROMPT_WITH_SCHEMA},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ]}])
        except Exception as exc:
            raise _map_error(exc, openai, self._model, self._base_url) from exc
        text = _response_text(response).strip()
        blocks = parse_blocks(_strip_fences(text))
        if blocks is not None:
            return blocks
        return [OCRBlock(type="text", content=text)] if text else []


def _strip_fences(text: str) -> str:
    s = text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        # drop opening fence (``` or ```json) and any closing fence
        lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s


def _response_text(response) -> str:
    try:
        content = response.choices[0].message.content
    except (AttributeError, IndexError, TypeError):
        return ""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for part in content:  # list-of-parts form
        text = part.get("text") if isinstance(part, dict) else getattr(part, "text", None)
        if text:
            parts.append(text)
    return "".join(parts)


def _map_error(exc: Exception, openai_mod, model: str, base_url: str):
    if isinstance(exc, openai_mod.APITimeoutError):
        return OCRTimeoutError(
            f"Request to {base_url} timed out. Check your connection and try again.")
    if isinstance(exc, openai_mod.AuthenticationError):
        return OCRServiceError(
            "OpenAI-compatible request rejected the API key (check OPENAI_API_KEY).")
    if isinstance(exc, openai_mod.APIStatusError):
        status = getattr(exc, "status_code", "?")
        return OCRServiceError(
            f"OCR request to {base_url} failed (HTTP {status}) for model "
            f"'{model}'. Check the base URL (must be the /v1 API root) and model name.")
    if isinstance(exc, openai_mod.APIConnectionError):
        return OCRNetworkError(
            f"Could not reach {base_url} ({str(exc)[:160]}). "
            "Check the base URL and your connection.")
    logger.exception("OpenAI-compatible OCR failed")
    return OCRServiceError(f"OCR request failed: {str(exc)[:200]}")
