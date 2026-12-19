import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from vinyl_catalog.database import (
    allocate_next_vinyl_id,
    database_connection,
    open_database,
    validate_candidate_target,
    validate_copy_loan,
    validate_identifier_target,
)


EXPECTED_TABLES = {
    "catalog",
    "artist",
    "artist_alias",
    "album",
    "album_artist",
    "release",
    "location",
    "copy",
    "playback_selection",
    "playback_device",
    "vinyl_id_sequence",
    "disc",
    "side",
    "track",
    "track_artist",
    "identifier",
    "image",
    "audio_reference",
    "identification_event",
    "identification_candidate",
}

EXPECTED_EXPLICIT_INDEXES = {
    "idx_artist_canonical_name",
    "idx_album_artist_artist_id",
    "idx_release_album_id",
    "idx_copy_release_id",
    "idx_copy_location_id",
    "idx_track_artist_artist_id",
    "idx_identifier_entity",
    "idx_identifier_value",
    "idx_image_album_id",
    "idx_image_copy_id",
    "idx_image_album_primary",
    "idx_image_copy_primary",
    "idx_audio_reference_track_id",
    "idx_audio_reference_copy_id",
    "idx_identification_event_attempted_at",
    "idx_identification_candidate_event_id",
}


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "catalog.db"
        self.connection = open_database(self.database_path)

    def tearDown(self):
        self.connection.close()
        self.temporary_directory.cleanup()

    def _insert_album_release(self):
        album_id = str(uuid4())
        release_id = str(uuid4())
        self.connection.execute(
            "INSERT INTO album (album_id, title) VALUES (?, ?)",
            (album_id, "Test Album"),
        )
        self.connection.execute(
            """
            INSERT INTO release (release_id, album_id, release_description)
            VALUES (?, ?, NULL)
            """,
            (release_id, album_id),
        )
        return album_id, release_id

    def _insert_track(self, release_id):
        disc_id = str(uuid4())
        side_id = str(uuid4())
        track_id = str(uuid4())
        self.connection.execute(
            "INSERT INTO disc (disc_id, release_id, disc_number) VALUES (?, ?, 1)",
            (disc_id, release_id),
        )
        self.connection.execute(
            """
            INSERT INTO side (side_id, disc_id, side_label, position)
            VALUES (?, ?, 'A', 1)
            """,
            (side_id, disc_id),
        )
        self.connection.execute(
            """
            INSERT INTO track (
                track_id, side_id, position, title, printed_duration_ms,
                catalog_duration_ms, verified_duration_ms, transition_type,
                transition_notes
            ) VALUES (?, ?, 1, 'Test Track', NULL, NULL, NULL, NULL, NULL)
            """,
            (track_id, side_id),
        )
        return track_id

    def test_schema_upgrade_preserves_existing_copies_as_unresolved(self):
        legacy_path = Path(self.temporary_directory.name) / "legacy.db"
        legacy = sqlite3.connect(legacy_path)
        migration_path = (
            Path(__file__).parent.parent
            / "src"
            / "vinyl_catalog"
            / "migrations"
            / "001_initial.sql"
        )
        legacy.executescript(migration_path.read_text(encoding="utf-8"))
        album_id = str(uuid4())
        release_id = str(uuid4())
        copy_id = str(uuid4())
        now = "2026-12-02T00:00:00Z"
        legacy.execute(
            """
            INSERT INTO catalog (
                catalog_id, catalog_name, schema_version, created_at, updated_at
            ) VALUES (?, 'Vinyl Catalog', 1, ?, ?)
            """,
            (str(uuid4()), now, now),
        )
        legacy.execute(
            "INSERT INTO vinyl_id_sequence (sequence_key, last_allocated) VALUES ('copy_vinyl', 1)"
        )
        legacy.execute(
            "INSERT INTO album (album_id, title) VALUES (?, 'Legacy Album')",
            (album_id,),
        )
        legacy.execute(
            "INSERT INTO release (release_id, album_id) VALUES (?, ?)",
            (release_id, album_id),
        )
        disc_id = str(uuid4())
        side_id = str(uuid4())
        track_id = str(uuid4())
        legacy.execute(
            "INSERT INTO disc (disc_id, release_id, disc_number) VALUES (?, ?, 1)",
            (disc_id, release_id),
        )
        legacy.execute(
            """
            INSERT INTO side (side_id, disc_id, side_label, position)
            VALUES (?, ?, 'A', 1)
            """,
            (side_id, disc_id),
        )
        legacy.execute(
            """
            INSERT INTO track (
                track_id, side_id, position, title, catalog_duration_ms
            ) VALUES (?, ?, 1, 'Legacy Track', 181000)
            """,
            (track_id, side_id),
        )
        legacy.execute(
            """
            INSERT INTO copy (
                copy_id, vinyl_id, release_id, sealed, playable_status
            ) VALUES (?, 'VINYL-0001', ?, 0, 'unknown')
            """,
            (copy_id, release_id),
        )
        legacy.execute("PRAGMA user_version = 1")
        legacy.commit()
        legacy.close()

        upgraded = open_database(legacy_path)
        try:
            copy = upgraded.execute(
                "SELECT pressing_status, discogs_release_id FROM copy WHERE copy_id = ?",
                (copy_id,),
            ).fetchone()
            self.assertEqual(copy["pressing_status"], "unresolved")
            self.assertIsNone(copy["discogs_release_id"])
            self.assertEqual(upgraded.execute("PRAGMA user_version").fetchone()[0], 9)
            track = upgraded.execute(
                """
                SELECT catalog_duration_ms, catalog_duration_source
                FROM track WHERE track_id = ?
                """,
                (track_id,),
            ).fetchone()
            self.assertEqual(track["catalog_duration_ms"], 181000)
            self.assertIsNone(track["catalog_duration_source"])
        finally:
            upgraded.close()

    def _insert_copy(
        self,
        release_id,
        vinyl_id,
        *,
        location_id=None,
        media_grade=None,
        sleeve_grade=None,
        sealed=0,
        playable_status="unknown",
        loaned_to=None,
    ):
        copy_id = str(uuid4())
        self.connection.execute(
            """
            INSERT INTO copy (
                copy_id, vinyl_id, release_id, media_grade, sleeve_grade,
                media_condition_notes, sleeve_condition_notes, sealed,
                playable_status, location_id, loaned_to, loaned_at, loan_notes
            ) VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, NULL, NULL)
            """,
            (
                copy_id,
                vinyl_id,
                release_id,
                media_grade,
                sleeve_grade,
                sealed,
                playable_status,
                location_id,
                loaned_to,
            ),
        )
        return copy_id

    def test_initial_migration_creates_expected_schema_and_seeds(self):
        tables = {
            row["name"]
            for row in self.connection.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                """
            )
        }
        self.assertEqual(tables, EXPECTED_TABLES)

        indexes = {
            row["name"]
            for row in self.connection.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'index' AND sql IS NOT NULL
                """
            )
        }
        self.assertEqual(indexes, EXPECTED_EXPLICIT_INDEXES)

        self.assertEqual(
            self.connection.execute("PRAGMA user_version").fetchone()[0], 9
        )
        catalogs = self.connection.execute(
            "SELECT catalog_id, catalog_name, schema_version, created_at, updated_at "
            "FROM catalog"
        ).fetchall()
        self.assertEqual(len(catalogs), 1)
        self.assertEqual(catalogs[0]["catalog_name"], "Vinyl Catalog")
        self.assertEqual(catalogs[0]["schema_version"], 9)
        self.assertRegex(catalogs[0]["catalog_id"], r"^[0-9a-f-]{36}$")
        self.assertTrue(catalogs[0]["created_at"].endswith("Z"))
        self.assertTrue(catalogs[0]["updated_at"].endswith("Z"))

        locations = {
            row["name"]: row["location_type"]
            for row in self.connection.execute(
                "SELECT name, location_type FROM location"
            )
        }
        self.assertEqual(
            locations,
            {
                "Cannon Beach Home": "home",
                "NYC Home": "home",
                "Seattle Home": "home",
                "On Loan": "on_loan",
            },
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT last_allocated FROM vinyl_id_sequence"
            ).fetchone()[0],
            0,
        )
        self.assertNotIn("temporary_capture", tables)
        self.assertEqual(self.connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)

        for table_name in EXPECTED_TABLES:
            columns = self.connection.execute(
                f"PRAGMA table_info({table_name})"
            ).fetchall()
            self.assertTrue(columns)
            self.assertTrue(
                all(column["type"].upper() != "BLOB" for column in columns),
                f"{table_name} must not contain a BLOB column",
            )

    def test_foreign_keys_are_enabled_and_invalid_references_fail(self):
        self.assertEqual(self.connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        with database_connection(self.database_path) as second_connection:
            self.assertEqual(
                second_connection.execute("PRAGMA foreign_keys").fetchone()[0], 1
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                """
                INSERT INTO release (release_id, album_id, release_description)
                VALUES (?, ?, NULL)
                """,
                (str(uuid4()), str(uuid4())),
            )

    def test_reopening_does_not_duplicate_seeds_or_reset_sequence(self):
        self.assertEqual(allocate_next_vinyl_id(self.connection), "VINYL-0001")
        original_catalog_id = self.connection.execute(
            "SELECT catalog_id FROM catalog"
        ).fetchone()[0]
        original_location_count = self.connection.execute(
            "SELECT COUNT(*) FROM location"
        ).fetchone()[0]
        self.connection.close()

        self.connection = open_database(self.database_path)
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM catalog").fetchone()[0], 1
        )
        self.assertEqual(
            self.connection.execute("SELECT catalog_id FROM catalog").fetchone()[0],
            original_catalog_id,
        )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM location").fetchone()[0],
            original_location_count,
        )
        self.assertEqual(allocate_next_vinyl_id(self.connection), "VINYL-0002")

    def test_vinyl_ids_allocate_atomically_across_connections(self):
        def allocate_one(_):
            with database_connection(self.database_path) as connection:
                return allocate_next_vinyl_id(connection)

        with ThreadPoolExecutor(max_workers=8) as executor:
            allocated = list(executor.map(allocate_one, range(16)))

        self.assertEqual(len(set(allocated)), 16)
        self.assertEqual(
            set(allocated),
            {f"VINYL-{number:04d}" for number in range(1, 17)},
        )

    def test_copy_location_grading_loan_and_deletion_preserve_vinyl_sequence(self):
        _, release_id = self._insert_album_release()
        on_loan_id = self.connection.execute(
            "SELECT location_id FROM location WHERE name = 'On Loan'"
        ).fetchone()[0]

        with self.assertRaises(ValueError):
            validate_copy_loan(self.connection, on_loan_id, None)
        validate_copy_loan(self.connection, on_loan_id, "Friend")

        first_vinyl_id = allocate_next_vinyl_id(self.connection)
        copy_id = self._insert_copy(
            release_id,
            first_vinyl_id,
            media_grade="NM",
            sleeve_grade="VG+",
            sealed=1,
            playable_status="do_not_play",
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_copy(release_id, first_vinyl_id)
        track_id = self._insert_track(release_id)
        audio_reference_id = str(uuid4())
        self.connection.execute(
            """
            INSERT INTO audio_reference (
                audio_reference_id, track_id, copy_id, sample_ref
            ) VALUES (?, ?, ?, ?)
            """,
            (audio_reference_id, track_id, copy_id, "samples/test.wav"),
        )
        image_id = str(uuid4())
        self.connection.execute(
            """
            INSERT INTO image (image_id, copy_id, local_file_ref)
            VALUES (?, ?, ?)
            """,
            (image_id, copy_id, "images/copy.jpg"),
        )

        # A nullable Location and independent sealed/playable values are valid.
        self.assertIsNone(
            self.connection.execute(
                "SELECT location_id FROM copy WHERE copy_id = ?", (copy_id,)
            ).fetchone()[0]
        )
        second_copy_id = self._insert_copy(
            release_id,
            allocate_next_vinyl_id(self.connection),
            sealed=0,
            playable_status="sealed",
        )
        self.assertEqual(
            tuple(
                self.connection.execute(
                    "SELECT sealed, playable_status FROM copy WHERE copy_id = ?",
                    (copy_id,),
                ).fetchone()
            ),
            (1, "do_not_play"),
        )
        self.assertEqual(
            tuple(
                self.connection.execute(
                    "SELECT sealed, playable_status FROM copy WHERE copy_id = ?",
                    (second_copy_id,),
                ).fetchone()
            ),
            (0, "sealed"),
        )

        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_copy(release_id, "VINYL-0003", media_grade="Excellent")
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_copy(release_id, "INVALID-0001")

        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute("DELETE FROM copy WHERE copy_id = ?", (copy_id,))
        self.connection.execute("DELETE FROM image WHERE image_id = ?", (image_id,))
        self.connection.execute("DELETE FROM copy WHERE copy_id = ?", (copy_id,))
        self.assertIsNone(
            self.connection.execute(
                "SELECT copy_id FROM audio_reference WHERE audio_reference_id = ?",
                (audio_reference_id,),
            ).fetchone()[0]
        )
        self.assertEqual(allocate_next_vinyl_id(self.connection), "VINYL-0003")

    def test_loan_copy_can_be_stored_with_recipient(self):
        _, release_id = self._insert_album_release()
        location = self.connection.execute(
            "SELECT location_id FROM location WHERE name = 'On Loan'"
        ).fetchone()[0]
        validate_copy_loan(self.connection, location, "Friend")
        copy_id = self._insert_copy(
            release_id,
            allocate_next_vinyl_id(self.connection),
            location_id=location,
            loaned_to="Friend",
        )
        stored = self.connection.execute(
            "SELECT location_id, loaned_to FROM copy WHERE copy_id = ?", (copy_id,)
        ).fetchone()
        self.assertEqual(stored["location_id"], location)
        self.assertEqual(stored["loaned_to"], "Friend")

    def test_track_timing_and_transition_constraints(self):
        _, release_id = self._insert_album_release()
        track_id = self._insert_track(release_id)
        self.assertEqual(
            tuple(
                self.connection.execute(
                    """
                    SELECT printed_duration_ms, catalog_duration_ms,
                           catalog_duration_source, verified_duration_ms
                    FROM track WHERE track_id = ?
                    """,
                    (track_id,),
                ).fetchone()
            ),
            (None, None, None, None),
        )

        self.connection.execute(
            """
            UPDATE track
            SET printed_duration_ms = 182000,
                catalog_duration_ms = 183000,
                catalog_duration_source = 'discogs',
                verified_duration_ms = 184000,
                transition_type = 'continuous'
            WHERE track_id = ?
            """,
            (track_id,),
        )
        row = self.connection.execute(
            """
            SELECT verified_duration_ms, transition_type, catalog_duration_source
            FROM track WHERE track_id = ?
            """,
            (track_id,),
        ).fetchone()
        self.assertEqual(row["verified_duration_ms"], 184000)
        self.assertEqual(row["transition_type"], "continuous")
        self.assertEqual(row["catalog_duration_source"], "discogs")

        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE track SET transition_type = 'unknown-value' WHERE track_id = ?",
                (track_id,),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE track SET catalog_duration_source = 'unknown' WHERE track_id = ?",
                (track_id,),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE track SET verified_duration_ms = -1 WHERE track_id = ?",
                (track_id,),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE track SET verified_duration_ms = 1.5 WHERE track_id = ?",
                (track_id,),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE track SET position = 1.5 WHERE track_id = ?",
                (track_id,),
            )

    def test_image_audio_and_identification_constraints(self):
        album_id, release_id = self._insert_album_release()
        track_id = self._insert_track(release_id)
        local_image_id = str(uuid4())
        external_image_id = str(uuid4())
        self.connection.execute(
            """
            INSERT INTO image (image_id, album_id, local_file_ref, is_primary)
            VALUES (?, ?, ?, 1)
            """,
            (local_image_id, album_id, "images/album.jpg"),
        )
        self.connection.execute(
            """
            INSERT INTO image (image_id, album_id, external_url)
            VALUES (?, ?, ?)
            """,
            (external_image_id, album_id, "https://example.invalid/cover.jpg"),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                """
                INSERT INTO image (image_id, album_id, local_file_ref, is_primary)
                VALUES (?, ?, ?, 1)
                """,
                (str(uuid4()), album_id, "images/another.jpg"),
            )
        copy_id = self._insert_copy(
            release_id, allocate_next_vinyl_id(self.connection)
        )
        self.connection.execute(
            """
            INSERT INTO image (image_id, copy_id, local_file_ref, is_primary)
            VALUES (?, ?, ?, 1)
            """,
            (str(uuid4()), copy_id, "images/copy.jpg"),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                """
                INSERT INTO image (image_id, copy_id, local_file_ref, is_primary)
                VALUES (?, ?, ?, 1)
                """,
                (str(uuid4()), copy_id, "images/another-copy.jpg"),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "INSERT INTO image (image_id, album_id) VALUES (?, ?)",
                (str(uuid4()), album_id),
            )

        audio_refs = (
            (str(uuid4()), track_id, "samples/retained.wav", None),
            (str(uuid4()), track_id, None, "fingerprints/track.ref"),
            (str(uuid4()), track_id, "samples/other.wav", "fingerprints/other.ref"),
        )
        self.connection.executemany(
            """
            INSERT INTO audio_reference (
                audio_reference_id, track_id, sample_ref, fingerprint_ref
            ) VALUES (?, ?, ?, ?)
            """,
            audio_refs,
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM audio_reference"
            ).fetchone()[0],
            3,
        )
        self.assertEqual(
            {
                row["storage_backend"]
                for row in self.connection.execute(
                    "SELECT DISTINCT storage_backend FROM audio_reference"
                )
            },
            {"local"},
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "INSERT INTO audio_reference (audio_reference_id, track_id) VALUES (?, ?)",
                (str(uuid4()), track_id),
            )

        event_id = str(uuid4())
        self.connection.execute(
            """
            INSERT INTO identification_event (
                identification_event_id, provider, attempted_at
            ) VALUES (?, 'test-provider', '2026-01-01T00:00:00Z')
            """,
            (event_id,),
        )
        self.assertEqual(
            self.connection.execute(
                """
                SELECT COUNT(*) FROM identification_candidate
                WHERE identification_event_id = ?
                """,
                (event_id,),
            ).fetchone()[0],
            0,
        )
        self.connection.execute(
            """
            INSERT INTO identification_candidate (
                identification_candidate_id, identification_event_id,
                candidate_summary, provider_confidence, normalized_confidence
            ) VALUES (?, ?, 'Candidate without resolved entity', 0.75, 0.8)
            """,
            (str(uuid4()), event_id),
        )
        self.connection.execute(
            """
            INSERT INTO identification_candidate (
                identification_candidate_id, identification_event_id,
                candidate_summary, entity_type, entity_id
            ) VALUES (?, ?, 'Matched Album candidate', 'album', ?)
            """,
            (str(uuid4()), event_id, album_id),
        )
        self.assertEqual(
            self.connection.execute(
                """
                SELECT COUNT(*) FROM identification_candidate
                WHERE identification_event_id = ?
                """,
                (event_id,),
            ).fetchone()[0],
            2,
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                """
                INSERT INTO identification_candidate (
                    identification_candidate_id, identification_event_id,
                    candidate_summary, entity_type
                ) VALUES (?, ?, 'Invalid partial reference', 'track')
                """,
                (str(uuid4()), event_id),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                """
                INSERT INTO identification_candidate (
                    identification_candidate_id, identification_event_id,
                    candidate_summary, normalized_confidence
                ) VALUES (?, ?, 'Invalid confidence', 1.1)
                """,
                (str(uuid4()), event_id),
            )

        image_columns = {
            row["name"] for row in self.connection.execute("PRAGMA table_info(image)")
        }
        self.assertNotIn("image_blob", image_columns)
        self.assertNotIn("temporary_capture", EXPECTED_TABLES)

    def test_identifier_target_validation_is_application_level(self):
        album_id, _ = self._insert_album_release()
        validate_identifier_target(self.connection, "album", album_id)
        with self.assertRaises(ValueError):
            validate_identifier_target(self.connection, "album", str(uuid4()))
        with self.assertRaises(ValueError):
            validate_identifier_target(self.connection, "copy", str(uuid4()))
        validate_candidate_target(self.connection, "album", album_id)
        with self.assertRaises(ValueError):
            validate_candidate_target(self.connection, "track", str(uuid4()))


if __name__ == "__main__":
    unittest.main()
