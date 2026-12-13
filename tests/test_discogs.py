import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from fastapi.testclient import TestClient

from vinyl_catalog.api import create_app
from vinyl_catalog.cataloging import (
    map_release_detail,
    map_tracklist,
    parse_duration,
)
from vinyl_catalog.discogs import (
    AuthenticationError,
    DiscogsClient,
    MalformedResponseError,
    ProviderUnavailableError,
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
    def test_sleeve_search_never_logs_query_text(self):
        client = DiscogsClient(
            token="fixture",
            opener=lambda request, timeout: MockResponse({"results": []}),
        )
        with self.assertLogs("uvicorn.error", level="DEBUG") as captured:
            client.search_masters("transient sleeve text", log_query=False)
        text = "\n".join(captured.output)
        self.assertIn("sleeve identification", text)
        self.assertIn("returned 0 results", text)
        self.assertNotIn("transient sleeve text", text)

    def test_search_logs_query_and_result_without_token(self):
        client = DiscogsClient(
            token="private-token",
            opener=lambda request, timeout: MockResponse({"results": [{"id": 1}]}),
        )
        with self.assertLogs("uvicorn.error", level="INFO") as captured:
            client.search({"artist": "Artist", "release_title": "Album private-token"})
        text = "\n".join(captured.output)
        self.assertIn("Artist", text)
        self.assertIn("Album [redacted]", text)
        self.assertIn("returned 1 results", text)
        self.assertNotIn("private-token", text)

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

    def test_master_detail_uses_the_master_endpoint(self):
        seen = {}

        def opener(request, timeout):
            seen["url"] = request.full_url
            return MockResponse({"id": 456, "main_release": 123})

        client = DiscogsClient(token="test", opener=opener)
        result = client.get_master(456)
        self.assertEqual(seen["url"], "https://api.discogs.com/masters/456")
        self.assertEqual(result["detail"]["main_release"], 123)

    def test_master_versions_are_paginated(self):
        requests = []

        def opener(request, timeout):
            requests.append(request.full_url)
            page = 1 if request.full_url.endswith("page=1") else 2
            return MockResponse({
                "versions": [{"id": page}],
                "pagination": {"pages": 2},
            })

        result = DiscogsClient(token="test", opener=opener).get_master_versions(456)
        self.assertEqual([item["id"] for item in result["versions"]], [1, 2])
        self.assertEqual(len(requests), 2)
        self.assertIn("/masters/456/versions", requests[0])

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

    def test_bad_request_message_is_sanitized_and_token_redacted(self):
        token = "private-test-token"

        def bad_request_opener(request, timeout):
            raise HTTPError(
                request.full_url,
                400,
                "Bad Request",
                {},
                io.BytesIO(
                    json.dumps({"message": f"Invalid value {token}"}).encode("utf-8")
                ),
            )

        client = DiscogsClient(token=token, opener=bad_request_opener)
        with self.assertRaises(ProviderUnavailableError) as raised:
            client.search({"barcode": "1"})
        self.assertEqual(raised.exception.provider_message, "Invalid value [redacted]")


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
        self.assertEqual(
            single["discs"][0]["sides"][0]["tracks"][0]["catalog_duration_source"],
            "discogs",
        )
        self.assertIsNone(
            single["discs"][0]["sides"][1]["tracks"][0]["catalog_duration_ms"]
        )
        self.assertIsNone(
            single["discs"][0]["sides"][1]["tracks"][0]["catalog_duration_source"]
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

    def test_unmapped_position_generates_preview_warning(self):
        mapped = map_tracklist({
            "tracklist": [{"position": "DVD1", "title": "Video"}]
        })
        self.assertTrue(mapped["warnings"])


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

    def test_provider_http_status_is_returned_for_unavailable_responses(self):
        class UnavailableClient(DiscogsClient):
            def search(self, params):
                raise ProviderUnavailableError(
                    "Discogs returned HTTP 503",
                    status_code=503,
                    provider_message="Temporary upstream error",
                )

        app = create_app(
            self.database_path,
            discogs_client=UnavailableClient(token="test"),
        )
        with TestClient(app) as test_client:
            response = test_client.post(
                "/api/cataloging/discogs/search/barcode",
                json={"barcode": "123"},
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.json()["error"]["message"],
            "Discogs returned HTTP 503. Temporary upstream error",
        )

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

    def test_legacy_pressing_questionnaire_endpoint_is_removed(self):
        app = create_app(self.database_path, discogs_client=DiscogsClient(token="test"))
        with TestClient(app) as test_client:
            response = test_client.get(
                "/api/cataloging/discogs/releases/123/questions"
            )
        self.assertEqual(response.status_code, 404)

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
            imported_tracks = [
                track
                for disc in first.json()["discs"]
                for side in disc["sides"]
                for track in side["tracks"]
            ]
            self.assertEqual(imported_tracks[0]["catalog_duration_ms"], 180000)
            self.assertEqual(imported_tracks[0]["catalog_duration_source"], "discogs")
            self.assertIsNone(imported_tracks[1]["catalog_duration_source"])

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
