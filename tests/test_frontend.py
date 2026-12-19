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
        self.assertEqual(
            entry.headers["cache-control"],
            "no-store, no-cache, must-revalidate",
        )
        self.assertIn("Moxy Vinyl Catalog", entry.text)
        self.assertIn('name="theme-color" content="#0d173e"', entry.text)
        self.assertIn("© 2026 MoxyAI LLC", entry.text)

        catalog = self.client.get("/catalog")
        self.assertEqual(catalog.status_code, 200)

        css = self.client.get("/static/styles.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("text/css", css.headers["content-type"])
        self.assertEqual(
            css.headers["cache-control"],
            "no-store, no-cache, must-revalidate",
        )
        self.assertIn("--accent-cool: #4cc9ff", css.text)
        self.assertIn("linear-gradient(120deg, var(--accent), var(--accent-strong))", css.text)

        javascript = self.client.get("/static/app.js")
        self.assertEqual(javascript.status_code, 200)
        self.assertIn("javascript", javascript.headers["content-type"])
        self.assertEqual(
            javascript.headers["cache-control"],
            "no-store, no-cache, must-revalidate",
        )

    def test_existing_api_and_docs_remain_available(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(self.client.get("/docs").status_code, 200)
        self.assertEqual(self.client.get("/openapi.json").status_code, 200)

    def test_frontend_contract_and_safe_api_usage(self):
        html = self.client.get("/").text
        css = self.client.get("/static/styles.css").text
        javascript = self.client.get("/static/app.js").text

        self.assertIn('href="static/styles.css"', html)
        self.assertIn('src="static/app.js"', html)
        self.assertIn("Find the record", html)
        self.assertIn("My Collection", html)
        self.assertIn('id="nav-collection"', html)
        self.assertIn('id="nav-settings"', html)
        self.assertIn('id="step-device"', html)
        self.assertIn('id="device-back-to-settings"', html)
        self.assertIn('class="picker photo-action photo-action-camera"', html)
        self.assertIn('class="picker photo-action photo-action-library"', html)
        self.assertIn('className = "inline-room-editor"', javascript)
        self.assertIn('Save room', javascript)
        self.assertIn(">Settings</span>", html)
        self.assertIn('data-theme-choice="modern"', html)
        self.assertIn('data-theme-choice="70s"', html)
        self.assertIn('vinyl-catalog.appearance', javascript)
        self.assertIn('document.documentElement.dataset.theme', javascript)
        self.assertIn('html[data-theme="modern"]', css)
        self.assertIn('id="refresh-devices"', html)
        self.assertIn('details.className = "record-section"', javascript)
        self.assertIn('className = "device-detail-hero"', javascript)
        self.assertIn('return `${brand} Television`', javascript)
        self.assertIn('"/api/playback/group"', javascript)
        self.assertIn("Add to HomeView", javascript)
        self.assertIn("Remove from HomeView", javascript)
        self.assertIn('id="nav-add-record"', html)
        self.assertIn('id="device-form"', html)
        self.assertIn('id="collection-search"', html)
        self.assertIn('id="collection-location-filter"', html)
        self.assertIn('id="collection-sort"', html)
        self.assertIn("Choose an album", html)
        self.assertIn("Save Copy", html)
        self.assertIn("Open an existing Copy", html)
        self.assertIn('id="record-lookup-form"', html)
        self.assertIn('id="refine-pressing-after-save"', html)
        self.assertNotIn("Compare plausible pressings", html)
        self.assertNotIn("Import preview", html)
        self.assertIn('id="copy-form"', html)
        self.assertIn('id="location"', html)
        self.assertIn('id="sealed"', html)
        self.assertIn('id="playable-status"', html)
        self.assertIn('id="loaned-to"', html)
        self.assertNotIn('id="confirm-import"', html)
        self.assertIn("VINYL", html)
        self.assertIn("/api/collection", javascript)
        self.assertIn("sortCollectionItems", javascript)
        self.assertIn("vinyl-catalog.collection-sort", javascript)
        self.assertIn("cover-picker-grid", javascript)
        self.assertIn("/images/upload", javascript)
        self.assertIn("up to 10 provider images", javascript)
        self.assertIn("Remove upload", javascript)
        self.assertIn("!image.external_url", javascript)
        self.assertIn("prepareCoverUpload", javascript)
        self.assertIn("object-fit: contain", css)
        self.assertIn("Refine pressing", javascript)
        self.assertIn("/api/playback/devices", javascript)
        self.assertIn("/api/playback/devices/discover", javascript)
        self.assertIn("HA paired — pair in Music Assistant", javascript)
        self.assertIn('safeText(locationSection, "h3", "Location");', javascript)
        self.assertIn("Fill missing durations from MusicBrainz", javascript)
        self.assertIn("`${track.position}. ${track.title}${trackDuration ? ` (${trackDuration})` : \"\"}`", javascript)
        self.assertNotIn("catalogSource", javascript)
        self.assertNotIn("Catalog (${catalogSource})", javascript)
        self.assertIn("No durations or pressing data were changed.", javascript)
        self.assertIn("Ask Gemini for reviewed timings", javascript)
        self.assertIn("Apply reviewed timings", javascript)
        self.assertNotIn("track.source_url ? ` — ${track.source_url}` : \"\"", javascript)
        self.assertIn("/durations/musicbrainz", javascript)
        self.assertIn("Delete copy", javascript)
        self.assertIn('"Select"', javascript)
        self.assertIn("grid-template-columns: repeat(4, minmax(0, 1fr))", css)
        self.assertIn('"Details"', javascript)
        self.assertIn('"Refine"', javascript)
        self.assertIn("openDevice(device)", javascript)
        self.assertIn("renderDeviceDetail(device)", javascript)
        self.assertIn("Room not assigned", javascript)
        self.assertIn("grid-template-columns: repeat(3, minmax(0, 1fr))", css)
        self.assertNotIn("Select for playback", javascript)
        self.assertIn("/api/playback/selection", javascript)
        self.assertIn("/api/copies/${encodeURIComponent(record.copy.copy_id)}", javascript)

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
            "Audio Reference",
            "Temporary Capture",
        )
        combined = f"{html}\n{javascript}".lower()
        for phrase in prohibited:
            self.assertNotIn(phrase.lower(), combined)

    def test_album_first_selection_and_state_contract(self):
        html = self.client.get("/").text
        javascript = self.client.get("/static/app.js").text

        self.assertIn(
            'id="select-album"'
            ' class="primary-button" disabled>Select album',
            html,
        )
        self.assertNotIn('id="continue-candidate"', html)
        self.assertIn("normalizeDiscogsReleaseId", javascript)
        self.assertIn("selectPrimaryCandidate", javascript)
        self.assertIn("clearCandidateSelection", javascript)
        self.assertIn("canSelectPhysicalRecord", javascript)
        self.assertIn('safeText(pressingSection, "h4", "Pressing");', javascript)
        self.assertIn("/pressing/refine", javascript)
        self.assertIn("Start a new comparison", javascript)
        self.assertIn("/api/records/${encodeURIComponent(vinylId)}", javascript)
        self.assertIn("Not sure", javascript)
        self.assertIn("/api/cataloging/discogs/album-selection", javascript)
        self.assertIn(
            'radio.name = "candidate-album"',
            javascript,
        )
        self.assertIn(
            'document.querySelector("#select-album").disabled',
            javascript,
        )
        self.assertIn('button.textContent = "Save Copy";', javascript)

    def test_sleeve_scan_supports_triage_and_persistent_rapid_review_queue(self):
        html = self.client.get("/").text
        javascript = self.client.get("/static/app.js").text
        css = self.client.get("/static/styles.css").text

        self.assertIn('id="sleeve-camera"', html)
        self.assertIn('id="rapid-scan"', html)
        self.assertNotIn("One photo, one likely album", html)
        self.assertNotIn("Start with the sleeve", html)
        self.assertIn('id="rapid-accept"', html)
        self.assertIn('id="rapid-review"', html)
        self.assertIn("Why these matches?", html)
        self.assertIn("item.authoritative", javascript)
        self.assertIn("image clue", javascript)
        self.assertIn("Gemini reviewed", javascript)
        self.assertIn("Runout / matrix", javascript)
        self.assertIn("Sleeve / spine clues", javascript)
        self.assertIn('needs_review: needsReview', javascript)
        self.assertIn("Needs review", javascript)
        self.assertIn("Mark review complete", javascript)
        self.assertIn("Reference Release", javascript)
        self.assertIn('id="tab-release-id"', html)
        self.assertIn('aria-controls="release-id-form"', html)
        self.assertIn("Add Collection", html)
        self.assertNotIn("Rapid-fire mode", html)
        self.assertNotIn("Photo lookup needs a Google Cloud Vision API key", html)
        self.assertNotIn("Live lookup needs a Discogs token", javascript)
        self.assertNotIn("reference, not your verified pressing", javascript)
        self.assertIn(".rapid-actions", css)
        self.assertIn("overflow-y: auto", css)
        self.assertIn("scrollbar-width: none", css)
        self.assertIn("overflow-x: hidden", css)
        self.assertIn("--accent: #ff5870", css)

    def test_record_detail_sections_and_track_metadata(self):
        javascript = self.client.get("/static/app.js").text
        css = self.client.get("/static/styles.css").text
        render_record = javascript.split("function renderRecord(record)", 1)[1]

        identity_position = render_record.index("container.appendChild(identity);")
        identifiers_position = render_record.index(
            "container.appendChild(identifierSection);"
        )
        location_position = render_record.index(
            "container.appendChild(locationSection);"
        )
        copy_position = render_record.index("container.appendChild(copySection);")
        tracks_position = render_record.index("container.appendChild(hierarchy);")
        delete_position = render_record.index("container.appendChild(deleteSection);")
        self.assertLess(identity_position, identifiers_position)
        self.assertLess(identifiers_position, location_position)
        self.assertLess(location_position, copy_position)
        self.assertLess(copy_position, tracks_position)
        self.assertLess(tracks_position, delete_position)

        self.assertIn('identity.classList.add("has-cover")', render_record)
        self.assertNotIn("Location: ${record.location.name}", render_record)
        self.assertIn("copySection.appendChild(pressingSection)", render_record)
        self.assertIn("track.printed_duration_ms", render_record)
        self.assertIn("track.verified_duration_ms", render_record)
        self.assertIn("track.transition_notes", render_record)
        self.assertIn("(track.artists || [])", render_record)
        self.assertIn("credit.role?.trim()", render_record)
        self.assertIn(".track-credits", css)
        self.assertIn("font-size: 0.78rem", css)

    def test_candidate_selection_is_grouped_by_discogs_master(self):
        javascript = self.client.get("/static/app.js").text
        primary_section = javascript.split("function selectCandidate(releaseId)", 1)[1]
        self.assertIn("selectPrimaryCandidate", primary_section)
        self.assertIn("canSelectPhysicalRecord", primary_section)
        self.assertIn("seenAlbums", javascript)
        self.assertIn("master-", javascript)

    def test_playback_controls_belong_to_collection_not_search_results(self):
        javascript = self.client.get("/static/app.js").text
        candidates = javascript.split("function renderCandidates()", 1)[1].split(
            "function selectCandidate", 1
        )[0]
        collection = javascript.split("function renderCollection()", 1)[1].split(
            "async function showCollection", 1
        )[0]
        self.assertNotIn("selectForPlayback", candidates)
        self.assertIn("selectForPlayback(item.vinyl_id, isSelected)", collection)
        self.assertIn("playbackButton.disabled = !state.playbackSelectionKnown", collection)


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
                "master_id": 456,
                "labels": [{"name": "Example Records", "catno": "EXP-123"}],
                "formats": [{
                    "name": "Vinyl",
                    "qty": "2" if release_id == 124 else "1",
                    "descriptions": ["LP", "Album"],
                }],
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
                    *(
                        [
                            {"position": "C1", "title": "Side C", "duration": "3:30"},
                            {"position": "D1", "title": "Side D", "duration": "4:12"},
                        ]
                        if release_id == 124
                        else []
                    ),
                ],
            },
            "rate_limit": {},
        }

    def get_master(self, master_id):
        return {
            "detail": {"id": master_id, "main_release": 123},
            "rate_limit": {},
        }

    def get_master_versions(self, master_id):
        return {
            "versions": [
                {
                    "id": 123,
                    "status": "Accepted",
                    "title": "The Example Album",
                    "year": 1977,
                    "country": "US",
                    "label": "Example Records",
                    "catno": "EXP-123",
                    "format_quantity": 1,
                    "formats": [{"name": "Vinyl", "qty": "1", "descriptions": ["LP"]}],
                },
                {
                    "id": 124,
                    "status": "Accepted",
                    "title": "The Example Album",
                    "year": 2009,
                    "country": "US",
                    "label": "Example Records",
                    "catno": "EXP-123-D",
                    "format_quantity": 2,
                    "formats": [{"name": "Vinyl", "qty": "2", "descriptions": ["LP"]}],
                },
            ],
            "rate_limit": {},
        }


class MissingQuantityDiscogsClient(MockDiscogsClient):
    def __init__(self):
        super().__init__()
        self.release_detail_requests = []

    def get_master_versions(self, master_id):
        return {
            "versions": [
                {
                    "id": release_id,
                    "status": "Accepted",
                    "title": "The Example Album",
                    "year": 1989,
                    "country": "US",
                    "label": "Sub Pop",
                    "catno": catno,
                    "format": "LP, Album",
                }
                for release_id, catno in (
                    (201, "SP 834"),
                    (202, "SP 834"),
                    (203, "SP 34"),
                )
            ],
            "rate_limit": {},
        }

    def get_release(self, release_id):
        self.release_detail_requests.append(release_id)
        response = super().get_release(release_id)
        detail = response["detail"]
        detail["year"] = 1989
        detail["country"] = "US"
        detail["labels"] = [{
            "name": "Sub Pop",
            "catno": "SP 34" if release_id == 203 else "SP 834",
        }]
        detail["formats"] = [{
            "name": "Vinyl",
            "qty": "2" if release_id == 202 else "1",
            "descriptions": ["LP", "Album"],
        }]
        return response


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

    def test_album_first_add_saves_unresolved_copy_and_record_view(self):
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

        album_selection = self.client.post(
            "/api/cataloging/discogs/album-selection",
            json={"master_id": candidate["master_id"], "release_id": release_id},
        )
        self.assertEqual(album_selection.status_code, 200, album_selection.text)
        self.assertEqual(album_selection.json()["detail"]["discogs_release_id"], 123)
        release_fallback = self.client.post(
            "/api/cataloging/discogs/album-selection",
            json={"release_id": 124},
        )
        self.assertEqual(release_fallback.status_code, 200, release_fallback.text)
        self.assertEqual(
            release_fallback.json()["detail"]["discogs_release_id"], 124
        )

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
            "release_id": 123,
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
        self.assertEqual(first.json()["copy"]["pressing_status"], "unresolved")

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

    def test_refine_pressing_updates_existing_copy_and_imports_double_disc_release(self):
        imported = self.client.post(
            "/api/cataloging/discogs/import",
            json={
                "release_id": 123,
                "confirmed": True,
                "copy": {"media_grade": "NM", "playable_status": "playable"},
            },
        )
        self.assertEqual(imported.status_code, 201, imported.text)
        original_copy = imported.json()["copy"]

        started = self.client.post(
            f"/api/copies/{original_copy['copy_id']}/pressing/refine"
        )
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()["question"]["attribute"], "disc_count")
        self.assertEqual(len(started.json()["candidates"]), 2)

        answered = self.client.post(
            f"/api/copies/{original_copy['copy_id']}/pressing/refine/answer",
            json={"attribute": "disc_count", "value": "2"},
        )
        self.assertEqual(answered.status_code, 200, answered.text)
        self.assertEqual(answered.json()["outcome"]["status"], "exact")
        self.assertEqual(
            answered.json()["outcome"]["candidate_ids"],
            [124],
        )
        resumed = self.client.get(
            f"/api/copies/{original_copy['copy_id']}/pressing/refine/state"
        )
        self.assertEqual(resumed.json()["answers"][0]["value"], "2")

        rejected = self.client.post(
            f"/api/copies/{original_copy['copy_id']}/pressing/refine/select",
            json={
                "discogs_release_id": 999,
                "pressing_status": "exact",
            },
        )
        self.assertEqual(rejected.status_code, 422)

        selected = self.client.post(
            f"/api/copies/{original_copy['copy_id']}/pressing/refine/select",
            json={
                "discogs_release_id": 124,
                "pressing_status": "exact",
            },
        )
        self.assertEqual(selected.status_code, 200, selected.text)
        self.assertEqual(selected.json()["copy"]["copy_id"], original_copy["copy_id"])
        self.assertEqual(selected.json()["copy"]["vinyl_id"], "VINYL-0001")
        self.assertEqual(selected.json()["copy"]["pressing_status"], "exact")
        self.assertEqual(selected.json()["copy"]["discogs_release_id"], 124)
        self.assertEqual(selected.json()["copy"]["media_grade"], "NM")
        self.assertEqual(len(selected.json()["discs"]), 2)

        state = self.client.get(
            f"/api/copies/{original_copy['copy_id']}/pressing/refine/state"
        )
        self.assertFalse(state.json()["active"])
        self.assertEqual(state.json()["selected_discogs_release_id"], 124)

    def test_refinement_fetches_details_after_catalog_number_to_ask_disc_count(self):
        imported = self.client.post(
            "/api/cataloging/discogs/import",
            json={
                "release_id": 123,
                "confirmed": True,
                "copy": {"media_grade": "NM", "playable_status": "playable"},
            },
        )
        self.assertEqual(imported.status_code, 201, imported.text)
        copy_id = imported.json()["copy"]["copy_id"]
        discogs = MissingQuantityDiscogsClient()
        self.client.app.state.discogs_client = discogs

        started = self.client.post(f"/api/copies/{copy_id}/pressing/refine")
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()["question"]["attribute"], "catalog_number")
        self.assertEqual(discogs.release_detail_requests, [])

        narrowed = self.client.post(
            f"/api/copies/{copy_id}/pressing/refine/answer",
            json={"attribute": "catalog_number", "value": "SP 834"},
        )
        self.assertEqual(narrowed.status_code, 200, narrowed.text)
        self.assertCountEqual(discogs.release_detail_requests, [201, 202])
        self.assertEqual(narrowed.json()["question"]["attribute"], "disc_count")
        self.assertEqual(
            [choice["value"] for choice in narrowed.json()["question"]["choices"]],
            [1, 2],
        )

        two_disc = self.client.post(
            f"/api/copies/{copy_id}/pressing/refine/answer",
            json={"attribute": "disc_count", "value": "2"},
        )
        self.assertEqual(two_disc.status_code, 200, two_disc.text)
        self.assertEqual(two_disc.json()["outcome"]["candidate_ids"], [202])
        self.assertCountEqual(discogs.release_detail_requests, [201, 202])


if __name__ == "__main__":
    unittest.main()
