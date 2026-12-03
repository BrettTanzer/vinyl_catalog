# HomeView Turntable: Project Plan (living document)

Copilot: read this at the start of each session, work on the first unchecked item, and update the checkboxes and Session log before finishing.

Goal: turntable audio (A2D2 stream) plays through HomePods; the system detects vinyl audio, identifies album and track, keeps an authoritative catalog of Brett's ~200 records, and shows accurate Now Playing in HomeView with minimal manual interaction. NFC is paused/optional.

Repos (local, under C:\Users\brettt\OneDrive\GitHub\):
- vinyl_catalog: GitHub BrettTanzer/vinyl_catalog. Phase 1 merged to main via PR #1 (merge commit 548293a); implementation branch: `pressing-identification`.
- vinyl_listener: fork BrettTanzer/vinyl_listener. main v1.6.1; branch rms-diagnostics (v1.6.2).

## Decisions (locked 2026-12-02)
1. **Album-first onboarding.** Add a record by choosing the album (Discogs master), save the Copy (location, condition) with Pressing: Unresolved. No mandatory pressing questions.
2. **Reference timings.** Store the master tracklist, sides and durations; fill missing durations from MusicBrainz (only 8 of 40 Bleach releases have durations on Discogs). No durations means sound-only detection.
3. **Timings are hints, not triggers.** The Listener uses expected times to focus detection of track changes, end of side/runout and side turns. Audio wins on disagreement. Tolerance is a few seconds.
4. **Learning.** Each full play records actual track starts, side lengths and runout for that Copy (permanent Catalog data). After 1–2 clean plays, measured timings replace the reference ones.
5. **Optional Refine Pressing.** A candidate-comparison engine on the Copy page asks at most 1–2 high-value questions with answer choices from the candidates. "Not sure" never eliminates a candidate. Play evidence (tracklist/track count) also eliminates editions. Outcomes: Exact / Probable / Unresolved.
6. Exact / Probable / Unresolved stay distinct; Unresolved is a successful outcome.

## Phase 1: Catalog album-first (repo vinyl_catalog; complete on main)
Details: docs/NEXT_STEPS_album_first.md
- [x] Single-candidate Select Physical Record fix committed and pushed (8c0cb66); 41 tests pass
- [x] Bleach Discogs fixture captured: tests/fixtures/bleach_discogs.json (commit it with step 1.3)
- [x] 1.1 Album-first add: pick album/master, save Copy with pressing_status = unresolved (schema migration if needed)
- [x] 1.2 Reference tracklist/sides/durations stored on the album/release; Discogs/MusicBrainz source recorded for catalog durations
- [x] 1.3 Refine Pressing engine (`pressing.py`): normalize Discogs release attributes, skip non-discriminating attributes, score questions by split value × ease, handle missing data and "Not sure", and produce Exact / Probable / Unresolved outcomes. Unit tests use the Bleach fixture.
- [x] 1.4 API endpoints: start refinement for a Copy, answer, get state/outcome, and select a candidate. Answers and candidate evidence are persisted with Identification Events/Candidates; applying a selection reuses the existing Copy and preserves its condition/location.
- [x] 1.5 Mobile UI: a collection-first home view supports searching/filtering copies by title, artist, location, and pressing status; cards show cover art, release year, and actions for detail, refinement, and confirmed deletion. Detail view supports location edits and refinement, with persistent Collection/Add navigation and an empty-collection onboarding action.
- [x] 1.6 Retire the old single-release pressing questionnaire helper and endpoint
- [x] 1.7 MusicBrainz duration fill (lookup by release/recording; respect rate limit 1 req/s; set a proper User-Agent); tests with recorded fixtures
- [x] 1.8 Merged to main via PR #1 (548293a); architecture and checkpoint updated

## Phase 2: Listener diagnostics (repo vinyl_listener)
- [ ] 2.0 Brett rotates the exposed MQTT password (HA and add-on config) — required first
- [ ] 2.1 Install/confirm v1.6.2 rms-diagnostics build on HA Green; verify persistent network_stream operation
- [ ] 2.2 Collect RMS/peak logs for representative cases: normal track gaps, gapless, quiet passages, live, runout, needle lift, side end
- [ ] 2.3 Analyze RMS vs peak; define separate "audio present" and "track boundary" detectors with thresholds and hold times
- [ ] 2.4 Implement improved audio-present detection; publish audio-present state over MQTT
- [ ] 2.5 Resolve reproducible connection/resource warnings; startup/reconnect reliability tests

## Phase 3: Connect Listener and Catalog
- [ ] 3.1 Catalog exposes "active album/copy" and its expected timings (local API) to the Listener
- [ ] 3.2 Listener uses expected timings as hints around predicted track changes, side end/runout
- [ ] 3.3 Listener track IDs matched against the album tracklist; play evidence eliminates mismatching editions
- [ ] 3.4 Per-Copy measured timings recorded after full plays; switch to measured timings after 1–2 clean plays
- [ ] 3.5 Identity fusion basics: Selected / Active / Queued album; surface conflicts instead of silently replacing

## Phase 4: HomeView player
- [ ] 4.1 Bottom-right Play/Pause states plus unavailable/loading behavior
- [ ] 4.2 Manual-pause latch (deliberate pause not overridden by detection)
- [ ] 4.3 Needle down/audio present starts playback; needle up/end stops or resets; autoplay fallback when uncertain
- [ ] 4.4 Now Playing metadata: artwork, artist, album, track, side/position, confidence state
- [ ] 4.5 Pre-roll buffering 5–10 s (only after 4.1–4.4 are stable)

## Phase 5: Reliability and wrap-up
- [ ] 5.1 Failure testing: HA/Listener/Catalog restarts, A2D2 down, network drops, MQTT down, provider failures, ambiguous/bootleg releases (Great White Wonder), gapless/live/noisy records, manual pause, runout
- [ ] 5.2 Confirm Catalog data (db, images, audio references) survives app/container upgrades on HA Green
- [ ] 5.3 Decide whether NFC is needed at all
- Deferred: local DNS/AdGuard, chrome-free HomeView, native app, multiroom, large-scale NFC

## Good ideas not yet implemented
- **Cover-photo-assisted album identification:** Let the user photograph or select an album cover, use local OCR/barcode recognition and optionally evaluate image-web matching to suggest a Discogs Master, then require confirmation. A cover image is for album-level identification, not reliable pressing selection. Before building a bulk workflow, test a representative set of the user's collection and measure correct-master matches, manual corrections, cost, and privacy implications of any third-party image service.

## Session log
- 2026-12-02: Repo state verified; single-candidate fix pushed (8c0cb66); branch pressing-identification created; album-first decision made; Bleach fixture captured and analyzed. Next: 1.1.
- 2026-12-02: Completed step 1.1 locally: added schema v2 pressing fields and migration, master-to-representative-release selection, and direct album-first Copy save with `unresolved` status. Full test suite passes.
- 2026-12-02: Implemented steps 1.3–1.5 locally: Discogs master-version comparison, evidence-aware two-question refinement, persisted question/candidate history, and a Copy-page flow that updates the existing Copy to a selected release. Discogs-missing attributes keep candidates in the result, so matching a known color can be Probable rather than falsely Exact. Listening-based track identification still depends on the later Listener integration.
- 2026-12-02: Completed step 1.2 locally: release imports preserve Discogs tracklists, disc/side ordering and duration values; catalog durations now store Discogs/MusicBrainz provenance, and migration 003 preserves prior timing values with unknown provenance left NULL. Measured values remain represented by `verified_duration_ms`. Full suite: 61 tests passed.
- 2026-12-02: Completed step 1.6 locally: removed the obsolete single-release question generator and its API route; the candidate-comparison refinement flow remains. Full suite: 62 tests passed.
- 2026-12-02: Completed step 1.7 locally: MusicBrainz lookup requires an exact album, artist, and ordered-tracklist match, respects the one-request-per-second limit, and fills only missing catalog durations. Added the record-page action, fixture-backed tests, provider error handling, and per-track timing/credit details. Full suite: 73 tests passed.
- 2026-12-02: Completed step 1.8: PR #1 merged to main as 548293a. Verified the feature tip is contained in origin/main; full suite (73), frontend suite (9), browser checks, and diff checks passed. Updated the architecture and session checkpoints.
