"""SleeveScan photo matching and Discogs reference triage."""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlsplit

from .cataloging import get_release_detail
from .discogs import DiscogsClient, NotFoundError
from .vision import GoogleVisionClient


MAX_PHOTO_BYTES = 3_000_000


def _positive_id(value: object) -> Optional[int]:
    return value if type(value) is int and value > 0 else None


def _format_duration(duration_ms: object) -> Optional[str]:
    if type(duration_ms) is not int or duration_ms < 0:
        return None
    total_seconds = duration_ms // 1000
    minutes, seconds = divmod(total_seconds, 60)
    return f"{minutes}:{seconds:02d}"


def _tracks(detail: dict[str, Any]) -> list[dict[str, Any]]:
    tracks = []
    for disc in detail.get("tracklist", {}).get("discs", []):
        if not isinstance(disc, dict):
            continue
        for side in disc.get("sides", []):
            if not isinstance(side, dict):
                continue
            for track in side.get("tracks", []):
                if not isinstance(track, dict):
                    continue
                duration_ms = track.get("catalog_duration_ms")
                tracks.append(
                    {
                        "position": track.get("provider_position"),
                        "title": track.get("title"),
                        "duration_ms": duration_ms,
                        "duration": _format_duration(duration_ms),
                    }
                )
    return tracks


def _spine_clues(notes: object) -> list[str]:
    if not isinstance(notes, str):
        return []
    clues = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", notes):
        clean = " ".join(sentence.split())
        if "spine" in clean.lower():
            clues.append(clean[:240])
    return list(dict.fromkeys(clues))[:5]


def _triage(detail: dict[str, Any]) -> dict[str, Any]:
    matrix = []
    for item in detail.get("identifiers", []):
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        value = item.get("value")
        if (
            isinstance(kind, str)
            and isinstance(value, str)
            and "runout" in kind.lower()
        ):
            matrix.append(
                {
                    "value": value,
                    "description": item.get("description"),
                }
            )
    return {
        "tracks": _tracks(detail),
        "matrix_runout": matrix,
        "spine_clues": _spine_clues(detail.get("notes")),
        "notes": detail.get("notes"),
    }


def _candidate_from_master(
    discogs: DiscogsClient, master: dict[str, Any]
) -> Optional[dict[str, Any]]:
    master_id = _positive_id(master.get("id"))
    if master_id is None:
        return None
    release_id = _positive_id(master.get("main_release"))
    if release_id is None:
        master = discogs.get_master(master_id)["detail"]
        release_id = _positive_id(master.get("main_release"))
    if release_id is None:
        return None
    detail = get_release_detail(discogs, release_id)["detail"]
    detail["discogs_master_id"] = master_id
    artist = ", ".join(
        item["name"]
        for item in detail.get("artists", [])
        if isinstance(item, dict) and item.get("name")
    )
    image = next(
        (
            item.get("uri") or item.get("thumb")
            for item in detail.get("images", [])
            if isinstance(item, dict) and (item.get("uri") or item.get("thumb"))
        ),
        None,
    )
    return {
        "provider": "discogs",
        "master_id": master_id,
        "discogs_release_id": release_id,
        "title": master.get("title") or detail.get("title"),
        "artist_display": artist or None,
        "year": detail.get("year") or master.get("year"),
        "country": detail.get("country"),
        "labels": [
            item.get("name") for item in detail.get("labels", [])
            if isinstance(item, dict) and item.get("name")
        ],
        "catalog_numbers": detail.get("catalog_numbers", []),
        "formats": detail.get("format_descriptions", []),
        "thumbnail": image,
        "resource_url": f"https://www.discogs.com/master/{master_id}",
        "distinguishing_summary": "Discogs designated main release; pressing not verified",
        "reference_release": {
            "discogs_release_id": release_id,
            "year": detail.get("year"),
            "country": detail.get("country"),
            "labels": detail.get("labels", []),
            "catalog_numbers": detail.get("catalog_numbers", []),
            "formats": detail.get("formats", []),
            "triage": _triage(detail),
        },
    }


def search_masters(
    discogs: DiscogsClient, query: str
) -> list[dict[str, Any]]:
    response = discogs.search_masters(query)
    candidates = []
    for item in response["results"]:
        if not isinstance(item, dict):
            continue
        master_id = _positive_id(item.get("id"))
        if master_id is None:
            continue
        master = discogs.get_master(master_id)["detail"]
        candidate = _candidate_from_master(discogs, master)
        if candidate is not None:
            candidates.append(candidate)
        if len(candidates) == 6:
            break
    return candidates


def photo_matches(
    vision: GoogleVisionClient,
    discogs: DiscogsClient,
    image: bytes,
) -> dict[str, Any]:
    discogs.require_token()
    result = vision.analyze(image)
    web = result.get("webDetection", {})
    if not isinstance(web, dict):
        web = {}
    labels = [
        str(item.get("label", "")).strip()[:160]
        for item in web.get("bestGuessLabels", [])
        if isinstance(item, dict)
    ]
    full_text = result.get("fullTextAnnotation", {})
    raw_ocr = full_text.get("text", "") if isinstance(full_text, dict) else ""
    ocr = raw_ocr.strip() if isinstance(raw_ocr, str) else ""
    text = " ".join(line.strip() for line in ocr.splitlines() if line.strip())[:160]
    queries = list(dict.fromkeys(query for query in [*labels, text] if query))[:3]

    masters: dict[int, dict[str, Any]] = {}
    checked_pages = {}
    for page in web.get("pagesWithMatchingImages", []):
        if not isinstance(page, dict) or not (
            page.get("fullMatchingImages") or page.get("partialMatchingImages")
        ):
            continue
        try:
            url = urlsplit(page.get("url", ""))
        except ValueError:
            continue
        if url.scheme != "https" or url.netloc not in ("www.discogs.com", "discogs.com"):
            continue
        match = re.match(
            r"^/(?:[a-z]{2}/)?(master|release)/([1-9][0-9]{0,11})(?:[-/]|$)",
            url.path,
        )
        if not match:
            continue
        kind, item_id_text = match.groups()
        item_id = int(item_id_text)
        if (kind, item_id) in checked_pages:
            continue
        checked_pages[kind, item_id] = (
            f"https://www.discogs.com/{kind}/{item_id}"
        )
        try:
            if kind == "release":
                release = discogs.get_release(item_id)["detail"]
                master_id = _positive_id(release.get("master_id"))
                if master_id is None:
                    continue
            else:
                master_id = item_id
            master = discogs.get_master(master_id)["detail"]
            candidate = _candidate_from_master(discogs, master)
            if candidate is not None:
                masters[master_id] = candidate
        except NotFoundError:
            continue
        if len(checked_pages) == 3:
            break

    searches = []
    if not masters:
        for query in queries:
            found = search_masters(discogs, query)
            searches.append({"query": query, "count": len(found)})
            for candidate in found:
                masters.setdefault(candidate["master_id"], candidate)

    return {
        "matches": list(masters.values())[:6],
        "hint": queries[0] if queries else "",
        "explanation": {
            "labels": [label for label in labels if label][:5],
            "recognizedText": ocr[:500],
            "textTruncated": len(ocr) > 500,
            "pages": list(checked_pages.values()),
            "searches": searches,
        },
    }
