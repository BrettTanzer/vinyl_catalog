"""Local FastAPI boundary for the Vinyl Catalog service."""

from contextlib import asynccontextmanager
import hmac
import json
import logging
import os
import re
import hashlib
from pathlib import Path
from typing import Annotated, Iterator, Literal, Optional, Union
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from .database import database_connection, open_database
from .discogs import (
    DiscogsClient,
    DiscogsError,
    AuthenticationError,
    MissingConfigurationError,
    RateLimitError,
    TimeoutError,
    NetworkError,
    NotFoundError,
    MalformedResponseError,
    ProviderUnavailableError,
)
from .musicbrainz import (
    MusicBrainzClient,
    MusicBrainzError,
    MusicBrainzMalformedResponseError,
    MusicBrainzNetworkError,
    MusicBrainzNotFoundError,
    MusicBrainzRateLimitError,
    MusicBrainzTimeoutError,
    MusicBrainzUnavailableError,
    find_matching_release,
)
from .gemini import (
    GeminiAuthenticationError,
    GeminiError,
    GeminiMalformedResponseError,
    GeminiMissingConfigurationError,
    GeminiRateLimitError,
    GeminiSleeveClient,
    GeminiUnavailableError,
)
from .home_assistant import (
    HomeAssistantDiscoveryError,
    discover_media_players,
    set_homeview_group,
)
from .cataloging import (
    build_import_preview,
    compare_releases,
    get_release_detail,
    import_release,
    search_candidates,
)
from .pressing import (
    NOT_SURE,
    apply_answer,
    next_question,
    normalize as normalize_pressing,
    outcome as pressing_outcome,
)
from .service import (
    CatalogError,
    CatalogService,
    ConflictError,
    ProtectedDeletionError,
    RecordNotFoundError,
    ValidationError,
)
from .sleevescan import MAX_PHOTO_BYTES, photo_matches, search_masters
from .vision import (
    GoogleVisionClient,
    VisionAuthenticationError,
    VisionError,
    VisionMalformedResponseError,
    VisionMissingConfigurationError,
    VisionRateLimitError,
    VisionUnavailableError,
)


NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
}


class RevalidatedStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers.update(NO_CACHE_HEADERS)
        return response


logger = logging.getLogger(__name__)

_MAX_PRESSING_DETAIL_LOOKUPS = 20

Grade = Literal["M", "NM", "VG+", "VG", "G+", "G", "F", "P"]
PressingStatus = Literal["unresolved", "probable", "exact"]
PlayableStatus = Literal["playable", "sealed", "do_not_play", "damaged", "unknown"]
TransitionType = Literal[
    "standard_gap", "short_gap", "continuous", "fade", "spoken", "applause", "unknown"
]
IdentifierEntityType = Literal["artist", "album", "release", "side", "track"]
DiscoverySource = Literal["manual", "home_assistant", "music_assistant"]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResponseModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ValidationIssue(ResponseModel):
    location: str
    message: str
    type: str


class ErrorDetail(ResponseModel):
    code: str
    message: str
    details: list[ValidationIssue] = Field(default_factory=list)


class ErrorResponse(ResponseModel):
    error: ErrorDetail


class HealthResponse(ResponseModel):
    status: Literal["ok"]
    database: Literal["available"]
    schema_version: int


class LocationResponse(ResponseModel):
    location_id: str
    name: str
    location_type: str
    description: Optional[str] = None
    created_at: str


class PlaybackDeviceCreate(RequestModel):
    name: str
    room_name: Optional[str] = None
    home_assistant_entity_id: Optional[str] = None
    music_assistant_player_id: Optional[str] = None
    discovery_source: DiscoverySource = "manual"
    discovered: StrictBool = True
    home_assistant_paired: StrictBool = False
    music_assistant_paired: StrictBool = False
    enabled: StrictBool = True
    device_type: Optional[str] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    notes: Optional[str] = None


class PlaybackDeviceUpdate(RequestModel):
    name: Optional[str] = None
    room_name: Optional[str] = None
    home_assistant_entity_id: Optional[str] = None
    music_assistant_player_id: Optional[str] = None
    discovery_source: Optional[DiscoverySource] = None
    discovered: Optional[StrictBool] = None
    home_assistant_paired: Optional[StrictBool] = None
    music_assistant_paired: Optional[StrictBool] = None
    enabled: Optional[StrictBool] = None
    device_type: Optional[str] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    notes: Optional[str] = None


class PlaybackDeviceResponse(ResponseModel):
    device_id: str
    name: str
    room_name: Optional[str] = None
    home_assistant_entity_id: Optional[str] = None
    music_assistant_player_id: Optional[str] = None
    discovery_source: DiscoverySource
    discovered: bool
    home_assistant_paired: bool
    music_assistant_paired: bool
    enabled: bool
    usable: bool
    status: Literal[
        "missing", "discovered", "needs_music_assistant", "disabled", "ready"
    ]
    device_type: Optional[str] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    in_homeview_group: bool = False
    notes: Optional[str] = None
    created_at: str
    updated_at: str


class PlaybackQueueUpdate(RequestModel):
    entity_id: str
    queue_state: dict[str, object]


class PlaybackQueuesResponse(ResponseModel):
    queues: dict[str, dict[str, object]]


class PlaybackGroupUpdate(RequestModel):
    entity_id: str
    joined: StrictBool


class ArtistAliasCreate(RequestModel):
    alias_name: str


class ArtistAliasResponse(ResponseModel):
    artist_alias_id: str
    artist_id: str
    alias_name: str


class ArtistCreate(RequestModel):
    canonical_name: str
    artist_type: str
    sort_name: Optional[str] = None
    notes: Optional[str] = None


class ArtistUpdate(RequestModel):
    canonical_name: Optional[str] = None
    artist_type: Optional[str] = None
    sort_name: Optional[str] = None
    notes: Optional[str] = None


class IdentifierResponse(ResponseModel):
    identifier_id: str
    entity_type: str
    entity_id: str
    identifier_type: str
    value: str
    source: str
    notes: Optional[str] = None
    created_at: str


class ImageResponse(ResponseModel):
    image_id: str
    album_id: Optional[str] = None
    copy_id: Optional[str] = None
    local_file_ref: Optional[str] = None
    external_url: Optional[str] = None
    is_primary: bool


class ArtistResponse(ResponseModel):
    artist_id: str
    canonical_name: str
    sort_name: Optional[str] = None
    artist_type: str
    notes: Optional[str] = None
    created_at: str
    updated_at: str
    aliases: list[ArtistAliasResponse] = Field(default_factory=list)
    identifiers: list[IdentifierResponse] = Field(default_factory=list)


class ArtistCreditInput(RequestModel):
    artist_id: str
    role: Optional[str] = None
    credited_name: Optional[str] = None


class ArtistCreditsUpdate(RequestModel):
    artists: list[ArtistCreditInput] = Field(
        description="Ordered credits; list order becomes the catalog position."
    )


class ArtistCreditResponse(ResponseModel):
    artist_id: str
    role: Optional[str] = None
    credited_name: Optional[str] = None
    position: int
    artist: ArtistResponse


class AlbumCreate(RequestModel):
    title: str


class AlbumUpdate(RequestModel):
    title: Optional[str] = None


class AlbumResponse(ResponseModel):
    album_id: str
    title: str
    artists: list[ArtistCreditResponse] = Field(default_factory=list)
    identifiers: list[IdentifierResponse] = Field(default_factory=list)
    images: list[ImageResponse] = Field(default_factory=list)


class ReleaseCreate(RequestModel):
    release_description: Optional[str] = None


class ReleaseUpdate(RequestModel):
    release_description: Optional[str] = None


class ReleaseResponse(ResponseModel):
    release_id: str
    album_id: str
    release_description: Optional[str] = None
    identifiers: list[IdentifierResponse] = Field(default_factory=list)


class CopyCreate(RequestModel):
    needs_review: StrictBool = False
    pressing_status: PressingStatus = "unresolved"
    discogs_release_id: Optional[int] = Field(default=None, gt=0)
    media_grade: Optional[Grade] = None
    sleeve_grade: Optional[Grade] = None
    media_condition_notes: Optional[str] = None
    sleeve_condition_notes: Optional[str] = None
    sealed: StrictBool = False
    playable_status: PlayableStatus = "unknown"
    location_id: Optional[str] = None
    loaned_to: Optional[str] = None
    loaned_at: Optional[str] = Field(
        default=None,
        description="Optional UTC ISO-8601 timestamp ending in Z.",
    )
    loan_notes: Optional[str] = None


class CopyUpdate(RequestModel):
    needs_review: Optional[StrictBool] = None
    pressing_status: Optional[PressingStatus] = None
    discogs_release_id: Optional[int] = Field(default=None, gt=0)
    media_grade: Optional[Grade] = None
    sleeve_grade: Optional[Grade] = None
    media_condition_notes: Optional[str] = None
    sleeve_condition_notes: Optional[str] = None
    sealed: Optional[StrictBool] = None
    playable_status: Optional[PlayableStatus] = None
    location_id: Optional[str] = None
    loaned_to: Optional[str] = None
    loaned_at: Optional[str] = Field(
        default=None,
        description="Optional UTC ISO-8601 timestamp ending in Z.",
    )
    loan_notes: Optional[str] = None


class CopyResponse(ResponseModel):
    copy_id: str
    vinyl_id: str
    release_id: str
    needs_review: bool
    pressing_status: PressingStatus
    discogs_release_id: Optional[int] = None
    media_grade: Optional[str] = None
    sleeve_grade: Optional[str] = None
    media_condition_notes: Optional[str] = None
    sleeve_condition_notes: Optional[str] = None
    sealed: bool
    playable_status: str
    location_id: Optional[str] = None
    loaned_to: Optional[str] = None
    loaned_at: Optional[str] = None
    loan_notes: Optional[str] = None
    images: list[ImageResponse] = Field(default_factory=list)


class CopyDetailResponse(CopyResponse):
    location: Optional[LocationResponse] = None


class DiscCreate(RequestModel):
    disc_number: Optional[int] = Field(default=None, gt=0)


class DiscUpdate(RequestModel):
    disc_number: Optional[int] = Field(default=None, gt=0)


class DiscResponse(ResponseModel):
    disc_id: str
    release_id: str
    disc_number: int


class SideCreate(RequestModel):
    side_label: str
    position: Optional[int] = Field(default=None, gt=0)


class SideUpdate(RequestModel):
    side_label: Optional[str] = None
    position: Optional[int] = Field(default=None, gt=0)


class SideResponse(ResponseModel):
    side_id: str
    disc_id: str
    side_label: str
    position: int
    identifiers: list[IdentifierResponse] = Field(default_factory=list)


CatalogDurationSource = Literal["discogs", "musicbrainz", "gemini_reviewed"]


class GeminiDurationInput(RequestModel):
    track_id: str = Field(min_length=1)
    duration_ms: int = Field(gt=0, le=3_600_000)


class GeminiDurationsApply(RequestModel):
    tracks: list[GeminiDurationInput] = Field(min_length=1)


class TrackCreate(RequestModel):
    title: str
    position: Optional[int] = Field(default=None, gt=0)
    printed_duration_ms: Optional[int] = Field(
        default=None, ge=0, description="Printed duration in milliseconds."
    )
    catalog_duration_ms: Optional[int] = Field(
        default=None, ge=0, description="Catalog duration in milliseconds."
    )
    catalog_duration_source: Optional[CatalogDurationSource] = Field(
        default=None,
        description="Provider for the catalog duration, when known.",
    )
    verified_duration_ms: Optional[int] = Field(
        default=None, ge=0, description="Independently verified duration in milliseconds."
    )
    transition_type: Optional[TransitionType] = None
    transition_notes: Optional[str] = None


class TrackUpdate(RequestModel):
    title: Optional[str] = None
    position: Optional[int] = Field(default=None, gt=0)
    printed_duration_ms: Optional[int] = Field(
        default=None, ge=0, description="Printed duration in milliseconds."
    )
    catalog_duration_ms: Optional[int] = Field(
        default=None, ge=0, description="Catalog duration in milliseconds."
    )
    catalog_duration_source: Optional[CatalogDurationSource] = Field(
        default=None,
        description="Provider for the catalog duration, when known.",
    )
    verified_duration_ms: Optional[int] = Field(
        default=None, ge=0, description="Independently verified duration in milliseconds."
    )
    transition_type: Optional[TransitionType] = None
    transition_notes: Optional[str] = None


class TrackResponse(ResponseModel):
    track_id: str
    side_id: str
    position: int
    title: str
    printed_duration_ms: Optional[int] = Field(
        description="Printed duration in milliseconds."
    )
    catalog_duration_ms: Optional[int] = Field(
        description="Catalog duration in milliseconds."
    )
    catalog_duration_source: Optional[CatalogDurationSource] = Field(
        description="Provider for the catalog duration, when known."
    )
    verified_duration_ms: Optional[int] = Field(
        description="Independently verified duration in milliseconds."
    )
    transition_type: Optional[str] = None
    transition_notes: Optional[str] = None
    artists: list[ArtistCreditResponse] = Field(default_factory=list)
    identifiers: list[IdentifierResponse] = Field(default_factory=list)


class SideRecordResponse(SideResponse):
    tracks: list[TrackResponse] = Field(default_factory=list)


class DiscRecordResponse(DiscResponse):
    sides: list[SideRecordResponse] = Field(default_factory=list)


class CatalogRecordResponse(ResponseModel):
    copy_record: CopyResponse = Field(alias="copy")
    location: Optional[LocationResponse] = None
    release: ReleaseResponse
    album: AlbumResponse
    discs: list[DiscRecordResponse] = Field(default_factory=list)


class PlaybackSelectionRequest(RequestModel):
    vinyl_id: str = Field(min_length=1)


class PlaybackSelectionResponse(ResponseModel):
    record: Optional[CatalogRecordResponse]


class RecognitionMatchRequest(RequestModel):
    artist: str = Field(min_length=1)
    title: str = Field(min_length=1)
    isrc: Optional[str] = Field(default=None, min_length=1)


class RecognitionMatchResponse(ResponseModel):
    status: Literal["exact", "probable", "ambiguous", "unresolved"]
    record: Optional[CatalogRecordResponse]
    matching_vinyl_ids: list[str] = Field(default_factory=list)


class CollectionItemResponse(ResponseModel):
    copy_id: str
    vinyl_id: str
    needs_review: bool
    pressing_status: PressingStatus
    discogs_release_id: Optional[int] = None
    media_grade: Optional[str] = None
    sleeve_grade: Optional[str] = None
    location_id: Optional[str] = None
    location_name: Optional[str] = None
    release_id: str
    release_description: Optional[str] = None
    release_year: Optional[int] = None
    album_id: str
    album_title: str
    artist_names: str
    cover_art_url: Optional[str] = None


class IdentifierCreate(RequestModel):
    entity_type: IdentifierEntityType
    entity_id: str
    identifier_type: str
    value: str
    source: str
    notes: Optional[str] = None


class IdentifierUpdate(RequestModel):
    entity_type: Optional[IdentifierEntityType] = None
    entity_id: Optional[str] = None
    identifier_type: Optional[str] = None
    value: Optional[str] = None
    source: Optional[str] = None
    notes: Optional[str] = None


class ImageCreate(RequestModel):
    local_file_ref: Optional[str] = None
    external_url: Optional[str] = None
    is_primary: StrictBool = False


class ImageUpdate(RequestModel):
    album_id: Optional[str] = None
    copy_id: Optional[str] = None
    local_file_ref: Optional[str] = None
    external_url: Optional[str] = None
    is_primary: Optional[StrictBool] = None


class SearchResult(ResponseModel):
    kind: Literal["copy", "album", "artist", "identifier"]
    id: str
    label: str
    vinyl_id: Optional[str] = None
    album_title: Optional[str] = None
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    identifier_type: Optional[str] = None
    value: Optional[str] = None


class SearchResponse(ResponseModel):
    query: str
    results: list[SearchResult]


class DiscogsBarcodeSearch(RequestModel):
    barcode: str = Field(min_length=1)


class DiscogsArtistTitleSearch(RequestModel):
    artist: str = Field(min_length=1)
    title: str = Field(min_length=1)


class DiscogsCatalogNumberSearch(RequestModel):
    catalog_number: str = Field(min_length=1)
    label: Optional[str] = None


class DiscogsCompareRequest(RequestModel):
    release_ids: list[int] = Field(min_length=1, max_length=10)


class DiscogsImportCopy(RequestModel):
    needs_review: StrictBool = False
    location_id: Optional[str] = None
    media_grade: Optional[Grade] = None
    sleeve_grade: Optional[Grade] = None
    media_condition_notes: Optional[str] = None
    sleeve_condition_notes: Optional[str] = None
    sealed: StrictBool = False
    playable_status: PlayableStatus = "unknown"
    loaned_to: Optional[str] = None
    loaned_at: Optional[str] = None
    loan_notes: Optional[str] = None


class DiscogsImportRequest(RequestModel):
    release_id: int = Field(gt=0)
    confirmed: StrictBool
    copy_fields: DiscogsImportCopy = Field(alias="copy")


class DiscogsPreviewRequest(RequestModel):
    release_id: int = Field(gt=0)


class DiscogsAlbumSelectionRequest(RequestModel):
    release_id: int = Field(gt=0)
    master_id: Optional[int] = Field(default=None, gt=0)


class SleeveScanSearch(RequestModel):
    query: str = Field(min_length=1, max_length=160)


PressingAttribute = Literal[
    "disc_count",
    "color",
    "format_descriptions",
    "catalog_number",
    "label",
    "country",
    "year",
    "barcode",
    "track_count",
    "matrix_runout",
]


class PressingAnswerRequest(RequestModel):
    attribute: PressingAttribute
    value: str = Field(max_length=200)


class PressingSelectionRequest(RequestModel):
    discogs_release_id: int = Field(gt=0)
    pressing_status: Literal["probable", "exact"]


def get_catalog_service(request: Request) -> Iterator[CatalogService]:
    with database_connection(
        request.app.state.database_path, check_same_thread=False
    ) as connection:
        yield CatalogService(connection)


def _error_response(
    status_code: int,
    code: str,
    message: str,
    details: Optional[list[dict[str, str]]] = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details or [],
            }
        },
    )


def _album_detail(service: CatalogService, album_id: str) -> dict:
    album = service.get_album(album_id)
    album["artists"] = service.list_album_artists(album_id)
    for credit in album["artists"]:
        artist = credit["artist"]
        artist["identifiers"] = service.list_identifiers("artist", artist["artist_id"])
    album["identifiers"] = service.list_identifiers("album", album_id)
    album["images"] = service.list_images("album", album_id)
    return album


def _artist_detail(service: CatalogService, artist_id: str) -> dict:
    artist = service.get_artist(artist_id)
    artist["aliases"] = service.list_artist_aliases(artist_id)
    artist["identifiers"] = service.list_identifiers("artist", artist_id)
    return artist


def _release_detail(service: CatalogService, release_id: str) -> dict:
    release = service.get_release(release_id)
    release["identifiers"] = service.list_identifiers("release", release_id)
    return release


def _track_detail(service: CatalogService, track_id: str) -> dict:
    track = service.get_track(track_id)
    track["artists"] = service.list_track_artists(track_id)
    for credit in track["artists"]:
        artist = credit["artist"]
        artist["identifiers"] = service.list_identifiers("artist", artist["artist_id"])
    track["identifiers"] = service.list_identifiers("track", track_id)
    return track


def _copy_detail(service: CatalogService, copy_id: str) -> dict:
    copy = service.get_copy(copy_id)
    copy["images"] = service.list_images("copy", copy_id)
    copy["location"] = (
        service.get_location(copy["location_id"])
        if copy["location_id"] is not None
        else None
    )
    return copy


def _copy_discogs_master_id(service: CatalogService, copy_id: str) -> int:
    copy = service.get_copy(copy_id)
    release = service.get_release(copy["release_id"])
    identifiers = service.list_identifiers("album", release["album_id"])
    for identifier in identifiers:
        if identifier["identifier_type"] != "discogs_master":
            continue
        try:
            master_id = int(identifier["value"])
        except (TypeError, ValueError):
            continue
        if master_id > 0:
            return master_id
    raise ValidationError(
        "This Copy's album has no Discogs master to compare pressings against"
    )


def _pressing_candidate(version: dict) -> Optional[dict]:
    release_id = version.get("id")
    if isinstance(release_id, bool) or not isinstance(release_id, int) or release_id < 1:
        return None
    if version.get("status") and str(version["status"]).casefold() != "accepted":
        return None
    attributes = normalize_pressing(version)
    format_value = version.get("format")
    if isinstance(format_value, list):
        format_value = ", ".join(str(item) for item in format_value if item)
    return {
        "discogs_release_id": release_id,
        "title": version.get("title") or "Untitled release",
        "country": attributes["country"],
        "year": attributes["year"],
        "label": attributes["label"],
        "catalog_number": attributes["catalog_number"],
        "format": format_value if isinstance(format_value, str) else None,
        "attributes": attributes,
        "_evidence": {"matched": [], "missing": [], "skipped": []},
        "_details_loaded": False,
    }


def _enrich_pressing_candidates(candidates: list[dict], discogs: DiscogsClient):
    if len(candidates) > _MAX_PRESSING_DETAIL_LOOKUPS:
        return candidates

    for candidate in candidates:
        attributes = candidate["attributes"]
        if candidate.get("_details_loaded") or attributes.get("disc_count") is not None:
            continue
        release_id = candidate["discogs_release_id"]
        response = discogs.get_release(release_id)
        detail = response.get("detail")
        if not isinstance(detail, dict) or detail.get("id") != release_id:
            raise MalformedResponseError(
                "Discogs release details did not match the candidate release"
            )
        for attribute, value in normalize_pressing(detail).items():
            if value is not None:
                attributes[attribute] = value
        candidate["_details_loaded"] = True
    return candidates


def _pressing_candidate_payload(candidate: dict) -> dict:
    return {
        "discogs_release_id": candidate["discogs_release_id"],
        "title": candidate["title"],
        "country": candidate["country"],
        "year": candidate["year"],
        "label": candidate["label"],
        "catalog_number": candidate["catalog_number"],
        "format": candidate["format"],
        "attributes": candidate["attributes"],
        "evidence": candidate["_evidence"],
        "details_loaded": bool(candidate.get("_details_loaded", False)),
    }


def _save_pressing_refinement(
    service: CatalogService,
    copy_id: str,
    master_id: int,
    answers: list[dict],
    candidates: list[dict],
    *,
    stopped: bool = False,
    selected_release_id: Optional[int] = None,
) -> dict:
    connection = service.connection
    owns_transaction = not connection.in_transaction
    if owns_transaction:
        connection.execute("BEGIN IMMEDIATE")
    notes = json.dumps({
        "copy_id": copy_id,
        "discogs_master_id": master_id,
        "answers": answers,
        "stopped": stopped,
        "selected_discogs_release_id": selected_release_id,
    }, separators=(",", ":"), sort_keys=True)
    try:
        event = service.create_identification_event(
            "discogs_pressing_refinement",
            notes=notes,
        )
        for candidate in candidates:
            service.add_identification_candidate(
                event["identification_event_id"],
                json.dumps(
                    _pressing_candidate_payload(candidate),
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                entity_type="copy",
                entity_id=copy_id,
            )
        if owns_transaction:
            connection.commit()
        return event
    except Exception:
        if owns_transaction and connection.in_transaction:
            connection.rollback()
        raise


def _latest_pressing_refinement(service: CatalogService, copy_id: str):
    events = service.list_identification_events("copy", copy_id)
    for event in events:
        if event["provider"] != "discogs_pressing_refinement":
            continue
        try:
            notes = json.loads(event["notes"] or "")
        except (TypeError, json.JSONDecodeError) as error:
            raise ValidationError(
                "Saved pressing refinement state is unreadable; start a new refinement"
            ) from error
        if not isinstance(notes, dict) or notes.get("copy_id") != copy_id:
            continue
        candidates = []
        for row in service.list_identification_candidates(
            event["identification_event_id"]
        ):
            try:
                candidate = json.loads(row["candidate_summary"])
            except (TypeError, json.JSONDecodeError) as error:
                raise ValidationError(
                    "Saved pressing candidates are unreadable; start a new refinement"
                ) from error
            if not isinstance(candidate, dict):
                raise ValidationError(
                    "Saved pressing candidates are invalid; start a new refinement"
                )
            candidate["attributes"] = candidate.get("attributes") or {}
            candidate["_evidence"] = candidate.pop("evidence", {})
            candidate["_details_loaded"] = candidate.pop("details_loaded", False) is True
            candidates.append(candidate)
        return event, notes, candidates
    return None


def _pressing_refinement_payload(
    copy_id: str,
    master_id: int,
    answers: list[dict],
    candidates: list[dict],
    *,
    stopped: bool = False,
    selected_release_id: Optional[int] = None,
) -> dict:
    return {
        "copy_id": copy_id,
        "discogs_master_id": master_id,
        "active": selected_release_id is None,
        "selected_discogs_release_id": selected_release_id,
        "answers": answers,
        "question": None if stopped else next_question(candidates, answers),
        "outcome": pressing_outcome(candidates),
        "candidates": [
            _pressing_candidate_payload(candidate) for candidate in candidates
        ],
    }


def create_app(
    database_path: Optional[Union[str, Path]] = None,
    discogs_client: Optional[DiscogsClient] = None,
    musicbrainz_client: Optional[MusicBrainzClient] = None,
    vision_client: Optional[GoogleVisionClient] = None,
    gemini_client: Optional[GeminiSleeveClient] = None,
) -> FastAPI:
    """Create the API app; tests may supply an isolated database path."""
    if database_path is None:
        database_path = os.environ.get("VINYL_CATALOG_DB", "vinyl_catalog.db")
    configured_path = database_path
    if str(configured_path) == ":memory:":
        data_directory = Path.cwd()
    else:
        data_directory = Path(configured_path).expanduser().resolve().parent

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.database_path = configured_path
        app.state.data_directory = data_directory
        connection = open_database(configured_path)
        connection.close()
        try:
            yield
        finally:
            app.state.database_path = None

    app = FastAPI(
        title="Vinyl Catalog API",
        description="Local JSON API for cataloging a personal vinyl collection.",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.discogs_client = discogs_client
    app.state.musicbrainz_client = musicbrainz_client
    app.state.vision_client = vision_client
    app.state.gemini_client = gemini_client
    if os.environ.get("VINYL_CATALOG_INGRESS_ONLY") == "1":
        listener_api_key = os.environ.get("VINYL_LISTENER_API_KEY", "")
        if listener_api_key and not re.fullmatch(r"[A-Za-z0-9_-]{32,}", listener_api_key):
            raise ValueError("Listener key must be at least 32 URL-safe characters")

        if os.environ.get("VINYL_CATALOG_ALLOW_LAN") != "1":

            @app.middleware("http")
            async def restrict_addon_access(request: Request, call_next):
                from_supervisor = request.client and request.client.host == "172.30.32.2"
                supplied = request.headers.get("authorization", "")
                listener_allowed = (
                    bool(listener_api_key)
                    and request.method == "GET"
                    and request.url.path == "/api/playback/selection"
                    and hmac.compare_digest(
                        supplied.encode("utf-8"),
                        f"Bearer {listener_api_key}".encode("utf-8"),
                    )
                )
                if not from_supervisor and not listener_allowed:
                    return _error_response(403, "forbidden", "Access denied.")
                return await call_next(request)

    router = APIRouter(
        prefix="/api",
        responses={
            404: {"model": ErrorResponse, "description": "Catalog record not found."},
            409: {"model": ErrorResponse, "description": "Catalog conflict."},
            422: {"model": ErrorResponse, "description": "Invalid request."},
            500: {"model": ErrorResponse, "description": "Unexpected server error."},
        },
    )
    service_dep = Depends(get_catalog_service)

    def raise_starlette_error(error: CatalogError) -> None:
        raise error

    @app.exception_handler(RecordNotFoundError)
    async def not_found_handler(_request: Request, _error: RecordNotFoundError):
        return _error_response(404, "not_found", "The requested catalog record was not found.")

    @app.exception_handler(ValidationError)
    async def catalog_validation_handler(_request: Request, error: ValidationError):
        return _error_response(422, "validation_error", str(error))

    @app.exception_handler(ProtectedDeletionError)
    async def protected_delete_handler(
        _request: Request, _error: ProtectedDeletionError
    ):
        return _error_response(
            409, "protected_deletion", "The record is still referenced by catalog data."
        )

    @app.exception_handler(ConflictError)
    async def conflict_handler(_request: Request, _error: ConflictError):
        return _error_response(409, "conflict", "The operation conflicts with existing catalog data.")

    @app.exception_handler(CatalogError)
    async def catalog_error_handler(_request: Request, _error: CatalogError):
        logger.exception("Catalog service operation failed", exc_info=_error)
        return _error_response(500, "catalog_error", "The catalog operation failed.")

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(
        _request: Request, error: RequestValidationError
    ):
        details = [
            {
                "location": ".".join(str(part) for part in item.get("loc", ())),
                "message": str(item.get("msg", "Invalid request value")),
                "type": str(item.get("type", "validation_error")),
            }
            for item in error.errors()
        ]
        return _error_response(
            422, "request_validation_error", "The request is invalid.", details
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_request: Request, error: StarletteHTTPException):
        code = "not_found" if error.status_code == 404 else "http_error"
        message = "The requested resource was not found." if error.status_code == 404 else "The HTTP request failed."
        return _error_response(error.status_code, code, message)

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_request: Request, error: Exception):
        logger.exception("Unexpected API error", exc_info=error)
        return _error_response(
            500, "internal_error", "An unexpected server error occurred."
        )

    def discogs_provider() -> DiscogsClient:
        if app.state.discogs_client is None:
            app.state.discogs_client = DiscogsClient()
        return app.state.discogs_client

    def musicbrainz_provider() -> MusicBrainzClient:
        if app.state.musicbrainz_client is None:
            app.state.musicbrainz_client = MusicBrainzClient()
        return app.state.musicbrainz_client

    def vision_provider() -> GoogleVisionClient:
        if app.state.vision_client is None:
            app.state.vision_client = GoogleVisionClient()
        return app.state.vision_client

    def gemini_provider() -> GeminiSleeveClient:
        if app.state.gemini_client is None:
            app.state.gemini_client = GeminiSleeveClient()
        return app.state.gemini_client

    def gemini_error_response(error: GeminiError) -> JSONResponse:
        logging.getLogger("uvicorn.error").warning(
            "Gemini request failed: %s: %s", error.code, str(error)
        )
        if isinstance(error, GeminiMissingConfigurationError):
            return _error_response(
                503, error.code, "Gemini fallback is not configured on this server."
            )
        if isinstance(error, GeminiAuthenticationError):
            return _error_response(
                502, error.code, "Gemini authentication failed on the server."
            )
        if isinstance(error, GeminiRateLimitError):
            return _error_response(
                429, error.code, "Gemini request limit was reached; try again later."
            )
        if isinstance(error, GeminiMalformedResponseError):
            return _error_response(
                502, error.code, "Gemini returned an invalid timing proposal."
            )
        if isinstance(error, GeminiUnavailableError):
            return _error_response(
                503, error.code, "Gemini timing lookup is temporarily unavailable."
            )
        return _error_response(
            502, error.code, "Gemini timing lookup failed."
        )

    def vision_error_response(error: VisionError) -> JSONResponse:
        if isinstance(error, VisionMissingConfigurationError):
            return _error_response(
                503, error.code, "Photo lookup is not configured on this server."
            )
        if isinstance(error, VisionAuthenticationError):
            return _error_response(
                502, error.code,
                "Google Cloud Vision authentication failed on the server.",
            )
        if isinstance(error, VisionRateLimitError):
            return _error_response(
                429, error.code, "Google Cloud Vision request limit was reached."
            )
        if isinstance(error, VisionMalformedResponseError):
            return _error_response(
                502, error.code, "Google Cloud Vision returned an invalid response."
            )
        if isinstance(error, VisionUnavailableError):
            return _error_response(
                503, error.code, "Could not complete Google Cloud Vision lookup."
            )
        return _error_response(
            502, error.code, "The photo lookup integration encountered an error."
        )

    def musicbrainz_error_response(error: MusicBrainzError) -> JSONResponse:
        if isinstance(error, MusicBrainzRateLimitError):
            details = []
            if error.retry_after:
                details.append({
                    "location": "header",
                    "message": f"Retry after {error.retry_after}",
                    "type": "rate_limit",
                })
            return _error_response(
                503,
                error.code,
                "MusicBrainz temporarily limited or unavailable for this request.",
                details,
            )
        if isinstance(error, MusicBrainzNotFoundError):
            return _error_response(
                404, error.code, "The MusicBrainz release was not found."
            )
        if isinstance(error, MusicBrainzTimeoutError):
            return _error_response(
                504, error.code, "The MusicBrainz request timed out."
            )
        if isinstance(error, MusicBrainzNetworkError):
            return _error_response(
                503, error.code, "Could not connect to MusicBrainz."
            )
        if isinstance(error, MusicBrainzMalformedResponseError):
            return _error_response(
                502, error.code, "MusicBrainz returned a malformed response."
            )
        if isinstance(error, MusicBrainzUnavailableError):
            message = (
                f"MusicBrainz returned HTTP {error.status_code}."
                if error.status_code is not None
                else "MusicBrainz is unavailable."
            )
            return _error_response(502, error.code, message)
        return _error_response(
            502, error.code, "The MusicBrainz integration encountered an error."
        )

    def provider_error_response(error: DiscogsError) -> JSONResponse:
        logging.getLogger("uvicorn.error").warning("Discogs request failed: %s", error.code)
        if isinstance(error, MissingConfigurationError):
            return _error_response(
                503, error.code,
                "Discogs integration is not configured.",
            )
        if isinstance(error, AuthenticationError):
            return _error_response(
                401, error.code,
                "Discogs authentication failed.",
            )
        if isinstance(error, RateLimitError):
            details = []
            if error.retry_after:
                details.append({
                    "location": "header",
                    "message": f"Retry after {error.retry_after}",
                    "type": "rate_limit",
                })
            return _error_response(
                429, error.code,
                "Discogs request limit was reached.",
                details,
            )
        if isinstance(error, NotFoundError):
            return _error_response(
                404, error.code,
                "The Discogs release was not found.",
            )
        if isinstance(error, MalformedResponseError):
            return _error_response(
                502, error.code,
                "Discogs returned a malformed response.",
            )
        if isinstance(error, TimeoutError):
            return _error_response(
                504, error.code,
                "The Discogs request timed out.",
            )
        if isinstance(error, NetworkError):
            return _error_response(
                503, error.code,
                "Could not connect to Discogs.",
            )
        if isinstance(error, ProviderUnavailableError):
            if error.status_code is not None:
                message = f"Discogs returned HTTP {error.status_code}."
            else:
                message = "Discogs is unavailable."
            if error.provider_message:
                message = f"{message} {error.provider_message}"
            return _error_response(
                502, error.code, message,
            )
        return _error_response(
            502, error.code,
            "The Discogs integration encountered a provider error.",
        )

    @router.get(
        "/health",
        response_model=HealthResponse,
        summary="Check API and catalog readiness",
    )
    def health(service: CatalogService = service_dep):
        metadata = service.get_catalog_metadata()
        return {
            "status": "ok",
            "database": "available",
            "schema_version": metadata["schema_version"],
        }

    @router.get(
        "/locations",
        response_model=list[LocationResponse],
        summary="List catalog locations",
    )
    def locations(service: CatalogService = service_dep):
        return service.list_locations()

    @router.get(
        "/playback/devices",
        response_model=list[PlaybackDeviceResponse],
        summary="List playback devices and pairing readiness",
    )
    def playback_devices(service: CatalogService = service_dep):
        return service.list_playback_devices()

    @router.post(
        "/playback/devices",
        response_model=PlaybackDeviceResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add a playback device",
    )
    def create_playback_device(
        body: PlaybackDeviceCreate,
        service: CatalogService = service_dep,
    ):
        try:
            return service.create_playback_device(**body.model_dump())
        except (ConflictError, ValidationError) as error:
            raise_starlette_error(error)

    @router.post(
        "/playback/devices/discover",
        response_model=list[PlaybackDeviceResponse],
        summary="Discover and refresh Home Assistant playback devices",
    )
    def discover_playback_devices(
        service: CatalogService = service_dep,
    ):
        try:
            devices = discover_media_players()
            synced = service.sync_playback_devices(devices)
            grouped = {
                device["home_assistant_entity_id"]: device.get(
                    "in_homeview_group", False
                )
                for device in devices
            }
            for device in synced:
                device["in_homeview_group"] = grouped.get(
                    device["home_assistant_entity_id"], False
                )
            return synced
        except HomeAssistantDiscoveryError as error:
            raise_starlette_error(
                ValidationError(str(error))
            )

    @router.post(
        "/playback/group",
        summary="Join or remove a room from HomeView",
    )
    def update_playback_group(body: PlaybackGroupUpdate):
        if body.entity_id == "media_player.living_room_homeview":
            raise_starlette_error(
                ValidationError("HomeView is the fixed Turntable coordinator.")
            )
        try:
            set_homeview_group(body.entity_id, body.joined)
        except HomeAssistantDiscoveryError as error:
            raise_starlette_error(ValidationError(str(error)))
        return {"joined": body.joined}

    @router.patch(
        "/playback/devices/{device_id}",
        response_model=PlaybackDeviceResponse,
        summary="Update playback device details or pairing state",
    )
    def update_playback_device(
        device_id: str,
        body: PlaybackDeviceUpdate,
        service: CatalogService = service_dep,
    ):
        try:
            return service.update_playback_device(
                device_id, **body.model_dump(exclude_unset=True)
            )
        except (RecordNotFoundError, ConflictError, ValidationError) as error:
            raise_starlette_error(error)

    @router.delete(
        "/playback/devices/{device_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        summary="Remove a playback device",
    )
    def delete_playback_device(
        device_id: str,
        service: CatalogService = service_dep,
    ):
        try:
            service.delete_playback_device(device_id)
        except RecordNotFoundError as error:
            raise_starlette_error(error)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.put(
        "/playback/device-queues",
        summary="Save a player's independent queue state",
    )
    def save_playback_queue(
        body: PlaybackQueueUpdate,
        service: CatalogService = service_dep,
    ):
        try:
            service.save_playback_queue(body.entity_id, body.queue_state)
        except RecordNotFoundError as error:
            raise_starlette_error(error)
        return {"saved": True}

    @router.get(
        "/playback/device-queues",
        response_model=PlaybackQueuesResponse,
        summary="List saved independent player queues",
    )
    def playback_queues(service: CatalogService = service_dep):
        return {"queues": service.list_playback_queues()}

    @router.get(
        "/collection",
        response_model=list[CollectionItemResponse],
        summary="List collection copies with album summaries",
    )
    def list_collection(service: CatalogService = service_dep):
        return service.list_collection()

    @router.get(
        "/search",
        response_model=SearchResponse,
        summary="Search catalog records",
        description=(
            "Search Album titles and Artist names. Exact Identifier lookup is "
            "available when identifier_type is supplied."
        ),
    )
    def search(
        q: Annotated[str, Query(min_length=1, max_length=200)],
        identifier_type: Optional[str] = None,
        service: CatalogService = service_dep,
    ):
        results: list[dict] = []
        if re.fullmatch(r"(?i)VINYL-[0-9]{4}", q):
            try:
                copy = service.get_copy_by_vinyl_id(q.upper())
                aggregate = service.get_catalog_record(copy["vinyl_id"])
                results.append(
                    {
                        "kind": "copy",
                        "id": copy["copy_id"],
                        "label": copy["vinyl_id"],
                        "vinyl_id": copy["vinyl_id"],
                        "album_title": aggregate["album"]["title"],
                    }
                )
            except RecordNotFoundError:
                pass

        for album in service.search_albums_by_title(q):
            results.append(
                {"kind": "album", "id": album["album_id"], "label": album["title"]}
            )
        for artist in service.search_artists_by_name(q):
            results.append(
                {
                    "kind": "artist",
                    "id": artist["artist_id"],
                    "label": artist["canonical_name"],
                }
            )
        if identifier_type:
            for identifier in service.search_identifiers(identifier_type, q):
                results.append(
                    {
                        "kind": "identifier",
                        "id": identifier["identifier_id"],
                        "label": identifier["value"],
                        "entity_type": identifier["entity_type"],
                        "entity_id": identifier["entity_id"],
                        "identifier_type": identifier["identifier_type"],
                        "value": identifier["value"],
                    }
                )
        results.sort(
            key=lambda item: (
                item["kind"],
                item["label"].casefold(),
                item["id"],
            )
        )
        return {"query": q, "results": results}

    @router.get(
        "/records/{vinyl_id}",
        response_model=CatalogRecordResponse,
        summary="Retrieve a complete Copy record",
    )
    def get_record(vinyl_id: str, service: CatalogService = service_dep):
        return service.get_catalog_record(vinyl_id)

    @router.get("/playback/selection", response_model=PlaybackSelectionResponse)
    def get_playback_selection(service: CatalogService = service_dep):
        return {"record": service.get_playback_copy()}

    @router.put("/playback/selection", response_model=PlaybackSelectionResponse)
    def select_playback_copy(
        body: PlaybackSelectionRequest, service: CatalogService = service_dep
    ):
        return {"record": service.select_playback_copy(body.vinyl_id)}

    @router.delete("/playback/selection", response_model=PlaybackSelectionResponse)
    def clear_playback_selection(service: CatalogService = service_dep):
        service.clear_playback_copy()
        return {"record": None}

    @router.post(
        "/playback/recognition-match",
        response_model=RecognitionMatchResponse,
    )
    def match_playback_recognition(
        body: RecognitionMatchRequest, service: CatalogService = service_dep
    ):
        return service.match_recognition(body.artist, body.title, body.isrc)

    @router.post(
        "/artists",
        response_model=ArtistResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Create an Artist",
    )
    def create_artist(body: ArtistCreate, service: CatalogService = service_dep):
        artist = service.create_artist(**body.model_dump())
        return _artist_detail(service, artist["artist_id"])

    @router.get(
        "/artists/{artist_id}",
        response_model=ArtistResponse,
        summary="Retrieve an Artist",
    )
    def get_artist(artist_id: str, service: CatalogService = service_dep):
        return _artist_detail(service, artist_id)

    @router.patch(
        "/artists/{artist_id}",
        response_model=ArtistResponse,
        summary="Update an Artist",
    )
    def update_artist(
        artist_id: str, body: ArtistUpdate, service: CatalogService = service_dep
    ):
        service.update_artist(artist_id, **body.model_dump(exclude_unset=True))
        return _artist_detail(service, artist_id)

    @router.get(
        "/artists/{artist_id}/aliases",
        response_model=list[ArtistAliasResponse],
        summary="List Artist aliases",
    )
    def list_artist_aliases(
        artist_id: str, service: CatalogService = service_dep
    ):
        return service.list_artist_aliases(artist_id)

    @router.post(
        "/artists/{artist_id}/aliases",
        response_model=ArtistAliasResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add an Artist alias",
    )
    def create_artist_alias(
        artist_id: str,
        body: ArtistAliasCreate,
        service: CatalogService = service_dep,
    ):
        return service.add_artist_alias(artist_id, body.alias_name)

    @router.delete(
        "/artists/{artist_id}/aliases/{alias_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        summary="Remove an Artist alias",
    )
    def delete_artist_alias(
        artist_id: str, alias_id: str, service: CatalogService = service_dep
    ):
        service.remove_artist_alias(artist_id, alias_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get(
        "/artists",
        response_model=list[ArtistResponse],
        summary="Search Artists",
    )
    def search_artists(
        q: Annotated[str, Query(min_length=1, max_length=200)],
        service: CatalogService = service_dep,
    ):
        return [_artist_detail(service, row["artist_id"]) for row in service.search_artists_by_name(q)]

    @router.post(
        "/albums",
        response_model=AlbumResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Create an Album",
    )
    def create_album(body: AlbumCreate, service: CatalogService = service_dep):
        album = service.create_album(body.title)
        return _album_detail(service, album["album_id"])

    @router.get(
        "/albums",
        response_model=list[AlbumResponse],
        summary="Search Albums by title",
    )
    def search_albums(
        q: Annotated[str, Query(min_length=1, max_length=200)],
        service: CatalogService = service_dep,
    ):
        return [_album_detail(service, row["album_id"]) for row in service.search_albums_by_title(q)]

    @router.get(
        "/albums/{album_id}",
        response_model=AlbumResponse,
        summary="Retrieve an Album and its credits",
    )
    def get_album(album_id: str, service: CatalogService = service_dep):
        return _album_detail(service, album_id)

    @router.patch(
        "/albums/{album_id}",
        response_model=AlbumResponse,
        summary="Update an Album",
    )
    def update_album(
        album_id: str, body: AlbumUpdate, service: CatalogService = service_dep
    ):
        service.update_album(album_id, **body.model_dump(exclude_unset=True))
        return _album_detail(service, album_id)

    @router.get(
        "/albums/{album_id}/artists",
        response_model=list[ArtistCreditResponse],
        summary="List Album Artist credits",
    )
    def list_album_artists(album_id: str, service: CatalogService = service_dep):
        credits = service.list_album_artists(album_id)
        for credit in credits:
            artist = credit["artist"]
            artist["identifiers"] = service.list_identifiers(
                "artist", artist["artist_id"]
            )
        return credits

    @router.put(
        "/albums/{album_id}/artists",
        response_model=list[ArtistCreditResponse],
        summary="Replace ordered Album Artist credits",
    )
    def set_album_artists(
        album_id: str,
        body: ArtistCreditsUpdate,
        service: CatalogService = service_dep,
    ):
        credits = [item.model_dump() for item in body.artists]
        result = service.set_album_artists(album_id, credits)
        for credit in result:
            artist = credit["artist"]
            artist["identifiers"] = service.list_identifiers(
                "artist", artist["artist_id"]
            )
        return result

    @router.post(
        "/albums/{album_id}/releases",
        response_model=ReleaseResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Create a Release under an Album",
    )
    def create_release(
        album_id: str,
        body: ReleaseCreate,
        service: CatalogService = service_dep,
    ):
        release = service.create_release(album_id, body.release_description)
        return _release_detail(service, release["release_id"])

    @router.get(
        "/albums/{album_id}/releases",
        response_model=list[ReleaseResponse],
        summary="List Releases for an Album",
    )
    def list_releases(album_id: str, service: CatalogService = service_dep):
        return [
            _release_detail(service, release["release_id"])
            for release in service.list_releases(album_id)
        ]

    @router.get(
        "/releases/{release_id}",
        response_model=ReleaseResponse,
        summary="Retrieve a Release",
    )
    def get_release(release_id: str, service: CatalogService = service_dep):
        return _release_detail(service, release_id)

    @router.patch(
        "/releases/{release_id}",
        response_model=ReleaseResponse,
        summary="Update a Release",
    )
    def update_release(
        release_id: str, body: ReleaseUpdate, service: CatalogService = service_dep
    ):
        service.update_release(
            release_id, **body.model_dump(exclude_unset=True)
        )
        return _release_detail(service, release_id)

    @router.post(
        "/releases/{release_id}/copies",
        response_model=CopyResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Create a Copy and allocate its VINYL ID",
    )
    def create_copy(
        release_id: str, body: CopyCreate, service: CatalogService = service_dep
    ):
        copy = service.create_copy(release_id, **body.model_dump())
        copy["images"] = service.list_images("copy", copy["copy_id"])
        return copy

    @router.get(
        "/releases/{release_id}/copies",
        response_model=list[CopyResponse],
        summary="List Copies for a Release",
    )
    def list_copies(release_id: str, service: CatalogService = service_dep):
        copies = service.list_copies_for_release(release_id)
        for copy in copies:
            copy["images"] = service.list_images("copy", copy["copy_id"])
        return copies

    @router.get(
        "/copies/{copy_id}",
        response_model=CopyDetailResponse,
        summary="Retrieve a Copy by internal ID",
    )
    def get_copy(copy_id: str, service: CatalogService = service_dep):
        return _copy_detail(service, copy_id)

    @router.patch(
        "/copies/{copy_id}",
        response_model=CopyDetailResponse,
        summary="Update a Copy",
    )
    def update_copy(
        copy_id: str, body: CopyUpdate, service: CatalogService = service_dep
    ):
        service.update_copy(copy_id, **body.model_dump(exclude_unset=True))
        return _copy_detail(service, copy_id)

    @router.delete(
        "/copies/{copy_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        summary="Delete a Copy",
        description="Copy deletion may fail with 409 when protected references remain.",
    )
    def delete_copy(copy_id: str, service: CatalogService = service_dep):
        service.delete_copy(copy_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post(
        "/releases/{release_id}/discs",
        response_model=DiscResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add a Disc to a Release",
    )
    def create_disc(
        release_id: str, body: DiscCreate, service: CatalogService = service_dep
    ):
        return service.create_disc(release_id, body.disc_number)

    @router.get(
        "/releases/{release_id}/discs",
        response_model=list[DiscResponse],
        summary="List Discs in catalog order",
    )
    def list_discs(release_id: str, service: CatalogService = service_dep):
        return service.list_discs(release_id)

    @router.post(
        "/releases/{release_id}/durations/musicbrainz",
        summary="Fill missing track durations from MusicBrainz",
    )
    def fill_musicbrainz_durations(
        release_id: str, service: CatalogService = service_dep
    ):
        release = service.get_release(release_id)
        album = service.get_album(release["album_id"])
        artist_names = [
            credit.get("credited_name")
            or credit["artist"]["canonical_name"]
            for credit in service.list_album_artists(album["album_id"])
        ]
        local_tracks = []
        for disc in service.list_discs(release_id):
            for side in service.list_sides(disc["disc_id"]):
                local_tracks.extend(service.list_tracks(side["side_id"]))

        missing_tracks = [
            track for track in local_tracks
            if track["catalog_duration_ms"] is None
        ]
        if not missing_tracks:
            return {
                "status": "no_missing_durations",
                "message": "All tracks already have catalog durations.",
                "updated_track_count": 0,
                "updated_tracks": [],
                "candidates": [],
            }

        try:
            match = find_matching_release(
                musicbrainz_provider(),
                album_title=album["title"],
                artist_names=artist_names,
                track_titles=[track["title"] for track in local_tracks],
            )
        except MusicBrainzError as error:
            return musicbrainz_error_response(error)

        if match["status"] != "matched":
            message = (
                "More than one MusicBrainz release matched; no durations were changed."
                if match["status"] == "ambiguous"
                else (
                    "No MusicBrainz release matched the album, artists, and complete "
                    "ordered tracklist; no durations were changed."
                )
            )
            return {
                "status": match["status"],
                "message": message,
                "updated_track_count": 0,
                "updated_tracks": [],
                "candidates": match["candidates"],
            }

        updates = {
            local_track["track_id"]: musicbrainz_track["duration_ms"]
            for local_track, musicbrainz_track in zip(
                local_tracks, match["tracks"]
            )
            if local_track["catalog_duration_ms"] is None
            and musicbrainz_track["duration_ms"] is not None
        }
        updated_tracks = service.fill_missing_catalog_durations(
            release_id, updates
        )
        return {
            "status": "updated" if updated_tracks else "matched_no_durations",
            "message": (
                f"Filled {len(updated_tracks)} missing track duration(s) from MusicBrainz."
                if updated_tracks
                else (
                    "The matching MusicBrainz release has no durations for the "
                    "tracks that are missing them."
                )
            ),
            "musicbrainz_release_id": (
                match["release"]["id"]
                if match["release"].get("match_kind") != "release_group_consensus"
                else None
            ),
            "musicbrainz_release_group_id": (
                match["release"]["id"]
                if match["release"].get("match_kind") == "release_group_consensus"
                else None
            ),
            "updated_track_count": len(updated_tracks),
            "updated_tracks": [
                {
                    "track_id": track["track_id"],
                    "title": track["title"],
                    "catalog_duration_ms": track["catalog_duration_ms"],
                    "catalog_duration_source": track["catalog_duration_source"],
                }
                for track in updated_tracks
            ],
            "candidates": [],
        }

    @router.post(
        "/releases/{release_id}/durations/gemini",
        summary="Propose missing track durations from Gemini for review",
    )
    def propose_gemini_durations(
        release_id: str, service: CatalogService = service_dep
    ):
        release = service.get_release(release_id)
        album = service.get_album(release["album_id"])
        artist_names = [
            credit.get("credited_name") or credit["artist"]["canonical_name"]
            for credit in service.list_album_artists(album["album_id"])
        ]
        local_tracks = []
        for disc in service.list_discs(release_id):
            for side in service.list_sides(disc["disc_id"]):
                local_tracks.extend(service.list_tracks(side["side_id"]))
        missing_tracks = [
            track for track in local_tracks
            if track["catalog_duration_ms"] is None
        ]
        if not missing_tracks:
            return {
                "status": "no_missing_durations",
                "message": "All tracks already have catalog durations.",
                "tracks": [],
            }
        try:
            raw = gemini_provider().propose_durations(
                album=album["title"],
                artist=", ".join(artist_names),
                tracks=[track["title"] for track in missing_tracks],
                release_description=release.get("release_description") or "",
            )
        except GeminiError as error:
            return gemini_error_response(error)
        proposed = raw.get("tracks")
        if not isinstance(proposed, list) or len(proposed) != len(missing_tracks):
            return _error_response(
                502,
                "gemini_malformed_response",
                "Gemini did not return one proposal per missing track.",
            )
        tracks = []
        for expected, item in zip(missing_tracks, proposed):
            if not isinstance(item, dict) or item.get("title") != expected["title"]:
                return _error_response(
                    502,
                    "gemini_malformed_response",
                    "Gemini changed the required track order or titles.",
                )
            duration_ms = item.get("duration_ms")
            if (
                isinstance(duration_ms, bool)
                or not isinstance(duration_ms, int)
                or not 0 <= duration_ms <= 3_600_000
            ):
                continue
            if duration_ms == 0:
                continue
            tracks.append({
                "track_id": expected["track_id"],
                "title": expected["title"],
                "duration_ms": duration_ms,
                "confidence": item.get("confidence"),
                "source_url": item.get("source_url"),
                "notes": item.get("notes"),
            })
        return {
            "status": "review_required",
            "message": (
                f"Review {len(tracks)} Gemini timing proposal(s) before applying."
                if tracks
                else "Gemini found no credible timings to propose."
            ),
            "tracks": tracks,
        }

    @router.post(
        "/releases/{release_id}/durations/gemini/apply",
        summary="Apply reviewed Gemini duration proposals",
    )
    def apply_gemini_durations(
        release_id: str,
        body: GeminiDurationsApply,
        service: CatalogService = service_dep,
    ):
        updates = {track.track_id: track.duration_ms for track in body.tracks}
        updated_tracks = service.fill_missing_catalog_durations(
            release_id, updates, source="gemini_reviewed"
        )
        return {
            "status": "updated" if updated_tracks else "no_changes",
            "message": (
                f"Applied {len(updated_tracks)} reviewed Gemini duration(s)."
                if updated_tracks
                else "No durations were changed."
            ),
            "updated_track_count": len(updated_tracks),
            "updated_tracks": [
                {
                    "track_id": track["track_id"],
                    "title": track["title"],
                    "catalog_duration_ms": track["catalog_duration_ms"],
                    "catalog_duration_source": track["catalog_duration_source"],
                }
                for track in updated_tracks
            ],
        }

    @router.get(
        "/discs/{disc_id}",
        response_model=DiscResponse,
        summary="Retrieve a Disc",
    )
    def get_disc(disc_id: str, service: CatalogService = service_dep):
        return service.get_disc(disc_id)

    @router.patch(
        "/discs/{disc_id}",
        response_model=DiscResponse,
        summary="Update a Disc",
    )
    def update_disc(
        disc_id: str, body: DiscUpdate, service: CatalogService = service_dep
    ):
        return service.update_disc(disc_id, **body.model_dump(exclude_unset=True))

    @router.delete(
        "/discs/{disc_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        summary="Delete an empty Disc",
    )
    def delete_disc(disc_id: str, service: CatalogService = service_dep):
        service.delete_disc(disc_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post(
        "/discs/{disc_id}/sides",
        response_model=SideResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add a Side to a Disc",
    )
    def create_side(
        disc_id: str, body: SideCreate, service: CatalogService = service_dep
    ):
        return service.create_side(disc_id, body.side_label, body.position)

    @router.get(
        "/discs/{disc_id}/sides",
        response_model=list[SideResponse],
        summary="List Sides in catalog order",
    )
    def list_sides(disc_id: str, service: CatalogService = service_dep):
        return [
            _side_detail(service, side)
            for side in service.list_sides(disc_id)
        ]

    @router.get(
        "/sides/{side_id}",
        response_model=SideResponse,
        summary="Retrieve a Side",
    )
    def get_side(side_id: str, service: CatalogService = service_dep):
        return _side_detail(service, service.get_side(side_id))

    @router.patch(
        "/sides/{side_id}",
        response_model=SideResponse,
        summary="Update a Side",
    )
    def update_side(
        side_id: str, body: SideUpdate, service: CatalogService = service_dep
    ):
        side = service.update_side(side_id, **body.model_dump(exclude_unset=True))
        return _side_detail(service, side)

    @router.delete(
        "/sides/{side_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        summary="Delete an empty Side",
    )
    def delete_side(side_id: str, service: CatalogService = service_dep):
        service.delete_side(side_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post(
        "/sides/{side_id}/tracks",
        response_model=TrackResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add a Track to a Side",
    )
    def create_track(
        side_id: str, body: TrackCreate, service: CatalogService = service_dep
    ):
        track = service.create_track(side_id, **body.model_dump())
        return _track_detail(service, track["track_id"])

    @router.get(
        "/sides/{side_id}/tracks",
        response_model=list[TrackResponse],
        summary="List Tracks in catalog order",
    )
    def list_tracks(side_id: str, service: CatalogService = service_dep):
        return [
            _track_detail(service, track["track_id"])
            for track in service.list_tracks(side_id)
        ]

    @router.get(
        "/tracks/{track_id}",
        response_model=TrackResponse,
        summary="Retrieve a Track",
    )
    def get_track(track_id: str, service: CatalogService = service_dep):
        return _track_detail(service, service.get_track(track_id)["track_id"])

    @router.patch(
        "/tracks/{track_id}",
        response_model=TrackResponse,
        summary="Update a Track",
    )
    def update_track(
        track_id: str, body: TrackUpdate, service: CatalogService = service_dep
    ):
        service.update_track(track_id, **body.model_dump(exclude_unset=True))
        return _track_detail(service, track_id)

    @router.delete(
        "/tracks/{track_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        summary="Delete a Track",
    )
    def delete_track(track_id: str, service: CatalogService = service_dep):
        service.delete_track(track_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get(
        "/tracks/{track_id}/artists",
        response_model=list[ArtistCreditResponse],
        summary="List Track Artist credits",
    )
    def list_track_artists(track_id: str, service: CatalogService = service_dep):
        return _track_detail(service, track_id)["artists"]

    @router.put(
        "/tracks/{track_id}/artists",
        response_model=list[ArtistCreditResponse],
        summary="Replace ordered Track Artist credits",
    )
    def set_track_artists(
        track_id: str,
        body: ArtistCreditsUpdate,
        service: CatalogService = service_dep,
    ):
        result = service.set_track_artists(
            track_id, [item.model_dump() for item in body.artists]
        )
        for credit in result:
            artist = credit["artist"]
            artist["identifiers"] = service.list_identifiers(
                "artist", artist["artist_id"]
            )
        return result

    @router.get(
        "/identifiers",
        response_model=list[IdentifierResponse],
        summary="List Identifiers for a catalog entity",
    )
    def list_identifiers(
        entity_type: IdentifierEntityType,
        entity_id: str,
        service: CatalogService = service_dep,
    ):
        return service.list_identifiers(entity_type, entity_id)

    @router.post(
        "/identifiers",
        response_model=IdentifierResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add a generic Identifier",
    )
    def create_identifier(
        body: IdentifierCreate, service: CatalogService = service_dep
    ):
        return service.add_identifier(**body.model_dump())

    @router.patch(
        "/identifiers/{identifier_id}",
        response_model=IdentifierResponse,
        summary="Update an Identifier",
    )
    def update_identifier(
        identifier_id: str,
        body: IdentifierUpdate,
        service: CatalogService = service_dep,
    ):
        return service.update_identifier(
            identifier_id, **body.model_dump(exclude_unset=True)
        )

    @router.delete(
        "/identifiers/{identifier_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        summary="Delete an Identifier",
    )
    def delete_identifier(
        identifier_id: str, service: CatalogService = service_dep
    ):
        service.delete_identifier(identifier_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get(
        "/albums/{album_id}/images",
        response_model=list[ImageResponse],
        summary="List Album Image metadata",
    )
    def list_album_images(album_id: str, service: CatalogService = service_dep):
        return service.list_images("album", album_id)

    @router.post(
        "/albums/{album_id}/images",
        response_model=ImageResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add Album Image metadata",
    )
    def create_album_image(
        album_id: str, body: ImageCreate, service: CatalogService = service_dep
    ):
        return service.create_image(album_id=album_id, **body.model_dump())

    @router.post(
        "/albums/{album_id}/images/upload",
        response_model=ImageResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Upload a persistent Album Image",
    )
    async def upload_album_image(
        album_id: str,
        request: Request,
        is_primary: bool = False,
        service: CatalogService = service_dep,
    ):
        service.get_album(album_id)
        content_type = request.headers.get("content-type", "").split(";", 1)[0]
        extensions = {
            "image/jpeg": (".jpg", b"\xff\xd8\xff"),
            "image/png": (".png", b"\x89PNG\r\n\x1a\n"),
        }
        if content_type not in extensions:
            return _error_response(
                415, "unsupported_media_type", "Choose a JPEG or PNG image."
            )
        chunks = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_PHOTO_BYTES:
                return _error_response(
                    413, "image_too_large", "The image is too large."
                )
            chunks.append(chunk)
        image = b"".join(chunks)
        extension, signature = extensions[content_type]
        if not image:
            return _error_response(400, "empty_image", "The image upload is empty.")
        if not image.startswith(signature):
            return _error_response(
                415, "unsupported_media_type", "The file does not match its image type."
            )
        image_directory = data_directory / "images"
        image_directory.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(image).digest()
        for existing in service.list_images("album", album_id):
            local_ref = existing.get("local_file_ref")
            if not isinstance(local_ref, str) or not local_ref:
                continue
            existing_path = (data_directory / local_ref).resolve()
            if existing_path.parent != image_directory.resolve() or not existing_path.is_file():
                continue
            if hashlib.sha256(existing_path.read_bytes()).digest() == digest:
                if is_primary and not existing["is_primary"]:
                    return service.set_primary_image(existing["image_id"])
                return existing
        filename = f"{uuid4()}{extension}"
        image_path = image_directory / filename
        image_path.write_bytes(image)
        created = False
        try:
            image_record = service.create_image(
                album_id=album_id,
                local_file_ref=f"images/{filename}",
                is_primary=is_primary,
            )
            created = True
            return image_record
        finally:
            if not created:
                image_path.unlink(missing_ok=True)

    @router.get(
        "/copies/{copy_id}/images",
        response_model=list[ImageResponse],
        summary="List Copy Image metadata",
    )
    def list_copy_images(copy_id: str, service: CatalogService = service_dep):
        return service.list_images("copy", copy_id)

    @router.post(
        "/copies/{copy_id}/images",
        response_model=ImageResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add Copy Image metadata",
    )
    def create_copy_image(
        copy_id: str, body: ImageCreate, service: CatalogService = service_dep
    ):
        return service.create_image(copy_id=copy_id, **body.model_dump())

    @router.patch(
        "/images/{image_id}",
        response_model=ImageResponse,
        summary="Update Image metadata",
    )
    def update_image(
        image_id: str, body: ImageUpdate, service: CatalogService = service_dep
    ):
        return service.update_image(
            image_id, **body.model_dump(exclude_unset=True)
        )

    @router.put(
        "/images/{image_id}/primary",
        response_model=ImageResponse,
        summary="Select an Image as primary",
    )
    def set_primary_image(image_id: str, service: CatalogService = service_dep):
        return service.set_primary_image(image_id)

    @router.delete(
        "/images/{image_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        summary="Delete Image metadata only",
    )
    def delete_image(image_id: str, service: CatalogService = service_dep):
        service.delete_image(image_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get(
        "/images/{image_id}/content",
        summary="Read a persistent local Image",
    )
    def get_image_content(
        image_id: str,
        request: Request,
        service: CatalogService = service_dep,
    ):
        image = service.get_image(image_id)
        local_ref = image.get("local_file_ref")
        if not isinstance(local_ref, str) or not local_ref:
            return _error_response(
                404, "image_content_unavailable", "This image has no local file."
            )
        path = (request.app.state.data_directory / local_ref).resolve()
        data_root = request.app.state.data_directory.resolve()
        if path.parent != (data_root / "images").resolve() or not path.is_file():
            return _error_response(
                404, "image_content_unavailable", "The local image is unavailable."
            )
        return FileResponse(
            path,
            media_type="image/png" if path.suffix.casefold() == ".png" else "image/jpeg",
            headers=NO_CACHE_HEADERS,
        )

    static_dir = Path(__file__).with_name("static")
    if static_dir.is_dir():
        app.mount(
            "/static",
            RevalidatedStaticFiles(directory=str(static_dir)),
            name="vinyl-catalog-static",
        )

        def frontend_index():
            return FileResponse(static_dir / "index.html", headers=NO_CACHE_HEADERS)

        app.add_api_route(
            "/",
            frontend_index,
            methods=["GET"],
            include_in_schema=False,
        )
        app.add_api_route(
            "/catalog",
            frontend_index,
            methods=["GET"],
            include_in_schema=False,
        )

    @router.post("/cataloging/discogs/search/barcode")
    def discogs_search_barcode(body: DiscogsBarcodeSearch):
        try:
            return search_candidates(
                discogs_provider(),
                "barcode",
                {"barcode": body.barcode},
            )
        except DiscogsError as error:
            return provider_error_response(error)

    @router.post("/cataloging/discogs/search/artist-title")
    def discogs_search_artist_title(body: DiscogsArtistTitleSearch):
        try:
            return search_candidates(
                discogs_provider(),
                "artist_title",
                {"artist": body.artist, "title": body.title},
            )
        except DiscogsError as error:
            return provider_error_response(error)

    @router.post("/cataloging/discogs/search/catalog-number")
    def discogs_search_catalog_number(body: DiscogsCatalogNumberSearch):
        try:
            return search_candidates(
                discogs_provider(),
                "catalog_number",
                {
                    "catalog_number": body.catalog_number,
                    "label": body.label,
                },
            )
        except DiscogsError as error:
            return provider_error_response(error)

    @router.get("/cataloging/sleevescan/status")
    def sleevescan_status():
        discogs = discogs_provider()
        gemini = gemini_provider()
        return {
            "photo": gemini.configured,
            "discogs": bool(discogs.token and discogs.token.strip()),
            "gemini": gemini.configured,
        }

    @router.post("/cataloging/sleevescan/search")
    def sleevescan_search(body: SleeveScanSearch):
        try:
            return {"matches": search_masters(discogs_provider(), body.query.strip())}
        except DiscogsError as error:
            return provider_error_response(error)

    @router.post("/cataloging/sleevescan/photo")
    async def sleevescan_photo(request: Request):
        if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
            return _error_response(
                403, "cross_site_request", "Open Vinyl Catalog directly to scan a cover."
            )
        content_type = request.headers.get("content-type", "").split(";", 1)[0]
        if content_type != "image/jpeg":
            return _error_response(
                415, "unsupported_media_type", "Choose a JPEG photo."
            )
        chunks = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_PHOTO_BYTES:
                return _error_response(
                    413, "photo_too_large", "The prepared photo is too large."
                )
            chunks.append(chunk)
        image = b"".join(chunks)
        if not image:
            return _error_response(400, "empty_photo", "The photo upload is empty.")
        if not image.startswith(b"\xff\xd8\xff"):
            return _error_response(
                415, "unsupported_media_type",
                "Choose a photo that Safari can open as a JPEG.",
            )
        try:
            return await run_in_threadpool(
                photo_matches,
                vision_provider(),
                discogs_provider(),
                image,
                gemini_provider(),
            )
        except DiscogsError as error:
            return provider_error_response(error)
        except VisionError as error:
            return vision_error_response(error)

    @router.get("/cataloging/discogs/releases/{release_id}")
    def discogs_release_detail(release_id: int):
        try:
            return get_release_detail(discogs_provider(), release_id)
        except DiscogsError as error:
            return provider_error_response(error)

    @router.post("/cataloging/discogs/album-selection")
    def discogs_album_selection(body: DiscogsAlbumSelectionRequest):
        client = discogs_provider()
        try:
            master_id = body.master_id
            if master_id is not None:
                master = client.get_master(master_id)["detail"]
                release_id = master.get("main_release")
                if not isinstance(release_id, int) or release_id < 1:
                    release_id = body.release_id
            else:
                release_id = body.release_id
            result = get_release_detail(client, release_id)
            if master_id is not None:
                result["detail"]["discogs_master_id"] = master_id
            logging.getLogger("uvicorn.error").info(
                "Discogs album selection: master=%s reference_release=%s; pressing unverified",
                master_id, release_id,
            )
            return result
        except DiscogsError as error:
            return provider_error_response(error)

    @router.post("/copies/{copy_id}/pressing/refine")
    def start_pressing_refinement(
        copy_id: str,
        service: CatalogService = service_dep,
    ):
        master_id = _copy_discogs_master_id(service, copy_id)
        try:
            response = discogs_provider().get_master_versions(master_id)
            candidates = [
                candidate
                for version in response["versions"]
                if isinstance(version, dict)
                and (candidate := _pressing_candidate(version)) is not None
            ]
            if not candidates:
                raise ValidationError(
                    "Discogs did not return accepted releases for this album"
                )
            answers = []
            _save_pressing_refinement(
                service, copy_id, master_id, answers, candidates
            )
            return _pressing_refinement_payload(
                copy_id, master_id, answers, candidates
            )
        except DiscogsError as error:
            return provider_error_response(error)

    @router.get("/copies/{copy_id}/pressing/refine/state")
    def get_pressing_refinement_state(
        copy_id: str,
        service: CatalogService = service_dep,
    ):
        service.get_copy(copy_id)
        latest = _latest_pressing_refinement(service, copy_id)
        if latest is None:
            return {"active": False, "candidates": [], "answers": [], "question": None}
        _event, notes, candidates = latest
        return _pressing_refinement_payload(
            copy_id,
            notes["discogs_master_id"],
            notes.get("answers", []),
            candidates,
            stopped=notes.get("stopped") is True,
            selected_release_id=notes.get("selected_discogs_release_id"),
        )

    @router.post("/copies/{copy_id}/pressing/refine/answer")
    def answer_pressing_refinement(
        copy_id: str,
        body: PressingAnswerRequest,
        service: CatalogService = service_dep,
    ):
        latest = _latest_pressing_refinement(service, copy_id)
        if latest is None:
            raise RecordNotFoundError(
                "Start a pressing refinement before answering questions"
            )
        _event, notes, candidates = latest
        if notes.get("selected_discogs_release_id") is not None:
            raise ConflictError("This pressing refinement has already been applied")
        if notes.get("stopped") is True:
            raise ConflictError("This pressing refinement was stopped")
        answers = list(notes.get("answers", []))
        question = next_question(candidates, answers)
        if question is None:
            raise ValidationError("There are no more pressing questions to answer")
        if body.attribute != question["attribute"]:
            raise ValidationError("Answer the current pressing question")
        if body.value != NOT_SURE:
            choices = {str(item["value"]) for item in question["choices"]}
            if body.value not in choices:
                raise ValidationError("Choose one of the displayed pressing answers")
        candidates = apply_answer(candidates, body.attribute, body.value)
        if not candidates:
            raise ValidationError("That answer did not match any known pressing")
        try:
            candidates = _enrich_pressing_candidates(
                candidates, discogs_provider()
            )
        except DiscogsError as error:
            return provider_error_response(error)
        answers.append({"attribute": body.attribute, "value": body.value})
        master_id = notes["discogs_master_id"]
        _save_pressing_refinement(
            service, copy_id, master_id, answers, candidates
        )
        return _pressing_refinement_payload(
            copy_id, master_id, answers, candidates
        )

    @router.post("/copies/{copy_id}/pressing/refine/stop")
    def stop_pressing_refinement(
        copy_id: str,
        service: CatalogService = service_dep,
    ):
        latest = _latest_pressing_refinement(service, copy_id)
        if latest is None:
            raise RecordNotFoundError(
                "Start a pressing refinement before stopping it"
            )
        _event, notes, candidates = latest
        if notes.get("selected_discogs_release_id") is not None:
            raise ConflictError("This pressing refinement has already been applied")
        master_id = notes["discogs_master_id"]
        answers = list(notes.get("answers", []))
        _save_pressing_refinement(
            service, copy_id, master_id, answers, candidates, stopped=True
        )
        logging.getLogger("uvicorn.error").info(
            "Pressing refinement stopped: copy=%s outcome=%s candidates=%d",
            copy_id, pressing_outcome(candidates)["status"], len(candidates),
        )
        return _pressing_refinement_payload(
            copy_id, master_id, answers, candidates, stopped=True
        )

    @router.post("/copies/{copy_id}/pressing/refine/select")
    def select_copy_pressing(
        copy_id: str,
        body: PressingSelectionRequest,
        service: CatalogService = service_dep,
    ):
        latest = _latest_pressing_refinement(service, copy_id)
        if latest is None:
            raise RecordNotFoundError(
                "Start a pressing refinement before selecting a release"
            )
        event, notes, candidates = latest
        if notes.get("selected_discogs_release_id") is not None:
            raise ConflictError("This pressing refinement has already been applied")
        candidate_ids = {
            candidate["discogs_release_id"] for candidate in candidates
        }
        if body.discogs_release_id not in candidate_ids:
            raise ValidationError(
                "Select a Discogs release that remains in the pressing candidates"
            )

        master_id = notes["discogs_master_id"]
        client = discogs_provider()
        try:
            detail = get_release_detail(
                client, body.discogs_release_id
            )["detail"]
            detail_master_id = detail.get("discogs_master_id")
            if detail_master_id is not None and detail_master_id != master_id:
                raise ValidationError(
                    "The selected Discogs release does not belong to this album"
                )
            if detail.get("discogs_release_id") != body.discogs_release_id:
                raise ValidationError(
                    "Discogs returned a different release than the selected candidate"
                )
            record = import_release(
                service,
                detail,
                confirmation=True,
                copy_fields={
                    "pressing_status": body.pressing_status,
                    "discogs_release_id": body.discogs_release_id,
                },
                existing_copy_id=copy_id,
            )
        except DiscogsError as error:
            return provider_error_response(error)

        updated_notes = dict(notes)
        updated_notes["selected_discogs_release_id"] = body.discogs_release_id
        service.update_identification_event(
            event["identification_event_id"],
            notes=json.dumps(updated_notes, separators=(",", ":"), sort_keys=True),
        )
        logging.getLogger("uvicorn.error").info(
            "Pressing selected: copy=%s release=%s status=%s",
            copy_id, body.discogs_release_id, body.pressing_status,
        )
        return record

    @router.post("/cataloging/discogs/compare")
    def discogs_compare(body: DiscogsCompareRequest):
        try:
            details = [
                get_release_detail(discogs_provider(), release_id)["detail"]
                for release_id in body.release_ids
            ]
            return compare_releases(details)
        except DiscogsError as error:
            return provider_error_response(error)

    @router.post("/cataloging/discogs/preview")
    def discogs_import_preview(body: DiscogsPreviewRequest):
        try:
            detail = get_release_detail(discogs_provider(), body.release_id)["detail"]
            preview = build_import_preview(detail)
            preview["requires_explicit_confirmation"] = True
            return preview
        except DiscogsError as error:
            return provider_error_response(error)

    @router.post("/cataloging/discogs/import", status_code=status.HTTP_201_CREATED)
    def discogs_import(
        body: DiscogsImportRequest,
        service: CatalogService = service_dep,
    ):
        try:
            detail = get_release_detail(discogs_provider(), body.release_id)["detail"]
            return import_release(
                service,
                detail,
                confirmation=body.confirmed is True,
                copy_fields=body.copy_fields.model_dump(exclude_none=True),
            )
        except DiscogsError as error:
            return provider_error_response(error)

    app.include_router(router)
    return app


def _side_detail(service: CatalogService, side: dict) -> dict:
    side["identifiers"] = service.list_identifiers("side", side["side_id"])
    return side


app = create_app()
