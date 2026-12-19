import unittest
import tempfile
import json
import logging
import threading
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from vinyl_catalog.api import create_app
from vinyl_catalog.discogs import DiscogsClient
from vinyl_catalog.gemini import GeminiSleeveClient, GeminiUnavailableError
from vinyl_catalog.sleevescan import photo_matches, search_masters


class SleeveScanTests(unittest.TestCase):
    def test_photo_search_never_logs_transient_text_even_in_debug(self):
        client = DiscogsClient(
            token="private-discogs-token",
            opener=lambda request, timeout: BytesIO(b'{"results": []}'),
        )
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "transient sleeve artist",
            "album": "transient sleeve album",
            "observed_text": "transient sleeve text",
            "search_queries": ["transient provider search"],
        }
        diagnostic = logging.getLogger("uvicorn.error.catalog_debug")
        previous_level = diagnostic.level
        diagnostic.setLevel("DEBUG")
        try:
            with self.assertLogs("uvicorn.error", level="DEBUG") as captured:
                photo_matches(Mock(), client, b"private-image-data", gemini)
        finally:
            diagnostic.setLevel(previous_level)
        text = "\n".join(captured.output)
        self.assertIn("Sleeve search stages", text)
        self.assertNotIn("transient", text)
        self.assertNotIn("private-image-data", text)
        self.assertNotIn("private-discogs-token", text)

    def test_photo_logs_gemini_and_unverified_resolution_without_photo_or_raw_text(self):
        discogs = self._discogs()
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "Test Artist",
            "album": "Test Album",
            "observed_text": "private sleeve text",
        }
        with self.assertLogs("uvicorn.error", level="INFO") as captured:
            photo_matches(Mock(), discogs, b"private-image-data", gemini)
        text = "\n".join(captured.output)
        self.assertIn("Gemini sleeve identification requested", text)
        self.assertIn("Gemini sleeve identification completed", text)
        self.assertIn("master IDs [88]; pressing unverified", text)
        self.assertNotIn("private-image-data", text)
        self.assertNotIn("private sleeve text", text)

    def test_photo_logs_gemini_failure_without_provider_detail(self):
        gemini = Mock(configured=True)
        gemini.identify.side_effect = GeminiUnavailableError("private-provider-detail")
        with self.assertLogs("uvicorn.error", level="INFO") as captured:
            result = photo_matches(Mock(), self._discogs(), b"photo", gemini)
        text = "\n".join(captured.output)
        self.assertIn("gemini_unavailable", text)
        self.assertIn("0 candidate(s)", text)
        self.assertNotIn("private-provider-detail", text)
        self.assertEqual(result["matches"], [])

    def _discogs(self):
        client = Mock()
        client.token = "fixture"
        client.require_token.return_value = None
        client.get_release.return_value = {
            "detail": {
                "id": 42,
                "master_id": 88,
                "title": "Test Album",
                "artists": [{"id": 7, "name": "Test Artist"}],
                "year": 2024,
                "country": "US",
                "labels": [{"name": "Test Label", "catno": "T-42"}],
                "formats": [{"name": "Vinyl", "qty": "1", "descriptions": ["LP"]}],
                "images": [{"uri": "https://img.discogs.test/cover.jpg"}],
                "identifiers": [
                    {
                        "type": "Matrix / Runout",
                        "value": "T42-A",
                        "description": "Side A runout",
                    }
                ],
                "notes": "The catalog number appears on the spine.\nOther notes.",
                "tracklist": [
                    {"position": "A1", "title": "First Song", "duration": "3:12"},
                    {"position": "A2", "title": "Second Song", "duration": "4:01"},
                ],
            },
            "rate_limit": {},
        }
        client.get_master.return_value = {
            "detail": {
                "id": 88,
                "title": "Test Album",
                "main_release": 42,
            },
            "rate_limit": {},
        }
        client.search_masters.return_value = {
            "results": [{"id": 88}],
            "rate_limit": {},
        }
        return client

    def test_gemini_album_clues_resolve_to_discogs_reference_triage(self):
        discogs = self._discogs()
        vision = Mock()
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "Test Artist",
            "album": "Test Album",
            "observed_text": "Test Artist\nTest Album",
            "alternate_titles": [],
            "search_queries": ["Test Artist Test Album"],
        }

        result = photo_matches(vision, discogs, b"photo", gemini)

        self.assertEqual([item["master_id"] for item in result["matches"]], [88])
        candidate = result["matches"][0]
        self.assertEqual(candidate["discogs_release_id"], 42)
        self.assertEqual(
            candidate["reference_release"]["triage"]["tracks"][0]["duration"],
            "3:12",
        )
        self.assertEqual(
            candidate["reference_release"]["triage"]["matrix_runout"][0]["value"],
            "T42-A",
        )
        self.assertIn(
            "spine",
            candidate["reference_release"]["triage"]["spine_clues"][0].lower(),
        )
        self.assertIn(
            "pressing not verified", candidate["distinguishing_summary"].lower()
        )
        self.assertEqual(result["explanation"]["pages"], [])
        self.assertTrue(
            any(
                search["authoritative"]
                for search in result["explanation"]["searches"]
            )
        )

    def test_text_fallback_deduplicates_queries_and_keeps_review_evidence(self):
        discogs = self._discogs()
        vision = Mock()
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "Test Artist",
            "album": "Test Album",
            "observed_text": "Test Artist\nTest Album",
            "alternate_titles": [],
            "search_queries": [],
        }

        result = photo_matches(vision, discogs, b"photo", gemini)

        self.assertEqual(len(result["matches"]), 1)
        self.assertEqual(
            [item["query"] for item in result["explanation"]["searches"]],
            ["Test Artist Test Album", "Test Artist", "Test Album"],
        )
        self.assertEqual(result["explanation"]["recognizedText"], "Test Artist\nTest Album")
        self.assertEqual(discogs.search_masters.call_count, 3)

    def test_gemini_text_queries_resolve_discogs_candidates(self):
        discogs = self._discogs()
        vision = Mock()
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "",
            "album": "",
            "observed_text": "Correct Artist\nCorrect Album",
            "alternate_titles": [],
            "search_queries": [],
        }
        discogs.search_masters.side_effect = lambda query, **kwargs: {
            "results": (
                [{"id": 88, "title": "Correct Artist - Correct Album"}]
                if query in ("Correct Artist", "Correct Album")
                else [{"id": 99, "title": "Wrong Artist - Wrong Image Guess"}]
            ),
            "rate_limit": {},
        }
        discogs.get_master.side_effect = lambda master_id: {
            "detail": {
                "id": master_id,
                "title": "Correct Album" if master_id == 88 else "Wrong Album",
                "main_release": 42 if master_id == 88 else 43,
            },
            "rate_limit": {},
        }
        discogs.get_release.side_effect = lambda release_id: {
            "detail": {
                "id": release_id,
                "master_id": 88 if release_id == 42 else 99,
                "title": "Correct Album" if release_id == 42 else "Wrong Album",
                "artists": [
                    {
                        "name": (
                            "Correct Artist" if release_id == 42 else "Wrong Artist"
                        )
                    }
                ],
                "formats": [{"name": "Vinyl"}],
                "tracklist": [],
            },
            "rate_limit": {},
        }

        result = photo_matches(vision, discogs, b"photo", gemini)

        self.assertEqual(result["matches"][0]["master_id"], 88)
        self.assertTrue(
            result["matches"][0]["match_evidence"]["matched_by"][0].startswith(
                "gemini_text:"
            )
        )
        self.assertTrue(
            next(
                search
                for search in result["explanation"]["searches"]
                if search["query"] == "Correct Artist Correct Album"
            )["authoritative"]
        )

    def test_designated_main_release_is_used_even_when_not_vinyl(self):
        discogs = self._discogs()
        discogs.get_release.return_value["detail"]["formats"] = [
            {"name": "CD", "qty": "1", "descriptions": ["Album"]}
        ]

        candidates = search_masters(discogs, "Test Album")

        self.assertEqual(candidates[0]["discogs_release_id"], 42)
        self.assertIn("pressing not verified", candidates[0]["distinguishing_summary"])

    def test_photo_endpoint_enforces_type_and_size_without_sending_to_provider(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        vision = Mock(configured=False)
        discogs = self._discogs()
        client = TestClient(
            create_app(
                Path(directory.name) / "catalog.db",
                discogs_client=discogs,
                vision_client=vision,
            )
        )
        with client:
            status = client.get("/api/cataloging/sleevescan/status")
            self.assertEqual(
                status.json(),
                {"photo": False, "discogs": True, "gemini": False},
            )
            wrong_type = client.post(
                "/api/cataloging/sleevescan/photo",
                content=b"\xff\xd8\xffphoto",
                headers={"Content-Type": "image/png"},
            )
            self.assertEqual(wrong_type.status_code, 415)
            too_large = client.post(
                "/api/cataloging/sleevescan/photo",
                content=b"\xff\xd8\xff" + b"x" * 3_000_000,
                headers={"Content-Type": "image/jpeg"},
            )
            self.assertEqual(too_large.status_code, 413)
        vision.analyze.assert_not_called()

    def test_slow_photo_provider_does_not_block_health_requests(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        client = TestClient(
            create_app(
                Path(directory.name) / "catalog.db",
                discogs_client=self._discogs(),
                vision_client=Mock(configured=False),
            )
        )
        provider_started = threading.Event()
        release_provider = threading.Event()
        response = []

        def slow_photo(*_args):
            provider_started.set()
            release_provider.wait(3)
            return {"matches": [], "explanation": {}}

        with client, patch(
            "vinyl_catalog.api.photo_matches", side_effect=slow_photo
        ):
            thread = threading.Thread(
                target=lambda: response.append(
                    client.post(
                        "/api/cataloging/sleevescan/photo",
                        content=b"\xff\xd8\xffphoto",
                        headers={"Content-Type": "image/jpeg"},
                    )
                )
            )
            thread.start()
            self.assertTrue(provider_started.wait(1))
            health = client.get("/api/health")
            release_provider.set()
            thread.join(3)

        self.assertEqual(health.status_code, 200)
        self.assertFalse(thread.is_alive())
        self.assertEqual(response[0].status_code, 200)

    def test_gemini_fallback_requests_structured_grounded_album_clues(self):
        captured = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {
                        "output_text": json.dumps(
                            {
                                "artist": "Test Artist",
                                "album": "Test Album",
                                "observed_text": "TEST ARTIST / TEST ALBUM",
                                "alternate_titles": [],
                                "search_queries": ["Test Artist Test Album"],
                            }
                        )
                    }
                ).encode()

        def opener(request, timeout):
            captured["payload"] = json.loads(request.data)
            captured["timeout"] = timeout
            self.assertEqual(request.headers["X-goog-api-key"], "fixture")
            return Response()

        client = GeminiSleeveClient(api_key="fixture", opener=opener)
        result = client.identify(
            b"\xff\xd8\xffphoto",
            ocr="Test Artist\nTest Album",
            labels=["Wrong Guess"],
        )

        self.assertEqual(result["album"], "Test Album")
        self.assertFalse(captured["payload"]["store"])
        self.assertEqual(captured["payload"]["tools"], [{"type": "google_search"}])
        self.assertEqual(captured["payload"]["input"][1]["type"], "image")
        self.assertEqual(
            captured["payload"]["response_format"]["mime_type"],
            "application/json",
        )
        schema = captured["payload"]["response_format"]["schema"]
        self.assertIn("catalog_number", schema["properties"])
        self.assertIn("edition", schema["properties"])

    def test_gemini_duration_proposals_require_ordered_track_titles(self):
        captured = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps({
                    "output_text": json.dumps({
                        "tracks": [{
                            "position": 1,
                            "title": "Sarah Jackman",
                            "duration_ms": 154000,
                            "confidence": "medium",
                            "source_url": "https://example.test/track",
                            "notes": "Search-backed reference timing",
                        }],
                    }),
                }).encode()

        def opener(request, timeout):
            captured["payload"] = json.loads(request.data)
            captured["timeout"] = timeout
            return Response()

        client = GeminiSleeveClient(api_key="fixture", opener=opener)
        result = client.propose_durations(
            album="My Son, The Celebrity",
            artist="Allan Sherman",
            tracks=["Sarah Jackman"],
            release_description="US 1963",
        )

        self.assertEqual(result["tracks"][0]["duration_ms"], 154000)
        self.assertGreaterEqual(captured["timeout"], 90.0)
        prompt = captured["payload"]["input"][0]["text"]
        self.assertIn("Do not infer or guess", prompt)
        self.assertEqual(
            captured["payload"]["tools"],
            [{"type": "google_search"}],
        )

    def test_gemini_reports_safe_http_error_detail(self):
        def opener(_request, timeout):
            self.assertEqual(timeout, 20.0)
            raise HTTPError(
                "https://generativelanguage.googleapis.com/v1beta/interactions",
                400,
                "Bad Request",
                {},
                BytesIO(
                    json.dumps(
                        {"error": {"message": "Unsupported interaction request"}}
                    ).encode()
                ),
            )

        client = GeminiSleeveClient(api_key="fixture", opener=opener)

        with self.assertRaisesRegex(
            GeminiUnavailableError,
            "Gemini returned HTTP 400: Unsupported interaction request",
        ):
            client.identify(b"photo")

    def test_gemini_reports_dns_failure_without_exposing_request_data(self):
        def opener(_request, timeout):
            self.assertEqual(timeout, 20.0)
            raise URLError(OSError(-2, "Name or service not known"))

        client = GeminiSleeveClient(
            api_key="top-secret-fixture", opener=opener
        )

        with self.assertRaisesRegex(
            GeminiUnavailableError, "Could not reach Gemini: network error -2"
        ):
            client.identify(b"private-photo")

    def test_weak_vision_match_uses_configured_gemini_search_clues(self):
        discogs = self._discogs()
        vision = Mock()
        vision.analyze.return_value = {
            "webDetection": {"bestGuessLabels": [{"label": "Wrong Guess"}]},
            "fullTextAnnotation": {"text": ""},
        }
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "Test Artist",
            "album": "Test Album",
            "observed_text": "Test Artist Test Album",
            "alternate_titles": [],
            "search_queries": ["Test Artist Test Album"],
        }

        result = photo_matches(vision, discogs, b"photo", gemini)

        self.assertTrue(result["explanation"]["geminiUsed"])
        self.assertEqual(result["matches"][0]["master_id"], 88)
        self.assertIn(
            "gemini:Test Artist Test Album",
            result["matches"][0]["match_evidence"]["matched_by"],
        )
        gemini.identify.assert_called_once()

    def test_configured_gemini_reviews_photo_even_with_strong_vision_match(self):
        discogs = self._discogs()
        vision = Mock()
        vision.analyze.return_value = {
            "webDetection": {
                "pagesWithMatchingImages": [
                    {
                        "url": "https://www.discogs.com/release/42-Test",
                        "fullMatchingImages": [{}],
                    }
                ]
            },
            "fullTextAnnotation": {"text": "Test Artist\nTest Album"},
        }
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "Test Artist",
            "album": "Test Album",
            "observed_text": "",
            "alternate_titles": [],
            "search_queries": ["Test Artist Test Album"],
        }

        result = photo_matches(vision, discogs, b"photo", gemini)

        gemini.identify.assert_called_once_with(b"photo")
        self.assertTrue(result["explanation"]["geminiAttempted"])
        self.assertTrue(result["explanation"]["geminiUsed"])

    def test_discogs_validated_gemini_match_outranks_wrong_ocr_and_image_clues(self):
        discogs = self._discogs()
        vision = Mock()
        vision.analyze.return_value = {
            "webDetection": {
                "bestGuessLabels": [{"label": "Wrong Image Guess"}],
            },
            "fullTextAnnotation": {
                "text": "Wrong Artist\nWrong Album"
            },
        }
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "Test Artist",
            "album": "Test Album",
            "observed_text": "Test Artist Test Album",
            "alternate_titles": [],
            "search_queries": ["Test Artist Test Album"],
        }
        discogs.search_masters.side_effect = lambda query, **kwargs: {
            "results": (
                [{"id": 88, "title": "Test Artist - Test Album"}]
                if "Test Artist" in query
                else [{"id": 99, "title": "Wrong Artist - Wrong Album"}]
            ),
            "rate_limit": {},
        }
        discogs.get_master.side_effect = lambda master_id: {
            "detail": {
                "id": master_id,
                "title": "Test Album" if master_id == 88 else "Wrong Album",
                "main_release": 42 if master_id == 88 else 43,
            },
            "rate_limit": {},
        }
        discogs.get_release.side_effect = lambda release_id: {
            "detail": {
                "id": release_id,
                "master_id": 88 if release_id == 42 else 99,
                "title": "Test Album" if release_id == 42 else "Wrong Album",
                "artists": [
                    {
                        "name": (
                            "Test Artist"
                            if release_id == 42
                            else "Wrong Artist"
                        )
                    }
                ],
                "formats": [{"name": "Vinyl"}],
                "tracklist": [],
            },
            "rate_limit": {},
        }

        result = photo_matches(vision, discogs, b"photo", gemini)

        self.assertEqual(result["matches"][0]["master_id"], 88)
        self.assertTrue(
            any(
                source.startswith("gemini:")
                for source in result["matches"][0]["match_evidence"]["matched_by"]
            )
        )

    def test_single_discogs_album_from_gemini_outranks_broad_gemini_query(self):
        discogs = self._discogs()
        vision = Mock()
        vision.analyze.return_value = {}
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "Exact Artist",
            "album": "Exact Album",
            "observed_text": "",
            "alternate_titles": [],
            "search_queries": ["Exact Artist Exact Album", "Broad Album"],
        }
        discogs.search_masters.side_effect = lambda query, **kwargs: {
            "results": (
                [{"id": 88, "title": "Exact Artist - Exact Album"}]
                if query == "Exact Artist Exact Album"
                else [
                    {"id": 99, "title": "Broad Artist - Broad Album"},
                    {"id": 98, "title": "Other Artist - Broad Album"},
                ]
            ),
            "rate_limit": {},
        }
        discogs.get_master.side_effect = lambda master_id: {
            "detail": {
                "id": master_id,
                "title": "Exact Album" if master_id == 88 else "Broad Album",
                "main_release": master_id + 100,
            },
            "rate_limit": {},
        }
        discogs.get_release.side_effect = lambda release_id: {
            "detail": {
                "id": release_id,
                "master_id": release_id - 100,
                "title": "Exact Album" if release_id == 188 else "Broad Album",
                "artists": [
                    {
                        "name": (
                            "Exact Artist"
                            if release_id == 188
                            else "Broad Artist"
                        )
                    }
                ],
                "formats": [{"name": "Vinyl"}],
                "tracklist": [],
            },
            "rate_limit": {},
        }

        result = photo_matches(vision, discogs, b"photo", gemini)

        self.assertEqual(result["matches"][0]["master_id"], 88)

    def test_unique_gemini_pressing_clues_select_reference_release(self):
        discogs = self._discogs()
        vision = Mock()
        vision.analyze.return_value = {}
        gemini = Mock(configured=True)
        gemini.identify.return_value = {
            "artist": "Test Artist",
            "album": "Test Album",
            "observed_text": "Test Artist\nTest Album\nT-42 / US / 1984",
            "label": "Test Label",
            "catalog_number": "T-42",
            "country": "US",
            "year": "1984",
            "barcode": "",
            "edition": "Original issue",
            "alternate_titles": [],
            "search_queries": ["Test Artist Test Album"],
        }
        discogs.get_master_versions.return_value = {
            "versions": [
                {
                    "id": 77,
                    "catno": "T-42",
                    "label": "Test Label",
                    "country": "US",
                    "released": "1984",
                },
                {
                    "id": 78,
                    "catno": "T-42-R",
                    "label": "Test Label",
                    "country": "UK",
                    "released": "1985",
                },
            ],
            "rate_limit": {},
        }
        original_detail = discogs.get_release.return_value["detail"]
        discogs.get_release.side_effect = lambda release_id: {
            "detail": {**original_detail, "id": release_id},
            "rate_limit": {},
        }

        result = photo_matches(vision, discogs, b"photo", gemini)

        self.assertEqual(result["matches"][0]["discogs_release_id"], 77)
        self.assertIn(
            "matches Gemini sleeve clues",
            result["matches"][0]["distinguishing_summary"],
        )
        discogs.get_master_versions.assert_called_once_with(88)


if __name__ == "__main__":
    unittest.main()
