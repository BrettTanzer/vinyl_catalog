# Next steps: album-first onboarding and Refine Pressing (Phase 1)

Phase 1 was merged from `pressing-identification` to `main` via PR #1
(merge commit `548293a`). Tests: `$env:PYTHONPATH="src"; python -m unittest discover -s tests -v`

## Where the code is today
- `src/vinyl_catalog/cataloging.py`: Discogs search/mapping (`search_candidates`, `map_candidate`, `map_release_detail`, `map_tracklist`), `build_import_preview`, `import_release`. Pressing refinement compares candidates using `pressing.py`.
- `src/vinyl_catalog/discogs.py`: `DiscogsClient.search()` (type=release, format=Vinyl), `get_release()`. Token from `DISCOGS_TOKEN`.
- `src/vinyl_catalog/service.py`, `database.py`, `migrations/`: catalog model (Album, Release, Disc, Side, Track; Copy with VINYL-#### id, grading, location, loan fields).
- `src/vinyl_catalog/api.py` (FastAPI) and `static/` (mobile UI: app.js, index.html, styles.css).
- Read `docs/architecture.md` and `docs/schema-decisions.md` before changing the schema.

## Step 1.1: Album-first add
- Let Brett choose an album (Discogs master, or a representative release when no master exists) and save a Copy without any pressing questions.
- Copy gets a pressing status: `unresolved` (default) / `probable` / `exact`, plus an optional linked Discogs release id for probable/exact. Add a migration; keep existing data valid.
- UI: after choosing the album, go straight to the location/condition form and Save.
- **Completed locally:** migration 002 adds the Copy pressing fields; Discogs search results are grouped by master and resolve to a representative release; saving goes directly from album selection to Copy details with status `unresolved`.

## Step 1.2: Reference timings
- Store tracklist, side letters and durations from the master/representative release. Record the provider for catalog durations; store measured timings separately so they can override reference values later.
- **Completed locally:** release imports persist Discogs tracklist, discs, sides, and catalog durations; migration 003 adds nullable provider provenance (`discogs` or `musicbrainz`) without changing existing timing values. Independently verified durations remain the measured value.

## Step 1.3: Refine Pressing engine (`src/vinyl_catalog/pressing.py`)
Pure functions, no network, fully unit-tested:
- `normalize(release_detail) -> attributes`: disc count (formats[].qty), vinyl color/format text (formats[].text), format descriptions (Reissue, Repress, Remastered, Promo, Test Pressing, Unofficial Release, Picture Disc), label name, catalog number (normalize spacing/punctuation/case: "SP 34" == "SP34" != "SP 034"), country, year, barcode (digits only), matrix/runout per side (whitespace/punctuation-insensitive), track count.
- `next_question(candidates, answered)`: for each attribute, partition candidates by value; skip it when every candidate has the same value or fewer than ~half have any value; score = expected candidates eliminated (entropy or 1 - sum(p^2)) × ease weight. When known to vary, disc count is asked before less direct attributes. A generic "LP" summary does not imply one disc; after answers narrow the set to at most 20 releases, fetch release details to get Discogs' format quantity. Ease: disc count/color 1.0; catalog number/label 0.8; country/year 0.6; barcode 0.5; matrix 0.3. Return the question with answer choices drawn from the candidates plus "Not sure".
- `apply_answer(candidates, attribute, value)`: keep matches. Candidates with NO value for that attribute stay, but are marked weaker. "Not sure" removes nothing and marks the attribute as skipped.
- `outcome(candidates)`: Exact = one left, matched on at least one real answered attribute; Probable = more than one left and one clearly better supported (others only survived through missing data); Unresolved = nothing left can separate them. Always return remaining candidate ids and the evidence used.
- Also accept play evidence later: `apply_track_count(candidates, n)` eliminates editions with a different track count.
- **Completed locally:** `pressing.py` implements the pure comparison helpers and tests them against the captured Bleach releases. If a candidate lacks a color or other answered attribute, it remains in play; a unique known-color match is Probable when undocumented candidates still survive, not Exact.

### Tests with `tests/fixtures/bleach_discogs.json` (40 releases, master 13773)
Facts from the fixture to assert against:
- 6 US Sub Pop releases share matrix "SP-34-A Kdisc ch L-32926" / "SP-34-B ...": 1736344, 1645292, 2094631, 2499473, 7048701, 7048776. Matrix must never be chosen as a question when only these remain.
- 3 Australian DAMP 114 reissues share "DAMP114-A1": 9931559, 36415987, 36415975.
- 5 releases have no matrix: 4063446, 19698643, 19600486, 4362627, 32289057.
- Catalog-number families: SP 34/SP34 (US Sub Pop), SP 034 (2011/2021 remasters), GEF-24433 (Geffen Europe), DAMP 114 (Australia), TUPLP6 (UK Tupelo), SP 834 (2009 Deluxe, 2 LP).
- Track counts: 31 releases have 11 tracks, 8 have 13, 1 has 25 (2009 Deluxe, 2652102).
Test cases:
1. With all 40, the first question is NOT matrix (expect catalog number or color).
2. Answering catalog "SP 34" then color "black/none listed" for the 6 shared-matrix US releases ends Probable or Unresolved, never Exact, and never asks matrix.
3. Answering a unique known color (e.g. "Aqua Swirled", 1645292) leaves candidates with missing color data in play; the outcome is Probable when one candidate has stronger evidence and Unresolved otherwise.
4. "Not sure" never removes a candidate.
5. Track count 25 isolates 2652102; track count 13 removes all 11-track releases.
6. At most 2 questions are asked before stopping when Brett chooses "stop" (stop anytime returns the current outcome).

## Step 1.4–1.6
- **1.4 and 1.5 completed locally:** `POST /copies/{id}/pressing/refine` starts from the album's Discogs master versions; `POST .../answer`, `POST .../stop`, `GET .../state`, and `POST .../select` support the refinement. Each state is stored as an Identification Event and its candidate summaries/evidence. The Copy page preserves location/condition while linking the selected release and setting Probable or Exact. A saved Copy can be reopened by VINYL ID, and the completion page has a direct "Refine pressing" action. An active refinement can be restarted to refresh the candidate data. The mobile app opens to a searchable Collection view, with detail, location-edit, refinement, and confirmed-delete actions plus persistent Collection/Add navigation.
- Listening-based matching from track recognition is not wired into this UI yet; it remains dependent on the later Vinyl Listener integration. The pure engine accepts track-count evidence when available.
- **1.6 completed locally:** removed the legacy single-release questionnaire helper and endpoint after confirming no application clients relied on them.

## Step 1.7: MusicBrainz duration fill
- **Completed locally:** `musicbrainz.py` searches a small set of releases with a descriptive User-Agent and a shared one-request-per-second limiter. It accepts a result only when album title, artist credit, and the complete ordered tracklist match; ambiguous and unmatched results do not change catalog data.
- `POST /api/releases/{release_id}/durations/musicbrainz` fills only missing catalog durations and marks their source as `musicbrainz`. Existing Discogs or MusicBrainz values are preserved. Provider failures return explicit API errors.
- The record detail page offers **Fill missing durations from MusicBrainz** only when durations are missing, with accessible progress/results and candidate details for unresolved matches. It displays the primary cover, places Identifiers second, groups Pressing under Copy, and shows available per-track durations, transition metadata, identifiers, and artist credits.
- Tests use captured MusicBrainz JSON fixtures; no live provider call or credential is needed to run the suite.

## Step 1.9: SleeveScan photo onboarding
- Google Cloud Vision web detection and OCR run server-side. The prepared JPEG, OCR text, and explanation are transient and are never saved by Vinyl Catalog.
- Discogs page matches resolve through an album Master to its designated main release. The main release is displayed as reference metadata, not represented as the physical Copy's exact pressing.
- Candidate triage keeps track titles/timings, matrix/runout, and Discogs spine-related notes visible. Manual barcode, artist/title, catalog-number, and direct release-ID lookup remain available.
- Every photo lookup searches Discogs from OCR-derived artist/title text even when Google Vision also found an image-page match. OCR-backed results outrank conflicting visual guesses, and the explanation reports whether each query came from OCR or an image clue.
- Gemini receives the sleeve photo. Its grounded artist/album clues become the first Discogs searches, while its observed text supplies fallback Discogs queries. When visible catalog number, label, country, or year uniquely identifies one version under the verified master, that version becomes the reference release; the physical Copy remains unresolved. Cloud Vision is not called and no photo/Gemini response is persisted.
- Rapid photo mode selects the most likely album and offers only OK or Review later. Both actions create an unresolved Copy with default unknown/empty optional fields; Review later also sets `needs_review`, which is filterable in Collection and clearable from record detail.

## Commit plan
One commit per step (1.1, 1.2, 1.3 + fixture, 1.4, 1.5, 1.6, 1.7). Run the full test suite before each commit. Update docs/PLAN.md checkboxes and Session log.
