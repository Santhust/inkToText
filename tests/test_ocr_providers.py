"""Provider tests with fake SDK modules — no network, no real keys."""
import sys
import types as pytypes

import pytest

from inktotext.ocr.base import (
    OCR_PROMPT,
    MissingAPIKeyError,
    ModelNotConfiguredError,
    OCRServiceError,
    OCRTimeoutError,
)
from inktotext.ocr.gemini import GeminiProvider
from inktotext.ocr.openai_compat import OpenAICompatibleProvider
from inktotext.ocr.settings import (
    DEFAULT_GEMINI_MODEL,
    OcrSettings,
    resolve_gemini_model,
    resolve_openai_base_url,
    resolve_openai_model,
)

PNG = b"\x89PNG\r\n\x1a\nfake"


# ---------------------------------------------------------------- fake SDKs

def _fake_genai(monkeypatch, captured, response_text="hello\nworld", exc=None):
    genai = pytypes.ModuleType("google.genai")
    errors = pytypes.ModuleType("google.genai.errors")

    class APIError(Exception):
        def __init__(self, code, msg="boom"):
            super().__init__(msg)
            self.code = code

    errors.APIError = APIError
    types_mod = pytypes.ModuleType("google.genai.types")

    class HttpOptions:
        def __init__(self, timeout=None):
            self.timeout = timeout

    class Part:
        @staticmethod
        def from_bytes(data, mime_type):
            captured["part"] = (data, mime_type)
            return ("part", data, mime_type)

    types_mod.HttpOptions = HttpOptions
    types_mod.Part = Part

    class Models:
        def generate_content(self, model, contents):
            captured["model"] = model
            captured["contents"] = contents
            if captured.get("raise_exc") is not None:
                raise captured["raise_exc"]
            if exc is not None:
                raise exc
            return pytypes.SimpleNamespace(text=response_text)

    class Client:
        def __init__(self, api_key=None, http_options=None):
            captured["api_key"] = api_key
            captured["timeout"] = getattr(http_options, "timeout", None)
            self.models = Models()

    genai.Client = Client
    genai.errors = errors
    genai.types = types_mod
    google = pytypes.ModuleType("google")
    google.genai = genai
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    monkeypatch.setitem(sys.modules, "google.genai.errors", errors)
    monkeypatch.setitem(sys.modules, "google.genai.types", types_mod)
    return APIError


def _fake_openai(monkeypatch, captured, content="hi there", exc=None):
    mod = pytypes.ModuleType("openai")

    class OpenAIError(Exception):
        pass

    class APITimeoutError(OpenAIError):
        pass

    class AuthenticationError(OpenAIError):
        pass

    class APIStatusError(OpenAIError):
        status_code = 404

    class APIConnectionError(OpenAIError):
        pass

    mod.APITimeoutError = APITimeoutError
    mod.AuthenticationError = AuthenticationError
    mod.APIStatusError = APIStatusError
    mod.APIConnectionError = APIConnectionError

    class Completions:
        def create(self, model, messages):
            captured["model"] = model
            captured["messages"] = messages
            if captured.get("raise_exc") is not None:
                raise captured["raise_exc"]
            if exc is not None:
                raise exc
            msg = pytypes.SimpleNamespace(content=content)
            return pytypes.SimpleNamespace(
                choices=[pytypes.SimpleNamespace(message=msg)])

    class Client:
        def __init__(self, api_key=None, base_url=None, timeout=None):
            captured["api_key"] = api_key
            captured["base_url"] = base_url
            captured["timeout"] = timeout
            self.chat = pytypes.SimpleNamespace(
                completions=Completions())

    mod.OpenAI = Client
    monkeypatch.setitem(sys.modules, "openai", mod)
    return mod


# ---------------------------------------------------------------- resolution

def test_gemini_model_precedence(monkeypatch):
    monkeypatch.delenv("INKTOTEXT_GEMINI_MODEL", raising=False)
    assert resolve_gemini_model(OcrSettings()) == DEFAULT_GEMINI_MODEL
    assert resolve_gemini_model(OcrSettings(gemini_model="m1")) == "m1"
    monkeypatch.setenv("INKTOTEXT_GEMINI_MODEL", "m2")
    assert resolve_gemini_model(OcrSettings(gemini_model="m1")) == "m2"


def test_openai_resolution(monkeypatch):
    for var in ("OPENAI_MODEL", "OPENAI_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    assert resolve_openai_model(OcrSettings()) == ""
    assert resolve_openai_model(OcrSettings(openai_model="m")) == "m"
    assert resolve_openai_base_url(OcrSettings()) == "https://api.openai.com/v1"
    assert resolve_openai_base_url(OcrSettings(openai_base_url="http://x/v1/")) == "http://x/v1"
    monkeypatch.setenv("OPENAI_MODEL", "env-model")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://env/v1")
    assert resolve_openai_model(OcrSettings(openai_model="m")) == "env-model"
    assert resolve_openai_base_url(OcrSettings(openai_base_url="http://x/v1")) == "http://env/v1"


# ------------------------------------------------------------------- Gemini

def test_gemini_missing_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(MissingAPIKeyError):
        GeminiProvider().transcribe(PNG)


def test_gemini_happy_path(monkeypatch):
    captured = {}
    _fake_genai(monkeypatch, captured)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("INKTOTEXT_GEMINI_MODEL", "gemini-test")
    text = GeminiProvider(OcrSettings(timeout_s=12)).transcribe(PNG)
    assert text == "hello\nworld"
    assert captured["model"] == "gemini-test"
    assert captured["api_key"] == "test-key"
    assert captured["timeout"] == 12000
    assert captured["contents"][0] == OCR_PROMPT
    assert captured["part"] == (PNG, "image/png")


def test_gemini_api_error_mapped(monkeypatch):
    captured = {}
    APIError = _fake_genai(monkeypatch, captured)
    captured["raise_exc"] = APIError(404, "model not found")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    with pytest.raises(OCRServiceError, match="404"):
        GeminiProvider().transcribe(PNG)


# ------------------------------------------------------------------- OpenAI

def test_openai_no_model_configured(monkeypatch):
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    with pytest.raises(ModelNotConfiguredError):
        OpenAICompatibleProvider(OcrSettings()).transcribe(PNG)


def test_openai_missing_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_MODEL", "m")
    with pytest.raises(MissingAPIKeyError):
        OpenAICompatibleProvider(OcrSettings()).transcribe(PNG)


def test_openai_happy_path(monkeypatch):
    captured = {}
    _fake_openai(monkeypatch, captured)
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    provider = OpenAICompatibleProvider(
        OcrSettings(openai_model="vision-1", openai_base_url="http://host/v1",
                    timeout_s=9))
    assert provider.name == "OpenAI-compatible"
    assert provider.model_name == "vision-1"
    assert provider.transcribe(PNG) == "hi there"
    assert captured["base_url"] == "http://host/v1"
    assert captured["timeout"] == 9
    content = captured["messages"][0]["content"]
    assert content[0]["text"] == OCR_PROMPT
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_openai_timeout_mapped(monkeypatch):
    captured = {}
    mod = _fake_openai(monkeypatch, captured)
    captured["raise_exc"] = mod.APITimeoutError("slow")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    provider = OpenAICompatibleProvider(OcrSettings(openai_model="m"))
    with pytest.raises(OCRTimeoutError):
        provider.transcribe(PNG)


def test_openai_list_content():
    from inktotext.ocr.openai_compat import _response_text
    resp = pytypes.SimpleNamespace(choices=[pytypes.SimpleNamespace(
        message=pytypes.SimpleNamespace(
            content=[{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]))])
    assert _response_text(resp) == "ab"
