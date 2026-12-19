import logging
import tempfile
import types
import unittest
from pathlib import Path
from urllib.error import URLError
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from vinyl_catalog.access_log import SelectionPollFilter
from vinyl_catalog.api import create_app
from vinyl_catalog.database import database_connection
from vinyl_catalog.debug_switch import CatalogDebugSwitch
from vinyl_catalog.service import CatalogService


class AccessLogTests(unittest.TestCase):
    def test_only_successful_selection_poll_is_filtered(self):
        log_filter = SelectionPollFilter()

        def record(method, path, status):
            return logging.LogRecord(
                "uvicorn.access", logging.INFO, "", 0, "%s %s %s %s %s",
                ("client", method, path, "1.1", status), None,
            )

        self.assertFalse(log_filter.filter(record("GET", "/api/playback/selection", 200)))
        self.assertTrue(log_filter.filter(record("GET", "/api/playback/selection", 401)))
        self.assertTrue(log_filter.filter(record("PUT", "/api/playback/selection", 200)))
        self.assertTrue(log_filter.filter(record("GET", "/api/collection", 200)))


class DebugSwitchTests(unittest.TestCase):
    def test_instance_specific_switch_controls_debug_without_restart(self):
        switch = CatalogDebugSwitch("supervisor-token", enabled=False)
        client = Mock()
        client.subscribe.return_value = (0, 1)
        client.publish.return_value.rc = 0
        with patch("vinyl_catalog.debug_switch.mqtt.Client", return_value=client):
            switch._start_client(
                "local_vinyl_catalog_preview", "Vinyl Catalog Preview",
                {"host": "mqtt", "port": 1883},
            )
        client.on_connect(client, None, {}, types.SimpleNamespace(value=0), None)
        command = "home/vinyl_catalog/local_vinyl_catalog_preview/debug/command"
        state = "home/vinyl_catalog/local_vinyl_catalog_preview/debug/state"
        availability = "home/vinyl_catalog/local_vinyl_catalog_preview/debug/availability"
        client.subscribe.assert_called_once_with(command)
        client.publish.assert_any_call(availability, "offline", retain=True)
        client.on_subscribe(client, None, 1, [types.SimpleNamespace(is_failure=False)], None)
        client.publish.assert_any_call(availability, "online", retain=True)
        self.assertEqual(logging.getLogger("uvicorn.error.catalog_debug").level, logging.INFO)
        client.on_message(client, None, types.SimpleNamespace(topic=command, payload=b"ON"))
        self.assertEqual(logging.getLogger("uvicorn.error.catalog_debug").level, logging.DEBUG)
        client.publish.assert_any_call(state, "ON", retain=True)
        client.on_message(client, None, types.SimpleNamespace(topic=command, payload=b"OFF"))
        self.assertEqual(logging.getLogger("uvicorn.error.catalog_debug").level, logging.INFO)
        client.publish.assert_any_call(state, "OFF", retain=True)
        with self.assertLogs("uvicorn.error", level="WARNING") as captured:
            client.on_message(client, None, types.SimpleNamespace(topic=command, payload=b"invalid"))
        self.assertIn("Invalid Catalog debug switch command", captured.output[0])

    def test_missing_mqtt_service_is_reported_without_secrets(self):
        switch = CatalogDebugSwitch("supervisor-secret")
        switch._supervisor_data = Mock(side_effect=URLError("broker-secret"))
        switch._stop.wait = Mock(side_effect=lambda timeout: switch._stop.set())
        with self.assertLogs("uvicorn.error", level="WARNING") as captured:
            switch._connect()
        text = "\n".join(captured.output)
        self.assertIn("debug switch unavailable", text)
        self.assertNotIn("broker-secret", text)
        self.assertNotIn("supervisor-secret", text)


class CatalogAPITests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "catalog.db"
        self.client = TestClient(create_app(self.database_path))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temporary_directory.cleanup()

    def _create_album_release(self, title="Example Album", description=None):
        album_response = self.client.post("/api/albums", json={"title": title})
        self.assertEqual(album_response.status_code, 201, album_response.text)
        album = album_response.json()
        release_response = self.client.post(
            f"/api/albums/{album['album_id']}/releases",
            json={"release_description": description},
        )
        self.assertEqual(release_response.status_code, 201, release_response.text)
        return album, release_response.json()

    def _create_copy(self, release_id, **fields):
        response = self.client.post(
            f"/api/releases/{release_id}/copies", json=fields
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_health_and_seeded_locations(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(
            health.json(),
            {"status": "ok", "database": "available", "schema_version": 9},
        )

        locations = self.client.get("/api/locations")
        self.assertEqual(locations.status_code, 200)
        self.assertEqual(
            {location["name"] for location in locations.json()},
            {
                "Cannon Beach Home",
                "NYC Home",
                "Seattle Home",
                "On Loan",
            },
        )

    def test_playback_devices_track_discovery_and_pairing_readiness(self):
        discovered = self.client.post(
            "/api/playback/devices",
            json={
                "name": "Guest Room Apple TV",
                "room_name": "Guest Room",
                "home_assistant_entity_id": "media_player.guest_room",
                "discovery_source": "home_assistant",
            },
        )
        self.assertEqual(discovered.status_code, 201, discovered.text)
        device = discovered.json()
        self.assertEqual(device["status"], "discovered")
        self.assertFalse(device["usable"])

        ha_paired = self.client.patch(
            f"/api/playback/devices/{device['device_id']}",
            json={"home_assistant_paired": True},
        ).json()
        self.assertEqual(ha_paired["status"], "needs_music_assistant")
        self.assertFalse(ha_paired["usable"])

        ready = self.client.patch(
            f"/api/playback/devices/{device['device_id']}",
            json={
                "music_assistant_paired": True,
                "music_assistant_player_id": "guest-room-player",
            },
        ).json()
        self.assertEqual(ready["status"], "ready")
        self.assertTrue(ready["usable"])

        listed = self.client.get("/api/playback/devices").json()
        self.assertEqual([item["name"] for item in listed], ["Guest Room Apple TV"])
        self.assertEqual(
            self.client.delete(
                f"/api/playback/devices/{device['device_id']}"
            ).status_code,
            204,
        )
        self.assertEqual(self.client.get("/api/playback/devices").json(), [])

    @patch("vinyl_catalog.api.discover_media_players")
    @patch("vinyl_catalog.api.set_homeview_group")
    def test_playback_devices_are_discovered_from_home_assistant(
        self, set_group, discover
    ):
        discover.return_value = [
            {
                "name": "Bedroom",
                "home_assistant_entity_id": "media_player.bedroom_bedroom",
                "music_assistant_player_id": "media_player.bedroom_bedroom",
                "discovery_source": "home_assistant",
                "discovered": True,
                "home_assistant_paired": True,
                "music_assistant_paired": True,
                "enabled": True,
                "in_homeview_group": False,
                "notes": "Ready in Home Assistant and Music Assistant.",
            },
            {
                "name": "Guest Room",
                "home_assistant_entity_id": "media_player.guest_room_guest_room",
                "music_assistant_player_id": None,
                "discovery_source": "home_assistant",
                "discovered": True,
                "home_assistant_paired": True,
                "music_assistant_paired": False,
                "enabled": True,
                "in_homeview_group": False,
                "notes": "Pair in Music Assistant to make it usable.",
            },
        ]

        response = self.client.post("/api/playback/devices/discover")
        self.assertEqual(response.status_code, 200, response.text)
        devices = response.json()
        self.assertEqual(len(devices), 2)
        self.assertEqual(
            {device["status"] for device in devices},
            {"ready", "needs_music_assistant"},
        )
        self.assertEqual(
            self.client.post("/api/playback/devices/discover").status_code, 200
        )
        self.assertEqual(len(self.client.get("/api/playback/devices").json()), 2)
        grouped = self.client.post(
            "/api/playback/group",
            json={
                "entity_id": "media_player.bedroom_bedroom",
                "joined": True,
            },
        )
        self.assertEqual(grouped.status_code, 200)
        set_group.assert_called_once_with(
            "media_player.bedroom_bedroom", True
        )

        saved = self.client.put(
            "/api/playback/device-queues",
            json={
                "entity_id": "media_player.bedroom_bedroom",
                "queue_state": {
                    "media_ids": ["spotify://track/example"],
                    "elapsed_time": 42,
                    "state": "playing",
                },
            },
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(
            self.client.get("/api/playback/device-queues").json()["queues"],
            {
                "media_player.bedroom_bedroom": {
                    "media_ids": ["spotify://track/example"],
                    "elapsed_time": 42,
                    "state": "playing",
                }
            },
        )
        own_tone = self.client.post(
            "/api/playback/devices",
            json={
                "name": "OwnTone output (Bedroom)",
                "home_assistant_entity_id": "media_player.owntone_output_bedroom",
            },
        )
        self.assertEqual(own_tone.status_code, 201)
        self.client.post("/api/playback/devices/discover")
        self.assertNotIn(
            "media_player.owntone_output_bedroom",
            {
                device["home_assistant_entity_id"]
                for device in self.client.get("/api/playback/devices").json()
            },
        )

    @patch("vinyl_catalog.api.discover_media_players")
    def test_discovery_refresh_removes_native_duplicates_and_retired_groups(self, discover):
        native = self.client.post(
            "/api/playback/devices",
            json={
                "name": "Bedroom",
                "home_assistant_entity_id": "media_player.bedroom_bedroom_2",
                "discovery_source": "home_assistant",
                "home_assistant_paired": True,
            },
        )
        self.assertEqual(native.status_code, 201)
        virtual_group = self.client.post(
            "/api/playback/devices",
            json={
                "name": "Living Room Dual",
                "home_assistant_entity_id": "media_player.living_room_dual",
                "discovery_source": "home_assistant",
                "home_assistant_paired": True,
            },
        )
        self.assertEqual(virtual_group.status_code, 201)
        discover.return_value = [
            {
                "name": "Bedroom",
                "home_assistant_entity_id": "media_player.bedroom_bedroom",
                "music_assistant_player_id": "media_player.bedroom_bedroom",
                "discovery_source": "home_assistant",
                "discovered": True,
                "home_assistant_paired": True,
                "music_assistant_paired": True,
                "enabled": True,
                "notes": "Ready.",
            }
        ]
        devices = self.client.post("/api/playback/devices/discover").json()
        self.assertEqual(
            [device["home_assistant_entity_id"] for device in devices],
            ["media_player.bedroom_bedroom"],
        )

    def test_playback_selection_tracks_live_record_and_clears_on_deletion(self):
        self.assertIsNone(self.client.get("/api/playback/selection").json()["record"])
        album, release = self._create_album_release()
        copy = self._create_copy(release["release_id"])
        disc = self.client.post(
            f"/api/releases/{release['release_id']}/discs", json={"disc_number": 1}
        ).json()
        side = self.client.post(
            f"/api/discs/{disc['disc_id']}/sides", json={"side_label": "A", "position": 1}
        ).json()
        self.client.post(
            f"/api/sides/{side['side_id']}/tracks",
            json={"title": "First", "position": 1, "catalog_duration_ms": 180000},
        )
        selected = self.client.put(
            "/api/playback/selection", json={"vinyl_id": copy["vinyl_id"]}
        )
        self.assertEqual(selected.status_code, 200, selected.text)
        self.assertEqual(selected.json()["record"]["copy"]["vinyl_id"], copy["vinyl_id"])
        self.assertEqual(
            selected.json()["record"]["discs"][0]["sides"][0]["tracks"][0][
                "catalog_duration_ms"
            ],
            180000,
        )
        self.client.patch(f"/api/albums/{album['album_id']}", json={"title": "Changed"})
        self.assertEqual(
            self.client.get("/api/playback/selection").json()["record"]["album"]["title"],
            "Changed",
        )
        invalid = self.client.put(
            "/api/playback/selection", json={"vinyl_id": "VINYL-9999"}
        )
        self.assertEqual(invalid.status_code, 404)
        self.assertEqual(
            self.client.get("/api/playback/selection").json()["record"]["copy"]["vinyl_id"],
            copy["vinyl_id"],
        )
        self.assertEqual(self.client.delete(f"/api/copies/{copy['copy_id']}").status_code, 204)
        self.assertIsNone(self.client.get("/api/playback/selection").json()["record"])
        self.assertIsNone(self.client.delete("/api/playback/selection").json()["record"])

    def test_home_assistant_ingress_and_listener_access_are_restricted(self):
        token = "test-listener-key-" + "x" * 32
        environment = {
            "VINYL_CATALOG_INGRESS_ONLY": "1",
            "VINYL_LISTENER_API_KEY": token,
        }
        with patch.dict("os.environ", environment):
            app = create_app(self.database_path)
        with TestClient(app, client=("172.30.32.2", 1234)) as supervisor:
            self.assertEqual(supervisor.get("/api/health").status_code, 200)
        with TestClient(app, client=("172.30.32.5", 1234)) as other:
            self.assertEqual(other.get("/api/health").status_code, 403)
            self.assertEqual(other.get("/api/playback/selection").status_code, 403)
            self.assertEqual(
                other.get("/api/health", headers={"X-Forwarded-For": "172.30.32.2"}).status_code,
                403,
            )
            self.assertEqual(
                other.get("/api/playback/selection", headers={"Authorization": "Bearer wrong"}).status_code,
                403,
            )
            headers = {"Authorization": f"Bearer {token}"}
            self.assertEqual(other.get("/api/playback/selection", headers=headers).status_code, 200)
            self.assertEqual(
                other.put("/api/playback/selection", headers=headers, json={"vinyl_id": "VINYL-0001"}).status_code,
                403,
            )
            self.assertEqual(other.get("/api/collection", headers=headers).status_code, 403)

    def test_invalid_listener_key_fails_configuration(self):
        for key in ("short", "x" * 31 + " ", "x" * 31 + "\n"):
            with self.subTest(key=key), patch.dict(
                "os.environ", {"VINYL_CATALOG_INGRESS_ONLY": "1", "VINYL_LISTENER_API_KEY": key}
            ), self.assertRaisesRegex(ValueError, "at least 32 URL-safe"):
                create_app(self.database_path)

    def test_lan_mode_allows_direct_catalog_access_without_supervisor_login(self):
        environment = {
            "VINYL_CATALOG_INGRESS_ONLY": "1",
            "VINYL_CATALOG_ALLOW_LAN": "1",
        }
        with patch.dict("os.environ", environment):
            app = create_app(self.database_path)
        with TestClient(app, client=("192.168.4.100", 1234)) as lan_client:
            self.assertEqual(lan_client.get("/").status_code, 200)
            self.assertEqual(lan_client.get("/api/collection").status_code, 200)

    def test_artist_album_relationship_alias_and_updates(self):
        artist_response = self.client.post(
            "/api/artists",
            json={
                "canonical_name": "The Example Band",
                "artist_type": "group",
                "sort_name": "Example Band, The",
            },
        )
        self.assertEqual(artist_response.status_code, 201, artist_response.text)
        artist = artist_response.json()
        self.assertEqual(
            self.client.get(f"/api/artists/{artist['artist_id']}").status_code, 200
        )

        alias_response = self.client.post(
            f"/api/artists/{artist['artist_id']}/aliases",
            json={"alias_name": "Example Band"},
        )
        self.assertEqual(alias_response.status_code, 201, alias_response.text)
        self.assertEqual(
            self.client.get(
                f"/api/artists/{artist['artist_id']}/aliases"
            ).json()[0]["alias_name"],
            "Example Band",
        )
        duplicate_alias = self.client.post(
            f"/api/artists/{artist['artist_id']}/aliases",
            json={"alias_name": "Example Band"},
        )
        self.assertEqual(duplicate_alias.status_code, 409)
        self.assertEqual(duplicate_alias.json()["error"]["code"], "conflict")

        album_response = self.client.post(
            "/api/albums", json={"title": "Original Title"}
        )
        self.assertEqual(album_response.status_code, 201)
        album_id = album_response.json()["album_id"]
        relationship = self.client.put(
            f"/api/albums/{album_id}/artists",
            json={
                "artists": [
                    {
                        "artist_id": artist["artist_id"],
                        "role": "primary",
                        "credited_name": "Example Band",
                    }
                ]
            },
        )
        self.assertEqual(relationship.status_code, 200, relationship.text)
        retrieved = self.client.get(f"/api/albums/{album_id}")
        self.assertEqual(retrieved.status_code, 200)
        self.assertEqual(
            retrieved.json()["artists"][0]["artist"]["canonical_name"],
            "The Example Band",
        )
        self.assertEqual(
            self.client.patch(
                f"/api/albums/{album_id}", json={"title": "Updated Title"}
            ).json()["title"],
            "Updated Title",
        )
        self.assertEqual(
            self.client.patch(
                f"/api/artists/{artist['artist_id']}",
                json={"canonical_name": "Updated Band"},
            ).json()["canonical_name"],
            "Updated Band",
        )

    def test_release_copy_creation_validation_and_location_rules(self):
        _, release = self._create_album_release(description=None)
        self.assertIsNone(release["release_description"])
        updated_release = self.client.patch(
            f"/api/releases/{release['release_id']}",
            json={"release_description": "Test pressing"},
        )
        self.assertEqual(updated_release.status_code, 200)
        self.assertEqual(
            updated_release.json()["release_description"], "Test pressing"
        )

        first = self._create_copy(release["release_id"])
        second = self._create_copy(
            release["release_id"], media_grade="NM", sleeve_grade="VG+"
        )
        self.assertEqual(first["vinyl_id"], "VINYL-0001")
        self.assertEqual(second["vinyl_id"], "VINYL-0002")
        self.assertEqual(first["pressing_status"], "unresolved")
        self.assertIsNone(first["discogs_release_id"])
        self.assertIsNone(first["location_id"])
        self.assertEqual(
            self.client.get(f"/api/copies/{first['copy_id']}").status_code, 200
        )
        self.assertEqual(
            self.client.get(
                f"/api/albums/{release['album_id']}/releases"
            ).json()[0]["release_id"],
            release["release_id"],
        )

        invalid_grade = self.client.post(
            f"/api/releases/{release['release_id']}/copies",
            json={"media_grade": "Excellent"},
        )
        self.assertEqual(invalid_grade.status_code, 422)
        self.assertEqual(invalid_grade.json()["error"]["code"], "request_validation_error")
        invalid_status = self.client.post(
            f"/api/releases/{release['release_id']}/copies",
            json={"playable_status": "maybe"},
        )
        self.assertEqual(invalid_status.status_code, 422)
        self.assertIn("error", invalid_status.json())
        invalid_pressing_status = self.client.post(
            f"/api/releases/{release['release_id']}/copies",
            json={"pressing_status": "confirmed"},
        )
        self.assertEqual(invalid_pressing_status.status_code, 422)
        linked_pressing = self._create_copy(
            release["release_id"],
            pressing_status="probable",
            discogs_release_id=123,
        )
        self.assertEqual(linked_pressing["pressing_status"], "probable")
        self.assertEqual(linked_pressing["discogs_release_id"], 123)
        arbitrary_id = self.client.post(
            f"/api/releases/{release['release_id']}/copies",
            json={"vinyl_id": "VINYL-0099"},
        )
        self.assertEqual(arbitrary_id.status_code, 422)

        locations = {
            item["name"]: item["location_id"]
            for item in self.client.get("/api/locations").json()
        }
        invalid_loan = self.client.post(
            f"/api/releases/{release['release_id']}/copies",
            json={"location_id": locations["On Loan"]},
        )
        self.assertEqual(invalid_loan.status_code, 422)
        self.assertEqual(invalid_loan.json()["error"]["code"], "validation_error")
        valid_loan = self._create_copy(
            release["release_id"],
            location_id=locations["On Loan"],
            loaned_to="Pat",
        )
        self.assertEqual(valid_loan["loaned_to"], "Pat")
        changed = self.client.patch(
            f"/api/copies/{valid_loan['copy_id']}",
            json={"location_id": locations["NYC Home"]},
        )
        self.assertEqual(changed.status_code, 200)
        self.assertIsNone(changed.json()["loaned_to"])

    def test_disc_side_track_entry_order_and_millisecond_values(self):
        _, release = self._create_album_release()
        disc = self.client.post(
            f"/api/releases/{release['release_id']}/discs", json={}
        )
        self.assertEqual(disc.status_code, 201, disc.text)
        disc_id = disc.json()["disc_id"]
        side = self.client.post(
            f"/api/discs/{disc_id}/sides", json={"side_label": "A"}
        )
        self.assertEqual(side.status_code, 201, side.text)
        side_id = side.json()["side_id"]
        self.assertEqual(
            self.client.patch(
                f"/api/discs/{disc_id}", json={"disc_number": 2}
            ).json()["disc_number"],
            2,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/sides/{side_id}", json={"side_label": "B"}
            ).json()["side_label"],
            "B",
        )
        later = self.client.post(
            f"/api/sides/{side_id}/tracks",
            json={
                "title": "Second track",
                "position": 2,
                "printed_duration_ms": 180000,
                "catalog_duration_ms": 181000,
                "catalog_duration_source": "musicbrainz",
                "verified_duration_ms": 180250,
                "transition_type": "continuous",
                "transition_notes": "No gap",
            },
        )
        earlier = self.client.post(
            f"/api/sides/{side_id}/tracks",
            json={"title": "First track", "position": 1},
        )
        self.assertEqual(later.status_code, 201, later.text)
        self.assertEqual(earlier.status_code, 201, earlier.text)
        tracks = self.client.get(f"/api/sides/{side_id}/tracks")
        self.assertEqual(tracks.status_code, 200)
        self.assertEqual(
            [track["title"] for track in tracks.json()],
            ["First track", "Second track"],
        )
        self.assertEqual(tracks.json()[1]["verified_duration_ms"], 180250)
        self.assertEqual(
            tracks.json()[1]["catalog_duration_source"], "musicbrainz"
        )
        self.assertEqual(tracks.json()[1]["transition_type"], "continuous")
        cleared_duration = self.client.patch(
            f"/api/tracks/{later.json()['track_id']}",
            json={"catalog_duration_ms": None},
        )
        self.assertEqual(cleared_duration.status_code, 200)
        self.assertIsNone(cleared_duration.json()["catalog_duration_source"])
        self.assertEqual(
            self.client.patch(
                f"/api/tracks/{later.json()['track_id']}",
                json={"transition_notes": "Updated note"},
            ).json()["transition_notes"],
            "Updated note",
        )

    def test_identifier_and_image_metadata_routes(self):
        album, _ = self._create_album_release()
        identifier = self.client.post(
            "/api/identifiers",
            json={
                "entity_type": "album",
                "entity_id": album["album_id"],
                "identifier_type": "discogs",
                "value": "12345",
                "source": "manual",
            },
        )
        self.assertEqual(identifier.status_code, 201, identifier.text)
        listed = self.client.get(
            "/api/identifiers",
            params={"entity_type": "album", "entity_id": album["album_id"]},
        )
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()[0]["value"], "12345")
        self.assertEqual(
            self.client.patch(
                f"/api/identifiers/{identifier.json()['identifier_id']}",
                json={"value": "54321"},
            ).json()["value"],
            "54321",
        )
        bad_target = self.client.post(
            "/api/identifiers",
            json={
                "entity_type": "album",
                "entity_id": "missing-album",
                "identifier_type": "barcode",
                "value": "x",
                "source": "manual",
            },
        )
        self.assertEqual(bad_target.status_code, 422)
        self.assertEqual(bad_target.json()["error"]["code"], "validation_error")

        local_image = self.client.post(
            f"/api/albums/{album['album_id']}/images",
            json={"local_file_ref": "images/album-front.jpg"},
        )
        external_image = self.client.post(
            f"/api/albums/{album['album_id']}/images",
            json={"external_url": "https://example.invalid/cover.jpg"},
        )
        self.assertEqual(local_image.status_code, 201, local_image.text)
        self.assertEqual(external_image.status_code, 201, external_image.text)
        primary = self.client.put(
            f"/api/images/{external_image.json()['image_id']}/primary"
        )
        self.assertEqual(primary.status_code, 200, primary.text)
        updated_image = self.client.patch(
            f"/api/images/{local_image.json()['image_id']}",
            json={"external_url": "https://example.invalid/updated.jpg"},
        )
        self.assertEqual(updated_image.status_code, 200, updated_image.text)
        self.assertEqual(
            updated_image.json()["external_url"],
            "https://example.invalid/updated.jpg",
        )
        images = self.client.get(f"/api/albums/{album['album_id']}/images").json()
        self.assertEqual(
            [image["is_primary"] for image in images], [True, False]
        )
        self.assertFalse(
            (Path(self.temporary_directory.name) / "images").exists()
        )

    def test_album_image_upload_is_persistent_and_served(self):
        album, release = self._create_album_release()
        self._create_copy(release["release_id"])
        png = (
            b"\x89PNG\r\n\x1a\n"
            b"\x00\x00\x00\x0dIHDR"
            b"\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00"
        )

        uploaded = self.client.post(
            f"/api/albums/{album['album_id']}/images/upload?is_primary=true",
            content=png,
            headers={"content-type": "image/png"},
        )

        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        image = uploaded.json()
        self.assertTrue(image["is_primary"])
        self.assertTrue(image["local_file_ref"].startswith("images/"))
        self.assertTrue(
            (Path(self.temporary_directory.name) / image["local_file_ref"]).is_file()
        )
        content = self.client.get(f"/api/images/{image['image_id']}/content")
        self.assertEqual(content.status_code, 200, content.text)
        self.assertEqual(content.headers["content-type"], "image/png")
        self.assertEqual(content.content, png)
        collection = self.client.get("/api/collection").json()
        self.assertEqual(
            collection[0]["cover_art_url"],
            f"/api/images/{image['image_id']}/content",
        )

        invalid = self.client.post(
            f"/api/albums/{album['album_id']}/images/upload",
            content=b"not-an-image",
            headers={"content-type": "image/png"},
        )
        self.assertEqual(invalid.status_code, 415)

        duplicate = self.client.post(
            f"/api/albums/{album['album_id']}/images/upload",
            content=png,
            headers={"content-type": "image/png"},
        )
        self.assertEqual(duplicate.status_code, 201, duplicate.text)
        self.assertEqual(duplicate.json()["image_id"], image["image_id"])
        self.assertEqual(
            len(self.client.get(f"/api/albums/{album['album_id']}/images").json()),
            1,
        )

    def test_search_supports_vinyl_album_artist_and_identifier(self):
        artist = self.client.post(
            "/api/artists", json={"canonical_name": "Search Artist", "artist_type": "person"}
        ).json()
        album, release = self._create_album_release("Search Album")
        self.client.put(
            f"/api/albums/{album['album_id']}/artists",
            json={"artists": [{"artist_id": artist["artist_id"]}]},
        )
        copy = self._create_copy(release["release_id"])
        self.client.post(
            "/api/identifiers",
            json={
                "entity_type": "album",
                "entity_id": album["album_id"],
                "identifier_type": "barcode",
                "value": "987654",
                "source": "manual",
            },
        )

        self.assertEqual(
            self.client.get("/api/search", params={"q": "Search Album"}).json()[
                "results"
            ][0]["kind"],
            "album",
        )
        artist_results = self.client.get(
            "/api/search", params={"q": "Search Artist"}
        ).json()["results"]
        self.assertTrue(any(result["kind"] == "artist" for result in artist_results))
        vinyl_results = self.client.get(
            "/api/search", params={"q": "vinyl-0001"}
        ).json()["results"]
        self.assertEqual(vinyl_results[0]["vinyl_id"], "VINYL-0001")
        id_results = self.client.get(
            "/api/search",
            params={"q": "987654", "identifier_type": "barcode"},
        ).json()["results"]
        self.assertEqual(id_results[0]["kind"], "identifier")
        self.assertEqual(copy["vinyl_id"], "VINYL-0001")

    def test_complete_record_aggregate_and_missing_vinyl_id(self):
        artist = self.client.post(
            "/api/artists", json={"canonical_name": "Aggregate Artist", "artist_type": "group"}
        ).json()
        album, release = self._create_album_release("Aggregate Album", "First issue")
        self.client.put(
            f"/api/albums/{album['album_id']}/artists",
            json={"artists": [{"artist_id": artist["artist_id"], "role": "primary"}]},
        )
        copy = self._create_copy(release["release_id"])
        disc = self.client.post(
            f"/api/releases/{release['release_id']}/discs", json={}
        ).json()
        side = self.client.post(
            f"/api/discs/{disc['disc_id']}/sides", json={"side_label": "A"}
        ).json()
        track = self.client.post(
            f"/api/sides/{side['side_id']}/tracks",
            json={"title": "Aggregate Track", "verified_duration_ms": 120000},
        ).json()
        self.client.put(
            f"/api/tracks/{track['track_id']}/artists",
            json={"artists": [{"artist_id": artist["artist_id"]}]},
        )
        self.client.post(
            "/api/identifiers",
            json={
                "entity_type": "track",
                "entity_id": track["track_id"],
                "identifier_type": "isrc",
                "value": "USAAA0000001",
                "source": "label",
            },
        )
        self.client.post(
            f"/api/albums/{album['album_id']}/images",
            json={"local_file_ref": "images/aggregate.jpg", "is_primary": True},
        )

        result = self.client.get(f"/api/records/{copy['vinyl_id']}")
        self.assertEqual(result.status_code, 200, result.text)
        data = result.json()
        self.assertEqual(data["copy"]["vinyl_id"], "VINYL-0001")
        self.assertEqual(data["album"]["artists"][0]["artist"]["artist_id"], artist["artist_id"])
        record_track = data["discs"][0]["sides"][0]["tracks"][0]
        self.assertEqual(record_track["track_id"], track["track_id"])
        self.assertEqual(record_track["verified_duration_ms"], 120000)
        self.assertEqual(record_track["identifiers"][0]["value"], "USAAA0000001")
        self.assertTrue(data["album"]["images"][0]["is_primary"])
        self.assertNotIn("audio_references", record_track)

        missing = self.client.get("/api/records/VINYL-9999")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["error"]["code"], "not_found")

    def test_collection_list_has_card_metadata_and_supports_copy_management(self):
        artist = self.client.post(
            "/api/artists",
            json={"canonical_name": "Nirvana", "artist_type": "group"},
        ).json()
        album, release = self._create_album_release(
            "Bleach", "US, 1989, SP 34, LP, Album"
        )
        self.client.put(
            f"/api/albums/{album['album_id']}/artists",
            json={"artists": [{"artist_id": artist["artist_id"], "role": "primary"}]},
        )
        locations = {
            item["name"]: item["location_id"]
            for item in self.client.get("/api/locations").json()
        }
        copy = self._create_copy(
            release["release_id"], location_id=locations["NYC Home"]
        )
        self.client.post(
            f"/api/albums/{album['album_id']}/images",
            json={
                "external_url": "https://example.test/bleach.jpg",
                "is_primary": True,
            },
        )

        collection = self.client.get("/api/collection")
        self.assertEqual(collection.status_code, 200, collection.text)
        self.assertEqual(len(collection.json()), 1)
        item = collection.json()[0]
        self.assertEqual(item["vinyl_id"], copy["vinyl_id"])
        self.assertEqual(item["album_title"], "Bleach")
        self.assertEqual(item["artist_names"], "Nirvana")
        self.assertEqual(item["release_year"], 1989)
        self.assertEqual(item["cover_art_url"], "https://example.test/bleach.jpg")

        moved = self.client.patch(
            f"/api/copies/{copy['copy_id']}",
            json={"location_id": locations["Seattle Home"]},
        )
        self.assertEqual(moved.status_code, 200, moved.text)
        self.assertEqual(moved.json()["location_id"], locations["Seattle Home"])

        deleted = self.client.delete(f"/api/copies/{copy['copy_id']}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get("/api/collection").json(), [])

    def test_protected_deletion_errors_and_unsupported_routes(self):
        album, release = self._create_album_release()
        copy = self._create_copy(release["release_id"])
        disc = self.client.post(
            f"/api/releases/{release['release_id']}/discs", json={}
        ).json()
        side = self.client.post(
            f"/api/discs/{disc['disc_id']}/sides", json={"side_label": "A"}
        ).json()
        track = self.client.post(
            f"/api/sides/{side['side_id']}/tracks",
            json={"title": "Protected Track"},
        ).json()
        with database_connection(self.database_path) as connection:
            service = CatalogService(connection)
            service.create_audio_reference(
                track["track_id"], fingerprint_ref="fingerprints/private.ref"
            )
        protected = self.client.delete(f"/api/tracks/{track['track_id']}")
        self.assertEqual(protected.status_code, 409)
        self.assertEqual(protected.json()["error"]["code"], "protected_deletion")
        self.assertEqual(
            self.client.delete(f"/api/copies/{copy['copy_id']}").status_code, 204
        )

        paths = self.client.get("/openapi.json").json()["paths"]
        self.assertFalse(any("audio" in path for path in paths))
        self.assertFalse(any("identification" in path for path in paths))
        self.assertFalse(any("capture" in path for path in paths))
        schemas = self.client.get("/openapi.json").json()["components"]["schemas"]
        printed_duration_description = schemas["TrackCreate"]["properties"][
            "printed_duration_ms"
        ]["description"]
        self.assertIn("milliseconds", printed_duration_description)
        self.assertIn("ErrorResponse", schemas)
        self.assertEqual(
            self.client.post("/api/albums", json={"unexpected": "field"}).json()[
                "error"
            ]["code"],
            "request_validation_error",
        )

    def test_restart_preserves_catalog_seed_data_and_vinyl_sequence(self):
        album, release = self._create_album_release("Persistent Album")
        first = self._create_copy(release["release_id"])
        self.client.__exit__(None, None, None)

        self.client = TestClient(create_app(self.database_path))
        self.client.__enter__()
        persisted = self.client.get(f"/api/records/{first['vinyl_id']}")
        self.assertEqual(persisted.status_code, 200, persisted.text)
        self.assertEqual(persisted.json()["album"]["album_id"], album["album_id"])
        self.assertEqual(len(self.client.get("/api/locations").json()), 4)
        second = self._create_copy(release["release_id"])
        self.assertEqual(second["vinyl_id"], "VINYL-0002")


if __name__ == "__main__":
    unittest.main()
