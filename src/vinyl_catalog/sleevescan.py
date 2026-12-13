"""SleeveScan photo matching and Discogs reference triage."""

from __future__ import annotations

import re
import logging
from typing import Any, Optional

from .cataloging import get_release_detail
from .discogs import DiscogsClient
from .gemini import GeminiError, GeminiSleeveClient
from .vision import GoogleVisionClient


MAX_PHOTO_BYTES = 3_000_000
logger = logging.getLogger("uvicorn.error")
diagnostics = logging.getLogger("uvicorn.error.catalog_debug")
_IGNORED_OCR_LINES = {
    "stereo",
    "mono",
    "long playing",
    "high fidelity",
    "side a",
    "side b",
    "made in",
}


def _positive_id(value: object) -> Optional[int]:
    return value if type(value) is int and value > 0 else None


def _format_duration(duration_ms: object) -> Optional[str]:
    if type(duration_ms) is not int or duration_ms < 0:
        return None
    total_seconds = duration_ms // 1000
    minutes, seconds = divmod(total_seconds, 60)
    return f"{minutes}:{seconds:02d}"


def _normalized_words(value: object) -> set[str]:
    if not isinstance(value, str):
        return set()
    return {
        word
        for word in re.findall(r"[a-z0-9]+", value.casefold())
        if len(word) > 1
    }


def _ocr_queries(ocr: str) -> list[str]:
    lines = []
    for raw_line in ocr.splitlines():
        line = " ".join(raw_line.split()).strip(" \t-•·:;,")
        if not line or len(line) < 3 or len(line) > 120:
            continue
        lowered = line.casefold()
        if lowered in _IGNORED_OCR_LINES or lowered.startswith("catalogue "):
            continue
        if re.fullmatch(r"[\W\d_]+", line):
            continue
        lines.append(line)

    queries = []
    useful = lines[:8]
    for line in useful:
        queries.append(line)
    for first, second in zip(useful, useful[1:]):
        queries.append(f"{first} {second}"[:160])
    flattened = " ".join(useful)[:160].strip()
    if flattened:
        queries.append(flattened)
    return list(dict.fromkeys(queries))[:4]


def _text_match_score(candidate: dict[str, Any], query: str) -> float:
    query_words = _normalized_words(query)
    if not query_words:
        return 0.0
    candidate_words = _normalized_words(
        " ".join(
            value
            for value in (candidate.get("artist_display"), candidate.get("title"))
            if isinstance(value, str)
        )
    )
    overlap = len(query_words & candidate_words)
    if not overlap:
        return 0.0
    return overlap / len(query_words)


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
    discogs: DiscogsClient,
    master: dict[str, Any],
    *,
    release_id: Optional[int] = None,
    reference_summary: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    master_id = _positive_id(master.get("id"))
    if master_id is None:
        return None
    release_id = release_id or _positive_id(master.get("main_release"))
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
        "distinguishing_summary": (
            reference_summary
            or "Discogs designated main release; pressing not verified"
        ),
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


def _normalized_pressing_value(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold()) if value else ""


def _gemini_release_id(
    discogs: DiscogsClient,
    master_id: int,
    fallback: dict[str, Any],
) -> Optional[int]:
    catalog_number = _normalized_pressing_value(fallback.get("catalog_number"))
    label = _normalized_pressing_value(fallback.get("label"))
    country = _normalized_pressing_value(fallback.get("country"))
    year = _normalized_pressing_value(fallback.get("year"))
    if not catalog_number and not (label and (country or year)):
        return None

    versions = discogs.get_master_versions(master_id)["versions"]
    candidates = []
    for version in versions:
        if not isinstance(version, dict):
            continue
        release_id = _positive_id(version.get("id"))
        if release_id is None:
            continue
        version_catalog = _normalized_pressing_value(version.get("catno"))
        version_label = _normalized_pressing_value(version.get("label"))
        version_country = _normalized_pressing_value(version.get("country"))
        version_year = _normalized_pressing_value(version.get("released"))
        if catalog_number and catalog_number != version_catalog:
            continue
        if label and label not in version_label:
            continue
        if country and country != version_country:
            continue
        if year and year != version_year[:4]:
            continue
        candidates.append(release_id)

    unique = list(dict.fromkeys(candidates))
    return unique[0] if len(unique) == 1 else None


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


def _search_master_summaries(
    discogs: DiscogsClient, query: str
) -> list[dict[str, Any]]:
    response = discogs.search_masters(query, log_query=False)
    summaries = []
    for item in response["results"][:6]:
        if not isinstance(item, dict):
            continue
        master_id = _positive_id(item.get("id"))
        if master_id is None:
            continue
        title = item.get("title")
        artist = item.get("artist")
        if not isinstance(artist, str) and isinstance(title, str) and " - " in title:
            artist = title.split(" - ", 1)[0]
        summaries.append(
            {
                "master_id": master_id,
                "title": title,
                "artist_display": artist,
            }
        )
    return summaries


def photo_matches(
    vision: GoogleVisionClient,
    discogs: DiscogsClient,
    image: bytes,
    gemini: Optional[GeminiSleeveClient] = None,
) -> dict[str, Any]:
    discogs.require_token()
    gemini_warning = None
    gemini_attempted = bool(gemini is not None and gemini.configured)
    gemini_used = False
    gemini_fallback = None
    if gemini_attempted:
        logger.info("Gemini sleeve identification requested")
        try:
            gemini_fallback = gemini.identify(image)
        except GeminiError as error:
            gemini_warning = str(error)
            logger.warning("Gemini sleeve identification failed: %s", error.code)
        else:
            logger.info("Gemini sleeve identification completed")
    else:
        logger.info("Gemini sleeve identification unavailable: not configured")

    gemini_queries = []
    observed_text = ""
    if isinstance(gemini_fallback, dict):
        raw_observed_text = gemini_fallback.get("observed_text")
        if isinstance(raw_observed_text, str):
            observed_text = raw_observed_text.strip()[:2000]
        artist = gemini_fallback.get("artist")
        album = gemini_fallback.get("album")
        if isinstance(artist, str) and isinstance(album, str):
            combined = f"{artist.strip()} {album.strip()}".strip()
            if combined:
                gemini_queries.append(combined)
        alternate_titles = gemini_fallback.get("alternate_titles")
        if isinstance(alternate_titles, list):
            gemini_queries.extend(
                value.strip()
                for value in alternate_titles
                if isinstance(value, str) and value.strip()
            )
        search_queries = gemini_fallback.get("search_queries")
        if isinstance(search_queries, list):
            gemini_queries.extend(
                value.strip()
                for value in search_queries
                if isinstance(value, str) and value.strip()
            )
        gemini_queries = list(dict.fromkeys(gemini_queries))[:4]
        gemini_used = bool(gemini_queries)

    ocr_queries = _ocr_queries(observed_text)
    text_queries = [
        query
        for query in ocr_queries
        if query.casefold() not in {value.casefold() for value in gemini_queries}
    ]
    queries = [
        {"query": query, "source": "gemini", "authoritative": True}
        for query in gemini_queries
    ] + [
        {"query": query, "source": "gemini_text", "authoritative": True}
        for query in text_queries
    ]
    unique_queries = []
    seen_queries = set()
    for query in queries:
        key = query["query"].casefold()
        if key in seen_queries:
            continue
        seen_queries.add(key)
        unique_queries.append(query)
    queries = unique_queries
    diagnostics.debug(
        "Sleeve search stages: proposed=%d text=%d total=%d",
        len(gemini_queries), len(text_queries), len(queries),
    )

    masters: dict[int, dict[str, Any]] = {}
    evidence: dict[int, dict[str, Any]] = {}
    checked_pages = {}
    searches = []
    for query_data in queries:
        query = query_data["query"]
        found = _search_master_summaries(discogs, query)
        searches.append(
            {
                "query": query,
                "count": len(found),
                "source": query_data["source"],
                "authoritative": query_data["authoritative"],
            }
        )
        for position, candidate in enumerate(found):
            master_id = candidate["master_id"]
            similarity = _text_match_score(candidate, query)
            if query_data["source"] == "gemini":
                score = (
                    240.0 + (40.0 * similarity)
                    if len(found) == 1
                    else 140.0 + (40.0 * similarity)
                )
            elif query_data["source"] == "gemini_text":
                score = (120.0 * similarity) if similarity else 0.0
            else:
                score = 20.0 + (30.0 * similarity)
            score -= position * 0.25
            current = evidence.setdefault(
                master_id,
                {"rank": 0.0, "matched_by": []},
            )
            current["rank"] += score
            current["matched_by"].append(
                f'{query_data["source"]}:{query}'
            )
            if master_id not in masters:
                masters[master_id] = {"master_id": master_id, **candidate}

    ranked_ids = sorted(
        masters,
        key=lambda master_id: (
            any(
                source.startswith("gemini:")
                for source in evidence[master_id]["matched_by"]
            ),
            evidence[master_id]["rank"],
            -masters[master_id].get("master_id", 0),
        ),
        reverse=True,
    )
    ranked_matches = []
    for master_id in ranked_ids[:6]:
        candidate = masters[master_id]
        if "discogs_release_id" not in candidate:
            master = discogs.get_master(master_id)["detail"]
            reference_release_id = None
            if gemini_fallback is not None and any(
                source.startswith("gemini:")
                for source in evidence[master_id]["matched_by"]
            ):
                reference_release_id = _gemini_release_id(
                    discogs, master_id, gemini_fallback
                )
            candidate = _candidate_from_master(
                discogs,
                master,
                release_id=reference_release_id,
                reference_summary=(
                    "Discogs release matches Gemini sleeve clues; pressing not verified"
                    if reference_release_id is not None
                    else None
                ),
            )
            if candidate is None:
                continue
        candidate["match_evidence"] = {
            "matched_by": list(dict.fromkeys(evidence[master_id]["matched_by"])),
        }
        ranked_matches.append(candidate)

    logger.info(
        "Sleeve resolution: %d candidate(s), master IDs %s; pressing unverified",
        len(ranked_matches), [item["master_id"] for item in ranked_matches],
    )
    return {
        "matches": ranked_matches,
        "hint": queries[0]["query"] if queries else "",
        "explanation": {
            "labels": [],
            "webEntities": [],
            "recognizedText": observed_text[:500],
            "textTruncated": len(observed_text) > 500,
            "pages": [],
            "searches": searches,
            "geminiUsed": gemini_used,
            "geminiAttempted": gemini_attempted,
            "geminiWarning": gemini_warning,
        },
    }
