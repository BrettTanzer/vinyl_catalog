"""MusicBrainz release lookup and conservative tracklist matching."""

from __future__ import annotations

import json
import os
import re
import time
import socket
import threading
import time
import unicodedata
import uuid
from typing import Any, Callable, Optional, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


MUSICBRAINZ_API_ROOT = "https://musicbrainz.org/ws/2"
MUSICBRAINZ_USER_AGENT_ENV = "MUSICBRAINZ_USER_AGENT"
MUSICBRAINZ_TIMEOUT_ENV = "MUSICBRAINZ_TIMEOUT_SECONDS"
DEFAULT_MUSICBRAINZ_USER_AGENT = (
    "VinylCatalog/1.0 (https://github.com/BrettTanzer/vinyl_catalog)"
)
DEFAULT_TIMEOUT_SECONDS = 8.0
RELEASE_SEARCH_LIMIT = 5


class MusicBrainzError(Exception):
    code = "musicbrainz_error"


class MusicBrainzRateLimitError(MusicBrainzError):
    code = "musicbrainz_rate_limited"

    def __init__(self, message: str, *, retry_after: Optional[str] = None):
        super().__init__(message)
        self.retry_after = retry_after


class MusicBrainzNotFoundError(MusicBrainzError):
    code = "musicbrainz_not_found"


class MusicBrainzTimeoutError(MusicBrainzError):
    code = "musicbrainz_timeout"


class MusicBrainzNetworkError(MusicBrainzError):
    code = "musicbrainz_network_error"


class MusicBrainzMalformedResponseError(MusicBrainzError):
    code = "musicbrainz_malformed_response"


class MusicBrainzUnavailableError(MusicBrainzError):
    code = "musicbrainz_unavailable"

    def __init__(self, message: str, *, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class MusicBrainzRateLimiter:
    def __init__(
        self,
        interval_seconds: float = 1.0,
        *,
        clock: Optional[Callable[[], float]] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        if interval_seconds < 0:
            raise ValueError("The request interval cannot be negative")
        self.interval_seconds = interval_seconds
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._lock = threading.Lock()
        self._last_request_at: Optional[float] = None

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if self._last_request_at is not None:
                delay = self.interval_seconds - (now - self._last_request_at)
                if delay > 0:
                    self._sleep(delay)
            self._last_request_at = self._clock()


_DEFAULT_RATE_LIMITER = MusicBrainzRateLimiter()


def _configuration(
    user_agent: Optional[str], timeout: Optional[float]
) -> tuple[str, float]:
    resolved_agent = (
        user_agent
        if user_agent is not None
        else os.environ.get(
            MUSICBRAINZ_USER_AGENT_ENV,
            DEFAULT_MUSICBRAINZ_USER_AGENT,
        )
    )
    resolved_agent = resolved_agent.strip()
    if not resolved_agent:
        raise ValueError("A descriptive MusicBrainz User-Agent is required")
    if timeout is None:
        try:
            resolved_timeout = float(
                os.environ.get(
                    MUSICBRAINZ_TIMEOUT_ENV,
                    str(DEFAULT_TIMEOUT_SECONDS),
                )
            )
        except (TypeError, ValueError):
            resolved_timeout = DEFAULT_TIMEOUT_SECONDS
    else:
        resolved_timeout = float(timeout)
    if resolved_timeout <= 0:
        resolved_timeout = DEFAULT_TIMEOUT_SECONDS
    return resolved_agent, resolved_timeout


class MusicBrainzClient:
    """Small synchronous client that obeys MusicBrainz request limits."""

    def __init__(
        self,
        user_agent: Optional[str] = None,
        timeout: Optional[float] = None,
        *,
        base_url: str = MUSICBRAINZ_API_ROOT,
        opener: Optional[Callable[..., Any]] = None,
        rate_limiter: Optional[MusicBrainzRateLimiter] = None,
        rate_limit_retries: int = 2,
    ) -> None:
        if (
            isinstance(rate_limit_retries, bool)
            or not isinstance(rate_limit_retries, int)
            or rate_limit_retries < 0
        ):
            raise ValueError("rate_limit_retries must be a non-negative integer")
        self.user_agent, self.timeout = _configuration(user_agent, timeout)
        self.base_url = base_url.rstrip("/")
        self.opener = opener or urlopen
        self.rate_limiter = rate_limiter or _DEFAULT_RATE_LIMITER
        self.rate_limit_retries = rate_limit_retries

    def _request(
        self, path: str, params: Optional[dict[str, object]] = None
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": self.user_agent,
            },
        )
        retries = 0
        while True:
            self.rate_limiter.wait()
            try:
                with self.opener(request, timeout=self.timeout) as response:
                    raw = response.read()
                break
            except HTTPError as error:
                headers = (
                    {
                        str(key).lower(): str(value)
                        for key, value in error.headers.items()
                    }
                    if error.headers is not None
                    else {}
                )
                status_code = error.code
                error.close()
                if status_code in (429, 503):
                    retry_after = headers.get("retry-after")
                    if retries < self.rate_limit_retries:
                        retries += 1
                        try:
                            delay = max(1.0, float(retry_after or 1.0))
                        except ValueError:
                            delay = 1.0
                        time.sleep(delay)
                        continue
                    raise MusicBrainzRateLimitError(
                        "MusicBrainz rejected the request rate",
                        retry_after=retry_after,
                    ) from error
                if status_code == 404:
                    raise MusicBrainzNotFoundError(
                        "The requested MusicBrainz entity was not found"
                    ) from error
                raise MusicBrainzUnavailableError(
                    f"MusicBrainz returned HTTP {status_code}",
                    status_code=status_code,
                ) from error
            except (socket.timeout, TimeoutError) as error:
                raise MusicBrainzTimeoutError(
                    "The MusicBrainz request timed out"
                ) from error
            except URLError as error:
                raise MusicBrainzNetworkError(
                    "Could not connect to MusicBrainz"
                ) from error
            except (OSError, ValueError) as error:
                raise MusicBrainzNetworkError(
                    "The MusicBrainz request failed"
                ) from error

        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise MusicBrainzMalformedResponseError(
                "MusicBrainz returned invalid JSON"
            ) from error
        if not isinstance(payload, dict):
            raise MusicBrainzMalformedResponseError(
                "MusicBrainz returned an unexpected response structure"
            )
        return payload

    def search_releases(
        self, title: str, artist: str, *, limit: int = RELEASE_SEARCH_LIMIT
    ) -> list[dict[str, Any]]:
        if not isinstance(title, str) or not title.strip():
            raise ValueError("A release title is required")
        if not isinstance(artist, str) or not artist.strip():
            raise ValueError("An artist name is required")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("The MusicBrainz search limit must be from 1 to 100")

        query = (
            f"release:{_lucene_phrase(title.strip())} AND "
            f"artist:{_lucene_phrase(artist.strip())}"
        )
        payload = self._request(
            "/release",
            {"query": query, "fmt": "json", "limit": limit},
        )
        releases = payload.get("releases")
        if not isinstance(releases, list) or not all(
            isinstance(release, dict) for release in releases
        ):
            raise MusicBrainzMalformedResponseError(
                "MusicBrainz search response did not contain a release list"
            )
        return releases

    def get_release(self, release_mbid: str) -> dict[str, Any]:
        try:
            normalized_id = str(uuid.UUID(release_mbid))
        except (AttributeError, TypeError, ValueError) as error:
            raise ValueError("A valid MusicBrainz release ID is required") from error
        payload = self._request(
            f"/release/{normalized_id}",
            {"inc": "recordings", "fmt": "json"},
        )
        if payload.get("id") != normalized_id:
            raise MusicBrainzMalformedResponseError(
                "MusicBrainz returned a different release than requested"
            )
        return payload


def _lucene_phrase(value: str) -> str:
    escaped = re.sub(
        r'([+\-&|!(){}\[\]^"~*?:\\/])',
        r"\\\1",
        value,
    )
    return f'"{escaped}"'


def _match_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKC", value)
    return " ".join(normalized.casefold().split())


def _artist_credit_names(artist_credit: Any) -> list[str]:
    if not isinstance(artist_credit, list):
        return []
    names = []
    for credit in artist_credit:
        if not isinstance(credit, dict):
            return []
        artist = credit.get("artist")
        name = artist.get("name") if isinstance(artist, dict) else credit.get("name")
        if not isinstance(name, str) or not name.strip():
            return []
        names.append(name)
    return names


def _duration_ms(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _musicbrainz_tracks(release: dict[str, Any]) -> Optional[list[dict[str, Any]]]:
    media = release.get("media")
    if not isinstance(media, list):
        return None
    tracks = []
    for medium in media:
        if not isinstance(medium, dict) or not isinstance(medium.get("tracks"), list):
            return None
        for track in medium["tracks"]:
            if not isinstance(track, dict):
                return None
            recording = track.get("recording")
            if not isinstance(recording, dict):
                recording = {}
            title = track.get("title") or recording.get("title")
            if not isinstance(title, str) or not title.strip():
                return None
            duration = _duration_ms(track.get("length"))
            if duration is None:
                duration = _duration_ms(recording.get("length"))
            tracks.append({
                "title": title,
                "duration_ms": duration,
                "recording_id": recording.get("id"),
            })
    return tracks


def _release_summary(release: dict[str, Any]) -> dict[str, Any]:
    release_group = release.get("release-group")
    return {
        "id": release.get("id"),
        "release_group_id": (
            release_group.get("id") if isinstance(release_group, dict) else None
        ),
        "title": release.get("title"),
        "artist_credit": _artist_credit_names(release.get("artist-credit")),
        "date": release.get("date"),
        "track_count": release.get("track-count"),
    }


def find_matching_release(
    client: MusicBrainzClient,
    *,
    album_title: str,
    artist_names: Sequence[str],
    track_titles: Sequence[str],
) -> dict[str, Any]:
    """Return a single exact MusicBrainz tracklist match, or no mutation result."""
    clean_artist_names = [
        name.strip()
        for name in artist_names
        if isinstance(name, str) and name.strip()
    ]
    expected_artists = [_match_text(name) for name in clean_artist_names]
    expected_tracks = [_match_text(title) for title in track_titles]
    if not isinstance(album_title, str) or not album_title.strip():
        return {"status": "no_match", "candidates": []}
    if not expected_artists or not expected_tracks:
        return {"status": "no_match", "candidates": []}

    search_results = client.search_releases(
        album_title,
        clean_artist_names[0],
        limit=RELEASE_SEARCH_LIMIT,
    )
    identity_matches = []
    for result in search_results:
        summary = _release_summary(result)
        if (
            _match_text(summary["title"]) == _match_text(album_title)
            and [_match_text(name) for name in summary["artist_credit"]]
            == expected_artists
            and isinstance(summary["id"], str)
        ):
            try:
                summary["id"] = str(uuid.UUID(summary["id"]))
            except ValueError:
                continue
            identity_matches.append((result, summary))

    if not identity_matches:
        return {"status": "no_match", "candidates": []}

    full_matches = []
    for result, summary in identity_matches:
        track_count = summary["track_count"]
        if (
            isinstance(track_count, int)
            and not isinstance(track_count, bool)
            and track_count != len(expected_tracks)
        ):
            continue
        detail = client.get_release(summary["id"])
        detail_artist_names = _artist_credit_names(detail.get("artist-credit"))
        if (
            _match_text(detail.get("title")) != _match_text(album_title)
            or (
                detail_artist_names
                and [_match_text(name) for name in detail_artist_names]
                != expected_artists
            )
        ):
            continue
        tracks = _musicbrainz_tracks(detail)
        if tracks is None or len(tracks) != len(expected_tracks):
            continue
        if [_match_text(track["title"]) for track in tracks] != expected_tracks:
            continue
        full_matches.append((summary, tracks))

    if len(full_matches) == 1:
        summary, tracks = full_matches[0]
        return {
            "status": "matched",
            "release": summary,
            "tracks": tracks,
            "candidates": [],
        }
    group_ids = {
        summary["release_group_id"]
        for summary, _tracks in full_matches
        if summary["release_group_id"]
    }
    consensus_tracks = full_matches[0][1] if full_matches else []
    track_consensus = all(
        [
            (track["title"], track["recording_id"], track["duration_ms"])
            for track in tracks
        ]
        == [
            (track["title"], track["recording_id"], track["duration_ms"])
            for track in consensus_tracks
        ]
        for _summary, tracks in full_matches
    )
    if len(group_ids) == 1 and len(full_matches) > 1 and track_consensus:
        return {
            "status": "matched",
            "release": {
                "id": next(iter(group_ids)),
                "match_kind": "release_group_consensus",
                "candidate_count": len(full_matches),
            },
            "tracks": consensus_tracks,
            "candidates": [],
        }
    return {
        "status": "ambiguous" if full_matches else "no_match",
        "candidates": [summary for summary, _tracks in full_matches]
        or [summary for _result, summary in identity_matches],
    }
