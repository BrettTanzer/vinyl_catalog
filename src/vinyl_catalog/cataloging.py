"""Provider-neutral Discogs cataloging workflow and canonical preview/import mapping."""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from .database import utc_timestamp
from .discogs import DiscogsClient
from .service import CatalogService, ValidationError


def _text(value: object) -> Optional[str]:
    return value.strip() if isinstance(value, str) and value.strip() else None


def map_candidate(item: dict[str, Any]) -> dict[str, Any]:
    labels = item.get("label")
    if isinstance(labels, str):
        labels = [labels]
    elif not isinstance(labels, list):
        labels = []
    catalog_numbers = item.get("catno")
    if isinstance(catalog_numbers, str):
        catalog_numbers = [catalog_numbers]
    elif not isinstance(catalog_numbers, list):
        catalog_numbers = []
    formats = item.get("format")
    if isinstance(formats, str):
        formats = [formats]
    elif not isinstance(formats, list):
        formats = []

    release_id = item.get("id")
    return {
        "provider": "discogs",
        "discogs_release_id": release_id if isinstance(release_id, int) else None,
        "title": _text(item.get("title")) or _text(item.get("title")),
        "artist_display": _text(item.get("artist")) or (
            _text(item.get("title").split(" - ", 1)[0])
            if isinstance(item.get("title"), str) and " - " in item["title"]
            else None
        ),
        "year": item.get("year") if isinstance(item.get("year"), int) else None,
        "country": _text(item.get("country")),
        "labels": [value for value in labels if isinstance(value, str)],
        "catalog_numbers": [value for value in catalog_numbers if isinstance(value, str)],
        "formats": [value for value in formats if isinstance(value, str)],
        "barcode": [
            value for value in item.get("barcode", [])
            if isinstance(value, str)
        ] if isinstance(item.get("barcode"), list) else [],
        "thumbnail": _text(item.get("thumb")),
        "resource_url": _text(item.get("resource_url")),
        "master_id": item.get("master_id") if isinstance(item.get("master_id"), int) else None,
        "distinguishing_summary": ", ".join(
            value for value in (
                _text(item.get("country")),
                str(item["year"]) if isinstance(item.get("year"), int) else None,
                " / ".join(
                    value for value in (
                        catalog_numbers[0] if catalog_numbers else None,
                        formats[0] if formats else None,
                    ) if value
                ) or None,
            ) if value
        ) or None,
    }


def search_candidates(
    client: DiscogsClient,
    method: str,
    query: dict[str, object],
) -> dict[str, Any]:
    normalized = dict(query)
    if method == "barcode":
        params = {"barcode": normalized.get("barcode")}
        entered_query = normalized.get("barcode")
    elif method == "artist_title":
        artist = _text(normalized.get("artist"))
        title = _text(normalized.get("title"))
        params = {"artist": artist, "release_title": title}
        entered_query = {"artist": artist, "title": title}
    elif method == "catalog_number":
        params = {"catno": normalized.get("catalog_number")}
        if normalized.get("label"):
            params["label"] = normalized["label"]
        entered_query = {
            "catalog_number": normalized.get("catalog_number"),
            "label": normalized.get("label"),
        }
    else:
        raise ValidationError("Unsupported Discogs search method")

    response = client.search(params)
    candidates = [map_candidate(item) for item in response["results"]]
    return {
        "provider": "discogs",
        "method": method,
        "entered_query": entered_query,
        "candidates": candidates,
        "rate_limit": response["rate_limit"],
    }


def parse_duration(value: object) -> Optional[int]:
    if not isinstance(value, str):
        return None
    parts = value.strip().split(":")
    if len(parts) not in (2, 3) or any(not part.isdigit() for part in parts):
        return None
    numbers = [int(part) for part in parts]
    if len(numbers) == 2:
        minutes, seconds = numbers
        if seconds >= 60:
            return None
        return (minutes * 60 + seconds) * 1000
    hours, minutes, seconds = numbers
    if minutes >= 60 or seconds >= 60:
        return None
    return (hours * 3600 + minutes * 60 + seconds) * 1000


def map_tracklist(detail: dict[str, Any]) -> dict[str, Any]:
    discs: dict[int, dict[str, Any]] = {}
    warnings: list[str] = []
    tracklist = detail.get("tracklist")
    if not isinstance(tracklist, list):
        warnings.append("Discogs did not provide a usable tracklist.")
        return {"discs": [], "warnings": warnings}

    for index, track in enumerate(tracklist):
        if not isinstance(track, dict):
            warnings.append(f"Tracklist item {index + 1} has an invalid structure.")
            continue
        title = _text(track.get("title"))
        position = _text(track.get("position"))
        if not title:
            warnings.append(f"Tracklist item {index + 1} has no title.")
            continue
        if not position:
            warnings.append(f'Track "{title}" has no position and cannot be safely mapped.')
            continue

        match = re.fullmatch(r"([A-Z]+)(\d*)", position.upper())
        if not match:
            warnings.append(
                f'Track "{title}" uses unsupported position "{position}".'
            )
            continue
        letters, track_number_text = match.groups()
        if len(letters) != 1:
            warnings.append(
                f'Track "{title}" uses unsupported position "{position}".'
            )
            continue
        first_side = letters[0]
        if first_side not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            warnings.append(
                f'Track "{title}" uses unsupported position "{position}".'
            )
            continue
        side_index = ord(first_side) - ord("A")
        disc_number = (side_index // 2) + 1
        side_label = first_side
        if letters != first_side:
            warnings.append(
                f'Track "{title}" position "{position}" was mapped to side {side_label}.'
            )
        disc = discs.setdefault(disc_number, {"disc_number": disc_number, "sides": {}})
        sides = disc["sides"]
        side = sides.setdefault(
            side_label,
            {"side_label": side_label, "position": len(sides) + 1, "tracks": []},
        )
        track_position = int(track_number_text) if track_number_text.isdigit() else len(side["tracks"]) + 1
        side["tracks"].append({
            "title": title,
            "position": track_position,
            "catalog_duration_ms": parse_duration(track.get("duration")),
            "provider_position": position,
            "extraartists": track.get("extraartists") if isinstance(track.get("extraartists"), list) else [],
        })

    result = []
    for disc_number in sorted(discs):
        disc = discs[disc_number]
        sides = []
        for side_label in sorted(disc["sides"]):
            side = disc["sides"][side_label]
            side["tracks"].sort(key=lambda item: item["position"])
            sides.append(side)
        result.append({"disc_number": disc_number, "sides": sides})
    return {"discs": result, "warnings": warnings}


def map_release_detail(detail: dict[str, Any]) -> dict[str, Any]:
    artists = [
        {
            "name": _text(item.get("name")),
            "discogs_artist_id": item.get("id") if isinstance(item.get("id"), int) else None,
        }
        for item in detail.get("artists", [])
        if isinstance(item, dict)
    ]
    artists = [item for item in artists if item["name"]]
    labels = detail.get("labels") if isinstance(detail.get("labels"), list) else []
    identifiers = detail.get("identifiers") if isinstance(detail.get("identifiers"), list) else []
    formats = detail.get("formats") if isinstance(detail.get("formats"), list) else []
    images = detail.get("images") if isinstance(detail.get("images"), list) else []
    mapped_tracklist = map_tracklist(detail)

    return {
        "provider": "discogs",
        "discogs_release_id": detail.get("id") if isinstance(detail.get("id"), int) else None,
        "discogs_master_id": detail.get("master_id") if isinstance(detail.get("master_id"), int) else None,
        "title": _text(detail.get("title")),
        "artists": artists,
        "year": detail.get("year") if isinstance(detail.get("year"), int) else None,
        "country": _text(detail.get("country")),
        "labels": [
            {
                "name": _text(item.get("name")),
                "catalog_number": _text(item.get("catno")),
            }
            for item in labels
            if isinstance(item, dict)
        ],
        "catalog_numbers": [
            _text(item.get("catno")) for item in labels
            if isinstance(item, dict) and _text(item.get("catno"))
        ],
        "formats": formats,
        "format_descriptions": [
            value for item in formats if isinstance(item, dict)
            for value in item.get("descriptions", [])
            if isinstance(value, str)
        ],
        "identifiers": [
            item for item in identifiers if isinstance(item, dict)
        ],
        "images": [
            {
                "type": _text(item.get("type")),
                "uri": _text(item.get("uri")),
                "resource_url": _text(item.get("resource_url")),
                "thumb": _text(item.get("thumb")),
            }
            for item in images
            if isinstance(item, dict)
        ],
        "notes": _text(detail.get("notes")),
        "tracklist": mapped_tracklist,
    }


def get_release_detail(client: DiscogsClient, release_id: int) -> dict[str, Any]:
    response = client.get_release(release_id)
    return {
        "detail": map_release_detail(response["detail"]),
        "rate_limit": response["rate_limit"],
    }


def generate_pressing_questions(detail: dict[str, Any]) -> list[str]:
    questions: list[str] = []
    if detail.get("country"):
        questions.append("Which country is printed on the sleeve or label?")
    if detail.get("year"):
        questions.append("Which release year appears on the sleeve or label?")
    if detail.get("catalog_numbers"):
        questions.append("Which catalog number appears on the sleeve or label?")
    identifiers = detail.get("identifiers", [])
    barcode_values = [
        item.get("value") for item in identifiers
        if isinstance(item, dict)
        and item.get("type") in ("Barcode", "EAN", "UPC")
        and isinstance(item.get("value"), str)
    ]
    if barcode_values:
        questions.append(f'Does the barcode match {", ".join(barcode_values)}?')
    matrix_values = [
        item.get("value") for item in identifiers
        if isinstance(item, dict)
        and item.get("type") == "Matrix / Runout"
        and isinstance(item.get("value"), str)
    ]
    if matrix_values:
        questions.append("What matrix/runout text appears on the record?")
    for format_item in detail.get("formats", []):
        if isinstance(format_item, dict):
            qty = format_item.get("qty")
            if isinstance(qty, str) and qty.isdigit():
                questions.append(
                    "Is this a single LP or double LP?"
                    if int(qty) == 1
                    else f"Does the record contain {qty} vinyl discs?"
                )
            descriptions = format_item.get("descriptions")
            if isinstance(descriptions, list) and descriptions:
                questions.append(
                    "Does the label description match "
                    + ", ".join(str(value) for value in descriptions)
                    + "?"
                )
    if detail.get("notes"):
        questions.append("Does the Discogs pressing note match your physical copy?")
    return list(dict.fromkeys(questions))


def compare_releases(details: Iterable[dict[str, Any]]) -> dict[str, Any]:
    items = list(details)
    fields = (
        "year", "country", "catalog_numbers", "format_descriptions",
        "discogs_master_id",
    )
    comparison: dict[str, list[dict[str, Any]]] = {}
    for field in fields:
        comparison[field] = [
            {
                "discogs_release_id": item.get("discogs_release_id"),
                "value": item.get(field),
            }
            for item in items
        ]
    comparison["vinyl_quantity"] = [
        {
            "discogs_release_id": item.get("discogs_release_id"),
            "value": [
                format_item.get("qty")
                for format_item in item.get("formats", [])
                if isinstance(format_item, dict)
            ],
        }
        for item in items
    ]
    comparison["matrix_runout"] = [
        {
            "discogs_release_id": item.get("discogs_release_id"),
            "value": [
                identifier.get("value")
                for identifier in item.get("identifiers", [])
                if isinstance(identifier, dict)
                and identifier.get("type") == "Matrix / Runout"
            ],
        }
        for item in items
    ]
    comparison["tracklist"] = [
        {
            "discogs_release_id": item.get("discogs_release_id"),
            "value": item["tracklist"]["discs"],
        }
        for item in items
    ]
    return {"winner": None, "fields": comparison}


def _identifier_preview(detail: dict[str, Any]) -> list[dict[str, Any]]:
    identifiers: list[dict[str, Any]] = []
    release_id = detail.get("discogs_release_id")
    if release_id is not None:
        identifiers.append({
            "scope": "release",
            "identifier_type": "discogs_release",
            "value": str(release_id),
        })
    master_id = detail.get("discogs_master_id")
    if master_id is not None:
        identifiers.append({
            "scope": "album",
            "identifier_type": "discogs_master",
            "value": str(master_id),
        })
    for artist in detail.get("artists", []):
        artist_id = artist.get("discogs_artist_id")
        if artist_id is not None:
            identifiers.append({
                "scope": "artist",
                "identifier_type": "discogs_artist",
                "value": str(artist_id),
            })
    for item in detail.get("identifiers", []):
        if not isinstance(item, dict):
            continue
        kind = _text(item.get("type"))
        value = _text(item.get("value"))
        if not kind or not value:
            continue
        lower = kind.lower()
        if "barcode" in lower or lower in ("ean", "upc"):
            identifiers.append({
                "scope": "release",
                "identifier_type": "barcode",
                "value": value,
            })
        elif "matrix" in lower or "runout" in lower:
            identifiers.append({
                "scope": "side",
                "identifier_type": "matrix_runout",
                "value": value,
                "mapping_limitation": "Matrix/runout text is reported as unmapped unless an exact side association is supplied.",
            })
    for catalog_number in detail.get("catalog_numbers", []):
        if catalog_number:
            identifiers.append({
                "scope": "release",
                "identifier_type": "catalog_number",
                "value": catalog_number,
            })
    return identifiers


def build_import_preview(detail: dict[str, Any]) -> dict[str, Any]:
    identifiers = _identifier_preview(detail)
    warnings = list(detail["tracklist"]["warnings"])
    unknown_copy_fields = [
        "location",
        "media_grade",
        "sleeve_grade",
        "media_condition_notes",
        "sleeve_condition_notes",
        "sealed",
        "playable_status",
        "loan_fields",
        "personal_photographs",
    ]
    image_previews = []
    primary_selected = False
    for index, image in enumerate(detail.get("images", [])):
        url = image.get("uri") or image.get("resource_url")
        if not url:
            continue
        is_primary = False
        if not primary_selected:
            is_primary = True
            primary_selected = True
        image_previews.append({
            "external_url": url,
            "is_primary": is_primary,
            "provider_type": image.get("type"),
        })

    return {
        "source": {
            "provider": "discogs",
            "discogs_release_id": detail.get("discogs_release_id"),
            "discogs_master_id": detail.get("discogs_master_id"),
            "raw_payload_retained": False,
        },
        "canonical_preview": {
            "artists": [
                {
                    "canonical_name": artist["name"],
                    "artist_type": "artist",
                    "discogs_artist_id": artist.get("discogs_artist_id"),
                }
                for artist in detail.get("artists", [])
            ],
            "album": {
                "title": detail.get("title"),
                "identity_rule": "Reuse an existing Album only when an exact title match is unique.",
            },
            "release": {
                "release_description": ", ".join(
                    value for value in (
                        detail.get("country"),
                        str(detail["year"]) if detail.get("year") is not None else None,
                        ", ".join(detail.get("catalog_numbers", [])) or None,
                        ", ".join(detail.get("format_descriptions", [])) or None,
                    ) if value
                ) or None,
            },
            "discs": detail["tracklist"]["discs"],
            "identifiers": identifiers,
            "images": image_previews,
        },
        "unknown_copy_fields": unknown_copy_fields,
        "warnings": warnings,
        "mapping_limitations": [
            "Discogs catalog timing is imported as catalog duration; verified duration remains unknown.",
            "Track transition type is not inferred.",
            "Discogs data does not determine Copy grade, location, sealed state, playability, loan data, or personal photographs.",
            "Matrix/runout text is retained only as an identifier when an unambiguous side mapping is available.",
        ],
        "vinyl_id_allocated": False,
        "database_rows_created": 0,
    }


def _find_existing_discogs_release(service: CatalogService, release_id: int) -> Optional[str]:
    matches = service.find_identifiers(
        "discogs_release",
        str(release_id),
    )
    for identifier in matches:
        if identifier["entity_type"] == "release":
            return identifier["entity_id"]
    return None


def import_release(
    service: CatalogService,
    detail: dict[str, Any],
    *,
    confirmation: bool,
    copy_fields: dict[str, Any],
) -> dict[str, Any]:
    if confirmation is not True:
        raise ValidationError(
            "Explicit confirmation is required to import this Discogs release"
        )
    if detail["tracklist"]["warnings"]:
        for warning in detail["tracklist"]["warnings"]:
            if "unsupported position" in warning.lower():
                raise ValidationError(
                    "An unsupported track position requires handling before import"
                )
    discogs_release_id = detail.get("discogs_release_id")
    if not isinstance(discogs_release_id, int):
        raise ValidationError("A selected Discogs release ID is required")

    connection = service.connection
    owns_transaction = not connection.in_transaction
    if owns_transaction:
        connection.execute("BEGIN IMMEDIATE")
    try:
        existing_release_id = _find_existing_discogs_release(
            service, discogs_release_id
        )
        if existing_release_id is not None:
            release_id = existing_release_id
            release = service.get_release(release_id)
            album = service.get_album(release["album_id"])
        else:
            artists = []
            for artist_data in detail.get("artists", []):
                name = artist_data.get("name")
                if not name:
                    continue
                matches = service.find_artists_by_name(name)
                exact = [
                    artist for artist in matches
                    if artist["canonical_name"].strip().casefold() == name.strip().casefold()
                ]
                artist = exact[0] if len(exact) == 1 else None
                if artist is None:
                    artist = service.create_artist(name, "artist")
                    provider_artist_id = artist_data.get("discogs_artist_id")
                    if provider_artist_id is not None:
                        service.add_identifier(
                            "artist",
                            artist["artist_id"],
                            "discogs_artist",
                            str(provider_artist_id),
                            "Discogs",
                        )
                artists.append(artist)

            title = detail.get("title")
            if not title:
                raise ValidationError("Discogs release title is missing")
            title_matches = [
                album for album in service.search_albums_by_title(title)
                if album["title"].strip().casefold() == title.strip().casefold()
            ]
            album = (
                title_matches[0]
                if len(title_matches) == 1
                else service.create_album(title)
            )

            for position, artist in enumerate(artists, start=1):
                credited = detail["artists"][position - 1].get("name")
                service.assign_artist_to_album(
                    album["album_id"],
                    artist["artist_id"],
                    role="primary",
                    credited_name=credited,
                )

            master_id = detail.get("discogs_master_id")
            if master_id is not None:
                existing_master = service.find_identifiers(
                    "discogs_master", str(master_id)
                )
                if not any(
                    item["entity_type"] == "album"
                    and item["entity_id"] == album["album_id"]
                    for item in existing_master
                ):
                    service.add_identifier(
                        "album",
                        album["album_id"],
                        "discogs_master",
                        str(master_id),
                        "Discogs",
                    )

            preview = build_import_preview(detail)
            release_description = preview["canonical_preview"]["release"]["release_description"]
            release = service.create_release(
                album["album_id"],
                release_description,
            )
            release_id = release["release_id"]
            service.add_identifier(
                "release",
                release_id,
                "discogs_release",
                str(discogs_release_id),
                "Discogs",
            )

            for catalog_number in detail.get("catalog_numbers", []):
                if catalog_number:
                    service.add_identifier(
                        "release",
                        release_id,
                        "catalog_number",
                        catalog_number,
                        "Discogs",
                    )
            for item in detail.get("identifiers", []):
                if not isinstance(item, dict):
                    continue
                kind = _text(item.get("type"))
                value = _text(item.get("value"))
                if kind and value and (
                    "barcode" in kind.lower()
                    or kind.lower() in ("ean", "upc")
                ):
                    service.add_identifier(
                        "release",
                        release_id,
                        "barcode",
                        value,
                        "Discogs",
                    )

            side_ids: dict[tuple[int, str], str] = {}
            for disc_data in detail["tracklist"]["discs"]:
                disc = service.create_disc(
                    release_id,
                    disc_number=disc_data["disc_number"],
                )
                for side_data in disc_data["sides"]:
                    side = service.create_side(
                        disc["disc_id"],
                        side_data["side_label"],
                        position=side_data["position"],
                    )
                    side_ids[(disc_data["disc_number"], side_data["side_label"])] = side["side_id"]
                    for track_data in side_data["tracks"]:
                        track = service.create_track(
                            side["side_id"],
                            track_data["title"],
                            position=track_data["position"],
                            catalog_duration_ms=track_data["catalog_duration_ms"],
                            verified_duration_ms=None,
                        )
                        for extra in track_data.get("extraartists", []):
                            if not isinstance(extra, dict):
                                continue
                            name = _text(extra.get("name"))
                            if not name:
                                continue
                            matches = service.find_artists_by_name(name)
                            track_artist = next(
                                (
                                    artist for artist in matches
                                    if artist["canonical_name"].strip().casefold() == name.strip().casefold()
                                ),
                                None,
                            )
                            if track_artist is None:
                                track_artist = service.create_artist(name, "artist")
                            service.assign_artist_to_track(
                                track["track_id"],
                                track_artist["artist_id"],
                                role=_text(extra.get("role")),
                                credited_name=name,
                            )

            primary_selected = False
            existing_primary = any(
                image["is_primary"]
                for image in service.list_images("album", album["album_id"])
            )
            for image in detail.get("images", []):
                url = image.get("uri") or image.get("resource_url")
                if not url:
                    continue
                is_primary = not existing_primary and not primary_selected
                service.create_image(
                    album_id=album["album_id"],
                    external_url=url,
                    is_primary=is_primary,
                )
                primary_selected = True

        copy = service.create_copy(
            release_id,
            **copy_fields,
        )
        if owns_transaction:
            connection.commit()
        return service.get_catalog_record(copy["vinyl_id"])
    except Exception:
        if owns_transaction and connection.in_transaction:
            connection.rollback()
        raise
