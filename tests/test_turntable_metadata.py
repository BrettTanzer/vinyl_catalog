import importlib.util
import io
import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, mock_open, patch
from urllib.error import URLError


path = Path(__file__).resolve().parents[1] / "turntable_metadata" / "app.py"
spec = importlib.util.spec_from_file_location("turntable_metadata_app", path)
proxy = importlib.util.module_from_spec(spec)
with patch("builtins.open", mock_open(read_data='{"source_url": "http://example.test/listen"}')):
    spec.loader.exec_module(proxy)


def state_response(state="Song", **attributes):
    return io.BytesIO(json.dumps({"state": state, "attributes": attributes}).encode())


class TurntableMetadataTests(unittest.TestCase):
    def setUp(self):
        proxy.recognized_track = None
        proxy.listener_source_state = None
        proxy.last_icy_artwork = None
        proxy.last_icy_title = None
        proxy.icy_artwork_marker = ""
        self.addCleanup(setattr, proxy, "recognized_track", None)
        self.addCleanup(setattr, proxy, "listener_source_state", None)
        self.metadata = {
            "artist": "Selected Artist",
            "title": "Selected Album",
            "album": "Selected Album",
            "artwork": "https://example.test/cover.png",
        }

    def icy_text(self):
        with patch.object(proxy, "current_metadata", return_value=self.metadata):
            block = proxy.icy_block()
        self.assertEqual(len(block), 1 + 16 * block[0])
        return block[1:].rstrip(b"\0").decode()

    def test_listener_snapshot_uses_one_consistent_timestamped_entity(self):
        response = state_response(
            title="Song",
            artist="Other Artist",
            album_art="https://example.test/song.png",
            recognized_at="2026-12-11T12:00:00+00:00",
        )
        with patch.object(proxy.urllib.request, "urlopen", return_value=response):
            self.assertEqual(
                proxy.listener_track(),
                (
                    "Other Artist",
                    "Song",
                    "https://example.test/song.png",
                    "recognized",
                ),
            )

    def test_idle_or_incomplete_snapshot_is_not_presented_as_identified(self):
        with patch.object(proxy.urllib.request, "urlopen", return_value=state_response("Idle")):
            self.assertIsNone(proxy.listener_track())
        for attributes in (
            {"title": "Old Song", "artist": "Artist", "recognized_at": "2026-12-11T12:00:00Z"},
            {"title": "Song", "artist": "Artist"},
            {"title": "Song", "artist": "Artist", "recognized_at": "2026-12-11T12:00:00"},
        ):
            with self.subTest(attributes=attributes):
                with patch.object(proxy.urllib.request, "urlopen", return_value=state_response(**attributes)):
                    with self.assertRaises(ValueError):
                        proxy.listener_track()

    def test_recognition_shows_title_and_keeps_selected_artwork(self):
        proxy.recognized_track = ("Other Artist", "Song")
        self.assertEqual(
            self.icy_text(),
            "StreamTitle='Other Artist - Song';"
            "StreamUrl='https://example.test/cover.png';",
        )
        self.assertEqual(self.metadata["album"], "Selected Album")

    def test_recognized_track_artwork_overrides_stale_helpers(self):
        proxy.recognized_track = (
            "Billy Joel",
            "Travellin' Prayer",
            "https://example.test/piano-man.png",
            "recognized",
        )
        text = self.icy_text()
        self.assertIn("StreamTitle='Billy Joel - Travellin Prayer';", text)
        self.assertIn("StreamUrl='https://example.test/piano-man.png';", text)
        self.assertNotIn("Selected Album", text)

    def test_artwork_only_change_forces_one_invisible_title_refresh(self):
        first = self.icy_text()
        self.metadata["artwork"] = "https://example.test/new-cover.png"
        changed = self.icy_text()
        stable = self.icy_text()

        self.assertNotEqual(first, changed)
        self.assertEqual(
            "StreamTitle='Selected Artist - Selected Album\u200b';"
            "StreamUrl='https://example.test/new-cover.png';",
            changed,
        )
        self.assertEqual(changed, stable)
        self.assertIn("StreamUrl='https://example.test/new-cover.png';", changed)

    def test_first_icy_block_forces_artwork_refresh(self):
        proxy.last_icy_artwork = None
        proxy.last_icy_title = None
        proxy.icy_artwork_marker = "\u200b"
        with patch.object(
            proxy,
            "current_metadata",
            return_value={
                "title": "Listening",
                "artist": "Turntable",
                "album": "Selected",
                "artwork": "http://ha.test/listening.png?v=1",
                "source_state": "listening",
            },
        ):
            block = proxy.icy_block()[1:].rstrip(b"\0").decode()

        self.assertIn("StreamTitle='Turntable - Listening\u200b';", block)
        self.assertIn("StreamUrl='http://ha.test/listening.png?v=1';", block)

    def test_projected_title_is_displayed_without_a_qualifier(self):
        response = state_response(
            title="Song", artist="Other Artist", recognized_at="2026-12-11T12:00:00Z",
            metadata_kind="projected", projected_at="2026-12-11T12:03:00Z",
            album_art="https://example.test/song.png",
        )
        with patch.object(proxy.urllib.request, "urlopen", return_value=response):
            proxy.recognized_track = proxy.listener_track()
        self.assertEqual(
            proxy.recognized_track,
            (
                "Other Artist",
                "Song",
                "https://example.test/song.png",
                "projected",
            ),
        )
        self.assertIn("StreamTitle='Other Artist - Song';", self.icy_text())

    def test_projected_title_requires_a_timestamp_and_unknown_track_is_hidden(self):
        attributes = {
            "title": "Song", "artist": "Artist", "recognized_at": "2026-12-11T12:00:00Z",
            "metadata_kind": "projected",
        }
        with patch.object(proxy.urllib.request, "urlopen", return_value=state_response(**attributes)):
            with self.assertRaises(ValueError):
                proxy.listener_track()
        with patch.object(proxy.urllib.request, "urlopen", return_value=state_response("Unknown Track")):
            self.assertIsNone(proxy.listener_track())

    def test_unavailable_listener_returns_to_existing_album_metadata(self):
        proxy.recognized_track = ("Artist", "Old Song")
        stop = threading.Event()

        def fail():
            stop.set()
            raise URLError("unavailable")

        with patch.object(proxy, "listener_track", side_effect=fail):
            with patch("builtins.print") as log:
                proxy.poll_listener(stop)
        log.assert_called_once()
        self.assertIn("StreamTitle='Selected Artist - Selected Album';", self.icy_text())

    def test_slow_listener_does_not_block_icy_output(self):
        entered = threading.Event()
        release = threading.Event()
        stop = threading.Event()

        def slow_lookup():
            entered.set()
            release.wait(5)
            return None

        with patch.object(proxy, "listener_track", side_effect=slow_lookup):
            worker = threading.Thread(target=proxy.poll_listener, args=(stop,))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertIn("Selected Album", self.icy_text())
                self.assertTrue(worker.is_alive())
            finally:
                stop.set()
                release.set()
                worker.join(2)
        self.assertFalse(worker.is_alive())

    def test_listener_state_poll_is_responsive_after_runout_resume(self):
        stop = Mock()
        stop.is_set.side_effect = [False, True]

        with patch.object(proxy, "listener_track", return_value=None):
            proxy.poll_listener(stop)

        stop.wait.assert_called_once_with(1)

    def test_synthetic_stream_retains_audio_and_inserts_metadata(self):
        source = io.BytesIO(b"a" * proxy.META_INTERVAL + b"tail")
        source.headers = {"Content-Type": "audio/mpeg"}
        proxy.recognized_track = ("Recognized Artist", "Recognized Song")
        server = proxy.ThreadingHTTPServer(("127.0.0.1", 0), proxy.TurntableHandler)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            with patch.object(proxy.urllib.request, "urlopen", return_value=source):
                with patch.object(proxy, "current_metadata", return_value=self.metadata):
                    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                    try:
                        connection.request("GET", "/listen")
                        response = connection.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.getheader("icy-metaint"), str(proxy.META_INTERVAL))
                        self.assertEqual(response.read(proxy.META_INTERVAL), b"a" * proxy.META_INTERVAL)
                        length = response.read(1)[0] * 16
                        metadata = response.read(length).rstrip(b"\0").decode()
                        self.assertIn("StreamTitle='Recognized Artist - Recognized Song';", metadata)
                        self.assertIn("https://example.test/cover.png", metadata)
                        self.assertEqual(response.read(), b"tail")
                    finally:
                        connection.close()
        finally:
            server.shutdown()
            server.server_close()
            worker.join(2)

    def test_source_covers_override_stale_titles_and_pause_has_priority(self):
        proxy.recognized_track = ("Artist", "Old Song")
        for state, paused, title, cover in (
            ("listening", "off", "Listening", "listening"),
            ("runout", "off", "End of Side", "runout"),
            ("quiet", "on", "Paused", "paused"),
            ("runout", "on", "Paused", "paused"),
            ("music", "on", "Paused", "paused"),
            ("unavailable", "on", "Paused", "paused"),
        ):
            with self.subTest(state=state, paused=paused):
                proxy.listener_source_state = state
                def get_state(entity, fallback=""):
                    return paused if entity == "input_boolean.turntable_pause" else fallback
                with patch.object(proxy, "STATUS_ARTWORK_BASE_URL", "http://ha.test:8002"), \
                        patch.object(proxy, "get_state", side_effect=get_state):
                    metadata = proxy.current_metadata()
                    text = proxy.icy_block()[1:].rstrip(b"\0").decode()
                self.assertEqual(metadata["title"], title)
                self.assertIn(f"StreamTitle='Turntable - {title}';", text)
                self.assertIn(f"http://ha.test:8002/artwork/{cover}.png", text)
                self.assertNotIn("Old Song", text)

    def test_music_without_a_fresh_recognition_uses_listening_state(self):
        proxy.recognized_track = None
        proxy.listener_source_state = "music"

        def get_state(entity, fallback=""):
            if entity == "input_boolean.turntable_pause":
                return "off"
            return fallback

        with patch.object(proxy, "STATUS_ARTWORK_BASE_URL", "http://ha.test:8002"), \
                patch.object(proxy, "get_state", side_effect=get_state):
            metadata = proxy.current_metadata()
            text = proxy.icy_block()[1:].rstrip(b"\0").decode()

        self.assertEqual(metadata["source_state"], "listening")
        self.assertIn("StreamTitle='Turntable - Listening';", text)
        self.assertIn("http://ha.test:8002/artwork/listening.png", text)
        self.assertNotIn("Selected Artist", text)
        self.assertNotIn("Selected Album", text)

    def test_status_artwork_url_is_versioned_from_file_mtime(self):
        with patch.object(Path, "stat", return_value=SimpleNamespace(st_mtime_ns=1234)), \
                patch.object(proxy, "STATUS_ARTWORK_BASE_URL", "http://ha.test:8002"):
            self.assertEqual(
                proxy.status_artwork_url("listening"),
                "http://ha.test:8002/artwork/listening.png?v=1234",
            )

    def test_quiet_gap_keeps_track_and_runout_uses_source_cover(self):
        proxy.recognized_track = ("Artist", "Song")
        def get_state(entity, fallback=""):
            return self.metadata["artwork"] if entity == proxy.ARTWORK_ENTITY else "off"
        with patch.object(proxy, "listener_source_state", "quiet"), \
                patch.object(proxy, "STATUS_ARTWORK_BASE_URL", "http://ha.test:8002"), \
                patch.object(proxy, "get_state", side_effect=get_state):
            text = proxy.icy_block()[1:].rstrip(b"\0").decode()
            self.assertIn("StreamTitle='Artist - Song';", text)
            self.assertIn(self.metadata["artwork"], text)
            self.assertNotIn("/artwork/listening.png", text)
            self.assertNotIn("/artwork/runout.png", text)
        with patch.object(proxy, "listener_source_state", "runout"), \
                patch.object(proxy, "STATUS_ARTWORK_BASE_URL", "http://ha.test:8002"), \
                patch.object(proxy, "get_state", side_effect=get_state):
            text = proxy.icy_block()[1:].rstrip(b"\0").decode()
        self.assertIn("StreamTitle='Turntable - End of Side';", text)
        self.assertIn("http://ha.test:8002/artwork/runout.png", text)

    def test_music_restores_selected_cover_and_recognized_title(self):
        proxy.recognized_track = ("Artist", "Song")
        proxy.listener_source_state = "music"
        def get_state(entity, fallback=""):
            return self.metadata["artwork"] if entity == proxy.ARTWORK_ENTITY else "off"
        with patch.object(proxy, "STATUS_ARTWORK_BASE_URL", "http://ha.test:8002"), \
                patch.object(proxy, "get_state", side_effect=get_state):
            text = proxy.icy_block()[1:].rstrip(b"\0").decode()
        self.assertIn("StreamTitle='Artist - Song';", text)
        self.assertIn(self.metadata["artwork"], text)
        self.assertNotIn("/artwork/listening.png", text)

    def test_source_state_survives_unknown_title_and_past_retained_timestamps(self):
        now = datetime.now(timezone.utc)
        for age in (0, 31, -10):
            response = state_response(
                "Unknown Track", source_state="quiet",
                source_updated_at=(now - timedelta(seconds=age)).isoformat(),
            )
            with self.subTest(age=age), \
                    patch.object(proxy.urllib.request, "urlopen", return_value=response):
                if age >= 0:
                    self.assertIsNone(proxy.listener_track())
                    self.assertEqual(proxy.listener_source_state, "quiet")
                else:
                    with self.assertRaisesRegex(ValueError, "in the future"):
                        proxy.listener_track()
                    self.assertEqual(proxy.listener_source_state, "unavailable")

    def test_artwork_route_serves_only_named_files_without_reading_audio(self):
        server = proxy.ThreadingHTTPServer(("127.0.0.1", 0), proxy.TurntableHandler)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            for path, exists, status in (
                ("/artwork/listening.png", True, 200),
                ("/artwork/runout.png", True, 200),
                ("/artwork/paused.png", False, 404),
                ("/artwork/../options.json", True, 404),
            ):
                with self.subTest(path=path), \
                        patch.object(Path, "read_bytes", return_value=b"\x89PNG\r\n\x1a\nart") as read, \
                        patch.object(proxy.urllib.request, "urlopen") as audio:
                    if not exists:
                        read.side_effect = FileNotFoundError("missing artwork")
                    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                    try:
                        connection.request("GET", path)
                        response = connection.getresponse()
                        self.assertEqual(response.status, status)
                        if status == 200:
                            self.assertEqual(response.getheader("Content-Type"), "image/png")
                            self.assertEqual(response.read(), b"\x89PNG\r\n\x1a\nart")
                        else:
                            response.read()
                        audio.assert_not_called()
                        if ".." in path:
                            read.assert_not_called()
                    finally:
                        connection.close()
        finally:
            server.shutdown()
            server.server_close()
            worker.join(2)


if __name__ == "__main__":
    unittest.main()
