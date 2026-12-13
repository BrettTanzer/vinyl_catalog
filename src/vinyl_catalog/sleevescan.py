"""SleeveScan photo matching and Discogs reference triage."""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlsplit

from .cataloging import get_release_detail
from .discogs import DiscogsClient, NotFoundError
from .gemini import GeminiError, GeminiSleeveClient
from .vision import GoogleVisionClient


MAX_PHOTO_BYTES = 3_000_000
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


def _entity_score(item: dict[str, Any]) -> float:
    score = item.get("score")
    if type(score) not in (int, float):
        return 0.0
    return float(score)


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


def _search_master_summaries(
    discogs: DiscogsClient, query: str
) -> list[dict[str, Any]]:
    response = discogs.search_masters(query)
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
    result = vision.analyze(image)
    web = result.get("webDetection", {})
    if not isinstance(web, dict):
        web = {}
    labels = [
        str(item.get("label", "")).strip()[:160]
        for item in web.get("bestGuessLabels", [])
        if isinstance(item, dict)
    ]
    entities = [
        str(item.get("description", "")).strip()[:160]
        for item in web.get("webEntities", [])
        if isinstance(item, dict) and _entity_score(item) >= 0.25
    ]
    full_text = result.get("fullTextAnnotation", {})
    raw_ocr = full_text.get("text", "") if isinstance(full_text, dict) else ""
    ocr = raw_ocr.strip() if isinstance(raw_ocr, str) else ""
    text = " ".join(line.strip() for line in ocr.splitlines() if line.strip())[:160]
    ocr_queries = _ocr_queries(ocr)
    label_queries = list(
        dict.fromkeys(query for query in [*labels, *entities] if query)
    )[:4]
    queries = [
        {"query": query, "source": "ocr", "authoritative": True}
        for query in ocr_queries
    ] + [
        {"query": query, "source": "web", "authoritative": not bool(ocr_queries)}
        for query in label_queries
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

    masters: dict[int, dict[str, Any]] = {}
    evidence: dict[int, dict[str, Any]] = {}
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
                evidence[master_id] = {
                    "rank": 20.0,
                    "matched_by": ["discogs_image_page"],
                }
        except NotFoundError:
            continue
        if len(checked_pages) == 3:
            break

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
            if query_data["source"] == "ocr":
                score = (100.0 * similarity) if similarity else 0.0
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

    gemini_warning = None
    gemini_used = False
    strongest_rank = max(
        (item["rank"] for item in evidence.values()),
        default=0.0,
    )
    if gemini is not None and gemini.configured and strongest_rank < 80.0:
        try:
            fallback = gemini.identify(image, ocr=ocr, labels=labels)
        except GeminiError as error:
            gemini_warning = str(error)
        else:
            gemini_used = True
            gemini_queries = []
            artist = fallback.get("artist")
            album = fallback.get("album")
            if isinstance(artist, str) and isinstance(album, str):
                combined = f"{artist.strip()} {album.strip()}".strip()
                if combined:
                    gemini_queries.append(combined)
            alternate_titles = fallback.get("alternate_titles")
            if isinstance(alternate_titles, list):
                gemini_queries.extend(
                    value.strip()
                    for value in alternate_titles
                    if isinstance(value, str) and value.strip()
                )
            search_queries = fallback.get("search_queries")
            if isinstance(search_queries, list):
                gemini_queries.extend(
                    value.strip()
                    for value in search_queries
                    if isinstance(value, str) and value.strip()
                )
            gemini_queries = list(dict.fromkeys(gemini_queries))[:4]
            for query in gemini_queries:
                found = _search_master_summaries(discogs, query)
                searches.append(
                    {
                        "query": query,
                        "count": len(found),
                        "source": "gemini",
                        "authoritative": True,
                    }
                )
                for position, candidate in enumerate(found):
                    master_id = candidate["master_id"]
                    similarity = _text_match_score(candidate, query)
                    score = 140.0 + (40.0 * similarity) - (position * 0.25)
                    current = evidence.setdefault(
                        master_id,
                        {"rank": 0.0, "matched_by": []},
                    )
                    current["rank"] += score
                    current["matched_by"].append(f"gemini:{query}")
                    if master_id not in masters:
                        masters[master_id] = {
                            "master_id": master_id,
                            **candidate,
                        }

    ranked_ids = sorted(
        masters,
        key=lambda master_id: (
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
            candidate = _candidate_from_master(discogs, master)
            if candidate is None:
                continue
        candidate["match_evidence"] = {
            "matched_by": list(dict.fromkeys(evidence[master_id]["matched_by"])),
        }
        ranked_matches.append(candidate)

    return {
        "matches": ranked_matches,
        "hint": queries[0]["query"] if queries else "",
        "explanation": {
            "labels": [label for label in labels if label][:5],
            "webEntities": entities[:5],
            "recognizedText": ocr[:500],
            "textTruncated": len(ocr) > 500,
            "pages": list(checked_pages.values()),
            "searches": searches,
            "geminiUsed": gemini_used,
            "geminiWarning": gemini_warning,
        },
    }
