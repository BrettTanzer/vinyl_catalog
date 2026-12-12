# Turntable UX Specification (v3 — current architecture)

Status: M1a controls were configured in HA on 2026-12-11; end-to-end
validation is pending. This spec supersedes the widget sections of the
original UX brief; it is grounded in the verified Music Assistant
sync-group transport (PT-002e) and the empirically confirmed HomeView
widget catalog behavior.

## Surfaces

1. **Native (HomeView widget catalog / built-in Home app)** — primary,
   iPhone-free. HomeKit-bridged HA switches render as native on/off
   widgets (confirmed on Brett's HomeView). Carries all *controls*.
2. **Rich dashboard (built-in Safari)** — the album player: artwork,
   track, states, progress-approximate, per-room volume. (M1b, pending.)
3. **Native Now Playing** — unchanged; populated by the MA AirPlay session.
4. **WidgetKit from a paired iPhone** — enrichment only. Apple docs
   confirm third-party HomeView widgets come from the paired iPhone and
   require it recently unlocked on the same network — fails the
   no-iPhone requirement, so never load-bearing.

## Native widget set (M1a — configured; behavior unverified)

| Widget | Entity | ON | OFF |
| --- | --- | --- | --- |
| Turntable | `input_boolean.turntable_on` (existing accessory) | configured automation calls `script.turntable`, intended to play the MA "Turntable" radio item on HomeView (default room: Living Room); audible start is unverified | configured automation calls the legacy `turntable_off` toggle and `script.turntable_stop`, intended to unjoin the bedroom pair and stop HomeView; behavior is unverified |
| Pause | `input_boolean.turntable_pause` | configured automation calls `media_player.media_pause` for HomeView; latch behavior is unverified | configured automation calls `media_player.media_play`; M1 live-resume behavior is unverified, and does not preserve a cursor |
| Bedroom | `switch.turntable_bedroom` (template) | configured to join both pair members (`living_room_living_room_2_2` + `living_room_living_room_dual`) together; live behavior is unverified | configured to unjoin both; live behavior is unverified |

The Bedroom state template is configured to check the HomeView player's
group membership. Its attribute/key and reported state have not been
validated against live HA state. "All Rooms" is deferred: with one
non-default room today, it duplicates the Bedroom switch.

## Playback states

M1 reachable: IDLE / LIVE / PAUSED(live-rejoin, labeled honestly) / ERROR.
M2 (Session Manager) adds: true PAUSED, DELAYED (−m:ss behind + Go Live),
SIDE_COMPLETE (turn-over prompt), DETECTING refinement. Source activity
(record spinning) is displayed independently of listening state.

## Session Manager (M2 — planned, PT-003)

HA add-on on Green. Captures A2D2 to per-side FLAC (~150 MB/side; retain
current+previous, prune), aligns timeline with Listener recognition and
Catalog durations, serves `GET /session/stream?from=cursor`, and owns the
state machine exposed as MQTT-discovered HA entities. Pause/Resume/Go-Live
= MA playing the SM stream vs the live proxy URL — same group, same sync,
no changes to proxy/MA/Listener. Ownership note (accepted): SM owns
disposable *session buffers*, a third category beside Listener recognition
captures and Catalog permanent Audio References.

## Milestones

- **M1a (configured; validation pending):** scripts, automations, pause
  control, Bedroom switch, and HomeKit exposure were configured through
  the HA UI. No repository HA configuration snapshot exists. Validate
  playback, pause/resume, both Bedroom pair members, state reporting,
  and HomeView widget behavior before marking this milestone complete.
- **M1b:** Lovelace Turntable dashboard (main widget from Listener MQTT +
  Catalog; room tiles; approximate progress clearly marked).
- **M2:** Session Manager v1 (gate: Green storage check + capture/serve
  prototype).
- **M3:** SIDE_COMPLETE + flip flow; Selected/Active/Queued; position
  hardening. Future: custom iPhone app (needs a Mac) for rich widgets +
  Now Playing framework on iPhone surfaces.

## Acceptance tests (M1a)

1. HomeView widget catalog shows Turntable, Pause, Bedroom after placement
2. Turntable ON → HomeView plays the turntable stream (no Safari, no iPhone)
3. Bedroom ON → both bedroom HomePods join, synchronized; widget state
   reflects reality even when changed elsewhere (MA UI / dashboard)
4. Pause ON → silence, latch holds through track gaps; OFF → live resumes
5. Turntable OFF → bedroom unjoined, HomeView stopped
6. Existing playback paths unaffected (proxy/MA/Listener untouched)
