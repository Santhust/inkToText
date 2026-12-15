"""OCR settings + env-var resolution. API keys are never stored here;
they come from the environment only (GEMINI_API_KEY / OPENAI_API_KEY)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROVIDERS = ("gemini", "openai-compatible")
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEBUG_DIRNAME = Path("inkToText") / "ocr-debug"

GEMINI_MODEL_ENV = "INKTOTEXT_GEMINI_MODEL"
OPENAI_MODEL_ENV = "OPENAI_MODEL"
OPENAI_BASE_URL_ENV = "OPENAI_BASE_URL"
DEBUG_DIR_ENV = "INKTOTEXT_OCR_DEBUG_DIR"


@dataclass
class OcrSettings:
    provider: str = "gemini"  # one of PROVIDERS
    gemini_model: str = ""    # empty -> env, else DEFAULT_GEMINI_MODEL
    openai_model: str = ""    # empty -> env OPENAI_MODEL, else unconfigured
    openai_base_url: str = ""  # empty -> env OPENAI_BASE_URL, else default
    timeout_s: float = 30.0
    debug_save_png: bool = False
    auto_copy_to_clipboard: bool = False
    replace_selection_with_text: bool = False

    def validate(self) -> None:
        if self.provider not in PROVIDERS:
            self.provider = "gemini"
        self.gemini_model = (self.gemini_model or "").strip()
        self.openai_model = (self.openai_model or "").strip()
        self.openai_base_url = (self.openai_base_url or "").strip().rstrip("/")
        self.timeout_s = min(300.0, max(1.0, float(self.timeout_s)))
        self.auto_copy_to_clipboard = bool(self.auto_copy_to_clipboard)
        self.replace_selection_with_text = bool(self.replace_selection_with_text)


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def resolve_gemini_model(settings: OcrSettings | None = None) -> str:
    settings = settings or OcrSettings()
    return _env(GEMINI_MODEL_ENV) or settings.gemini_model or DEFAULT_GEMINI_MODEL


def resolve_openai_model(settings: OcrSettings | None = None) -> str:
    """'' means unconfigured (no sensible default across servers)."""
    settings = settings or OcrSettings()
    return _env(OPENAI_MODEL_ENV) or settings.openai_model


def resolve_openai_base_url(settings: OcrSettings | None = None) -> str:
    settings = settings or OcrSettings()
    return (_env(OPENAI_BASE_URL_ENV) or settings.openai_base_url
            or DEFAULT_OPENAI_BASE_URL).rstrip("/")


def gemini_api_key() -> str:
    return _env("GEMINI_API_KEY")


def openai_api_key() -> str:
    return _env("OPENAI_API_KEY")


def resolve_debug_dir(settings: OcrSettings | None = None) -> Path | None:
    """Directory for debug PNGs, or None when debug saving is off."""
    settings = settings or OcrSettings()
    env_dir = _env(DEBUG_DIR_ENV)
    if env_dir:
        return Path(env_dir).expanduser()
    if settings.debug_save_png:
        docs = os.environ.get("XDG_DOCUMENTS_DIR")
        base = Path(docs).expanduser() if docs else Path.home() / "Documents"
        return base / DEBUG_DIRNAME
    return None
