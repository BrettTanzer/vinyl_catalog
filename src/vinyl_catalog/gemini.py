"""Optional Gemini multimodal fallback for sleeve identification."""

from __future__ import annotations

import base64
import json
import os
import socket
import ssl
from typing import Any, Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


GEMINI_KEY_ENV = "GEMINI_API_KEY"
GEMINI_TIMEOUT_ENV = "GEMINI_TIMEOUT_SECONDS"
DEFAULT_MODEL = "gemini-4-hydrogen"
DEFAULT_TIMEOUT_SECONDS = 20.0
INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"


class GeminiError(Exception):
    code = "gemini_error"


class GeminiMissingConfigurationError(GeminiError):
    code = "gemini_missing_configuration"


class GeminiAuthenticationError(GeminiError):
    code = "gemini_authentication_error"


class GeminiRateLimitError(GeminiError):
    code = "gemini_rate_limited"


class GeminiUnavailableError(GeminiError):
    code = "gemini_unavailable"


class GeminiMalformedResponseError(GeminiError):
    code = "gemini_malformed_response"


def gemini_configuration(
    api_key: Optional[str] = None,
    timeout: Optional[float] = None,
) -> tuple[Optional[str], float]:
    resolved_key = api_key if api_key is not None else os.environ.get(GEMINI_KEY_ENV)
    if timeout is not None:
        resolved_timeout = float(timeout)
    else:
        try:
            resolved_timeout = float(
                os.environ.get(GEMINI_TIMEOUT_ENV, str(DEFAULT_TIMEOUT_SECONDS))
            )
        except (TypeError, ValueError):
            resolved_timeout = DEFAULT_TIMEOUT_SECONDS
    return resolved_key, (
        resolved_timeout if resolved_timeout > 0 else DEFAULT_TIMEOUT_SECONDS
    )


class GeminiSleeveClient:
    """Ask Gemini to identify a record sleeve and propose Discogs search terms."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout: Optional[float] = None,
        *,
        model: str = DEFAULT_MODEL,
        endpoint: str = INTERACTIONS_URL,
        opener: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.api_key, self.timeout = gemini_configuration(api_key, timeout)
        self.model = model
        self.endpoint = endpoint
        self.opener = opener or urlopen

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    def identify(self, image: bytes, *, ocr: str = "", labels: list[str] = None) -> dict[str, Any]:
        if not self.configured:
            raise GeminiMissingConfigurationError(
                "Gemini fallback is not configured on this server"
            )
        prompt = (
            "Identify the music album shown in this record-sleeve photo. "
            "Read all visible artist, title, label, catalog number, track-name, "
            "back-cover, and spine text into observed_text, preserving line breaks. "
            "Also return any visible pressing clues separately: label, catalog "
            "number, country, year, barcode, and edition wording. "
            "Use Google Search only when useful to resolve the album. "
            "Return uncertain fields as empty strings or arrays. Do not identify "
            "a pressing or Discogs release as exact. "
        )
        schema = {
            "type": "object",
            "properties": {
                "artist": {"type": "string"},
                "album": {"type": "string"},
                "observed_text": {"type": "string"},
                "label": {"type": "string"},
                "catalog_number": {"type": "string"},
                "country": {"type": "string"},
                "year": {"type": "string"},
                "barcode": {"type": "string"},
                "edition": {"type": "string"},
                "alternate_titles": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "search_queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 4,
                },
            },
            "required": [
                "artist",
                "album",
                "observed_text",
                "label",
                "catalog_number",
                "country",
                "year",
                "barcode",
                "edition",
                "alternate_titles",
                "search_queries",
            ],
        }
        payload = {
            "model": self.model,
            "store": False,
            "input": [
                {"type": "text", "text": prompt},
                {
                    "type": "image",
                    "data": base64.b64encode(image).decode("ascii"),
                    "mime_type": "image/jpeg",
                },
            ],
            "tools": [{"type": "google_search"}],
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
        }
        request = Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "x-goog-api-key": self.api_key or "",
                "Content-Type": "application/json",
                "Api-Revision": "2026-05-20",
            },
        )
        try:
            with self.opener(request, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            detail = _http_error_detail(error)
            if error.code in (401, 403):
                raise GeminiAuthenticationError(
                    f"Gemini rejected the configured API key{detail}"
                ) from error
            if error.code == 429:
                raise GeminiRateLimitError(
                    f"Gemini is rate-limiting requests{detail}"
                ) from error
            raise GeminiUnavailableError(
                f"Gemini returned HTTP {error.code}{detail}"
            ) from error
        except (socket.timeout, TimeoutError) as error:
            raise GeminiUnavailableError("The Gemini request timed out") from error
        except URLError as error:
            reason = _network_error_detail(error.reason)
            raise GeminiUnavailableError(
                f"Could not reach Gemini: {reason}"
            ) from error
        except OSError as error:
            reason = _network_error_detail(error)
            raise GeminiUnavailableError(
                f"Could not reach Gemini: {reason}"
            ) from error
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise GeminiMalformedResponseError(
                "Gemini returned invalid JSON"
            ) from error

        if not isinstance(result, dict):
            raise GeminiMalformedResponseError(
                "Gemini returned an unexpected response"
            )
        output = result.get("output_text")
        if isinstance(output, str):
            try:
                parsed = json.loads(output)
            except json.JSONDecodeError as error:
                raise GeminiMalformedResponseError(
                    "Gemini did not return the requested structured output"
                ) from error
        else:
            parsed = _interaction_model_text(result)
        if not isinstance(parsed, dict):
            raise GeminiMalformedResponseError(
                "Gemini returned no usable sleeve identification"
            )
        return parsed


def _http_error_detail(error: HTTPError) -> str:
    try:
        body = error.read()
        payload = json.loads(body.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ""
    value = payload.get("error", payload) if isinstance(payload, dict) else {}
    message = value.get("message") if isinstance(value, dict) else None
    return f": {_safe_error_text(message)}" if isinstance(message, str) else ""


def _network_error_detail(error: object) -> str:
    if isinstance(error, ssl.SSLError):
        return "TLS error"
    if isinstance(error, socket.gaierror):
        return "DNS resolution failed"
    if isinstance(error, ConnectionRefusedError):
        return "connection refused"
    if isinstance(error, (ConnectionResetError, BrokenPipeError)):
        return "connection closed by the network"
    if isinstance(error, OSError) and error.errno is not None:
        return f"network error {error.errno}"
    text = _safe_error_text(str(error))
    return text or error.__class__.__name__


def _safe_error_text(value: str) -> str:
    return " ".join(value.split())[:240]


def _interaction_model_text(result: dict[str, Any]) -> dict[str, Any] | None:
    for step in reversed(result.get("steps", [])):
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        for content in step.get("content", []):
            if not isinstance(content, dict) or content.get("type") != "text":
                continue
            text = content.get("text")
            if not isinstance(text, str):
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return None
