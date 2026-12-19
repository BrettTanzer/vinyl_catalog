"""Small V1 catalog service built on the SQLite database layer."""

from contextlib import contextmanager
from datetime import datetime
import json
import math
import re
import sqlite3
import unicodedata
from typing import Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

from .database import (
    allocate_next_vinyl_id,
    new_uuid,
    utc_timestamp,
    validate_candidate_target,
    validate_copy_loan,
    validate_identifier_target,
)


class CatalogError(Exception):
    """Base error for catalog service operations."""


class RecordNotFoundError(CatalogError):
    """A requested catalog record does not exist."""


class ValidationError(CatalogError, ValueError):
    """Input is invalid or violates a V1 catalog constraint."""


class ConflictError(CatalogError):
    """An operation conflicts with an existing catalog record."""


class ProtectedDeletionError(ConflictError):
    """A record is still referenced by protected catalog relationships."""


_ARTIST_LINKS = {
    "album": {
        "table": "album_artist",
        "parent_column": "album_id",
        "parent_table": "album",
        "parent_id_column": "album_id",
        "link_id_column": "album_artist_id",
    },
    "track": {
        "table": "track_artist",
        "parent_column": "track_id",
        "parent_table": "track",
        "parent_id_column": "track_id",
        "link_id_column": "track_artist_id",
    },
}

_ORDERED_CHILDREN = {
    "disc": {
        "table": "disc",
        "parent_column": "release_id",
        "parent_table": "release",
        "parent_id_column": "release_id",
        "id_column": "disc_id",
        "order_column": "disc_number",
    },
    "side": {
        "table": "side",
        "parent_column": "disc_id",
        "parent_table": "disc",
        "parent_id_column": "disc_id",
        "id_column": "side_id",
        "order_column": "position",
    },
    "track": {
        "table": "track",
        "parent_column": "side_id",
        "parent_table": "side",
        "parent_id_column": "side_id",
        "id_column": "track_id",
        "order_column": "position",
    },
}


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} must be a non-empty string")
    return value


def _optional_text(value: object, field: str) -> Optional[str]:
    if value is not None and not isinstance(value, str):
        raise ValidationError(f"{field} must be text or None")
    return value


def _positive_integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError(f"{field} must be a positive integer")
    return value


def _optional_duration(value: object, field: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValidationError(f"{field} must be a non-negative integer in milliseconds")
    return value


def _boolean_integer(value: object, field: str) -> int:
    if value is True or value == 1 and type(value) is int:
        return 1
    if value is False or value == 0 and type(value) is int:
        return 0
    raise ValidationError(f"{field} must be a Boolean")


def _optional_timestamp(value: object, field: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValidationError(f"{field} must be a UTC ISO-8601 timestamp ending in Z")
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as error:
        raise ValidationError(
            f"{field} must be a UTC ISO-8601 timestamp ending in Z"
        ) from error
    return value


def _optional_real(value: object, field: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{field} must be a number or None")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValidationError(f"{field} must be finite")
    return numeric


class CatalogService:
    """CRUD and search operations for the Vinyl Catalog V1 schema."""

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection
        self._savepoint_counter = 0

    @contextmanager
    def _atomic(self, deleting: bool = False) -> Iterator[None]:
        owns_transaction = not self.connection.in_transaction
        savepoint = ""
        if owns_transaction:
            self.connection.execute("BEGIN IMMEDIATE")
        else:
            self._savepoint_counter += 1
            savepoint = f"catalog_service_{self._savepoint_counter}"
            self.connection.execute(f"SAVEPOINT {savepoint}")

        try:
            yield
            if owns_transaction:
                self.connection.commit()
            else:
                self.connection.execute(f"RELEASE SAVEPOINT {savepoint}")
        except sqlite3.IntegrityError as error:
            self._rollback(owns_transaction, savepoint)
            message = str(error).lower()
            if "foreign key constraint failed" in message and deleting:
                raise ProtectedDeletionError(
                    "The record is still referenced by catalog data"
                ) from error
            if "foreign key constraint failed" in message:
                raise ValidationError(
                    "A referenced catalog record does not exist"
                ) from error
            if "unique constraint failed" in message or "primary key" in message:
                raise ConflictError(
                    "The operation conflicts with an existing catalog record"
                ) from error
            raise ValidationError(
                "Catalog data violates a V1 database constraint"
            ) from error
        except sqlite3.Error as error:
            self._rollback(owns_transaction, savepoint)
            raise CatalogError("The catalog database operation failed") from error
        except Exception:
            self._rollback(owns_transaction, savepoint)
            raise

    def _rollback(self, owns_transaction: bool, savepoint: str) -> None:
        if owns_transaction:
            if self.connection.in_transaction:
                self.connection.rollback()
        elif self.connection.in_transaction:
            self.connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            self.connection.execute(f"RELEASE SAVEPOINT {savepoint}")

    def _insert(self, table: str, values: Mapping[str, object]) -> None:
        columns = tuple(values)
        column_sql = ", ".join(columns)
        placeholder_sql = ", ".join("?" for _ in columns)
        self.connection.execute(
            f"INSERT INTO {table} ({column_sql}) VALUES ({placeholder_sql})",
            tuple(values[column] for column in columns),
        )

    def _update(
        self,
        table: str,
        id_column: str,
        record_id: str,
        values: Mapping[str, object],
    ) -> None:
        if not values:
            return
        assignments = ", ".join(f"{column} = ?" for column in values)
        self.connection.execute(
            f"UPDATE {table} SET {assignments} WHERE {id_column} = ?",
            tuple(values.values()) + (record_id,),
        )

    def _get(
        self, table: str, id_column: str, record_id: str, label: str
    ) -> Dict[str, object]:
        row = self.connection.execute(
            f"SELECT * FROM {table} WHERE {id_column} = ?", (record_id,)
        ).fetchone()
        if row is None:
            raise RecordNotFoundError(f"{label} not found: {record_id}")
        return dict(row)

    def _exists(self, table: str, id_column: str, record_id: str) -> bool:
        return (
            self.connection.execute(
                f"SELECT 1 FROM {table} WHERE {id_column} = ?", (record_id,)
            ).fetchone()
            is not None
        )

    def _require_exists(
        self, table: str, id_column: str, record_id: str, label: str
    ) -> None:
        if not self._exists(table, id_column, record_id):
            raise RecordNotFoundError(f"{label} not found: {record_id}")

    @staticmethod
    def _reject_unknown_fields(fields: Mapping[str, object], allowed: Sequence[str]):
        unknown = set(fields) - set(allowed)
        if unknown:
            names = ", ".join(sorted(unknown))
            raise ValidationError(f"Unsupported field(s): {names}")

    @staticmethod
    def _check_nullable_fields(
        fields: Mapping[str, object], names: Sequence[str]
    ) -> None:
        for field in names:
            if field in fields:
                _optional_text(fields[field], field)

    # Catalog metadata

    def get_catalog_metadata(self) -> Dict[str, object]:
        row = self.connection.execute("SELECT * FROM catalog").fetchone()
        if row is None:
            raise CatalogError("Catalog metadata is missing")
        return dict(row)

    def update_catalog_name(self, catalog_name: str) -> Dict[str, object]:
        values = {
            "catalog_name": _required_text(catalog_name, "catalog_name"),
            "updated_at": utc_timestamp(),
        }
        with self._atomic():
            row = self.connection.execute(
                "SELECT catalog_id FROM catalog"
            ).fetchone()
            if row is None:
                raise CatalogError("Catalog metadata is missing")
            self._update("catalog", "catalog_id", row["catalog_id"], values)
        return self.get_catalog_metadata()

    # Artist

    def create_artist(
        self,
        canonical_name: str,
        artist_type: str,
        *,
        sort_name: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, object]:
        values = {
            "artist_id": new_uuid(),
            "canonical_name": _required_text(canonical_name, "canonical_name"),
            "sort_name": _optional_text(sort_name, "sort_name"),
            "artist_type": _required_text(artist_type, "artist_type"),
            "notes": _optional_text(notes, "notes"),
            "created_at": utc_timestamp(),
            "updated_at": utc_timestamp(),
        }
        with self._atomic():
            self._insert("artist", values)
        return self.get_artist(values["artist_id"])

    def get_artist(self, artist_id: str) -> Dict[str, object]:
        return self._get("artist", "artist_id", artist_id, "Artist")

    def find_artists_by_name(self, canonical_name: str) -> List[Dict[str, object]]:
        name = _required_text(canonical_name, "canonical_name")
        rows = self.connection.execute(
            """
            SELECT * FROM artist
            WHERE canonical_name = ? COLLATE NOCASE
            ORDER BY canonical_name COLLATE NOCASE, artist_id
            """,
            (name,),
        ).fetchall()
        return [dict(row) for row in rows]

    def update_artist(self, artist_id: str, **fields: object) -> Dict[str, object]:
        allowed = ("canonical_name", "sort_name", "artist_type", "notes")
        self._reject_unknown_fields(fields, allowed)
        if not fields:
            return self.get_artist(artist_id)

        values = dict(fields)
        for field in ("canonical_name", "artist_type"):
            if field in values:
                values[field] = _required_text(values[field], field)
        self._check_nullable_fields(values, ("sort_name", "notes"))
        values["updated_at"] = utc_timestamp()
        with self._atomic():
            self._require_exists("artist", "artist_id", artist_id, "Artist")
            self._update("artist", "artist_id", artist_id, values)
        return self.get_artist(artist_id)

    def add_artist_alias(self, artist_id: str, alias_name: str) -> Dict[str, object]:
        alias_id = new_uuid()
        with self._atomic():
            self._require_exists("artist", "artist_id", artist_id, "Artist")
            self._insert(
                "artist_alias",
                {
                    "artist_alias_id": alias_id,
                    "artist_id": artist_id,
                    "alias_name": _required_text(alias_name, "alias_name"),
                },
            )
        return self._get("artist_alias", "artist_alias_id", alias_id, "Artist alias")

    def list_artist_aliases(self, artist_id: str) -> List[Dict[str, object]]:
        self._require_exists("artist", "artist_id", artist_id, "Artist")
        rows = self.connection.execute(
            """
            SELECT * FROM artist_alias
            WHERE artist_id = ?
            ORDER BY alias_name COLLATE NOCASE, artist_alias_id
            """,
            (artist_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def remove_artist_alias(self, artist_id: str, alias_id: str) -> None:
        with self._atomic(deleting=True):
            cursor = self.connection.execute(
                """
                DELETE FROM artist_alias
                WHERE artist_id = ? AND artist_alias_id = ?
                """,
                (artist_id, alias_id),
            )
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Artist alias not found: {alias_id}")

    def delete_artist(self, artist_id: str) -> None:
        self._delete_record("artist", "artist_id", artist_id, "Artist")

    # Album and Artist relationships

    def create_album(self, title: str) -> Dict[str, object]:
        album_id = new_uuid()
        with self._atomic():
            self._insert(
                "album",
                {"album_id": album_id, "title": _required_text(title, "title")},
            )
        return self.get_album(album_id)

    def get_album(self, album_id: str) -> Dict[str, object]:
        return self._get("album", "album_id", album_id, "Album")

    def update_album(self, album_id: str, **fields: object) -> Dict[str, object]:
        self._reject_unknown_fields(fields, ("title",))
        if not fields:
            return self.get_album(album_id)
        values = {"title": _required_text(fields["title"], "title")}
        with self._atomic():
            self._require_exists("album", "album_id", album_id, "Album")
            self._update("album", "album_id", album_id, values)
        return self.get_album(album_id)

    def delete_album(self, album_id: str) -> None:
        self._delete_record("album", "album_id", album_id, "Album")

    def _link_rows(self, kind: str, parent_id: str) -> List[Dict[str, object]]:
        config = _ARTIST_LINKS[kind]
        self._require_exists(
            config["parent_table"],
            config["parent_id_column"],
            parent_id,
            kind.title(),
        )
        rows = self.connection.execute(
            f"""
            SELECT * FROM {config['table']}
            WHERE {config['parent_column']} = ?
            ORDER BY position, artist_id
            """,
            (parent_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def _list_artist_links(
        self, kind: str, parent_id: str
    ) -> List[Dict[str, object]]:
        config = _ARTIST_LINKS[kind]
        result = []
        for link in self._link_rows(kind, parent_id):
            link["artist"] = self.get_artist(link["artist_id"])
            result.append(link)
        return result

    def _set_artist_links(
        self,
        kind: str,
        parent_id: str,
        credits: Sequence[Mapping[str, object]],
    ) -> None:
        config = _ARTIST_LINKS[kind]
        if not isinstance(credits, Sequence) or isinstance(credits, (str, bytes)):
            raise ValidationError("Artist credits must be a sequence of mappings")
        existing = self._link_rows(kind, parent_id)
        existing_by_artist = {link["artist_id"]: link for link in existing}

        normalized = []
        artist_ids = set()
        for credit in credits:
            if not isinstance(credit, Mapping):
                raise ValidationError("Each Artist credit must be a mapping")
            self._reject_unknown_fields(
                credit, ("artist_id", "role", "credited_name")
            )
            artist_id = _required_text(credit.get("artist_id"), "artist_id")
            if artist_id in artist_ids:
                raise ValidationError("An Artist may appear only once per Album or Track")
            artist_ids.add(artist_id)
            self._require_exists("artist", "artist_id", artist_id, "Artist")
            previous = existing_by_artist.get(artist_id)
            link_id = (
                previous[config["link_id_column"]]
                if previous is not None
                else new_uuid()
            )
            normalized.append({
                "artist_id": artist_id,
                "role": _optional_text(credit.get("role"), "role"),
                "credited_name": _optional_text(
                    credit.get("credited_name"), "credited_name"
                ),
                "link_id": link_id,
            })

        self.connection.execute(
            f"DELETE FROM {config['table']} WHERE {config['parent_column']} = ?",
            (parent_id,),
        )
        for position, credit in enumerate(normalized, 1):
            values = {
                config["link_id_column"]: credit["link_id"],
                config["parent_column"]: parent_id,
                "artist_id": credit["artist_id"],
                "role": credit["role"],
                "credited_name": credit["credited_name"],
                "position": position,
            }
            self._insert(config["table"], values)

    def _assign_artist(
        self,
        kind: str,
        parent_id: str,
        artist_id: str,
        role: Optional[str],
        credited_name: Optional[str],
        position: Optional[int],
    ) -> List[Dict[str, object]]:
        with self._atomic():
            current = self._link_rows(kind, parent_id)
            self._require_exists("artist", "artist_id", artist_id, "Artist")
            credits = [
                {
                    "artist_id": row["artist_id"],
                    "role": row["role"],
                    "credited_name": row["credited_name"],
                }
                for row in current
                if row["artist_id"] != artist_id
            ]
            requested_position = (
                len(credits) + 1
                if position is None
                else _positive_integer(position, "position")
            )
            if requested_position > len(credits) + 1:
                raise ValidationError("position must not exceed the next list position")
            credits.insert(
                requested_position - 1,
                {
                    "artist_id": artist_id,
                    "role": _optional_text(role, "role"),
                    "credited_name": _optional_text(credited_name, "credited_name"),
                },
            )
            self._set_artist_links(kind, parent_id, credits)
        return self._list_artist_links(kind, parent_id)

    def _remove_artist(
        self, kind: str, parent_id: str, artist_id: str
    ) -> List[Dict[str, object]]:
        with self._atomic():
            current = self._link_rows(kind, parent_id)
            credits = [
                {
                    "artist_id": row["artist_id"],
                    "role": row["role"],
                    "credited_name": row["credited_name"],
                }
                for row in current
                if row["artist_id"] != artist_id
            ]
            if len(credits) == len(current):
                raise RecordNotFoundError(
                    f"Artist {artist_id} is not assigned to this {kind.title()}"
                )
            self._set_artist_links(kind, parent_id, credits)
        return self._list_artist_links(kind, parent_id)

    def _reorder_artists(
        self, kind: str, parent_id: str, ordered_artist_ids: Sequence[str]
    ) -> List[Dict[str, object]]:
        ordered_artist_ids = self._normalize_ordered_ids(ordered_artist_ids)
        with self._atomic():
            current = self._link_rows(kind, parent_id)
            current_ids = [row["artist_id"] for row in current]
            if (
                len(ordered_artist_ids) != len(current_ids)
                or set(ordered_artist_ids) != set(current_ids)
            ):
                raise ValidationError(
                    "Reordering must include every assigned Artist exactly once"
                )
            by_id = {row["artist_id"]: row for row in current}
            credits = [
                {
                    "artist_id": artist_id,
                    "role": by_id[artist_id]["role"],
                    "credited_name": by_id[artist_id]["credited_name"],
                }
                for artist_id in ordered_artist_ids
            ]
            self._set_artist_links(kind, parent_id, credits)
        return self._list_artist_links(kind, parent_id)

    def list_album_artists(self, album_id: str) -> List[Dict[str, object]]:
        return self._list_artist_links("album", album_id)

    def set_album_artists(
        self, album_id: str, credits: Sequence[Mapping[str, object]]
    ) -> List[Dict[str, object]]:
        with self._atomic():
            self._set_artist_links("album", album_id, credits)
        return self.list_album_artists(album_id)

    def assign_artist_to_album(
        self,
        album_id: str,
        artist_id: str,
        *,
        role: Optional[str] = None,
        credited_name: Optional[str] = None,
        position: Optional[int] = None,
    ) -> List[Dict[str, object]]:
        return self._assign_artist(
            "album", album_id, artist_id, role, credited_name, position
        )

    def remove_artist_from_album(
        self, album_id: str, artist_id: str
    ) -> List[Dict[str, object]]:
        return self._remove_artist("album", album_id, artist_id)

    def reorder_album_artists(
        self, album_id: str, ordered_artist_ids: Sequence[str]
    ) -> List[Dict[str, object]]:
        return self._reorder_artists("album", album_id, ordered_artist_ids)

    def list_track_artists(self, track_id: str) -> List[Dict[str, object]]:
        return self._list_artist_links("track", track_id)

    def set_track_artists(
        self, track_id: str, credits: Sequence[Mapping[str, object]]
    ) -> List[Dict[str, object]]:
        with self._atomic():
            self._set_artist_links("track", track_id, credits)
        return self.list_track_artists(track_id)

    def assign_artist_to_track(
        self,
        track_id: str,
        artist_id: str,
        *,
        role: Optional[str] = None,
        credited_name: Optional[str] = None,
        position: Optional[int] = None,
    ) -> List[Dict[str, object]]:
        return self._assign_artist(
            "track", track_id, artist_id, role, credited_name, position
        )

    def remove_artist_from_track(
        self, track_id: str, artist_id: str
    ) -> List[Dict[str, object]]:
        return self._remove_artist("track", track_id, artist_id)

    def reorder_track_artists(
        self, track_id: str, ordered_artist_ids: Sequence[str]
    ) -> List[Dict[str, object]]:
        return self._reorder_artists("track", track_id, ordered_artist_ids)

    # Release

    def create_release(
        self, album_id: str, release_description: Optional[str] = None
    ) -> Dict[str, object]:
        release_id = new_uuid()
        description = _optional_text(release_description, "release_description")
        with self._atomic():
            self._require_exists("album", "album_id", album_id, "Album")
            self._insert(
                "release",
                {
                    "release_id": release_id,
                    "album_id": album_id,
                    "release_description": description,
                },
            )
        return self.get_release(release_id)

    def get_release(self, release_id: str) -> Dict[str, object]:
        return self._get("release", "release_id", release_id, "Release")

    def update_release(self, release_id: str, **fields: object) -> Dict[str, object]:
        allowed = ("album_id", "release_description")
        self._reject_unknown_fields(fields, allowed)
        if not fields:
            return self.get_release(release_id)
        values = dict(fields)
        if "release_description" in values:
            values["release_description"] = _optional_text(
                values["release_description"], "release_description"
            )
        with self._atomic():
            self._require_exists("release", "release_id", release_id, "Release")
            if "album_id" in values:
                self._require_exists("album", "album_id", values["album_id"], "Album")
            self._update("release", "release_id", release_id, values)
        return self.get_release(release_id)

    def list_releases(self, album_id: str) -> List[Dict[str, object]]:
        self._require_exists("album", "album_id", album_id, "Album")
        rows = self.connection.execute(
            """
            SELECT * FROM release
            WHERE album_id = ?
            ORDER BY COALESCE(release_description, '') COLLATE NOCASE, release_id
            """,
            (album_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def delete_release(self, release_id: str) -> None:
        self._delete_record("release", "release_id", release_id, "Release")

    # Playback devices

    @staticmethod
    def _device_state(record: Dict[str, object]) -> Dict[str, object]:
        record["discovered"] = bool(record["discovered"])
        record["home_assistant_paired"] = bool(record["home_assistant_paired"])
        record["music_assistant_paired"] = bool(record["music_assistant_paired"])
        record["enabled"] = bool(record["enabled"])
        record["usable"] = (
            record["enabled"]
            and record["home_assistant_paired"]
            and record["music_assistant_paired"]
        )
        if not record["discovered"]:
            record["status"] = "missing"
        elif not record["home_assistant_paired"]:
            record["status"] = "discovered"
        elif not record["music_assistant_paired"]:
            record["status"] = "needs_music_assistant"
        elif not record["enabled"]:
            record["status"] = "disabled"
        else:
            record["status"] = "ready"
        return record

    def list_playback_devices(self) -> List[Dict[str, object]]:
        rows = self.connection.execute(
            """
            SELECT * FROM playback_device
            ORDER BY COALESCE(room_name, '') COLLATE NOCASE,
                     name COLLATE NOCASE, device_id
            """
        ).fetchall()
        return [self._device_state(dict(row)) for row in rows]

    def create_playback_device(
        self,
        name: str,
        *,
        room_name: Optional[str] = None,
        home_assistant_entity_id: Optional[str] = None,
        music_assistant_player_id: Optional[str] = None,
        discovery_source: str = "manual",
        discovered: bool = True,
        home_assistant_paired: bool = False,
        music_assistant_paired: bool = False,
        enabled: bool = True,
        device_type: Optional[str] = None,
        manufacturer: Optional[str] = None,
        model: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, object]:
        if discovery_source not in {
            "manual",
            "home_assistant",
            "music_assistant",
        }:
            raise ValidationError("discovery_source must be a supported source")
        device_id = new_uuid()
        now = utc_timestamp()
        with self._atomic():
            self._insert(
                "playback_device",
                {
                    "device_id": device_id,
                    "name": _required_text(name, "name"),
                    "room_name": _optional_text(room_name, "room_name"),
                    "home_assistant_entity_id": _optional_text(
                        home_assistant_entity_id, "home_assistant_entity_id"
                    ),
                    "music_assistant_player_id": _optional_text(
                        music_assistant_player_id, "music_assistant_player_id"
                    ),
                    "discovery_source": discovery_source,
                    "discovered": _boolean_integer(discovered, "discovered"),
                    "home_assistant_paired": _boolean_integer(
                        home_assistant_paired, "home_assistant_paired"
                    ),
                    "music_assistant_paired": _boolean_integer(
                        music_assistant_paired, "music_assistant_paired"
                    ),
                    "enabled": _boolean_integer(enabled, "enabled"),
                    "device_type": _optional_text(device_type, "device_type"),
                    "manufacturer": _optional_text(manufacturer, "manufacturer"),
                    "model": _optional_text(model, "model"),
                    "notes": _optional_text(notes, "notes"),
                    "created_at": now,
                    "updated_at": now,
                },
            )
        return self.get_playback_device(device_id)

    def sync_playback_devices(
        self, discovered_devices: Sequence[Mapping[str, object]]
    ) -> List[Dict[str, object]]:
        discovered_ids = {
            device.get("home_assistant_entity_id")
            for device in discovered_devices
            if isinstance(device.get("home_assistant_entity_id"), str)
        }
        with self._atomic():
            self.connection.execute(
                """
                DELETE FROM playback_device
                WHERE home_assistant_entity_id LIKE 'media_player.owntone_%'
                """
            )
            if discovered_ids:
                placeholders = ", ".join("?" for _ in discovered_ids)
                self.connection.execute(
                    f"""
                    DELETE FROM playback_device
                    WHERE discovery_source = 'home_assistant'
                      AND home_assistant_entity_id NOT IN ({placeholders})
                    """,
                    tuple(discovered_ids),
                )
        for discovered in discovered_devices:
            entity_id = discovered.get("home_assistant_entity_id")
            if not isinstance(entity_id, str) or not entity_id:
                continue
            existing = self.connection.execute(
                """
                SELECT device_id FROM playback_device
                WHERE home_assistant_entity_id = ?
                """,
                (entity_id,),
            ).fetchone()
            values = {
                key: value
                for key, value in discovered.items()
                if key
                in {
                    "name",
                    "room_name",
                    "home_assistant_entity_id",
                    "music_assistant_player_id",
                    "discovery_source",
                    "discovered",
                    "home_assistant_paired",
                    "music_assistant_paired",
                    "device_type",
                    "manufacturer",
                    "model",
                    "notes",
                }
            }
            if existing is None:
                self.create_playback_device(**values)
            else:
                self.update_playback_device(existing["device_id"], **values)
        return self.list_playback_devices()

    def get_playback_device(self, device_id: str) -> Dict[str, object]:
        record = self._get(
            "playback_device", "device_id", device_id, "Playback device"
        )
        return self._device_state(record)

    def update_playback_device(
        self, device_id: str, **fields: object
    ) -> Dict[str, object]:
        allowed = (
            "name",
            "room_name",
            "home_assistant_entity_id",
            "music_assistant_player_id",
            "discovery_source",
            "discovered",
            "home_assistant_paired",
            "music_assistant_paired",
            "enabled",
            "device_type",
            "manufacturer",
            "model",
            "notes",
        )
        self._reject_unknown_fields(fields, allowed)
        if not fields:
            return self.get_playback_device(device_id)
        values = dict(fields)
        if "name" in values:
            values["name"] = _required_text(values["name"], "name")
        self._check_nullable_fields(
            values,
            (
                "room_name",
                "home_assistant_entity_id",
                "music_assistant_player_id",
                "device_type",
                "manufacturer",
                "model",
                "notes",
            ),
        )
        if "discovery_source" in values and values["discovery_source"] not in {
            "manual",
            "home_assistant",
            "music_assistant",
        }:
            raise ValidationError("discovery_source must be a supported source")
        for field in (
            "discovered",
            "home_assistant_paired",
            "music_assistant_paired",
            "enabled",
        ):
            if field in values:
                values[field] = _boolean_integer(values[field], field)
        values["updated_at"] = utc_timestamp()
        with self._atomic():
            self._require_exists(
                "playback_device", "device_id", device_id, "Playback device"
            )
            self._update("playback_device", "device_id", device_id, values)
        return self.get_playback_device(device_id)

    def delete_playback_device(self, device_id: str) -> None:
        self._delete_record(
            "playback_device", "device_id", device_id, "Playback device"
        )

    def save_playback_queue(
        self, entity_id: str, queue_state: Mapping[str, object]
    ) -> Dict[str, object]:
        row = self.connection.execute(
            """
            SELECT device_id FROM playback_device
            WHERE home_assistant_entity_id = ?
            """,
            (entity_id,),
        ).fetchone()
        if row is None:
            raise RecordNotFoundError(f"Playback device not found: {entity_id}")
        encoded = json.dumps(queue_state, separators=(",", ":"), sort_keys=True)
        with self._atomic():
            self._update(
                "playback_device",
                "device_id",
                row["device_id"],
                {"queue_state": encoded, "updated_at": utc_timestamp()},
            )
        return self.get_playback_device(row["device_id"])

    def list_playback_queues(self) -> Dict[str, Dict[str, object]]:
        rows = self.connection.execute(
            """
            SELECT home_assistant_entity_id, queue_state
            FROM playback_device
            WHERE home_assistant_entity_id IS NOT NULL
              AND queue_state IS NOT NULL
            """
        ).fetchall()
        queues = {}
        for row in rows:
            try:
                state = json.loads(row["queue_state"])
            except (TypeError, json.JSONDecodeError) as error:
                raise CatalogError(
                    f"Saved queue is invalid for {row['home_assistant_entity_id']}"
                ) from error
            if not isinstance(state, dict):
                raise CatalogError(
                    f"Saved queue is invalid for {row['home_assistant_entity_id']}"
                )
            queues[row["home_assistant_entity_id"]] = state
        return queues

    # Location

    def list_locations(self) -> List[Dict[str, object]]:
        rows = self.connection.execute(
            "SELECT * FROM location ORDER BY name COLLATE NOCASE, location_id"
        ).fetchall()
        return [dict(row) for row in rows]

    def create_location(
        self,
        name: str,
        location_type: str,
        *,
        description: Optional[str] = None,
    ) -> Dict[str, object]:
        location_id = new_uuid()
        with self._atomic():
            self._insert(
                "location",
                {
                    "location_id": location_id,
                    "name": _required_text(name, "name"),
                    "location_type": _required_text(location_type, "location_type"),
                    "description": _optional_text(description, "description"),
                    "created_at": utc_timestamp(),
                },
            )
        return self.get_location(location_id)

    def get_location(self, location_id: str) -> Dict[str, object]:
        return self._get("location", "location_id", location_id, "Location")

    def update_location(self, location_id: str, **fields: object) -> Dict[str, object]:
        allowed = ("name", "location_type", "description")
        self._reject_unknown_fields(fields, allowed)
        if not fields:
            return self.get_location(location_id)
        values = dict(fields)
        for field in ("name", "location_type"):
            if field in values:
                values[field] = _required_text(values[field], field)
        self._check_nullable_fields(values, ("description",))
        with self._atomic():
            self._require_exists("location", "location_id", location_id, "Location")
            if "location_type" in values:
                current = self.get_location(location_id)
                if values["location_type"] != current["location_type"]:
                    copy_count = self.connection.execute(
                        "SELECT COUNT(*) FROM copy WHERE location_id = ?",
                        (location_id,),
                    ).fetchone()[0]
                    if copy_count:
                        raise ValidationError(
                            "Reassign Copies before changing a Location's type"
                        )
            self._update("location", "location_id", location_id, values)
        return self.get_location(location_id)

    def delete_location(self, location_id: str) -> None:
        self._delete_record("location", "location_id", location_id, "Location")

    def find_location_by_name(self, name: str) -> Dict[str, object]:
        name = _required_text(name, "name")
        row = self.connection.execute(
            "SELECT * FROM location WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()
        if row is None:
            raise RecordNotFoundError(f"Location not found: {name}")
        return dict(row)

    # Copy

    def _copy_fields(
        self,
        values: Mapping[str, object],
        current: Optional[Mapping[str, object]] = None,
    ) -> Dict[str, object]:
        allowed = (
            "release_id",
            "pressing_status",
            "discogs_release_id",
            "media_grade",
            "sleeve_grade",
            "media_condition_notes",
            "sleeve_condition_notes",
            "sealed",
            "playable_status",
            "location_id",
            "loaned_to",
            "loaned_at",
            "loan_notes",
            "needs_review",
        )
        self._reject_unknown_fields(values, allowed)
        merged = {
            "release_id": None,
            "pressing_status": "unresolved",
            "discogs_release_id": None,
            "media_grade": None,
            "sleeve_grade": None,
            "media_condition_notes": None,
            "sleeve_condition_notes": None,
            "sealed": 0,
            "playable_status": "unknown",
            "location_id": None,
            "loaned_to": None,
            "loaned_at": None,
            "loan_notes": None,
            "needs_review": 0,
        }
        if current is not None:
            merged.update({field: current[field] for field in merged})
        merged.update(values)

        if merged["release_id"] is None:
            raise ValidationError("release_id is required")
        self._require_exists("release", "release_id", merged["release_id"], "Release")
        if merged["pressing_status"] not in ("unresolved", "probable", "exact"):
            raise ValidationError(
                "pressing_status must be unresolved, probable, or exact"
            )
        discogs_release_id = merged["discogs_release_id"]
        if discogs_release_id is not None and (
            isinstance(discogs_release_id, bool)
            or not isinstance(discogs_release_id, int)
            or discogs_release_id < 1
        ):
            raise ValidationError("discogs_release_id must be a positive integer")
        if discogs_release_id is not None and merged["pressing_status"] == "unresolved":
            raise ValidationError(
                "discogs_release_id may be linked only to a probable or exact pressing"
            )
        for field in ("media_grade", "sleeve_grade"):
            grade = merged[field]
            if grade is not None and grade not in ("M", "NM", "VG+", "VG", "G+", "G", "F", "P"):
                raise ValidationError(f"{field} is not an approved V1 grade")
        self._check_nullable_fields(
            merged,
            ("media_condition_notes", "sleeve_condition_notes", "loaned_to", "loan_notes"),
        )
        merged["sealed"] = _boolean_integer(merged["sealed"], "sealed")
        merged["needs_review"] = _boolean_integer(
            merged["needs_review"], "needs_review"
        )
        if merged["playable_status"] not in (
            "playable",
            "sealed",
            "do_not_play",
            "damaged",
            "unknown",
        ):
            raise ValidationError("playable_status is not an approved V1 value")
        merged["loaned_at"] = _optional_timestamp(merged["loaned_at"], "loaned_at")

        location_type = None
        if merged["location_id"] is not None:
            location = self._get(
                "location", "location_id", merged["location_id"], "Location"
            )
            location_type = location["location_type"]
        if location_type == "on_loan":
            try:
                validate_copy_loan(
                    self.connection, merged["location_id"], merged["loaned_to"]
                )
            except ValueError as error:
                raise ValidationError(str(error)) from error
        else:
            if any(
                field in values and values[field] is not None
                for field in ("loaned_to", "loaned_at", "loan_notes")
            ):
                raise ValidationError(
                    "Loan details may be set only when the Copy is On Loan"
                )
            merged["loaned_to"] = None
            merged["loaned_at"] = None
            merged["loan_notes"] = None
        return merged

    def create_copy(self, release_id: str, **fields: object) -> Dict[str, object]:
        values = self._copy_fields({"release_id": release_id, **fields})
        copy_id = new_uuid()
        with self._atomic():
            vinyl_id = allocate_next_vinyl_id(self.connection)
            self._insert("copy", {"copy_id": copy_id, "vinyl_id": vinyl_id, **values})
        return self.get_copy(copy_id)

    def get_copy(self, copy_id: str) -> Dict[str, object]:
        return self._get("copy", "copy_id", copy_id, "Copy")

    def get_copy_by_vinyl_id(self, vinyl_id: str) -> Dict[str, object]:
        row = self.connection.execute(
            "SELECT * FROM copy WHERE vinyl_id = ?", (vinyl_id,)
        ).fetchone()
        if row is None:
            raise RecordNotFoundError(f"Copy not found: {vinyl_id}")
        return dict(row)

    def update_copy(self, copy_id: str, **fields: object) -> Dict[str, object]:
        current = self.get_copy(copy_id)
        values = self._copy_fields(fields, current)
        with self._atomic():
            self._require_exists("copy", "copy_id", copy_id, "Copy")
            self._update("copy", "copy_id", copy_id, values)
        return self.get_copy(copy_id)

    def list_copies_for_release(self, release_id: str) -> List[Dict[str, object]]:
        self._require_exists("release", "release_id", release_id, "Release")
        rows = self.connection.execute(
            "SELECT * FROM copy WHERE release_id = ? ORDER BY vinyl_id, copy_id",
            (release_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def list_copies_by_location(self, location_id: str) -> List[Dict[str, object]]:
        self._require_exists("location", "location_id", location_id, "Location")
        rows = self.connection.execute(
            "SELECT * FROM copy WHERE location_id = ? ORDER BY vinyl_id, copy_id",
            (location_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def delete_copy(self, copy_id: str) -> None:
        with self._atomic(deleting=True):
            self._require_exists("copy", "copy_id", copy_id, "Copy")
            self.connection.execute("DELETE FROM image WHERE copy_id = ?", (copy_id,))
            self.connection.execute("DELETE FROM copy WHERE copy_id = ?", (copy_id,))

    # Disc, Side, and Track

    def _next_child_position(
        self, table: str, parent_column: str, parent_id: str, order_column: str
    ) -> int:
        row = self.connection.execute(
            f"SELECT COALESCE(MAX({order_column}), 0) + 1 FROM {table} "
            f"WHERE {parent_column} = ?",
            (parent_id,),
        ).fetchone()
        return row[0]

    def create_disc(
        self, release_id: str, disc_number: Optional[int] = None
    ) -> Dict[str, object]:
        disc_id = new_uuid()
        with self._atomic():
            self._require_exists("release", "release_id", release_id, "Release")
            number = (
                self._next_child_position("disc", "release_id", release_id, "disc_number")
                if disc_number is None
                else _positive_integer(disc_number, "disc_number")
            )
            self._insert(
                "disc",
                {"disc_id": disc_id, "release_id": release_id, "disc_number": number},
            )
        return self.get_disc(disc_id)

    def get_disc(self, disc_id: str) -> Dict[str, object]:
        return self._get("disc", "disc_id", disc_id, "Disc")

    def update_disc(self, disc_id: str, **fields: object) -> Dict[str, object]:
        allowed = ("release_id", "disc_number")
        self._reject_unknown_fields(fields, allowed)
        if not fields:
            return self.get_disc(disc_id)
        values = dict(fields)
        if "disc_number" in values:
            values["disc_number"] = _positive_integer(
                values["disc_number"], "disc_number"
            )
        with self._atomic():
            self._require_exists("disc", "disc_id", disc_id, "Disc")
            if "release_id" in values:
                self._require_exists("release", "release_id", values["release_id"], "Release")
            self._update("disc", "disc_id", disc_id, values)
        return self.get_disc(disc_id)

    def list_discs(self, release_id: str) -> List[Dict[str, object]]:
        self._require_exists("release", "release_id", release_id, "Release")
        rows = self.connection.execute(
            "SELECT * FROM disc WHERE release_id = ? ORDER BY disc_number, disc_id",
            (release_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def delete_disc(self, disc_id: str) -> None:
        self._delete_record("disc", "disc_id", disc_id, "Disc")

    def create_side(
        self, disc_id: str, side_label: str, position: Optional[int] = None
    ) -> Dict[str, object]:
        side_id = new_uuid()
        label = _required_text(side_label, "side_label")
        with self._atomic():
            self._require_exists("disc", "disc_id", disc_id, "Disc")
            order = (
                self._next_child_position("side", "disc_id", disc_id, "position")
                if position is None
                else _positive_integer(position, "position")
            )
            self._insert(
                "side",
                {
                    "side_id": side_id,
                    "disc_id": disc_id,
                    "side_label": label,
                    "position": order,
                },
            )
        return self.get_side(side_id)

    def get_side(self, side_id: str) -> Dict[str, object]:
        return self._get("side", "side_id", side_id, "Side")

    def update_side(self, side_id: str, **fields: object) -> Dict[str, object]:
        allowed = ("disc_id", "side_label", "position")
        self._reject_unknown_fields(fields, allowed)
        if not fields:
            return self.get_side(side_id)
        values = dict(fields)
        if "side_label" in values:
            values["side_label"] = _required_text(values["side_label"], "side_label")
        if "position" in values:
            values["position"] = _positive_integer(values["position"], "position")
        with self._atomic():
            self._require_exists("side", "side_id", side_id, "Side")
            if "disc_id" in values:
                self._require_exists("disc", "disc_id", values["disc_id"], "Disc")
            self._update("side", "side_id", side_id, values)
        return self.get_side(side_id)

    def list_sides(self, disc_id: str) -> List[Dict[str, object]]:
        self._require_exists("disc", "disc_id", disc_id, "Disc")
        rows = self.connection.execute(
            "SELECT * FROM side WHERE disc_id = ? ORDER BY position, side_id",
            (disc_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def delete_side(self, side_id: str) -> None:
        self._delete_record("side", "side_id", side_id, "Side")

    def create_track(
        self,
        side_id: str,
        title: str,
        position: Optional[int] = None,
        *,
        printed_duration_ms: Optional[int] = None,
        catalog_duration_ms: Optional[int] = None,
        catalog_duration_source: Optional[str] = None,
        verified_duration_ms: Optional[int] = None,
        transition_type: Optional[str] = None,
        transition_notes: Optional[str] = None,
    ) -> Dict[str, object]:
        track_id = new_uuid()
        values = self._track_fields(
            {
                "side_id": side_id,
                "title": title,
                "position": position,
                "printed_duration_ms": printed_duration_ms,
                "catalog_duration_ms": catalog_duration_ms,
                "catalog_duration_source": catalog_duration_source,
                "verified_duration_ms": verified_duration_ms,
                "transition_type": transition_type,
                "transition_notes": transition_notes,
            },
            creating=True,
        )
        with self._atomic():
            if values["position"] is None:
                values["position"] = self._next_child_position(
                    "track", "side_id", side_id, "position"
                )
            self._insert("track", {"track_id": track_id, **values})
        return self.get_track(track_id)

    def _track_fields(
        self,
        fields: Mapping[str, object],
        current: Optional[Mapping[str, object]] = None,
        creating: bool = False,
    ) -> Dict[str, object]:
        allowed = (
            "side_id",
            "position",
            "title",
            "printed_duration_ms",
            "catalog_duration_ms",
            "catalog_duration_source",
            "verified_duration_ms",
            "transition_type",
            "transition_notes",
        )
        self._reject_unknown_fields(fields, allowed)
        merged = {
            "side_id": None,
            "position": None,
            "title": None,
            "printed_duration_ms": None,
            "catalog_duration_ms": None,
            "catalog_duration_source": None,
            "verified_duration_ms": None,
            "transition_type": None,
            "transition_notes": None,
        }
        if current is not None:
            merged.update({key: current[key] for key in merged})
        merged.update(fields)
        if (
            current is not None
            and "catalog_duration_ms" in fields
            and "catalog_duration_source" not in fields
            and fields["catalog_duration_ms"] != current["catalog_duration_ms"]
        ):
            merged["catalog_duration_source"] = None
        if merged["side_id"] is None:
            raise ValidationError("side_id is required")
        self._require_exists("side", "side_id", merged["side_id"], "Side")
        if merged["position"] is not None:
            merged["position"] = _positive_integer(merged["position"], "position")
        elif not creating:
            raise ValidationError("position is required")
        merged["title"] = _required_text(merged["title"], "title")
        for field in (
            "printed_duration_ms",
            "catalog_duration_ms",
            "verified_duration_ms",
        ):
            merged[field] = _optional_duration(merged[field], field)
        if merged["catalog_duration_source"] not in (
            None,
            "discogs",
            "musicbrainz",
            "gemini_reviewed",
        ):
            raise ValidationError(
                "catalog_duration_source is not supported"
            )
        if merged["catalog_duration_ms"] is None:
            if merged["catalog_duration_source"] is not None:
                raise ValidationError(
                    "catalog_duration_source requires catalog_duration_ms"
                )
        elif "catalog_duration_ms" in fields and fields["catalog_duration_ms"] is None:
            merged["catalog_duration_source"] = None
        transition = merged["transition_type"]
        if transition is not None and transition not in (
            "standard_gap",
            "short_gap",
            "continuous",
            "fade",
            "spoken",
            "applause",
            "unknown",
        ):
            raise ValidationError("transition_type is not an approved V1 value")
        merged["transition_notes"] = _optional_text(
            merged["transition_notes"], "transition_notes"
        )
        return merged

    def get_track(self, track_id: str) -> Dict[str, object]:
        return self._get("track", "track_id", track_id, "Track")

    def update_track(self, track_id: str, **fields: object) -> Dict[str, object]:
        current = self.get_track(track_id)
        values = self._track_fields(fields, current)
        with self._atomic():
            self._require_exists("track", "track_id", track_id, "Track")
            self._update("track", "track_id", track_id, values)
        return self.get_track(track_id)

    def fill_missing_catalog_durations(
        self,
        release_id: str,
        durations: Mapping[str, object],
        *,
        source: str = "musicbrainz",
    ) -> List[Dict[str, object]]:
        if not isinstance(durations, Mapping):
            raise ValidationError("Track durations must be supplied as a mapping")
        normalized = {
            _required_text(track_id, "track_id"): _optional_duration(
                duration, "catalog_duration_ms"
            )
            for track_id, duration in durations.items()
        }
        normalized = {
            track_id: duration
            for track_id, duration in normalized.items()
            if duration is not None
        }
        if source not in ("musicbrainz", "gemini_reviewed"):
            raise ValidationError("Track duration source is not supported")
        updated_track_ids = []
        with self._atomic():
            self._require_exists("release", "release_id", release_id, "Release")
            for track_id, duration in normalized.items():
                row = self.connection.execute(
                    """
                    SELECT track.catalog_duration_ms
                    FROM track
                    JOIN side ON side.side_id = track.side_id
                    JOIN disc ON disc.disc_id = side.disc_id
                    WHERE track.track_id = ? AND disc.release_id = ?
                    """,
                    (track_id, release_id),
                ).fetchone()
                if row is None:
                    raise ValidationError(
                        "A duration update references a Track outside this Release"
                    )
                if row["catalog_duration_ms"] is None:
                    self.connection.execute(
                        """
                        UPDATE track
                        SET catalog_duration_ms = ?,
                            catalog_duration_source = ?
                        WHERE track_id = ? AND catalog_duration_ms IS NULL
                        """,
                        (duration, source, track_id),
                    )
                    updated_track_ids.append(track_id)
        return [self.get_track(track_id) for track_id in updated_track_ids]

    def list_tracks(self, side_id: str) -> List[Dict[str, object]]:
        self._require_exists("side", "side_id", side_id, "Side")
        rows = self.connection.execute(
            "SELECT * FROM track WHERE side_id = ? ORDER BY position, track_id",
            (side_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def delete_track(self, track_id: str) -> None:
        self._delete_record("track", "track_id", track_id, "Track")

    def _reorder_children(
        self, kind: str, parent_id: str, ordered_ids: Sequence[str]
    ) -> List[Dict[str, object]]:
        ordered_ids = self._normalize_ordered_ids(ordered_ids)
        config = _ORDERED_CHILDREN[kind]
        with self._atomic():
            self._require_exists(
                config["parent_table"],
                config["parent_id_column"],
                parent_id,
                config["parent_table"].title(),
            )
            rows = self.connection.execute(
                f"""
                SELECT {config['id_column']}, {config['order_column']}
                FROM {config['table']}
                WHERE {config['parent_column']} = ?
                """,
                (parent_id,),
            ).fetchall()
            existing_ids = {row[config["id_column"]] for row in rows}
            if len(ordered_ids) != len(existing_ids) or set(ordered_ids) != existing_ids:
                raise ValidationError(
                    "Reordering must include every child record exactly once"
                )
            if rows:
                offset = max(row[config["order_column"]] for row in rows) + len(rows) + 1
                self.connection.execute(
                    f"""
                    UPDATE {config['table']}
                    SET {config['order_column']} = {config['order_column']} + ?
                    WHERE {config['parent_column']} = ?
                    """,
                    (offset, parent_id),
                )
            for position, child_id in enumerate(ordered_ids, 1):
                self.connection.execute(
                    f"""
                    UPDATE {config['table']}
                    SET {config['order_column']} = ?
                    WHERE {config['id_column']} = ?
                    """,
                    (position, child_id),
                )
        if kind == "disc":
            return self.list_discs(parent_id)
        if kind == "side":
            return self.list_sides(parent_id)
        return self.list_tracks(parent_id)

    @staticmethod
    def _normalize_ordered_ids(ordered_ids: Sequence[str]) -> List[str]:
        if not isinstance(ordered_ids, Sequence) or isinstance(
            ordered_ids, (str, bytes)
        ):
            raise ValidationError("Ordered IDs must be a sequence of record IDs")
        normalized = [_required_text(record_id, "record ID") for record_id in ordered_ids]
        if len(set(normalized)) != len(normalized):
            raise ValidationError("An ordered list cannot contain duplicate IDs")
        return normalized

    def reorder_discs(
        self, release_id: str, ordered_disc_ids: Sequence[str]
    ) -> List[Dict[str, object]]:
        return self._reorder_children("disc", release_id, ordered_disc_ids)

    def reorder_sides(
        self, disc_id: str, ordered_side_ids: Sequence[str]
    ) -> List[Dict[str, object]]:
        return self._reorder_children("side", disc_id, ordered_side_ids)

    def reorder_tracks(
        self, side_id: str, ordered_track_ids: Sequence[str]
    ) -> List[Dict[str, object]]:
        return self._reorder_children("track", side_id, ordered_track_ids)

    # Identifier

    def _validate_identifier_reference(self, entity_type: str, entity_id: str):
        try:
            validate_identifier_target(self.connection, entity_type, entity_id)
        except ValueError as error:
            raise ValidationError(str(error)) from error

    def add_identifier(
        self,
        entity_type: str,
        entity_id: str,
        identifier_type: str,
        value: str,
        source: str,
        notes: Optional[str] = None,
    ) -> Dict[str, object]:
        identifier_id = new_uuid()
        with self._atomic():
            self._validate_identifier_reference(entity_type, entity_id)
            self._insert(
                "identifier",
                {
                    "identifier_id": identifier_id,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "identifier_type": _required_text(identifier_type, "identifier_type"),
                    "value": _required_text(value, "value"),
                    "source": _required_text(source, "source"),
                    "notes": _optional_text(notes, "notes"),
                    "created_at": utc_timestamp(),
                },
            )
        return self.get_identifier(identifier_id)

    def get_identifier(self, identifier_id: str) -> Dict[str, object]:
        return self._get("identifier", "identifier_id", identifier_id, "Identifier")

    def list_identifiers(
        self, entity_type: str, entity_id: str
    ) -> List[Dict[str, object]]:
        self._validate_identifier_reference(entity_type, entity_id)
        rows = self.connection.execute(
            """
            SELECT * FROM identifier
            WHERE entity_type = ? AND entity_id = ?
            ORDER BY created_at, identifier_id
            """,
            (entity_type, entity_id),
        ).fetchall()
        return [dict(row) for row in rows]

    def find_identifiers(
        self, identifier_type: str, value: str
    ) -> List[Dict[str, object]]:
        rows = self.connection.execute(
            """
            SELECT * FROM identifier
            WHERE identifier_type = ? AND value = ?
            ORDER BY entity_type, entity_id, identifier_id
            """,
            (identifier_type, value),
        ).fetchall()
        return [dict(row) for row in rows]

    def update_identifier(
        self, identifier_id: str, **fields: object
    ) -> Dict[str, object]:
        allowed = (
            "entity_type",
            "entity_id",
            "identifier_type",
            "value",
            "source",
            "notes",
        )
        self._reject_unknown_fields(fields, allowed)
        current = self.get_identifier(identifier_id)
        values = dict(fields)
        merged_type = values.get("entity_type", current["entity_type"])
        merged_id = values.get("entity_id", current["entity_id"])
        self._validate_identifier_reference(merged_type, merged_id)
        for field in ("identifier_type", "value", "source"):
            if field in values:
                values[field] = _required_text(values[field], field)
        self._check_nullable_fields(values, ("notes",))
        with self._atomic():
            self._require_exists(
                "identifier", "identifier_id", identifier_id, "Identifier"
            )
            self._update("identifier", "identifier_id", identifier_id, values)
        return self.get_identifier(identifier_id)

    def delete_identifier(self, identifier_id: str) -> None:
        self._delete_record(
            "identifier", "identifier_id", identifier_id, "Identifier"
        )

    # Image metadata

    def _validate_image_target(
        self, album_id: Optional[str], copy_id: Optional[str]
    ) -> Tuple[str, str]:
        if (album_id is None) == (copy_id is None):
            raise ValidationError("An Image must target exactly one Album or Copy")
        if album_id is not None:
            self._require_exists("album", "album_id", album_id, "Album")
            return "album_id", album_id
        self._require_exists("copy", "copy_id", copy_id, "Copy")
        return "copy_id", copy_id

    def _clear_primary_image(
        self, target_column: str, target_id: str, keep_image_id: Optional[str] = None
    ) -> None:
        if keep_image_id is None:
            self.connection.execute(
                f"UPDATE image SET is_primary = 0 WHERE {target_column} = ?",
                (target_id,),
            )
        else:
            self.connection.execute(
                f"""
                UPDATE image SET is_primary = 0
                WHERE {target_column} = ? AND image_id <> ?
                """,
                (target_id, keep_image_id),
            )

    def create_image(
        self,
        *,
        album_id: Optional[str] = None,
        copy_id: Optional[str] = None,
        local_file_ref: Optional[str] = None,
        external_url: Optional[str] = None,
        is_primary: bool = False,
    ) -> Dict[str, object]:
        image_id = new_uuid()
        target_column, target_id = self._validate_image_target(album_id, copy_id)
        local_ref = _optional_text(local_file_ref, "local_file_ref")
        url = _optional_text(external_url, "external_url")
        if not ((local_ref and local_ref.strip()) or (url and url.strip())):
            raise ValidationError("An Image requires local_file_ref or external_url")
        primary = _boolean_integer(is_primary, "is_primary")
        with self._atomic():
            if primary:
                self._clear_primary_image(target_column, target_id)
            self._insert(
                "image",
                {
                    "image_id": image_id,
                    "album_id": album_id,
                    "copy_id": copy_id,
                    "local_file_ref": local_ref,
                    "external_url": url,
                    "is_primary": primary,
                },
            )
        return self.get_image(image_id)

    def get_image(self, image_id: str) -> Dict[str, object]:
        return self._get("image", "image_id", image_id, "Image")

    def list_images(
        self, entity_type: str, entity_id: str
    ) -> List[Dict[str, object]]:
        if entity_type == "album":
            self._require_exists("album", "album_id", entity_id, "Album")
            column = "album_id"
        elif entity_type == "copy":
            self._require_exists("copy", "copy_id", entity_id, "Copy")
            column = "copy_id"
        else:
            raise ValidationError("Images may target only Albums or Copies")
        rows = self.connection.execute(
            f"""
            SELECT * FROM image
            WHERE {column} = ?
            ORDER BY is_primary DESC, image_id
            """,
            (entity_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def update_image(self, image_id: str, **fields: object) -> Dict[str, object]:
        allowed = (
            "album_id",
            "copy_id",
            "local_file_ref",
            "external_url",
            "is_primary",
        )
        self._reject_unknown_fields(fields, allowed)
        current = self.get_image(image_id)
        merged = dict(current)
        merged.update(fields)
        target_column, target_id = self._validate_image_target(
            merged["album_id"], merged["copy_id"]
        )
        local_ref = _optional_text(merged["local_file_ref"], "local_file_ref")
        external_url = _optional_text(merged["external_url"], "external_url")
        if not (
            (local_ref and local_ref.strip())
            or (external_url and external_url.strip())
        ):
            raise ValidationError("An Image requires local_file_ref or external_url")
        primary = _boolean_integer(merged["is_primary"], "is_primary")
        values = {
            field: merged[field]
            for field in allowed
            if field in merged
        }
        values["is_primary"] = primary
        with self._atomic():
            self._require_exists("image", "image_id", image_id, "Image")
            if primary:
                self._clear_primary_image(target_column, target_id, image_id)
            self._update("image", "image_id", image_id, values)
        return self.get_image(image_id)

    def set_primary_image(self, image_id: str) -> Dict[str, object]:
        return self.update_image(image_id, is_primary=True)

    def delete_image(self, image_id: str) -> None:
        self._delete_record("image", "image_id", image_id, "Image")

    # Audio Reference metadata

    @staticmethod
    def _validate_audio_references(
        sample_ref: Optional[str], fingerprint_ref: Optional[str]
    ) -> Tuple[Optional[str], Optional[str]]:
        sample = _optional_text(sample_ref, "sample_ref")
        fingerprint = _optional_text(fingerprint_ref, "fingerprint_ref")
        if not (
            (sample and sample.strip())
            or (fingerprint and fingerprint.strip())
        ):
            raise ValidationError("An Audio Reference needs a sample or fingerprint reference")
        return sample, fingerprint

    def create_audio_reference(
        self,
        track_id: str,
        *,
        copy_id: Optional[str] = None,
        sample_ref: Optional[str] = None,
        fingerprint_ref: Optional[str] = None,
        storage_backend: str = "local",
    ) -> Dict[str, object]:
        if storage_backend != "local":
            raise ValidationError("Only the local Audio Reference backend is enabled in V1")
        sample, fingerprint = self._validate_audio_references(
            sample_ref, fingerprint_ref
        )
        audio_reference_id = new_uuid()
        with self._atomic():
            self._require_exists("track", "track_id", track_id, "Track")
            if copy_id is not None:
                self._require_exists("copy", "copy_id", copy_id, "Copy")
            self._insert(
                "audio_reference",
                {
                    "audio_reference_id": audio_reference_id,
                    "track_id": track_id,
                    "copy_id": copy_id,
                    "storage_backend": storage_backend,
                    "sample_ref": sample,
                    "fingerprint_ref": fingerprint,
                },
            )
        return self.get_audio_reference(audio_reference_id)

    def get_audio_reference(self, audio_reference_id: str) -> Dict[str, object]:
        return self._get(
            "audio_reference",
            "audio_reference_id",
            audio_reference_id,
            "Audio Reference",
        )

    def list_audio_references(self, track_id: str) -> List[Dict[str, object]]:
        self._require_exists("track", "track_id", track_id, "Track")
        rows = self.connection.execute(
            """
            SELECT * FROM audio_reference
            WHERE track_id = ?
            ORDER BY audio_reference_id
            """,
            (track_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def update_audio_reference(
        self, audio_reference_id: str, **fields: object
    ) -> Dict[str, object]:
        allowed = (
            "track_id",
            "copy_id",
            "storage_backend",
            "sample_ref",
            "fingerprint_ref",
        )
        self._reject_unknown_fields(fields, allowed)
        current = self.get_audio_reference(audio_reference_id)
        merged = dict(current)
        merged.update(fields)
        if merged["storage_backend"] != "local":
            raise ValidationError("Only the local Audio Reference backend is enabled in V1")
        sample, fingerprint = self._validate_audio_references(
            merged["sample_ref"], merged["fingerprint_ref"]
        )
        merged["sample_ref"] = sample
        merged["fingerprint_ref"] = fingerprint
        with self._atomic():
            self._require_exists(
                "audio_reference", "audio_reference_id", audio_reference_id, "Audio Reference"
            )
            self._require_exists("track", "track_id", merged["track_id"], "Track")
            if merged["copy_id"] is not None:
                self._require_exists("copy", "copy_id", merged["copy_id"], "Copy")
            self._update(
                "audio_reference",
                "audio_reference_id",
                audio_reference_id,
                {field: merged[field] for field in allowed},
            )
        return self.get_audio_reference(audio_reference_id)

    def delete_audio_reference(self, audio_reference_id: str) -> None:
        self._delete_record(
            "audio_reference",
            "audio_reference_id",
            audio_reference_id,
            "Audio Reference",
        )

    # Identification history

    def create_identification_event(
        self,
        provider: str,
        attempted_at: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, object]:
        event_id = new_uuid()
        timestamp = utc_timestamp() if attempted_at is None else attempted_at
        timestamp = _optional_timestamp(timestamp, "attempted_at")
        with self._atomic():
            self._insert(
                "identification_event",
                {
                    "identification_event_id": event_id,
                    "provider": _required_text(provider, "provider"),
                    "attempted_at": timestamp,
                    "notes": _optional_text(notes, "notes"),
                },
            )
        return self.get_identification_event(event_id)

    def get_identification_event(self, event_id: str) -> Dict[str, object]:
        return self._get(
            "identification_event",
            "identification_event_id",
            event_id,
            "Identification Event",
        )

    def list_identification_events(
        self,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
    ) -> List[Dict[str, object]]:
        if entity_type is None and entity_id is None:
            rows = self.connection.execute(
                """
                SELECT * FROM identification_event
                ORDER BY attempted_at DESC, identification_event_id
                """
            ).fetchall()
        else:
            if entity_type is None or entity_id is None:
                raise ValidationError("entity_type and entity_id must be supplied together")
            try:
                validate_candidate_target(self.connection, entity_type, entity_id)
            except ValueError as error:
                raise ValidationError(str(error)) from error
            rows = self.connection.execute(
                """
                SELECT DISTINCT event.*
                FROM identification_event AS event
                JOIN identification_candidate AS candidate
                  ON candidate.identification_event_id = event.identification_event_id
                WHERE candidate.entity_type = ? AND candidate.entity_id = ?
                ORDER BY event.attempted_at DESC, event.identification_event_id
                """,
                (entity_type, entity_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def update_identification_event(
        self, event_id: str, **fields: object
    ) -> Dict[str, object]:
        allowed = ("provider", "attempted_at", "notes")
        self._reject_unknown_fields(fields, allowed)
        if not fields:
            return self.get_identification_event(event_id)
        values = dict(fields)
        if "provider" in values:
            values["provider"] = _required_text(values["provider"], "provider")
        if "attempted_at" in values:
            values["attempted_at"] = _optional_timestamp(
                values["attempted_at"], "attempted_at"
            )
            if values["attempted_at"] is None:
                raise ValidationError("attempted_at is required")
        self._check_nullable_fields(values, ("notes",))
        with self._atomic():
            self._require_exists(
                "identification_event",
                "identification_event_id",
                event_id,
                "Identification Event",
            )
            self._update(
                "identification_event", "identification_event_id", event_id, values
            )
        return self.get_identification_event(event_id)

    def delete_identification_event(self, event_id: str) -> None:
        self._delete_record(
            "identification_event",
            "identification_event_id",
            event_id,
            "Identification Event",
        )

    def add_identification_candidate(
        self,
        event_id: str,
        candidate_summary: str,
        *,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        provider_confidence: Optional[float] = None,
        normalized_confidence: Optional[float] = None,
    ) -> Dict[str, object]:
        if (entity_type is None) != (entity_id is None):
            raise ValidationError("entity_type and entity_id must be supplied together")
        provider_score = _optional_real(provider_confidence, "provider_confidence")
        normalized_score = _optional_real(
            normalized_confidence, "normalized_confidence"
        )
        if normalized_score is not None and not 0.0 <= normalized_score <= 1.0:
            raise ValidationError("normalized_confidence must be between 0.0 and 1.0")
        candidate_id = new_uuid()
        with self._atomic():
            self._require_exists(
                "identification_event",
                "identification_event_id",
                event_id,
                "Identification Event",
            )
            if entity_type is not None:
                try:
                    validate_candidate_target(
                        self.connection, entity_type, entity_id
                    )
                except ValueError as error:
                    raise ValidationError(str(error)) from error
            self._insert(
                "identification_candidate",
                {
                    "identification_candidate_id": candidate_id,
                    "identification_event_id": event_id,
                    "candidate_summary": _required_text(
                        candidate_summary, "candidate_summary"
                    ),
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "provider_confidence": provider_score,
                    "normalized_confidence": normalized_score,
                },
            )
        return self.get_identification_candidate(candidate_id)

    def get_identification_candidate(
        self, candidate_id: str
    ) -> Dict[str, object]:
        return self._get(
            "identification_candidate",
            "identification_candidate_id",
            candidate_id,
            "Identification Candidate",
        )

    def update_identification_candidate(
        self, candidate_id: str, **fields: object
    ) -> Dict[str, object]:
        allowed = (
            "candidate_summary",
            "entity_type",
            "entity_id",
            "provider_confidence",
            "normalized_confidence",
        )
        self._reject_unknown_fields(fields, allowed)
        if not fields:
            return self.get_identification_candidate(candidate_id)
        current = self.get_identification_candidate(candidate_id)
        merged = dict(current)
        merged.update(fields)
        if (merged["entity_type"] is None) != (merged["entity_id"] is None):
            raise ValidationError("entity_type and entity_id must be supplied together")
        if merged["entity_type"] is not None:
            try:
                validate_candidate_target(
                    self.connection, merged["entity_type"], merged["entity_id"]
                )
            except ValueError as error:
                raise ValidationError(str(error)) from error
        values = dict(fields)
        if "candidate_summary" in values:
            values["candidate_summary"] = _required_text(
                values["candidate_summary"], "candidate_summary"
            )
        if "provider_confidence" in values:
            values["provider_confidence"] = _optional_real(
                values["provider_confidence"], "provider_confidence"
            )
        if "normalized_confidence" in values:
            values["normalized_confidence"] = _optional_real(
                values["normalized_confidence"], "normalized_confidence"
            )
            score = values["normalized_confidence"]
            if score is not None and not 0.0 <= score <= 1.0:
                raise ValidationError(
                    "normalized_confidence must be between 0.0 and 1.0"
                )
        with self._atomic():
            self._require_exists(
                "identification_candidate",
                "identification_candidate_id",
                candidate_id,
                "Identification Candidate",
            )
            self._update(
                "identification_candidate",
                "identification_candidate_id",
                candidate_id,
                values,
            )
        return self.get_identification_candidate(candidate_id)

    def delete_identification_candidate(self, candidate_id: str) -> None:
        self._delete_record(
            "identification_candidate",
            "identification_candidate_id",
            candidate_id,
            "Identification Candidate",
        )

    def list_identification_candidates(
        self, event_id: str
    ) -> List[Dict[str, object]]:
        self._require_exists(
            "identification_event",
            "identification_event_id",
            event_id,
            "Identification Event",
        )
        rows = self.connection.execute(
            """
            SELECT * FROM identification_candidate
            WHERE identification_event_id = ?
            ORDER BY identification_candidate_id
            """,
            (event_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    # Complete catalog retrieval and V1 search

    def select_playback_copy(self, vinyl_id: str) -> Dict[str, object]:
        copy_record = self.get_copy_by_vinyl_id(vinyl_id)
        self.connection.execute(
            """
            INSERT INTO playback_selection (singleton, copy_id) VALUES (1, ?)
            ON CONFLICT(singleton) DO UPDATE SET copy_id = excluded.copy_id
            """,
            (copy_record["copy_id"],),
        )
        return self.get_catalog_record(copy_record["vinyl_id"])

    def get_playback_copy(self) -> Optional[Dict[str, object]]:
        row = self.connection.execute(
            """
            SELECT copy.vinyl_id FROM playback_selection
            JOIN copy ON copy.copy_id = playback_selection.copy_id
            WHERE playback_selection.singleton = 1
            """
        ).fetchone()
        return self.get_catalog_record(row["vinyl_id"]) if row else None

    def clear_playback_copy(self) -> None:
        self.connection.execute("DELETE FROM playback_selection WHERE singleton = 1")

    def match_recognition(
        self, artist: str, title: str, isrc: Optional[str] = None
    ) -> Dict[str, object]:
        def normalized(value: object) -> str:
            if not isinstance(value, str):
                return ""
            value = unicodedata.normalize("NFKC", value).casefold()
            value = value.replace("\u2018", "'").replace("\u2019", "'")
            return " ".join(value.split())

        def variants(value: object) -> set[str]:
            base = normalized(value)
            if not base:
                return set()
            values = {base}
            unqualified = re.sub(r"\s+\([1-9][0-9]*\)$", "", base).strip()
            if unqualified:
                values.add(unqualified)
            if base.startswith("the "):
                values.add(base[4:].strip())
            values.update(
                variant.replace(" & ", " and ")
                for variant in tuple(values)
            )
            values.update(
                re.sub(r"[\W_]+", " ", variant).strip()
                for variant in tuple(values)
            )
            return {variant for variant in values if variant}

        def normalized_isrc(value: object) -> str:
            if not isinstance(value, str):
                return ""
            return re.sub(r"[^A-Z0-9]", "", value.upper())

        artist_key = normalized(artist)
        title_key = normalized(title)
        isrc_key = normalized_isrc(isrc)
        session_title = re.fullmatch(
            r"(?P<base>.+?)\s+\(session\s+(?P<number>[1-9][0-9]*)\)",
            title_key,
        )
        provider_artist_keys = variants(artist)
        provider_title_keys = self._recognition_title_keys(title)
        matches = []
        for item in self.list_collection():
            record = self.get_catalog_record(item["vinyl_id"])
            album = record["album"]
            artist_keys = {
                normalized(link.get("credited_name"))
                for link in album.get("artists", [])
                if isinstance(link, dict)
            }
            artist_record = album.get("artists", [])
            for link in artist_record:
                if isinstance(link, dict) and isinstance(link.get("artist"), dict):
                    artist = link["artist"]
                    artist_keys.add(normalized(artist.get("canonical_name")))
                    artist_keys.update(
                        normalized(alias.get("alias_name"))
                        for alias in artist.get("aliases", [])
                        if isinstance(alias, dict)
                    )
            artist_keys.discard("")
            comparable_artist_keys = set().union(*(variants(key) for key in artist_keys))
            matching_isrc = isrc_key and any(
                identifier.get("identifier_type") == "isrc"
                and normalized_isrc(identifier.get("value")) == isrc_key
                for disc in record.get("discs", [])
                for side in disc.get("sides", [])
                for track in side.get("tracks", [])
                for identifier in track.get("identifiers", [])
                if isinstance(identifier, dict)
            )
            artist_score = (
                10
                if artist_key in comparable_artist_keys
                else 5
                if provider_artist_keys.intersection(comparable_artist_keys)
                else 0
            )
            if not matching_isrc and not artist_score:
                continue
            matching_track_titles = [
                track.get("title")
                for disc in record.get("discs", [])
                for side in disc.get("sides", [])
                for track in side.get("tracks", [])
                if isinstance(track, dict)
            ]
            catalog_title_keys = {normalized(value) for value in matching_track_titles}
            direct_title_match = title_key in catalog_title_keys or (
                session_title is not None
                and session_title.group("base").strip() in catalog_title_keys
            )
            normalized_title_match = any(
                self._recognition_title_keys(value).intersection(provider_title_keys)
                for value in matching_track_titles
            )
            if matching_isrc:
                matches.append((1000, record))
            elif normalized_title_match:
                matches.append((artist_score + (10 if direct_title_match else 5), record))
        if len(matches) == 1:
            return {
                "status": "exact" if matches[0][0] >= 20 else "probable",
                "record": matches[0][1],
                "matching_vinyl_ids": [matches[0][1]["copy"]["vinyl_id"]],
            }
        if matches:
            best_score = max(score for score, _record in matches)
            best = [record for score, record in matches if score == best_score]
            if len(best) == 1:
                return {
                    "status": "probable",
                    "record": best[0],
                    "matching_vinyl_ids": [best[0]["copy"]["vinyl_id"]],
                }
            return {
                "status": "ambiguous",
                "record": None,
                "matching_vinyl_ids": [
                    record["copy"]["vinyl_id"] for _score, record in matches
                ],
            }
        return {"status": "unresolved", "record": None, "matching_vinyl_ids": []}

    @staticmethod
    def _recognition_title_keys(value: object) -> set[str]:
        if not isinstance(value, str):
            return set()
        normalized_value = " ".join(
            unicodedata.normalize("NFKC", value).casefold().split()
        ).replace("\u2018", "'").replace("\u2019", "'")
        keys = {normalized_value}
        qualified = re.fullmatch(r"(?P<base>.+?)\s+\([^)]+\)", normalized_value)
        if qualified:
            keys.add(qualified.group("base").strip())
        expanded = set(keys)
        expanded.update(value.replace(" & ", " and ") for value in tuple(keys))
        expanded.update(re.sub(r"[\W_]+", " ", value).strip() for value in tuple(keys))
        return {value for value in expanded if value}

    def _identifiers_for(self, entity_type: str, entity_id: str):
        rows = self.connection.execute(
            """
            SELECT * FROM identifier
            WHERE entity_type = ? AND entity_id = ?
            ORDER BY created_at, identifier_id
            """,
            (entity_type, entity_id),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_catalog_record(self, vinyl_id: str) -> Dict[str, object]:
        copy_record = self.get_copy_by_vinyl_id(vinyl_id)
        location = (
            self.get_location(copy_record["location_id"])
            if copy_record["location_id"] is not None
            else None
        )
        copy_record["images"] = self.list_images("copy", copy_record["copy_id"])

        release = self.get_release(copy_record["release_id"])
        release["identifiers"] = self._identifiers_for("release", release["release_id"])

        album = self.get_album(release["album_id"])
        album["identifiers"] = self._identifiers_for("album", album["album_id"])
        album["images"] = self.list_images("album", album["album_id"])
        album_artists = self.list_album_artists(album["album_id"])
        for link in album_artists:
            artist = link["artist"]
            artist["identifiers"] = self._identifiers_for("artist", artist["artist_id"])
        album["artists"] = album_artists

        discs = self.list_discs(release["release_id"])
        for disc in discs:
            sides = self.list_sides(disc["disc_id"])
            for side in sides:
                side["identifiers"] = self._identifiers_for("side", side["side_id"])
                tracks = self.list_tracks(side["side_id"])
                for track in tracks:
                    track["identifiers"] = self._identifiers_for(
                        "track", track["track_id"]
                    )
                    track["artists"] = self.list_track_artists(track["track_id"])
                    for link in track["artists"]:
                        artist = link["artist"]
                        artist["identifiers"] = self._identifiers_for(
                            "artist", artist["artist_id"]
                        )
                    track["audio_references"] = self.list_audio_references(
                        track["track_id"]
                    )
                side["tracks"] = tracks
            disc["sides"] = sides

        return {
            "copy": copy_record,
            "location": location,
            "release": release,
            "album": album,
            "discs": discs,
        }

    def list_collection(self) -> List[Dict[str, object]]:
        rows = self.connection.execute(
            """
            SELECT
                copy.copy_id,
                copy.vinyl_id,
                copy.needs_review,
                copy.pressing_status,
                copy.discogs_release_id,
                copy.media_grade,
                copy.sleeve_grade,
                copy.location_id,
                location.name AS location_name,
                release.release_id,
                release.release_description,
                album.album_id,
                album.title AS album_title,
                (
                    SELECT COALESCE(
                        image.external_url,
                        '/api/images/' || image.image_id || '/content'
                    )
                    FROM image
                    WHERE image.album_id = album.album_id
                      AND (
                          image.external_url IS NOT NULL
                          OR image.local_file_ref IS NOT NULL
                      )
                    ORDER BY image.is_primary DESC, image.image_id
                    LIMIT 1
                ) AS cover_art_url
            FROM copy
            JOIN release ON release.release_id = copy.release_id
            JOIN album ON album.album_id = release.album_id
            LEFT JOIN location ON location.location_id = copy.location_id
            ORDER BY album.title COLLATE NOCASE, copy.vinyl_id
            """
        ).fetchall()
        items = [dict(row) for row in rows]
        album_ids = list(dict.fromkeys(item["album_id"] for item in items))
        if not album_ids:
            return items

        placeholders = ",".join("?" for _ in album_ids)
        artist_rows = self.connection.execute(
            f"""
            SELECT
                album_artist.album_id,
                COALESCE(NULLIF(album_artist.credited_name, ''), artist.canonical_name)
                    AS artist_name
            FROM album_artist
            JOIN artist ON artist.artist_id = album_artist.artist_id
            WHERE album_artist.album_id IN ({placeholders})
            ORDER BY album_artist.album_id, album_artist.position
            """,
            album_ids,
        ).fetchall()
        artists_by_album: Dict[str, List[str]] = {}
        for artist_row in artist_rows:
            artists_by_album.setdefault(artist_row["album_id"], []).append(
                artist_row["artist_name"]
            )

        for item in items:
            item["artist_names"] = ", ".join(
                artists_by_album.get(item["album_id"], [])
            )
            description = item["release_description"]
            year = re.search(
                r"(?<!\d)(?:18|19|20)\d{2}(?!\d)",
                description if isinstance(description, str) else "",
            )
            item["release_year"] = int(year.group()) if year else None
        return items

    def search_albums_by_title(self, query: str) -> List[Dict[str, object]]:
        query = _required_text(query, "title query")
        rows = self.connection.execute(
            """
            SELECT * FROM album
            WHERE title LIKE ? COLLATE NOCASE
            ORDER BY title COLLATE NOCASE, album_id
            """,
            ("%" + query + "%",),
        ).fetchall()
        return [dict(row) for row in rows]

    def search_artists_by_name(self, query: str) -> List[Dict[str, object]]:
        query = _required_text(query, "artist query")
        pattern = "%" + query + "%"
        rows = self.connection.execute(
            """
            SELECT DISTINCT artist.*
            FROM artist
            LEFT JOIN artist_alias
                ON artist_alias.artist_id = artist.artist_id
            WHERE artist.canonical_name LIKE ? COLLATE NOCASE
               OR artist_alias.alias_name LIKE ? COLLATE NOCASE
            ORDER BY artist.canonical_name COLLATE NOCASE, artist.artist_id
            """,
            (pattern, pattern),
        ).fetchall()
        return [dict(row) for row in rows]

    def search_identifiers(
        self, identifier_type: str, value: str
    ) -> List[Dict[str, object]]:
        return self.find_identifiers(identifier_type, value)

    def _delete_record(
        self, table: str, id_column: str, record_id: str, label: str
    ) -> None:
        with self._atomic(deleting=True):
            self._require_exists(table, id_column, record_id, label)
            self.connection.execute(
                f"DELETE FROM {table} WHERE {id_column} = ?", (record_id,)
            )
