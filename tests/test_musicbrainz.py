import copy
import io
import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from vinyl_catalog.api import create_app
from vinyl_catalog.database import database_connection
from vinyl_catalog.musicbrainz import (
    MusicBrainzClient,
    MusicBrainzMalformedResponseError,
    MusicBrainzRateLimitError,
    MusicBrainzRateLimiter,
    find_matching_release,
)
from vinyl_catalog.service import CatalogService


FIXTURES = Path(__file__).parent / "fixtures"
SEARCH_FIXTURE = json.loads(
    (FIXTURES / "musicbrainz_release_search.json").read_text(encoding="utf-8")
)
RELEASE_FIXTURE = json.loads(
    (FIXTURES / "musicbrainz_release_detail.json").read_text(encoding="utf-8")
)
TRACK_TITLES = [
    track["title"]
    for track in RELEASE_FIXTURE["media"][0]["tracks"]
]


class MockResponse(io.BytesIO):
    def __init__(self, payload, headers=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        super().__init__(body)
        self.headers = headers or {}


class MusicBrainzClientTests(unittest.TestCase):
    def test_search_uses_contact_user_agent_and_encodes_release_query(self):
        seen = {}

        def opener(request, timeout):
            seen["url"] = request.full_url
            seen["user_agent"] = request.get_header("User-agent")
            seen["accept"] = request.get_header("Accept")
            seen["timeout"] = timeout
            return MockResponse(SEARCH_FIXTURE)

        client = MusicBrainzClient(
            user_agent="VinylCatalog Tests/1.0 (https://example.test/contact)",
            timeout=3.0,
            base_url="https://musicbrainz.test/ws/2",
            opener=opener,
            rate_limiter=MusicBrainzRateLimiter(interval_seconds=0),
        )
        releases = client.search_releases("OK Computer", "Radiohead")

        self.assertEqual(len(releases), 1)
        self.assertEqual(
            seen["user_agent"],
            "VinylCatalog Tests/1.0 (https://example.test/contact)",
        )
        self.assertEqual(seen["accept"], "application/json")
        self.assertEqual(seen["timeout"], 3.0)
        query = parse_qs(urlparse(seen["url"]).query)
        self.assertEqual(
            query["query"][0],
            'release:"OK Computer" AND artist:"Radiohead"',
        )
        self.assertEqual(query["fmt"], ["json"])

    def test_release_lookup_requests_recordings_and_checks_id(self):
        seen = {}

        def opener(request, timeout):
            seen["url"] = request.full_url
            return MockResponse(RELEASE_FIXTURE)

        result = MusicBrainzClient(
            opener=opener,
            rate_limiter=MusicBrainzRateLimiter(interval_seconds=0),
        ).get_release(RELEASE_FIXTURE["id"])
        query = parse_qs(urlparse(seen["url"]).query)
        self.assertEqual(query["inc"], ["recordings"])
        self.assertEqual(result["id"], RELEASE_FIXTURE["id"])

    def test_client_maps_rate_limit_and_malformed_json_errors(self):
        def rate_limited(request, timeout):
            raise HTTPError(
                request.full_url,
                503,
                "Service Unavailable",
                {"Retry-After": "2"},
                io.BytesIO(),
            )

        client = MusicBrainzClient(
            opener=rate_limited,
            rate_limiter=MusicBrainzRateLimiter(interval_seconds=0),
            rate_limit_retries=0,
        )
        with self.assertRaises(MusicBrainzRateLimitError) as raised:
            client.search_releases("OK Computer", "Radiohead")
        self.assertEqual(raised.exception.retry_after, "2")

        malformed = MusicBrainzClient(
            opener=lambda request, timeout: MockResponse(b"{invalid"),
            rate_limiter=MusicBrainzRateLimiter(interval_seconds=0),
        )
        with self.assertRaises(MusicBrainzMalformedResponseError):
            malformed.search_releases("OK Computer", "Radiohead")

    def test_client_retries_rate_limit_after_retry_header(self):
        calls = []
        sleeps = []

        def retry_once(request, timeout):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise HTTPError(
                    request.full_url,
                    503,
                    "Service Unavailable",
                    {"Retry-After": "3"},
                    io.BytesIO(),
                )
            return MockResponse(SEARCH_FIXTURE)

        with mock.patch(
            "vinyl_catalog.musicbrainz.time.sleep",
            side_effect=sleeps.append,
        ):
            result = MusicBrainzClient(
                opener=retry_once,
                rate_limiter=MusicBrainzRateLimiter(interval_seconds=0),
            ).search_releases("OK Computer", "Radiohead")

        self.assertEqual(len(result), 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [3.0])

    def test_rate_limiter_waits_at_least_one_second_between_requests(self):
        now = [0.0]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        limiter = MusicBrainzRateLimiter(
            clock=lambda: now[0],
            sleep=sleep,
        )
        limiter.wait()
        limiter.wait()
        self.assertEqual(sleeps, [1.0])


class FixtureMusicBrainzClient:
    def __init__(self, search_results=None, release_details=None):
        self.search_results = search_results or SEARCH_FIXTURE["releases"]
        self.release_details = release_details or {
            RELEASE_FIXTURE["id"]: RELEASE_FIXTURE,
        }
        self.search_calls = []
        self.release_calls = []

    def search_releases(self, title, artist, *, limit):
        self.search_calls.append((title, artist, limit))
        return copy.deepcopy(self.search_results)

    def get_release(self, release_mbid):
        self.release_calls.append(release_mbid)
        return copy.deepcopy(self.release_details[release_mbid])


class FixtureGeminiClient:
    configured = True

    def __init__(self):
        self.calls = []

    def propose_durations(
        self, *, album, artist, tracks, release_description=""
    ):
        self.calls.append((album, artist, tracks, release_description))
        return {
            "tracks": [
                {
                    "position": index,
                    "title": title,
                    "duration_ms": 180000 + index * 1000,
                    "confidence": "medium",
                    "source_url": f"https://example.test/{index}",
                    "notes": "Fixture review timing",
                }
                for index, title in enumerate(tracks, 1)
            ]
        }


class MusicBrainzMatchingTests(unittest.TestCase):
    def test_matching_requires_album_artist_and_complete_ordered_tracklist(self):
        client = FixtureMusicBrainzClient()
        result = find_matching_release(
            client,
            album_title="OK Computer",
            artist_names=["Radiohead"],
            track_titles=TRACK_TITLES,
        )
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["release"]["id"], RELEASE_FIXTURE["id"])
        self.assertEqual(
            result["tracks"][1]["duration_ms"],
            383493,
        )
        self.assertEqual(client.search_calls, [("OK Computer", "Radiohead", 5)])

    def test_ambiguous_release_matches_return_candidates_without_selecting(self):
        second_id = "7b09041b-0f79-3278-88d9-0552dd28d37f"
        second_search_result = copy.deepcopy(SEARCH_FIXTURE["releases"][0])
        second_search_result["id"] = second_id
        second_detail = copy.deepcopy(RELEASE_FIXTURE)
        second_detail["id"] = second_id
        client = FixtureMusicBrainzClient(
            search_results=[
                SEARCH_FIXTURE["releases"][0],
                second_search_result,
            ],
            release_details={
                RELEASE_FIXTURE["id"]: RELEASE_FIXTURE,
                second_id: second_detail,
            },
        )

        result = find_matching_release(
            client,
            album_title="OK Computer",
            artist_names=["Radiohead"],
            track_titles=TRACK_TITLES,
        )
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(len(result["candidates"]), 2)

    def test_matching_editions_use_release_group_consensus(self):
        release_group_id = "f5093c06-23e3-404f-afe0-fd3e8d5bbf12"
        second_id = "7b09041b-0f79-3278-88d9-0552dd28d37f"
        first_search_result = copy.deepcopy(SEARCH_FIXTURE["releases"][0])
        first_search_result["release-group"] = {"id": release_group_id}
        second_search_result = copy.deepcopy(first_search_result)
        second_search_result["id"] = second_id
        second_detail = copy.deepcopy(RELEASE_FIXTURE)
        second_detail["id"] = second_id
        client = FixtureMusicBrainzClient(
            search_results=[first_search_result, second_search_result],
            release_details={
                RELEASE_FIXTURE["id"]: RELEASE_FIXTURE,
                second_id: second_detail,
            },
        )

        result = find_matching_release(
            client,
            album_title="OK Computer",
            artist_names=["Radiohead"],
            track_titles=TRACK_TITLES,
        )

        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["release"]["id"], release_group_id)
        self.assertEqual(result["release"]["match_kind"], "release_group_consensus")
        self.assertEqual(result["release"]["candidate_count"], 2)
        self.assertEqual(result["tracks"][1]["duration_ms"], 383493)

    def test_different_track_order_does_not_match(self):
        result = find_matching_release(
            FixtureMusicBrainzClient(),
            album_title="OK Computer",
            artist_names=["Radiohead"],
            track_titles=list(reversed(TRACK_TITLES)),
        )
        self.assertEqual(result["status"], "no_match")


class MusicBrainzDurationAPITests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.database_path = Path(self.temporary_directory.name) / "catalog.db"
        self.musicbrainz = FixtureMusicBrainzClient()
        self.gemini = FixtureGeminiClient()
        self.client = TestClient(
            create_app(
                self.database_path,
                musicbrainz_client=self.musicbrainz,
                gemini_client=self.gemini,
            )
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def _create_release(self, track_titles=TRACK_TITLES):
        with database_connection(self.database_path) as connection:
            service = CatalogService(connection)
            artist = service.create_artist("Radiohead", "group")
            album = service.create_album("OK Computer")
            service.assign_artist_to_album(
                album["album_id"],
                artist["artist_id"],
                role="primary",
                credited_name="Radiohead",
            )
            release = service.create_release(album["album_id"])
            disc = service.create_disc(release["release_id"], 1)
            side = service.create_side(disc["disc_id"], "A", 1)
            tracks = [
                service.create_track(
                    side["side_id"],
                    title,
                    position=index,
                    catalog_duration_ms=300000 if index == 1 else None,
                    catalog_duration_source="discogs" if index == 1 else None,
                )
                for index, title in enumerate(track_titles, 1)
            ]
        return release, tracks

    def test_fill_updates_missing_durations_without_overwriting_discogs(self):
        release, tracks = self._create_release()

        response = self.client.post(
            f"/api/releases/{release['release_id']}/durations/musicbrainz"
        )

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["musicbrainz_release_id"], RELEASE_FIXTURE["id"])
        self.assertEqual(result["updated_track_count"], len(TRACK_TITLES) - 1)
        self.assertEqual(result["updated_tracks"][0]["catalog_duration_source"], "musicbrainz")
        record = self.client.get(f"/api/tracks/{tracks[0]['track_id']}").json()
        self.assertEqual(record["catalog_duration_ms"], 300000)
        self.assertEqual(record["catalog_duration_source"], "discogs")
        self.assertEqual(len(self.musicbrainz.search_calls), 1)

    def test_no_match_does_not_change_any_durations(self):
        release, tracks = self._create_release(
            ["Airbag", "Wrong Track", *TRACK_TITLES[2:]]
        )

        response = self.client.post(
            f"/api/releases/{release['release_id']}/durations/musicbrainz"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "no_match")
        self.assertEqual(response.json()["updated_tracks"], [])
        stored = self.client.get(f"/api/tracks/{tracks[1]['track_id']}").json()
        self.assertIsNone(stored["catalog_duration_ms"])

    def test_gemini_proposals_require_separate_apply(self):
        release, tracks = self._create_release()

        proposal = self.client.post(
            f"/api/releases/{release['release_id']}/durations/gemini"
        )

        self.assertEqual(proposal.status_code, 200, proposal.text)
        result = proposal.json()
        self.assertEqual(result["status"], "review_required")
        self.assertEqual(len(result["tracks"]), len(TRACK_TITLES) - 1)
        stored = self.client.get(f"/api/tracks/{tracks[1]['track_id']}").json()
        self.assertIsNone(stored["catalog_duration_ms"])

        applied = self.client.post(
            f"/api/releases/{release['release_id']}/durations/gemini/apply",
            json={"tracks": [{
                "track_id": tracks[1]["track_id"],
                "duration_ms": result["tracks"][0]["duration_ms"],
            }]},
        )

        self.assertEqual(applied.status_code, 200, applied.text)
        stored = self.client.get(f"/api/tracks/{tracks[1]['track_id']}").json()
        self.assertEqual(stored["catalog_duration_source"], "gemini_reviewed")
        self.assertIsNotNone(stored["catalog_duration_ms"])
        self.assertIsNone(
            self.client.get(f"/api/tracks/{tracks[2]['track_id']}")
            .json()["catalog_duration_ms"]
        )

    def test_ambiguous_matches_do_not_change_any_durations(self):
        second_id = "7b09041b-0f79-3278-88d9-0552dd28d37f"
        second_search_result = copy.deepcopy(SEARCH_FIXTURE["releases"][0])
        second_search_result["id"] = second_id
        second_detail = copy.deepcopy(RELEASE_FIXTURE)
        second_detail["id"] = second_id
        self.musicbrainz = FixtureMusicBrainzClient(
            search_results=[
                SEARCH_FIXTURE["releases"][0],
                second_search_result,
            ],
            release_details={
                RELEASE_FIXTURE["id"]: RELEASE_FIXTURE,
                second_id: second_detail,
            },
        )
        self.client.app.state.musicbrainz_client = self.musicbrainz
        release, tracks = self._create_release()

        response = self.client.post(
            f"/api/releases/{release['release_id']}/durations/musicbrainz"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ambiguous")
        self.assertEqual(response.json()["updated_tracks"], [])
        stored = self.client.get(f"/api/tracks/{tracks[1]['track_id']}").json()
        self.assertIsNone(stored["catalog_duration_ms"])


if __name__ == "__main__":
    unittest.main()
