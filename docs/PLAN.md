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
- [x] 2.0 Brett rotated the exposed MQTT password in Home Assistant and the Listener add-on config — required first
- [x] 2.1 Confirmed v1.6.2 rms-diagnostics on HA Green; after restart, add-on remained running and reported the audio source available
- [ ] 2.2 With `debug_mode` enabled, collect RMS/peak logs for representative cases: normal track gaps, gapless, quiet passages, live, runout, needle lift, side end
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
- **One Catalog across multiple HA Greens:** Brett wants one shared Catalog across all physical home locations, excluding On Loan. A possible approach is a single authoritative Catalog accessed over an encrypted private network, with separate playback selections per home. The current local-only connection and singleton selection do not implement this; do not share the SQLite file directly between hosts.

## Session log
- 2026-12-02: Repo state verified; single-candidate fix pushed (8c0cb66); branch pressing-identification created; album-first decision made; Bleach fixture captured and analyzed. Next: 1.1.
- 2026-12-02: Completed step 1.1 locally: added schema v2 pressing fields and migration, master-to-representative-release selection, and direct album-first Copy save with `unresolved` status. Full test suite passes.
- 2026-12-02: Implemented steps 1.3–1.5 locally: Discogs master-version comparison, evidence-aware two-question refinement, persisted question/candidate history, and a Copy-page flow that updates the existing Copy to a selected release. Discogs-missing attributes keep candidates in the result, so matching a known color can be Probable rather than falsely Exact. Listening-based track identification still depends on the later Listener integration.
- 2026-12-02: Completed step 1.2 locally: release imports preserve Discogs tracklists, disc/side ordering and duration values; catalog durations now store Discogs/MusicBrainz provenance, and migration 003 preserves prior timing values with unknown provenance left NULL. Measured values remain represented by `verified_duration_ms`. Full suite: 61 tests passed.
- 2026-12-02: Completed step 1.6 locally: removed the obsolete single-release question generator and its API route; the candidate-comparison refinement flow remains. Full suite: 62 tests passed.
- 2026-12-02: Completed step 1.7 locally: MusicBrainz lookup requires an exact album, artist, and ordered-tracklist match, respects the one-request-per-second limit, and fills only missing catalog durations. Added the record-page action, fixture-backed tests, provider error handling, and per-track timing/credit details. Full suite: 73 tests passed.
- 2026-12-02: Completed step 1.8: PR #1 merged to main as 548293a. Verified the feature tip is contained in origin/main; full suite (73), frontend suite (9), browser checks, and diff checks passed. Updated the architecture and session checkpoints.
- 2026-12-02: Brett confirmed the exposed MQTT password was changed in Home Assistant and the Listener add-on configuration. No credential values recorded. Next: verify MQTT reconnection and proceed with step 2.1.
- 2026-12-02: Listener restart logs show the network audio source became available and the turntable switch was monitored. Shutdown emitted an unclosed aiohttp retry-client/session warning. Mosquitto logs later showed local connections opening and closing every 30 seconds, with no explicit authentication failure or client ID; MQTT state and client identity remain unverified. Revisit cleanup in step 2.5.
- 2026-12-02: Brett confirmed HA Green reports Listener v1.6.2. Startup logs report the network audio source available, but persistent operation is still unverified; MQTT client identity remains unclear.
- 2026-12-02: Brett confirmed the v1.6.2 add-on remained running after restart. The network audio source was available at startup; step 2.1 complete. Next: collect representative RMS/peak logs for step 2.2.
- 2026-12-02: Inspected the v1.6.2 diagnostic code: `debug_mode` defaults off; RMS/peak diagnostics are emitted while the turntable is on and a track is locked. Debug mode also prints raw recognition responses, so share only the relevant audio-level lines.
- 2026-12-02: Brett confirmed debug mode is already enabled. The restart log showed the turntable helper OFF; switch it on and play a record to produce the audio-level diagnostics.
- 2026-12-03: Implemented and pushed timestamped Listener application logs and Python logging warnings on `rms-diagnostics` (41dfc15), with add-on version 1.6.3. Listener logging tests (2) and Catalog tests (73) passed. Not yet built or deployed to HA. Next: update the diagnostic add-on and collect step 2.2 audio-level evidence.
- 2026-12-03: Brett reported timestamps visible in the Listener logs on Home Assistant. Next: collect step 2.2 RMS/peak evidence with the turntable on and a track locked.
- 2026-12-03: With the turntable helper on, Brett confirmed the correct artist and title appeared. Timestamped logs show Shazam identified Nirvana's School and sustained audio-level diagnostics, with brief peak-based quiet candidates that did not re-arm during the shared excerpt. Some peaks reached PCM full scale; investigate if reproducible. A known transition and other representative cases remain to be collected.
- 2026-12-03: The Listener log shows a low-RMS gap before Love Buzz, followed by two re-arms at RMS 3788 and 4108 and repeat Shazam identifications of Love Buzz. Brett confirmed the music was continuous during both later re-arms, establishing false track-gap detections. Continue collecting representative evidence for 2.2.
- 2026-12-03: Final log confirms the helper went OFF at 20:22:28 and the Listener cleared MQTT track data. On enabling at 20:10:43, automatic calibration measured a floor of 9228 and set threshold 23070. Brett confirmed music was already playing, making calibration on music a likely contributor to the high threshold and false gaps.
- 2026-12-03: With the helper enabled before needle drop, calibration reported floor 41 and the minimum threshold 300. Three Shazam attempts returned no match and each emitted unclosed aiohttp client/session warnings; repeated PCM full-scale peaks also appeared. Brett later noted this test was played at 45 RPM, so do not interpret its recognition or transition behavior as a normal-speed test. Repeat at the record's intended speed.
- 2026-12-03: On the subsequent normal-speed test, the threshold was 4802. The Listener identified About a Girl, detected a low-RMS gap at 20:39:35 as Brett heard a transition, and identified School at 20:39:56. This is one successful transition, not evidence that all cases work.
- 2026-12-03: Shazam responses in the logs include match offsets that advanced approximately with playback time across repeated Love Buzz identifications. The Listener currently discards them. Investigate offset semantics, capture/response latency, match confidence, and pressing differences before using offsets as position hints for mid-track needle drops.
- 2026-12-03: Brett confirmed a transition around 20:45:52. The Listener's peak-only quiet timer reset on a full-scale peak after 0.4 candidate seconds, and no new identification followed; this is a confirmed missed transition. Timing hints and audio evidence should be considered together rather than tuning a standalone peak threshold.
- 2026-12-03: Brett reported Love Buzz and Paper Cuts were missed after School. The Listener identified Negative Creep, the last track on the side, at 20:50:22; during the subsequent runout it made two unsuccessful identification attempts before Brett turned the helper OFF at 20:53:50. Incorporate end-of-side timing as a hint without overriding audio evidence.
- 2026-12-03: Brett clarified the desired outcome is an end-of-side "please turn over" prompt, not runout classification for its own sake. Use available track and timing hints with audio evidence; keep uncertain cases distinct.
- 2026-12-03: Chose Home Assistant for the Catalog and persistent SQLite, manual copy selection, and a visual end-of-side prompt; spoken announcements are deferred. The last working local app used the session `ui-check.db` (two copies, schema 3); its read-only integrity and foreign-key checks passed. Do not migrate or overwrite it until the HA data path is ready.
- 2026-12-03: Began integration locally: added persistent manual copy selection and an API returning the selected copy's current tracklist/timings. The Listener can extract the raw first Shazam offset for diagnostics; its meaning is not yet validated sufficiently for position estimates. HA packaging, Listener integration, detection, and the prompt remain incomplete.
- 2026-12-03: Experimental HA add-on packaging and restricted access added locally, not built or deployed. A disposable backup of the last working database migrated to schema 4 with two copies and 47 tracks, and passed integrity and foreign-key checks; the source was not modified. Next: verify UI and ingress on HA, connect Listener securely, and validate offset semantics before detection.
- 2026-12-03: Local playback selection was verified in a browser using a synthetic database, including selection persistence and clearing. Catalog's full suite passed 76 tests and Listener's passed 4; HA build and real ingress security remain unverified. Next: checkpoint the work separately from the known-good branches, then prepare a safe HA test.
- 2026-12-03: Pushed Catalog integration checkpoint 2beb419 on `catalog-listener-integration` and Listener offset diagnostics b698a22 on `rms-diagnostics`; neither was merged to main. Built and ran Catalog as local HA app `local_vinyl_catalog` from the checkpoint. Ingress displayed a synthetic copy, selection survived an app restart, and unauthenticated direct requests from the SSH app returned 403. Removed the synthetic copy and stopped the test app with start-on-boot off; its database is test data, not the real collection. Listener-key access and upgrade persistence remain untested. Next: secure Listener integration and prepare a separately approved database migration.
- 2026-12-03: Brett approved a read-only secret over the unencrypted internal HA app network. Added an opt-in Listener monitor and Catalog key-format validation locally; failures clear the cached selection without affecting audio recognition. An isolated end-to-end HTTP test retrieved a selected copy and denied unauthorized reads and authenticated deletes. This connection does not alter the A2D2 stream or HomePod sharing. Next: verify on HA with a safely configured secret; track matching and timing-based detection remain incomplete.
- 2026-12-03: Pushed Catalog key validation 0dddf4b and Listener monitor c277afd. Rebuilt the HA test Catalog with the updated API; it remains stopped and contains only test data. Updated the debug Listener to 1.6.4 and confirmed it reports running and its turntable monitor started. Catalog tests: 77; Listener tests: 8. Next: configure a private matching key in both apps and verify the live authenticated connection.
- 2026-12-03: Verified the live HA Listener-Catalog connection with a privately configured key. Direct access checks returned 403 for an unauthenticated read, 200 for an authenticated read, and 403 for an authenticated delete. Listener reported both no selection and a selected temporary test copy; the copy was removed afterward, while test album/release metadata remains. HA still holds test data, not the real collection. The internal connection is unencrypted HTTP and does not change A2D2 or HomePod audio routing. Next: prepare a backup and migration procedure for approval, verify upgrade persistence, and validate track matching and offset semantics before timing-based detection.
- 2026-12-03: Enabled daily local HA backups with three retained, all apps included, and backup-before-app-update. The first encrypted HA backup completed and includes the test Catalog app; restore has not been tested and no independent HA backup destination is configured. Start on boot and crash watchdog are enabled for Catalog and Listener, but device-reboot recovery remains untested. Created a separate PC SQLite snapshot of the confirmed local source: schema 3, two copies and 47 tracks, integrity OK and no foreign-key violations. No local image files or audio references need migration. Brett approved replacing the HA test database with this source, but it has not yet been transferred. Next: establish a safe import path; add independent HA backup storage and test restores and reboot/upgrade persistence.
