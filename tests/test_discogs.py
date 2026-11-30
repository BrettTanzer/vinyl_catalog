import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from fastapi.testclient import TestClient

from vinyl_catalog.api import create_app
from vinyl_catalog.cataloging import (
    generate_pressing_questions,
    map_release_detail,
    map_tracklist,
    parse_duration,
)
from vinyl_catalog.discogs import (
    AuthenticationError,
    DiscogsClient,
    MalformedResponseError,
    RateLimitError,
)


class MockResponse(io.BytesIO):
    def __init__(self, payload, status=200, headers=None):
        super().__init__(
            payload if isinstance(payload, bytes)
            else json.dumps(payload).encode("utf-8")
        )
        self.status = status
        self.headers = headers or {}


class DiscogsClientTests(unittest.TestCase):
    def test_user_agent_authentication_timeout_and_search_mapping(self):
        seen = {}

        def opener(request, timeout):
            seen["authorization"] = request.get_header("Authorization")
            seen["user_agent"] = request.get_header("User-agent")
            seen["timeout"] = timeout
            return MockResponse(
                {
                    "results": [{
                        "id": 123,
                        "title": "Example - Album",
                        "year": 1981,
                        "country": "US",
                        "label": ["Example Label"],
                        "catno": ["ELP-1"],
                        "format": ["LP", "Album"],
                        "barcode": ["123456789"],
                        "thumb": "https://example.test/thumb.jpg",
                        "resource_url": "https://api.discogs.com/releases/123",
                        "master_id": 456,
                    }]
                },
                headers={
                    "X-Discogs-Ratelimit": "60",
                    "X-Discogs-Ratelimit-Remaining": "59",
                    "X-Discogs-Ratelimit-Reset": "1700000000",
                },
            )

        client = DiscogsClient(
            token="test-only-token",
            user_agent="Vinyl Catalog Test/1.0",
            timeout=3.5,
            opener=opener,
        )
        response = client.search({"barcode": "123456789"})
        self.assertEqual(seen["authorization"], "Discogs token=test-only-token")
        self.assertEqual(seen["user_agent"], "Vinyl Catalog Test/1.0")
        self.assertEqual(seen["timeout"], 3.5)
        self.assertEqual(response["results"][0]["id"], 123)
        self.assertEqual(response["rate_limit"]["remaining"], "59")

    def test_authentication_rate_limit_and_invalid_json_errors(self):
        def auth_opener(request, timeout):
            raise HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO())

        with self.assertRaises(AuthenticationError):
            DiscogsClient(token="bad", opener=auth_opener).search({"barcode": "1"})

        def rate_opener(request, timeout):
            raise HTTPError(
                request.full_url,
                429,
                "Too Many",
                {"Retry-After": "30"},
                io.BytesIO(),
            )

        with self.assertRaises(RateLimitError):
            DiscogsClient(token="test", opener=rate_opener).search({"barcode": "1"})

        def bad_json_opener(request, timeout):
            return MockResponse(b"{bad")

        with self.assertRaises(MalformedResponseError):
            DiscogsClient(token="test", opener=bad_json_opener).search({"barcode": "1"})


class DiscogsMappingTests(unittest.TestCase):
    def test_single_and_double_lp_track_mapping_and_duration(self):
        single = map_tracklist({
            "tracklist": [
                {"position": "A1", "title": "One", "duration": "3:15"},
                {"position": "B1", "title": "Two"},
            ]
        })
        self.assertEqual(single["discs"][0]["disc_number"], 1)
        self.assertEqual(
            single["discs"][0]["sides"][0]["tracks"][0]["catalog_duration_ms"],
            195000,
        )
        self.assertIsNone(
            single["discs"][0]["sides"][1]["tracks"][0]["catalog_duration_ms"]
        )

        double = map_tracklist({
            "tracklist": [
                {"position": "A1", "title": "A"},
                {"position": "B1", "title": "B"},
                {"position": "C1", "title": "C"},
                {"position": "D1", "title": "D"},
            ]
        })
        self.assertEqual([disc["disc_number"] for disc in double["discs"]], [1, 2])
        self.assertEqual(parse_duration("invalid"), None)

    def test_unmapped_position_preview_warning_and_pressing_questions(self):
        mapped = map_tracklist({
            "tracklist": [{"position": "DVD1", "title": "Video"}]
        })
        self.assertTrue(mapped["warnings"])

        detail = map_release_detail({
            "id": 100,
            "title": "Example",
            "year": 1977,
            "country": "US",
            "labels": [{"name": "Label", "catno": "CAT-1"}],
            "formats": [{"qty": "1", "descriptions": ["Reissue"]}],
            "identifiers": [{"type": "Barcode", "value": "123"}],
            "tracklist": [],
            "artists": [{"name": "Artist", "id": 55}],
        })
        questions = generate_pressing_questions(detail)
        self.assertIn("Does the barcode match 123?", questions)
        self.assertFalse(any("winner" in item for item in questions))


class DiscogsAPITests(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.database_path = Path(temporary_directory.name) / "catalog.db"

    def test_missing_configuration_and_mock_detail_preview(self):
        class MissingClient(DiscogsClient):
            def get_release(self, release_id):
                raise AuthenticationError("Test authentication failure")

        client = MissingClient(token="bad")
        app = create_app(self.database_path, discogs_client=client)
        with TestClient(app) as test_client:
            response = test_client.get("/api/cataloging/discogs/releases/123")
            self.assertEqual(response.status_code, 401)
            self.assertNotIn("bad", response.text)

    def test_preview_has_no_database_side_effect_or_vinyl_id(self):
        class DetailClient(DiscogsClient):
            def get_release(self, release_id):
                return {
                    "detail": {
                        "id": release_id,
                        "title": "Example",
                        "artists": [{"name": "Artist", "id": 55}],
                        "year": 1977,
                        "country": "US",
                        "labels": [{"name": "Label", "catno": "CAT-1"}],
                        "formats": [{"qty": "1", "descriptions": ["LP"]}],
                        "identifiers": [{"type": "Barcode", "value": "123"}],
                        "images": [{"type": "primary", "uri": "https://example.test/front.jpg"}],
                        "tracklist": [
                            {"position": "A1", "title": "One", "duration": "3:00"},
                        ],
                    },
                    "rate_limit": {},
                }

        app = create_app(self.database_path, discogs_client=DetailClient(token="test"))
        with TestClient(app) as test_client:
            response = test_client.post(
                "/api/cataloging/discogs/preview",
                json={"release_id": 123},
            )
            self.assertEqual(response.status_code, 200)
            preview = response.json()
            self.assertFalse(preview["vinyl_id_allocated"])
            self.assertEqual(preview["database_rows_created"], 0)
            self.assertIn("location", preview["unknown_copy_fields"])

    def test_explicit_import_reuses_release_and_allocates_second_vinyl_id(self):
        class DetailClient(DiscogsClient):
            def get_release(self, release_id):
                return {
                    "detail": {
                        "id": release_id,
                        "title": "Example",
                        "artists": [{"name": "Artist", "id": 55}],
                        "year": 1977,
                        "country": "US",
                        "labels": [{"name": "Label", "catno": "CAT-1"}],
                        "formats": [{"qty": "1", "descriptions": ["LP"]}],
                        "identifiers": [{"type": "Barcode", "value": "123"}],
                        "images": [{"type": "primary", "uri": "https://example.test/front.jpg"}],
                        "tracklist": [
                            {"position": "A1", "title": "One", "duration": "3:00"},
                            {"position": "B1", "title": "Two", "duration": None},
                        ],
                    },
                    "rate_limit": {},
                }

        app = create_app(
            self.database_path,
            discogs_client=DetailClient(token="test"),
        )
        with TestClient(app) as test_client:
            body = {
                "release_id": 123,
                "confirmed": True,
                "copy": {
                    "sealed": False,
                    "playable_status": "playable",
                    "media_grade": "NM",
                },
            }
            first = test_client.post(
                "/api/cataloging/discogs/import",
                json=body,
            )
            second = test_client.post(
                "/api/cataloging/discogs/import",
                json=body,
            )
            self.assertEqual(first.status_code, 201, first.text)
            self.assertEqual(second.status_code, 201, second.text)
            self.assertEqual(first.json()["copy"]["vinyl_id"], "VINYL-0001")
            self.assertEqual(second.json()["copy"]["vinyl_id"], "VINYL-0002")
            self.assertEqual(
                first.json()["release"]["release_id"],
                second.json()["release"]["release_id"],
            )

            unconfirmed = test_client.post(
                "/api/cataloging/discogs/import",
                json={
                    "release_id": 123,
                    "confirmed": False,
                    "copy": {"sealed": False},
                },
            )
            self.assertEqual(unconfirmed.status_code, 422)


if __name__ == "__main__":
    unittest.main()
