import json
import unittest
from pathlib import Path

from vinyl_catalog.pressing import (
    NOT_SURE,
    apply_answer,
    apply_track_count,
    next_question,
    normalize,
    outcome,
    prepare_candidate,
)


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "bleach_discogs.json"


class PressingEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with FIXTURE_PATH.open(encoding="utf-8") as fixture:
            cls.releases = json.load(fixture)["releases"]
        cls.by_id = {release["id"]: release for release in cls.releases}

    def test_disc_count_identifies_the_deluxe_two_lp_release(self):
        candidate = self.by_id[2652102]
        self.assertEqual(normalize(candidate)["disc_count"], 2)
        self.assertEqual(
            normalize({"format": "2 x Vinyl, LP, Album, Deluxe Edition"})[
                "disc_count"
            ],
            2,
        )
        self.assertEqual(
            normalize({"format": "2 x Vinyl, LP, Album, Deluxe Edition"})[
                "format_descriptions"
            ],
            "Deluxe Edition",
        )

    def test_generic_lp_summary_does_not_assume_a_single_disc(self):
        self.assertIsNone(normalize({"format": "LP, Album"})["disc_count"])

    def test_question_selection_skips_matrix_when_all_candidates_share_it(self):
        candidates = [prepare_candidate(release) for release in self.releases]
        question = next_question(candidates, [])
        self.assertIsNotNone(question)
        self.assertNotEqual(question["attribute"], "matrix_runout")

    def test_known_disc_count_is_asked_before_higher_entropy_attributes(self):
        candidates = [
            prepare_candidate({
                "id": index,
                "format_quantity": 2 if index == 8 else 1,
                "format": "LP, Album, Variant " + str(index % 4),
            })
            for index in range(1, 9)
        ]
        question = next_question(candidates, [])
        self.assertEqual(question["attribute"], "disc_count")

    def test_not_sure_keeps_candidates_and_is_recorded_as_skipped(self):
        candidates = [
            prepare_candidate(self.by_id[1736344]),
            prepare_candidate(self.by_id[1645292]),
        ]
        remaining = apply_answer(candidates, "color", NOT_SURE)
        self.assertEqual(len(remaining), 2)
        self.assertIn("color", remaining[0]["_evidence"]["skipped"])

    def test_catalog_number_then_color_leaves_unknown_variants_as_probable(self):
        candidates = [
            prepare_candidate(release)
            for release in self.releases
            if normalize(release)["catalog_number"]
            and normalize(release)["catalog_number"].replace(" ", "").casefold() == "sp34"
        ]
        remaining = apply_answer(candidates, "color", "Aqua Swirled")
        self.assertEqual(
            [candidate["id"] for candidate in remaining],
            [1645292, 2094631, 2499473, 14568721],
        )
        self.assertEqual(outcome(remaining)["status"], "probable")
        self.assertEqual(remaining[0]["_evidence"]["matched"], ["color"])
        self.assertIn("color", remaining[1]["_evidence"]["missing"])

    def test_shared_matrix_is_not_a_useful_question_after_catalog_filter(self):
        release_ids = {1736344, 1645292, 2094631, 2499473, 7048701, 7048776}
        candidates = [
            prepare_candidate(release)
            for release in self.releases
            if release["id"] in release_ids
        ]
        question = next_question(candidates, ["catalog_number"])
        self.assertIsNotNone(question)
        self.assertNotEqual(question["attribute"], "matrix_runout")

    def test_track_count_keeps_candidates_without_track_count_as_weaker_evidence(self):
        candidates = [
            prepare_candidate({"id": 1, "tracklist": [{"position": "A1"}]}),
            prepare_candidate({"id": 2}),
            prepare_candidate({"id": 3, "tracklist": [{"position": "A1"}, {"position": "A2"}]}),
        ]
        remaining = apply_track_count(candidates, 1)
        self.assertEqual(
            [candidate["id"] for candidate in remaining],
            [1, 2],
        )
        self.assertEqual(outcome(remaining)["status"], "probable")

    def test_question_limit_is_two(self):
        candidates = [prepare_candidate(release) for release in self.releases]
        self.assertIsNone(next_question(candidates, ["country", "year"]))


if __name__ == "__main__":
    unittest.main()
