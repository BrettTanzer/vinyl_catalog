import tempfile
import unittest
from pathlib import Path

from vinyl_catalog.database import open_database
from vinyl_catalog.service import (
    CatalogService,
    ProtectedDeletionError,
    RecordNotFoundError,
    ValidationError,
)


class CatalogServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "catalog.db"
        self.connection = open_database(self.database_path)
        self.service = CatalogService(self.connection)

    def tearDown(self):
        self.connection.close()
        self.temporary_directory.cleanup()

    def _catalog_tree(self):
        artist = self.service.create_artist("The Example Band", "group")
        album = self.service.create_album("Example Album")
        self.service.assign_artist_to_album(
            album["album_id"],
            artist["artist_id"],
            role="primary",
            credited_name="Example Band",
        )
        release = self.service.create_release(album["album_id"], "Original pressing")
        copy = self.service.create_copy(release["release_id"])
        disc = self.service.create_disc(release["release_id"])
        side = self.service.create_side(disc["disc_id"], "A")
        track = self.service.create_track(
            side["side_id"],
            "First Track",
            printed_duration_ms=181000,
            verified_duration_ms=180500,
            transition_type="continuous",
        )
        self.service.assign_artist_to_track(
            track["track_id"], artist["artist_id"], role="performer"
        )
        return artist, album, release, copy, disc, side, track

    def test_build_retrieve_and_reopen_complete_catalog_record(self):
        artist, album, release, copy, disc, side, track = self._catalog_tree()
        self.service.add_identifier(
            "album", album["album_id"], "musicbrainz", "mbid-example", "MusicBrainz"
        )
        self.service.add_identifier(
            "track", track["track_id"], "isrc", "USAAA0000001", "label"
        )

        self.service.create_audio_reference(
            track["track_id"],
            copy_id=copy["copy_id"],
            sample_ref="audio/track-sample.wav",
            fingerprint_ref="fingerprints/track.fp",
        )
        self.service.create_image(
            album_id=album["album_id"],
            local_file_ref="images/album-front.jpg",
            is_primary=True,
        )

        result = self.service.get_catalog_record(copy["vinyl_id"])
        self.assertEqual(result["copy"]["vinyl_id"], "VINYL-0001")
        self.assertEqual(result["album"]["title"], "Example Album")
        self.assertEqual(result["album"]["artists"][0]["artist"]["artist_id"], artist["artist_id"])
        self.assertEqual(result["discs"][0]["disc_id"], disc["disc_id"])
        self.assertEqual(result["discs"][0]["sides"][0]["side_id"], side["side_id"])
        result_track = result["discs"][0]["sides"][0]["tracks"][0]
        self.assertEqual(result_track["track_id"], track["track_id"])
        self.assertEqual(result_track["printed_duration_ms"], 181000)
        self.assertEqual(result_track["artists"][0]["artist"]["artist_id"], artist["artist_id"])
        self.assertEqual(len(result_track["audio_references"]), 1)
        self.assertEqual(result["album"]["identifiers"][0]["value"], "mbid-example")

        self.connection.close()
        self.connection = open_database(self.database_path)
        self.service = CatalogService(self.connection)
        self.assertEqual(
            self.service.get_copy_by_vinyl_id("VINYL-0001")["copy_id"],
            copy["copy_id"],
        )

    def test_recognition_resolves_unique_copy_without_playback_selection(self):
        _, _, _, copy, _, _, _ = self._catalog_tree()

        exact = self.service.match_recognition("The Example Band", "First Track")

        self.assertEqual(exact["status"], "exact")
        self.assertEqual(exact["record"]["copy"]["vinyl_id"], copy["vinyl_id"])
        self.assertEqual(exact["matching_vinyl_ids"], [copy["vinyl_id"]])
        self.assertEqual(
            self.service.match_recognition("The Example Band", "Missing Track")["status"],
            "unresolved",
        )

    def test_recognition_accepts_provider_session_qualifier_for_album_match(self):
        artist, _, _, copy, disc, _, _ = self._catalog_tree()
        second_side = self.service.create_side(disc["disc_id"], "B")
        friends_one = self.service.create_track(second_side["side_id"], "Friends")
        self.service.assign_artist_to_track(
            friends_one["track_id"], artist["artist_id"], role="primary"
        )

        exact = self.service.match_recognition(
            "The Example Band", "Friends (Session 1)"
        )

        self.assertEqual(exact["status"], "exact")
        self.assertEqual(exact["record"]["copy"]["vinyl_id"], copy["vinyl_id"])

    def test_recognition_accepts_article_and_provider_mix_qualifier(self):
        artist, album, _, copy, disc, side, _ = self._catalog_tree()
        self.service.update_artist(artist["artist_id"], canonical_name="Sugarhill Gang")
        self.service.update_album(album["album_id"], title="Rapper's Delight")
        self.service.create_track(
            side["side_id"], "Rapper's Delight (Long Version)"
        )

        exact = self.service.match_recognition(
            "The Sugarhill Gang", "Rapper's Delight (4SM Mix)"
        )

        self.assertEqual(exact["status"], "probable")
        self.assertEqual(exact["record"]["copy"]["vinyl_id"], copy["vinyl_id"])

    def test_recognition_ignores_discogs_artist_disambiguation_number(self):
        artist, _, _, copy, _, _, _ = self._catalog_tree()
        self.service.update_artist(
            artist["artist_id"], canonical_name="James Taylor (2)"
        )

        exact = self.service.match_recognition(
            "James Taylor", "First Track"
        )

        self.assertEqual(exact["status"], "exact")
        self.assertEqual(exact["record"]["copy"]["vinyl_id"], copy["vinyl_id"])

    def test_recognition_returns_best_supported_copy_as_probable(self):
        artist, _, _, copy, _, _, _ = self._catalog_tree()
        album = self.service.create_album("Alternate Album")
        self.service.assign_artist_to_album(
            album["album_id"], artist["artist_id"], role="primary",
            credited_name="Example Band",
        )
        release = self.service.create_release(album["album_id"], "Alternate pressing")
        self.service.create_copy(release["release_id"])
        disc = self.service.create_disc(release["release_id"])
        side = self.service.create_side(disc["disc_id"], "A")
        self.service.create_track(side["side_id"], "First Track (Live)")

        match = self.service.match_recognition(
            "The Example Band", "First Track"
        )

        self.assertEqual(match["status"], "probable")
        self.assertEqual(match["record"]["copy"]["vinyl_id"], copy["vinyl_id"])

    def test_recognition_prefers_isrc_over_provider_title_text(self):
        _, _, _, copy, _, _, track = self._catalog_tree()
        self.service.add_identifier(
            "track", track["track_id"], "isrc", "USAAA0000001", "test"
        )

        exact = self.service.match_recognition(
            "Provider Artist",
            "Provider Title (Live Version)",
            "US-AAA-00-00001",
        )

        self.assertEqual(exact["status"], "exact")
        self.assertEqual(exact["record"]["copy"]["vinyl_id"], copy["vinyl_id"])

    def test_catalog_duration_source_is_validated_and_cleared_on_value_change(self):
        _, _, _, _, _, side, track = self._catalog_tree()
        stored = self.service.update_track(
            track["track_id"],
            catalog_duration_ms=181000,
            catalog_duration_source="discogs",
        )
        self.assertEqual(stored["catalog_duration_source"], "discogs")

        changed = self.service.update_track(
            track["track_id"], catalog_duration_ms=182000
        )
        self.assertIsNone(changed["catalog_duration_source"])

        with self.assertRaises(ValidationError):
            self.service.update_track(
                track["track_id"], catalog_duration_source="unknown"
            )
        with self.assertRaises(ValidationError):
            self.service.create_track(
                side["side_id"],
                "Invalid Source Track",
                catalog_duration_source="discogs",
            )

    def test_collection_summaries_include_artists_release_year_and_cover(self):
        artist = self.service.create_artist("Nirvana", "group")
        album = self.service.create_album("Bleach")
        self.service.assign_artist_to_album(
            album["album_id"],
            artist["artist_id"],
            role="primary",
            credited_name="Nirvana",
        )
        release = self.service.create_release(
            album["album_id"], "US, 1989, SP 34, LP, Album"
        )
        location = self.service.list_locations()[0]
        self.service.create_copy(
            release["release_id"], location_id=location["location_id"]
        )
        self.service.create_image(
            album_id=album["album_id"],
            external_url="https://example.test/bleach.jpg",
            is_primary=True,
        )

        items = self.service.list_collection()

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["album_title"], "Bleach")
        self.assertEqual(items[0]["artist_names"], "Nirvana")
        self.assertEqual(items[0]["release_year"], 1989)
        self.assertEqual(items[0]["cover_art_url"], "https://example.test/bleach.jpg")
        self.assertEqual(items[0]["location_name"], location["name"])

    def test_copy_allocation_participates_in_callers_transaction(self):
        album = self.service.create_album("Rollback Album")
        release = self.service.create_release(album["album_id"])

        self.connection.execute("BEGIN")
        copy = self.service.create_copy(release["release_id"])
        self.assertEqual(copy["vinyl_id"], "VINYL-0001")
        self.connection.rollback()

        self.assertEqual(
            self.connection.execute(
                "SELECT last_allocated FROM vinyl_id_sequence"
            ).fetchone()[0],
            0,
        )
        next_copy = self.service.create_copy(release["release_id"])
        self.assertEqual(next_copy["vinyl_id"], "VINYL-0001")

    def test_copy_loan_validation_and_location_changes_clear_loan_details(self):
        album = self.service.create_album("Loan Album")
        release = self.service.create_release(album["album_id"])
        on_loan = self.service.find_location_by_name("On Loan")

        with self.assertRaises(ValidationError):
            self.service.create_copy(release["release_id"], location_id=on_loan["location_id"])
        with self.assertRaises(ValidationError):
            self.service.create_copy(release["release_id"], loaned_to="Pat")

        copy = self.service.create_copy(
            release["release_id"],
            location_id=on_loan["location_id"],
            loaned_to="Pat",
            loan_notes="Return after listening",
        )
        self.assertEqual(copy["loaned_to"], "Pat")
        home = self.service.find_location_by_name("NYC Home")
        updated = self.service.update_copy(
            copy["copy_id"], location_id=home["location_id"]
        )
        self.assertIsNone(updated["loaned_to"])
        self.assertIsNone(updated["loaned_at"])
        self.assertIsNone(updated["loan_notes"])

    def test_copy_pressing_status_defaults_and_validates_discogs_link(self):
        album = self.service.create_album("Pressing Album")
        release = self.service.create_release(album["album_id"])
        copy = self.service.create_copy(release["release_id"])
        self.assertEqual(copy["pressing_status"], "unresolved")
        self.assertIsNone(copy["discogs_release_id"])
        self.assertEqual(copy["needs_review"], 0)

        queued = self.service.update_copy(copy["copy_id"], needs_review=True)
        self.assertEqual(queued["needs_review"], 1)

        updated = self.service.update_copy(
            copy["copy_id"],
            pressing_status="probable",
            discogs_release_id=123,
        )
        self.assertEqual(updated["pressing_status"], "probable")
        self.assertEqual(updated["discogs_release_id"], 123)

        with self.assertRaises(ValidationError):
            self.service.update_copy(copy["copy_id"], pressing_status="unknown")
        unresolved_copy = self.service.create_copy(release["release_id"])
        with self.assertRaises(ValidationError):
            self.service.update_copy(
                unresolved_copy["copy_id"], discogs_release_id=124
            )
        with self.assertRaises(ValidationError):
            self.service.update_copy(copy["copy_id"], discogs_release_id=True)

    def test_artist_aliases_and_ordered_album_track_credits(self):
        first = self.service.create_artist("Alpha", "person")
        second = self.service.create_artist("Beta", "person")
        album = self.service.create_album("Credits")
        release = self.service.create_release(album["album_id"])
        disc = self.service.create_disc(release["release_id"])
        side = self.service.create_side(disc["disc_id"], "A")
        track = self.service.create_track(side["side_id"], "Duet")

        alias = self.service.add_artist_alias(first["artist_id"], "A. Artist")
        self.assertEqual(len(self.service.search_artists_by_name("A. Artist")), 1)
        self.service.set_album_artists(
            album["album_id"],
            [
                {"artist_id": first["artist_id"], "role": "primary"},
                {"artist_id": second["artist_id"], "role": "guest"},
            ],
        )
        reordered = self.service.reorder_album_artists(
            album["album_id"], [second["artist_id"], first["artist_id"]]
        )
        self.assertEqual(reordered[0]["artist_id"], second["artist_id"])
        with self.assertRaises(ValidationError):
            self.service.set_track_artists(
                track["track_id"],
                [
                    {"artist_id": first["artist_id"]},
                    {"artist_id": first["artist_id"]},
                ],
            )
        self.assertEqual(self.service.list_track_artists(track["track_id"]), [])
        self.service.remove_artist_alias(first["artist_id"], alias["artist_alias_id"])
        self.assertEqual(self.service.list_artist_aliases(first["artist_id"]), [])

    def test_images_enforce_single_primary_and_copy_delete_removes_metadata(self):
        album = self.service.create_album("Photo Album")
        release = self.service.create_release(album["album_id"])
        copy = self.service.create_copy(release["release_id"])
        first = self.service.create_image(
            album_id=album["album_id"],
            local_file_ref="images/one.jpg",
            is_primary=True,
        )
        second = self.service.create_image(
            album_id=album["album_id"],
            external_url="https://example.invalid/art.jpg",
            is_primary=True,
        )
        self.assertEqual(self.service.get_image(first["image_id"])["is_primary"], 0)
        self.assertEqual(self.service.get_image(second["image_id"])["is_primary"], 1)

        copy_image = self.service.create_image(
            copy_id=copy["copy_id"], local_file_ref="images/copy.jpg"
        )
        self.service.delete_copy(copy["copy_id"])
        with self.assertRaises(RecordNotFoundError):
            self.service.get_image(copy_image["image_id"])
        with self.assertRaises(RecordNotFoundError):
            self.service.get_copy(copy["copy_id"])

    def test_identifier_and_identification_history_operations(self):
        artist, album, release, copy, disc, side, track = self._catalog_tree()
        identifier = self.service.add_identifier(
            "track", track["track_id"], "isrc", "USAAA0000002", "manual"
        )
        self.assertEqual(
            self.service.find_identifiers("isrc", "USAAA0000002")[0]["identifier_id"],
            identifier["identifier_id"],
        )
        with self.assertRaises(ValidationError):
            self.service.add_identifier("copy", copy["copy_id"], "barcode", "x", "manual")

        event = self.service.create_identification_event("Example Provider")
        candidate = self.service.add_identification_candidate(
            event["identification_event_id"],
            "Possible track match",
            entity_type="track",
            entity_id=track["track_id"],
            provider_confidence=0.76,
            normalized_confidence=0.81,
        )
        self.assertEqual(
            self.service.list_identification_events("track", track["track_id"])[0][
                "identification_event_id"
            ],
            event["identification_event_id"],
        )
        with self.assertRaises(ValidationError):
            self.service.update_identification_candidate(
                candidate["identification_candidate_id"], normalized_confidence=1.1
            )
        with self.assertRaises(ProtectedDeletionError):
            self.service.delete_identification_event(event["identification_event_id"])
        self.service.delete_identification_candidate(
            candidate["identification_candidate_id"]
        )
        self.service.delete_identification_event(event["identification_event_id"])

    def test_restricted_deletions_and_location_management(self):
        album = self.service.create_album("Protected")
        release = self.service.create_release(album["album_id"])
        with self.assertRaises(ProtectedDeletionError):
            self.service.delete_album(album["album_id"])

        location = self.service.create_location(
            "Listening Room", "home", description="Temporary test location"
        )
        copy = self.service.create_copy(
            release["release_id"], location_id=location["location_id"]
        )
        with self.assertRaises(ProtectedDeletionError):
            self.service.delete_location(location["location_id"])
        self.service.update_location(location["location_id"], name="Record Room")
        self.assertEqual(
            self.service.find_location_by_name("Record Room")["location_id"],
            location["location_id"],
        )
        self.service.delete_copy(copy["copy_id"])
        self.service.delete_location(location["location_id"])

    def test_reordering_is_atomic_and_preserves_every_child(self):
        album = self.service.create_album("Order")
        release = self.service.create_release(album["album_id"])
        discs = [
            self.service.create_disc(release["release_id"]),
            self.service.create_disc(release["release_id"]),
        ]
        ordered = self.service.reorder_discs(
            release["release_id"], [discs[1]["disc_id"], discs[0]["disc_id"]]
        )
        self.assertEqual(
            [row["disc_id"] for row in ordered],
            [discs[1]["disc_id"], discs[0]["disc_id"]],
        )
        with self.assertRaises(ValidationError):
            self.service.reorder_discs(release["release_id"], [discs[0]["disc_id"]])
        self.assertEqual(len(self.service.list_discs(release["release_id"])), 2)

    def test_catalog_metadata_and_basic_search(self):
        metadata = self.service.get_catalog_metadata()
        updated = self.service.update_catalog_name("Brett's Records")
        self.assertEqual(updated["catalog_id"], metadata["catalog_id"])
        self.assertEqual(updated["schema_version"], 9)
        self.assertEqual(updated["catalog_name"], "Brett's Records")
        self.service.create_album("Blue Album")
        self.assertEqual(len(self.service.search_albums_by_title("blue")), 1)

    def test_update_operations_cover_catalog_entities_and_references(self):
        artist, album, release, copy, disc, side, track = self._catalog_tree()
        self.assertEqual(
            self.service.update_artist(
                artist["artist_id"], canonical_name="Updated Band"
            )["canonical_name"],
            "Updated Band",
        )
        self.assertEqual(
            self.service.update_album(album["album_id"], title="Updated Album")[
                "title"
            ],
            "Updated Album",
        )
        self.assertEqual(
            self.service.update_release(
                release["release_id"], release_description="Reissue"
            )["release_description"],
            "Reissue",
        )
        self.assertEqual(
            self.service.update_disc(disc["disc_id"], disc_number=2)["disc_number"],
            2,
        )
        self.assertEqual(
            self.service.update_side(side["side_id"], side_label="B")["side_label"],
            "B",
        )
        self.assertEqual(
            self.service.update_track(
                track["track_id"], title="Updated Track", verified_duration_ms=181500
            )["verified_duration_ms"],
            181500,
        )

        identifier = self.service.add_identifier(
            "album", album["album_id"], "discogs", "123", "manual"
        )
        self.assertEqual(
            self.service.update_identifier(
                identifier["identifier_id"], value="456"
            )["value"],
            "456",
        )
        image = self.service.create_image(
            album_id=album["album_id"], local_file_ref="images/front.jpg"
        )
        self.assertEqual(
            self.service.update_image(
                image["image_id"], external_url="https://example.invalid/front.jpg"
            )["external_url"],
            "https://example.invalid/front.jpg",
        )

        audio = self.service.create_audio_reference(
            track["track_id"], fingerprint_ref="fingerprints/old.fp"
        )
        self.assertEqual(
            self.service.update_audio_reference(
                audio["audio_reference_id"],
                fingerprint_ref="fingerprints/new.fp",
                sample_ref="audio/sample.wav",
            )["fingerprint_ref"],
            "fingerprints/new.fp",
        )
        event = self.service.create_identification_event("Provider")
        candidate = self.service.add_identification_candidate(
            event["identification_event_id"], "Candidate", provider_confidence=0.75
        )
        self.assertEqual(
            self.service.update_identification_candidate(
                candidate["identification_candidate_id"],
                candidate_summary="Updated candidate",
                normalized_confidence=0.7,
            )["normalized_confidence"],
            0.7,
        )


if __name__ == "__main__":
    unittest.main()
