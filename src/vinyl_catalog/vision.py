"""Server-side Google Cloud Vision image analysis."""

from __future__ import annotations

import base64
import json
import os
import socket
from typing import Any, Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


VISION_KEY_ENV = "GOOGLE_VISION_API_KEY"
VISION_TIMEOUT_ENV = "GOOGLE_VISION_TIMEOUT_SECONDS"
VISION_API_URL = "https://vision.googleapis.com/v1/images:annotate"
DEFAULT_TIMEOUT_SECONDS = 12.0


class VisionError(Exception):
    code = "vision_error"
    status_code = 502


class VisionMissingConfigurationError(VisionError):
    code = "vision_missing_configuration"
    status_code = 503


class VisionAuthenticationError(VisionError):
    code = "vision_authentication_error"
    status_code = 502


class VisionRateLimitError(VisionError):
    code = "vision_rate_limited"
    status_code = 429


class VisionUnavailableError(VisionError):
    code = "vision_unavailable"
    status_code = 502


class VisionMalformedResponseError(VisionError):
    code = "vision_malformed_response"
    status_code = 502


def vision_configuration(
    api_key: Optional[str] = None,
    timeout: Optional[float] = None,
) -> tuple[Optional[str], float]:
    resolved_key = api_key if api_key is not None else os.environ.get(VISION_KEY_ENV)
    if timeout is not None:
        resolved_timeout = float(timeout)
    else:
        try:
            resolved_timeout = float(
                os.environ.get(VISION_TIMEOUT_ENV, str(DEFAULT_TIMEOUT_SECONDS))
            )
        except (TypeError, ValueError):
            resolved_timeout = DEFAULT_TIMEOUT_SECONDS
    return resolved_key, (
        resolved_timeout if resolved_timeout > 0 else DEFAULT_TIMEOUT_SECONDS
    )


class GoogleVisionClient:
    """Minimal Cloud Vision client for web detection and OCR."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout: Optional[float] = None,
        *,
        endpoint: str = VISION_API_URL,
        opener: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.api_key, self.timeout = vision_configuration(api_key, timeout)
        self.endpoint = endpoint
        self.opener = opener or urlopen

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    def analyze(self, image: bytes) -> dict[str, Any]:
        if not self.configured:
            raise VisionMissingConfigurationError(
                "Photo lookup is not configured on this server"
            )
        payload = {
            "requests": [
                {
                    "image": {"content": base64.b64encode(image).decode("ascii")},
                    "features": [
                        {"type": "WEB_DETECTION", "maxResults": 10},
                        {"type": "TEXT_DETECTION"},
                    ],
                }
            ]
        }
        request = Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "X-Goog-Api-Key": self.api_key or "",
                "Content-Type": "application/json",
            },
        )
        try:
            with self.opener(request, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            if error.code in (401, 403):
                raise VisionAuthenticationError(
                    "Google Cloud Vision rejected the configured API key"
                ) from error
            if error.code == 429:
                raise VisionRateLimitError(
                    "Google Cloud Vision is rate-limiting requests"
                ) from error
            raise VisionUnavailableError(
                f"Google Cloud Vision returned HTTP {error.code}"
            ) from error
        except (socket.timeout, TimeoutError) as error:
            raise VisionUnavailableError(
                "The Google Cloud Vision request timed out"
            ) from error
        except (URLError, OSError) as error:
            raise VisionUnavailableError(
                "Could not reach Google Cloud Vision"
            ) from error
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise VisionMalformedResponseError(
                "Google Cloud Vision returned invalid JSON"
            ) from error
        if not isinstance(result, dict):
            raise VisionMalformedResponseError(
                "Google Cloud Vision returned an unexpected response"
            )
        responses = result.get("responses")
        if (
            not isinstance(responses, list)
            or not responses
            or not isinstance(responses[0], dict)
        ):
            raise VisionMalformedResponseError(
                "Google Cloud Vision returned no analysis"
            )
        if responses[0].get("error"):
            raise VisionUnavailableError(
                "Google Cloud Vision could not analyze the photo"
            )
        return responses[0]
