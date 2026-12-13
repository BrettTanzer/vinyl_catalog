"""Read-only synchronous Discogs API integration."""

from __future__ import annotations

import json
import logging
import os
import re
import socket
from typing import Any, Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DISCOGS_TOKEN_ENV = "DISCOGS_TOKEN"
DISCOGS_USER_AGENT_ENV = "DISCOGS_USER_AGENT"
DISCOGS_TIMEOUT_ENV = "DISCOGS_TIMEOUT_SECONDS"
DEFAULT_DISCOGS_USER_AGENT = "VinylCatalog/1.0 (local personal catalog)"
DEFAULT_TIMEOUT_SECONDS = 10.0
DISCOGS_API_ROOT = "https://api.discogs.com"
logger = logging.getLogger("uvicorn.error")


class DiscogsError(Exception):
    code = "provider_error"

    def __init__(self, message: str, *, status_code: Optional[int] = None,
                 retry_after: Optional[str] = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class MissingConfigurationError(DiscogsError):
    code = "discogs_missing_configuration"


class AuthenticationError(DiscogsError):
    code = "discogs_authentication_error"


class RateLimitError(DiscogsError):
    code = "discogs_rate_limited"


class ProviderUnavailableError(DiscogsError):
    code = "discogs_unavailable"

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        provider_message: Optional[str] = None,
    ):
        super().__init__(message, status_code=status_code)
        self.provider_message = provider_message


class TimeoutError(DiscogsError):
    code = "discogs_timeout"


class NetworkError(DiscogsError):
    code = "discogs_network_error"


class NotFoundError(DiscogsError):
    code = "discogs_not_found"


class MalformedResponseError(DiscogsError):
    code = "discogs_malformed_response"


def discogs_configuration(
    token: Optional[str] = None,
    user_agent: Optional[str] = None,
    timeout: Optional[float] = None,
) -> tuple[Optional[str], str, float]:
    resolved_token = token if token is not None else os.environ.get(DISCOGS_TOKEN_ENV)
    resolved_agent = (
        user_agent if user_agent is not None
        else os.environ.get(DISCOGS_USER_AGENT_ENV, DEFAULT_DISCOGS_USER_AGENT)
    )
    if timeout is not None:
        resolved_timeout = float(timeout)
    else:
        try:
            resolved_timeout = float(
                os.environ.get(DISCOGS_TIMEOUT_ENV, str(DEFAULT_TIMEOUT_SECONDS))
            )
        except (TypeError, ValueError):
            resolved_timeout = DEFAULT_TIMEOUT_SECONDS
    if resolved_timeout <= 0:
        resolved_timeout = DEFAULT_TIMEOUT_SECONDS
    return resolved_token, resolved_agent.strip(), resolved_timeout


class DiscogsClient:
    """Minimal official-API client with request-conscious error handling."""

    def __init__(
        self,
        token: Optional[str] = None,
        user_agent: Optional[str] = None,
        timeout: Optional[float] = None,
        *,
        base_url: str = DISCOGS_API_ROOT,
        opener: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.token, self.user_agent, self.timeout = discogs_configuration(
            token, user_agent, timeout
        )
        self.base_url = base_url.rstrip("/")
        self.opener = opener or urlopen

    def require_token(self) -> None:
        if not self.token or not self.token.strip():
            raise MissingConfigurationError(
                "Discogs access is not configured",
            )

    @staticmethod
    def _headers(response: Any) -> dict[str, str]:
        headers = getattr(response, "headers", None)
        if headers is None:
            return {}
        return {str(key): str(value) for key, value in headers.items()}

    @staticmethod
    def _rate_limit_info(headers: dict[str, str]) -> dict[str, Optional[str]]:
        return {
            "limit": next((v for k, v in headers.items() if k.lower() == "x-discogs-ratelimit"), None),
            "remaining": next((v for k, v in headers.items() if k.lower() == "x-discogs-ratelimit-remaining"), None),
            "reset": next((v for k, v in headers.items() if k.lower() == "x-discogs-ratelimit-reset"), None),
            "retry_after": next((v for k, v in headers.items() if k.lower() == "retry-after"), None),
        }

    def _request(self, path: str, params: Optional[dict[str, object]] = None) -> tuple[dict[str, Any], dict[str, str]]:
        self.require_token()
        url = f"{self.base_url}{path}"
        if params:
            clean = {k: v for k, v in params.items() if v is not None and v != ""}
            url = f"{url}?{urlencode(clean)}"

        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "Authorization": f"Discogs token={self.token}",
                "User-Agent": self.user_agent,
            },
        )
        try:
            response = self.opener(request, timeout=self.timeout)
            raw = response.read()
            headers = self._headers(response)
        except HTTPError as error:
            headers = (
                {str(k): str(v) for k, v in error.headers.items()}
                if error.headers is not None
                else {}
            )
            rate = self._rate_limit_info(headers)
            if error.code == 401 or error.code == 403:
                raise AuthenticationError(
                    "Discogs rejected the configured access token",
                    status_code=error.code,
                ) from error
            if error.code == 429:
                raise RateLimitError(
                    "Discogs request rate limit was reached",
                    status_code=429,
                    retry_after=rate["retry_after"],
                ) from error
            if error.code == 404:
                raise NotFoundError(
                    "The requested Discogs release was not found",
                    status_code=404,
                ) from error
            provider_message = None
            if error.code == 400:
                body = error.read(4096)
                try:
                    error_payload = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    error_payload = None
                if isinstance(error_payload, dict):
                    raw_message = error_payload.get("message")
                    if isinstance(raw_message, str):
                        provider_message = " ".join(raw_message.split())[:200]
                        if self.token:
                            provider_message = provider_message.replace(
                                self.token, "[redacted]"
                            )
            raise ProviderUnavailableError(
                f"Discogs returned HTTP {error.code}",
                status_code=error.code,
                provider_message=provider_message,
            ) from error
        except (socket.timeout, TimeoutError) as error:
            raise TimeoutError(
                "The Discogs request timed out",
            ) from error
        except URLError as error:
            raise NetworkError("Could not reach Discogs") from error
        except (OSError, ValueError) as error:
            raise NetworkError("The Discogs request failed") from error

        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise MalformedResponseError(
                "Discogs returned invalid JSON",
            ) from error
        if not isinstance(payload, dict):
            raise MalformedResponseError(
                "Discogs returned an unexpected response structure",
            )
        return payload, headers

    def search(self, params: dict[str, object]) -> dict[str, Any]:
        self._log_search(params, "release")
        payload, headers = self._request(
            "/database/search",
            dict(params, type="release", format="Vinyl"),
        )
        results = payload.get("results")
        if not isinstance(results, list):
            raise MalformedResponseError(
                "Discogs search response did not contain a result list",
            )
        logger.info("Discogs release search returned %d results", len(results))
        return {
            "results": results,
            "rate_limit": self._rate_limit_info(headers),
        }

    def search_masters(
        self, query: str, *, per_page: int = 6, log_query: bool = True
    ) -> dict[str, Any]:
        if log_query:
            self._log_search({"q": query}, "master")
        else:
            logger.info("Discogs master search requested from sleeve identification")
        payload, headers = self._request(
            "/database/search",
            {"type": "master", "q": query, "per_page": per_page},
        )
        results = payload.get("results")
        if not isinstance(results, list):
            raise MalformedResponseError(
                "Discogs master search response did not contain a result list",
            )
        logger.info("Discogs master search returned %d results", len(results))
        return {
            "results": results,
            "rate_limit": self._rate_limit_info(headers),
        }

    def _log_search(self, params: dict[str, object], kind: str) -> None:
        allowed = ("q", "artist", "release_title", "barcode", "catno", "label")
        values = {}
        for key in allowed:
            if params.get(key):
                text = " ".join(str(params[key]).split())
                secrets = (
                    self.token, os.environ.get("GEMINI_API_KEY"),
                    os.environ.get("GOOGLE_VISION_API_KEY"),
                    os.environ.get("VINYL_LISTENER_API_KEY"),
                )
                for secret in secrets:
                    if secret:
                        text = text.replace(secret, "[redacted]")
                values[key] = text[:160]
        logger.info("Discogs %s search: %s", kind, values)

    def get_master(self, master_id: int) -> dict[str, Any]:
        if isinstance(master_id, bool) or not isinstance(master_id, int) or master_id < 1:
            raise ValueError("Discogs master ID must be a positive integer")
        payload, headers = self._request(f"/masters/{master_id}")
        if payload.get("id") != master_id:
            raise MalformedResponseError(
                "Discogs master response did not contain the requested master ID",
            )
        return {
            "detail": payload,
            "rate_limit": self._rate_limit_info(headers),
        }

    def get_master_versions(self, master_id: int) -> dict[str, Any]:
        if isinstance(master_id, bool) or not isinstance(master_id, int) or master_id < 1:
            raise ValueError("Discogs master ID must be a positive integer")

        versions = []
        page = 1
        pages = 1
        rate_limit = {}
        while page <= pages:
            payload, headers = self._request(
                f"/masters/{master_id}/versions",
                {"per_page": 100, "page": page},
            )
            page_versions = payload.get("versions")
            if not isinstance(page_versions, list):
                raise MalformedResponseError(
                    "Discogs master versions response did not contain a version list",
                )
            versions.extend(page_versions)
            pagination = payload.get("pagination")
            if page == 1 and isinstance(pagination, dict):
                total_pages = pagination.get("pages")
                if isinstance(total_pages, int) and total_pages > 0:
                    pages = total_pages
            rate_limit = self._rate_limit_info(headers)
            page += 1

        return {"versions": versions, "rate_limit": rate_limit}

    def get_release(self, release_id: int) -> dict[str, Any]:
        if isinstance(release_id, bool) or not isinstance(release_id, int) or release_id < 1:
            raise ValueError("Discogs release ID must be a positive integer")
        payload, headers = self._request(f"/releases/{release_id}")
        if not isinstance(payload.get("id"), int):
            raise MalformedResponseError(
                "Discogs release response did not contain a release ID",
            )
        return {
            "detail": payload,
            "rate_limit": self._rate_limit_info(headers),
        }
