import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from vinyl_catalog.api import create_app
from vinyl_catalog.database import open_database
from vinyl_catalog.discogs import DiscogsClient


class FrontendContractTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database_path = Path(directory.name) / "catalog.db"
        self.client = TestClient(create_app(self.database_path))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_entry_route_and_local_assets(self):
        entry = self.client.get("/")
        self.assertEqual(entry.status_code, 200)
        self.assertIn("text/html", entry.headers["content-type"])
        self.assertIn("Catalog a record", entry.text)

        catalog = self.client.get("/catalog")
        self.assertEqual(catalog.status_code, 200)

        css = self.client.get("/static/styles.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("text/css", css.headers["content-type"])

        javascript = self.client.get("/static/app.js")
        self.assertEqual(javascript.status_code, 200)
        self.assertIn("javascript", javascript.headers["content-type"])

    def test_existing_api_and_docs_remain_available(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(self.client.get("/docs").status_code, 200)
        self.assertEqual(self.client.get("/openapi.json").status_code, 200)

    def test_frontend_contract_and_safe_api_usage(self):
        html = self.client.get("/").text
        css = self.client.get("/static/styles.css").text
        javascript = self.client.get("/static/app.js").text

        self.assertIn('href="/static/styles.css"', html)
        self.assertIn('src="/static/app.js"', html)
        self.assertIn("Find the record", html)
        self.assertIn("Choose a pressing", html)
        self.assertIn("Compare plausible pressings", html)
        self.assertIn("Import preview", html)
        self.assertIn('id="copy-form"', html)
        self.assertIn('id="location"', html)
        self.assertIn('id="sealed"', html)
        self.assertIn('id="playable-status"', html)
        self.assertIn('id="loaned-to"', html)
        self.assertIn('id="confirm-import"', html)
        self.assertIn("VINYL", html)

        for grade in ("M", "NM", "VG+", "VG", "G+", "G", "F", "P"):
            self.assertIn(f'value="{grade}"', html)
        for status in (
            "playable",
            "sealed",
            "do_not_play",
            "damaged",
            "unknown",
        ):
            self.assertIn(f'value="{status}"', html)

        self.assertNotIn("discogs_token", html.lower())
        self.assertNotIn("discogs.com", javascript.lower())
        self.assertIn("/api/", javascript)
        self.assertIn("textContent", javascript)
        self.assertNotIn("innerHTML", javascript)
        self.assertNotIn("eval(", javascript)
        self.assertNotIn("alert(", javascript)
        self.assertNotIn("http://", css)
        self.assertNotIn("https://", css)

        prohibited = (
            "photo upload",
            "camera",
            "OCR",
            "Audio Reference",
            "Temporary Capture",
        )
        combined = f"{html}\n{javascript}".lower()
        for phrase in prohibited:
            self.assertNotIn(phrase.lower(), combined)

    def test_primary_candidate_action_and_state_contract(self):
        html = self.client.get("/").text
        javascript = self.client.get("/static/app.js").text

        self.assertIn(
            'id="select-physical-record"'
            ' class="primary-button" disabled>Select Physical Record',
            html,
        )
        self.assertNotIn('id="continue-candidate"', html)
        self.assertIn("normalizeDiscogsReleaseId", javascript)
        self.assertIn("selectPrimaryCandidate", javascript)
        self.assertIn("clearCandidateSelection", javascript)
        self.assertIn("canSelectPhysicalRecord", javascript)
        self.assertIn("toggleComparisonCandidate", javascript)
        self.assertIn(
            'radio.name = "candidate-release"',
            javascript,
        )
        self.assertIn(
            'document.querySelector("#select-physical-record").disabled',
            javascript,
        )
        self.assertIn(
            "/api/cataloging/discogs/releases/${releaseId}",
            javascript,
        )

    def test_candidate_selection_source_is_not_controlled_by_comparison(self):
        javascript = self.client.get("/static/app.js").text
        primary_section = javascript.split(
            "function selectCandidate(releaseId)",
            1,
        )[1].split("function toggleComparison", 1)[0]
        self.assertIn("selectPrimaryCandidate", primary_section)
        self.assertIn("canSelectPhysicalRecord", primary_section)
        self.assertNotIn("comparisonIds", primary_section)

        toggle_section = javascript.split(
            "function toggleComparison(releaseId)",
            1,
        )[1].split("async function fetchReleaseDetail", 1)[0]
        self.assertIn("toggleComparisonCandidate", toggle_section)
        self.assertNotIn("selectedReleaseId", toggle_section)


class MockDiscogsClient(DiscogsClient):
    def __init__(self):
        super().__init__(token="test-token")

    def search(self, params):
        return {
            "results": [
                {
                    "id": 123,
                    "title": "The Example Album",
                    "artist": "The Example Band",
                    "year": 1977,
                    "country": "US",
                    "label": ["Example Records"],
                    "catno": ["EXP-123"],
                    "format": ["LP", "Album"],
                    "barcode": ["123456789"],
                    "thumb": "https://example.test/cover.jpg",
                    "resource_url": "https://api.discogs.com/releases/123",
                    "master_id": 456,
                },
                {
                    "id": 124,
                    "title": "The Example Album",
                    "artist": "The Example Band",
                    "year": 1982,
                    "country": "UK",
                    "label": ["Example Records"],
                    "catno": ["EXP-124"],
                    "format": ["LP", "Reissue"],
                    "barcode": ["987654321"],
                    "thumb": None,
                    "resource_url": "https://api.discogs.com/releases/124",
                    "master_id": 456,
                },
            ],
            "rate_limit": {},
        }

    def get_release(self, release_id):
        return {
            "detail": {
                "id": release_id,
                "title": "The Example Album",
                "artists": [{"name": "The Example Band", "id": 55}],
                "year": 1977,
                "country": "US",
                "labels": [{"name": "Example Records", "catno": "EXP-123"}],
                "formats": [{"qty": "1", "descriptions": ["LP", "Album"]}],
                "identifiers": [
                    {"type": "Barcode", "value": "123456789"},
                    {"type": "Matrix / Runout", "value": "EXP-123-A"},
                ],
                "images": [{
                    "type": "primary",
                    "uri": "https://example.test/cover.jpg",
                }],
                "tracklist": [
                    {"position": "A1", "title": "Side A", "duration": "3:30"},
                    {"position": "B1", "title": "Side B", "duration": "4:12"},
                ],
            },
            "rate_limit": {},
        }


class FrontendWorkflowE2ETests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database_path = Path(directory.name) / "catalog.db"
        self.client = TestClient(
            create_app(
                self.database_path,
                discogs_client=MockDiscogsClient(),
            )
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_search_detail_preview_import_second_copy_and_record_view(self):
        frontend = self.client.get("/")
        self.assertEqual(frontend.status_code, 200)

        search = self.client.post(
            "/api/cataloging/discogs/search/barcode",
            json={"barcode": "123456789"},
        )
        self.assertEqual(search.status_code, 200)
        self.assertEqual(len(search.json()["candidates"]), 2)
        candidate = search.json()["candidates"][0]
        release_id = candidate["discogs_release_id"]

        detail = self.client.get(
            f"/api/cataloging/discogs/releases/{release_id}"
        )
        self.assertEqual(detail.status_code, 200)
        questions = self.client.get(
            f"/api/cataloging/discogs/releases/{release_id}/questions"
        )
        self.assertEqual(questions.status_code, 200)

        connection = open_database(self.database_path)
        try:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM copy").fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM release").fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT last_allocated FROM vinyl_id_sequence "
                    "WHERE sequence_key = 'copy_vinyl'"
                ).fetchone()[0],
                0,
            )
        finally:
            connection.close()

        preview = self.client.post(
            "/api/cataloging/discogs/preview",
            json={"release_id": release_id},
        )
        self.assertEqual(preview.status_code, 200)
        self.assertFalse(preview.json()["vinyl_id_allocated"])
        self.assertEqual(preview.json()["database_rows_created"], 0)
        connection = open_database(self.database_path)
        try:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM copy").fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM release").fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT last_allocated FROM vinyl_id_sequence "
                    "WHERE sequence_key = 'copy_vinyl'"
                ).fetchone()[0],
                0,
            )
        finally:
            connection.close()

        copy_body = {
            "release_id": release_id,
            "confirmed": True,
            "copy": {
                "sealed": False,
                "playable_status": "playable",
                "media_grade": "NM",
                "sleeve_grade": "VG+",
            },
        }
        first = self.client.post(
            "/api/cataloging/discogs/import",
            json=copy_body,
        )
        self.assertEqual(first.status_code, 201, first.text)
        vinyl_id = first.json()["copy"]["vinyl_id"]
        self.assertEqual(vinyl_id, "VINYL-0001")

        record = self.client.get(f"/api/records/{vinyl_id}")
        self.assertEqual(record.status_code, 200)
        self.assertEqual(record.json()["copy"]["vinyl_id"], "VINYL-0001")

        second = self.client.post(
            "/api/cataloging/discogs/import",
            json=copy_body,
        )
        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(second.json()["copy"]["vinyl_id"], "VINYL-0002")
        self.assertEqual(
            first.json()["release"]["release_id"],
            second.json()["release"]["release_id"],
        )


if __name__ == "__main__":
    unittest.main()
