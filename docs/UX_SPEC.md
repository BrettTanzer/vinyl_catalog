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
2. **Native Now Playing** — primary display, populated by the MA AirPlay
   session. Whether the Turntable widget automatically opens it is
   unverified.
3. **Rich dashboard (built-in Safari)** — optional, not required for
   playback or the primary UX.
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

On 2026-12-11 Brett confirmed that all three widgets were visible and
added them to the HomeView dashboard. Playback and group behavior remain
untested. The Turntable start automation was corrected to call the
registered `script.turntable_2` action; its entity is named
`script.turntable`. The corrected action has not been playback-tested.

## Room media-player comparison

The existing HomeKit Bridge was configured to include the normal
Living Room HomeView media player alongside the three controls. Brett
reported that tapping the HomeView widget opened the Home app rather than
showing playback controls. He also found no Music widgets in the widget
catalog. Neither observation establishes playback-control behavior.

HA's template media-player helper offers a receiver device class and
configurable volume actions. A receiver must be exposed as a separate
HomeKit accessory. HA 2026.11.2's receiver implementation also exposes
power and mute controls; these must be mapped safely for the Bedroom
pair, not just volume. Both Bedroom entities reported idle, with
slightly different volume levels. Whether a command to one changes
the other has not been tested. No receiver helper or accessory was
created, and no volume or playback commands were issued during this
investigation. Verify pair behavior when listening tests are permitted
before configuring and exposing a receiver.

## Runout announcement

The installed HA automation `automation.turntable_turn_the_side_announcement`
(configuration id `turntable_runout_announcement`) watches the title sensor's
`runout_status` attribute changing to `candidate`. It calls
`music_assistant.play_announcement` on `media_player.living_room_homeview`:
`message: "Turn the side"`, `tts_entity_id: tts.google_translate_en_com`,
`use_pre_announce: false`. There is no volume override or playback-stop action.

The automation requires the turntable switch on, the pause latch off and the
HomeView player reporting playing. It ignores startup/unavailable state and
an already-present candidate, and runs in single mode. It is not a repeating
reminder. Music Assistant may route announcements to grouped speakers.

On 2026-12-12, Brett heard the approved manual test announcement. No music
was playing, despite HA reporting the stream playing, so audible resumption
was not tested. The next natural runout-triggered announcement remains to be
observed. The Listener's existing runout event is unchanged.

## Metadata

The existing proxy reads HA artist, album and artwork input helpers. Its
metadata endpoint reports those values, and artwork was confirmed on
HomeView in an earlier test. An artwork-only change may not refresh in
Music Assistant.

The Listener's MQTT artist, title and artwork sensors are now available
in HA. When recognition conflicts with the selected Catalog record, the
recognized track retains the selected album artwork.

The local HA Listener publishes recognition timestamps and selected-copy
comparison snapshots in MQTT and on the title sensor. They do not prove
the track is still playing or that the same copy remains selected.

A deployed proxy reads the timestamped Listener title sensor in a
background poll and sends the track title without certainty qualifiers through
the existing ICY stream, keeping the selected artwork. When recognition
is missing or unavailable it falls back to the existing album title. Existing
album-helper reads remain synchronous; the Listener lookup does not run in
the stream loop. In one live test, Brett confirmed the `Last identified`
text appeared on HomeView. The artwork was wrong: the helper still held a
different album's image and no Catalog copy was selected. Listener provided
another image, but its correspondence to the physical record was not
verified. Artwork refresh, stale retained MQTT messages and changes of
selected album still need validation. In the same test, Brett chose to try
Listener's suggested image for *The Divine Miss M*. The artwork helper and
proxy endpoint changed, but MA still reported the old image after 12 seconds
of playback. Brett confirmed HomeView retained the old image even after a
stream restart. The live proxy's ICY metadata contained the new image URL,
so the remaining failure is downstream of its emission; the precise cause
is unverified. The album and artist helpers still contain the prior selection.
No separate album field is guaranteed by this ICY path.

On 2026-12-04, the previous proxy with MA 2.10.15 displayed an updated
image after the ICY title was temporarily changed and restored. On
2026-12-11, MA 2.10.16 also refreshed the image when the Listener restarted
and its title fell back to the album; Brett confirmed it on HomeView. The
published 2.10.16 ICY parser returns early when the cleaned title is
unchanged. The current bridge uses the Listener title while a valid
recognition is available, so changing the album helper alone will not change
that ICY title. Automatic artwork-only refresh remains unresolved.

### Source-state artwork (deployed baseline; gap correction prepared locally)

The table is the revised contract agreed on 2026-12-12. Proxy 1.3.3 and
Listener 1.7.1 prepare the gap correction locally; Green still runs the
previous versions. Automatic Runout/waiting is not implemented.

| Condition | Artwork |
| --- | --- |
| Manually paused (`input_boolean.turntable_pause` on) | Static PNG copy of Brett's Paused GIF |
| Startup or unknown needle position after the conservative reset | Static PNG copy of Brett's Listening GIF |
| Ordinary song gap or source-side runout candidate | Retain track/album metadata; do not display Listening or Runout from that event alone |
| Automatic Runout/waiting after five seconds of delivered speaker runout (not implemented) | Brett's `end-of-side-album-cover.png` |
| Music playing, with manual pause off | Selected album cover |

Manual pause takes priority over source activity; returning music must not
clear the pause latch. A brief track separator should not flash the Listening
cover. Listening is for startup or lost needle position, not song gaps.
There is no physical lift sensor: Brett approved the existing conservative
20-second audio/position reset as a needle-lift proxy; long silence can
still reset position. A disconnected source is not ordinary waiting.

The original GIFs are in `C:\Users\brettt\OneDrive\vinyl_listener`, outside
the app repositories. Preserve them unchanged and store deployed personal
artwork separately from replaceable app/container code. An earlier PNG copy
exists in HA's authenticated media folder at `/media/paused-album-cover.png`;
it is not the new GIF deployment. Both original GIFs were uploaded to HA
My media (`/media/<original filename>`) and their SHA-256 checksums match
the PC originals. They are stored as Home Assistant media, not standalone
Music Assistant library items. With Brett's approval, first-frame PNG copies
were created alongside the PC originals and uploaded to HA My media with
matching filenames except for `.png`; the GIFs remain unchanged. On-device
PNG SHA-256 checksums match the local copies.

Implemented behavior:
- The existing focused Listener publishes independent source activity
  (`listening`, `music`, `quiet`, `runout`, `off`, `unavailable`) in its
  retained MQTT payload and as a discovered source-state sensor.
- Five seconds of quiet changes the independent source state to `quiet`;
  two seconds of returning activity restore music. The local correction
  returns to `listening` only when the unchanged 20-second position reset
  loses position, unless source state is already `runout`.
- The local proxy correction maps only `listening` to `Turntable - Listening`,
  retains metadata through `quiet` and source `runout`, and preserves manual
  pause as `Turntable - Paused`. Deployed proxy 1.3.2 still has the old
  listening/quiet/runout mapping until a separately approved deployment.
- Source snapshots have a 10-second heartbeat and become stale after 30
  seconds. Missing source/control access is not called quiet or needle-up.
- The existing runout announcement remains enabled, with no second
  announcement implementation. Heartbeats preserve its candidate attribute.

Deployed requirements: the metadata app has read-only HA media access
(`map: [media:ro]`) and the string option/schema key
`status_artwork_base_url`, set to `http://192.168.4.37:8002`
for this installation. The app validates it as an HTTP(S) origin. Leaving it
blank preserves existing metadata behavior. Fixed proxy routes
`/artwork/listening.png` and `/artwork/paused.png` read only the named PNGs
from persistent `/media`; they do not expose arbitrary media files or HA
credentials. The app manifest and matching Dockerfile are now also in the
repository, rather than only on Green. The artwork origin remains an
installation-specific option, not a hard-coded runtime URL.

The local 1.3.3 proxy adds the fixed `/artwork/runout.png` route, reading only
`/media/end-of-side-album-cover.png`. The supplied PC original remains outside
the repository at `C:\Users\brettt\OneDrive\vinyl_listener\end-of-side-album-cover.png`
(SHA-256 `c72b566927f16d6285ebb43ee782a355138adb029cb2044094f1c02b3d7e796b`).
The original is uploaded to HA My media and resolves to a readable 2,141,910-byte
file; only the local original's SHA-256 is verified. The 1.3.3 proxy route is
not yet deployed or selected automatically. The future waiting
display must be driven by aligned output state, not the Listener candidate.

The hostname URL initially returned connection resets from HA and the
shared browser; forced IPv4 and the numeric LAN URL returned HTTP 200 from
HA. DNS on the PC lists both IPv4 and IPv6. The active artwork origin
therefore uses the tested numeric IPv4 address, not the hostname. No DNS,
network or receiver configuration was changed.

Full suites pass locally. Both fixed routes returned the exact uploaded
PNG bytes from the PC, and HA fetched Listening successfully over IPv4.
HA reports source `listening`, and MA reports title `Listening` while Brett
reports no audible music. This verifies metadata ingestion, not the
physical receiver's displayed image. Receiver display remains unverified.
The published MA 2.10.16 ICY parser accepts PNG/JPEG artwork URLs, not GIFs;
the approved PNG copies are static, not animated. Paused-display refresh is
especially unverified: MA may stop consuming ICY when paused. Do not resume
or restart audio just to force a Paused cover. This change adds no buffer,
transport command, or guaranteed paused receiver-artwork update. An existing
MA image reference may retain the old hostname until the next real title
transition; no artificial title toggle or playback restart was used to force
an image refresh.

#### End-to-end result and revised output timing

Brett's 2026-12-12 test confirmed the projected Friends title was correct
and that manual pause silenced playback, displayed the Paused cover, and
resumed music afterward. MA and the proxy both reported the Paused PNG
during that test; volume remained 0.54. Paused artwork refresh therefore
worked in this installation for this test, rather than only in local tests.

The natural runout announcement fired once, but Brett heard it and saw
Listening before the speaker finished the song. **The source-to-display
mapping above is deployed, but its output timing failed this test.** The
Listener observes incoming audio, not what the buffered speaker is playing.
Do not treat the end-to-end test as passed or merge this timing behavior
to `main` as complete.

On 2026-12-12 Brett separately approved consolidating the existing code onto
`main` with the experimental/source-state features default off and these
limitations explicit. That repository checkpoint does not pass the failed
speaker-timing test or authorize enabling automatic pause.

Revised requested behavior (not implemented):
- Keep incoming source activity separate from speaker/output activity.
- Align the end-of-side announcement and Listening cover to runout reaching
  the speaker's playback timeline, not merely the incoming-source event.
- After five seconds of runout audio at the speaker, automatically pause
  playback and enter Runout/waiting with the End of Side artwork. This
  supersedes the earlier automatic-Paused artwork choice; deliberate manual
  pause still displays Paused.
- Stop recognition sample jobs while waiting, but keep lightweight source
  monitoring active so the next side can be detected.
- Resume automatically on sustained next-side music only when the pause
  was automatic. A deliberate manual pause remains latched.
- Account for buffering and pause/resume; do not start a five-second timer
  directly from the Listener event or hard-code an unmeasured delay.
- First say "Turn the side" when runout reaches speaker output. Once still
  waiting for 60 seconds after automatic pause, say "I am still waiting for
  you to flip" once, with no name. Use MA's existing announcement chime before
  both announcements. Cancel the reminder on next-side music, turntable-off,
  or deliberate manual pause; the announcement must not resume the record.

No receiver microphone or acoustic confirmation exists. Output-position
reporting, a valid source-to-output mapping, and behavior across
announcements/reconnects must be established before enabling automatic
pause; HA's radio position alone has not established that mapping.

#### Current clock observability

Refreshing the normal MA ingress page restored authenticated read-only API
access without reading or requesting credentials; the earlier 401 responses
were from the cached ingress session. The existing frontend client can read
`player_queues/get` and `players/get` for the HomeView. Native queue data offers
more detail than HA's filtered `get_queue` action, but its serialized
`streamdetails` still omits the internal buffer, source sample counters,
`seconds_streamed`, and `seek_position`. ICY `stream_metadata` has elapsed-time
field names but no numeric timing values in the current idle snapshot.

An idle snapshot retained 8682.2475 seconds in the queue while the player
reported zero: neither is a live common source/output origin. Version-pinned MA AirPlay code
(`providers/airplay/stream.py`, `_update_elapsed`) reports receiver elapsed
against the current START anchor and rejects stale streams in the player,
but that code evidence is not a verified mapping to this independent Listener
capture. A subsequently approved 21.910-second fresh start/pause/resume/stop
check succeeded using the authenticated client inside the MA iframe and HA's
`hass.callService` helper: the queue reset near zero, both pause snapshots held
5.609 seconds, resume advanced from that position, and HomeView returned to
idle at unchanged 0.54 volume with the manual-pause switch off. This verifies
pause/resume clock behavior, not a source-frame origin. Native player clock
updates can be sparse; queue progression includes interpolation.

A separate bounded source/audibility check captured 173.0636 seconds of
44.1 kHz stereo PCM privately with frame-indexed 100 ms level observations.
Capture was verified before the needle-drop cue. HomeView stopped on its
90-second watchdog and was independently verified idle; the decoder exited
and finalized its WAV. Brett confirmed audible music, but the chat/tool receipt
occurred after that stop, so it is not an acoustic-onset timestamp. Browser/PC
time was compared with HA's one-second-resolution HTTP Date header, not
precision-synchronized.

Brett separately measured approximately **7.5 seconds from physical needle
drop to audible music with the HomeView stream already running**. This is
user-reported steady-stream end-to-end delay, not startup duration, a verified
MA-only buffer depth, or permission to hard-code an output delay. Keep it as a
diagnostic cross-check. The version-pinned stream controller's public
`streams/info` returns the streamserver address, while decoded rolling-buffer
positions remain internal; the checked native queue snapshot does not expose
their link to this Listener's frames.

The remaining gate is a common source-frame/output-position anchor, including
invalidation across source reconnects and output restarts. Do not retry expired
ingress credentials, infer buffering from an idle queue, or introduce a fixed
delay. A direct, locally timestamped user marker would improve a future
audibility check; the temporary-button test was proposed but not approved or
implemented.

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
- **M1b:** Native Now Playing metadata from Catalog and Listener, plus a
  native approach to room volume. A Lovelace/Safari dashboard is optional.
- **M2:** Session Manager v1 (gate: Green storage check + capture/serve
  prototype).
- **M3:** SIDE_COMPLETE + flip flow; Selected/Active/Queued; position
  hardening. Future: custom iPhone app (needs a Mac) for rich widgets +
  Now Playing framework on iPhone surfaces.

## Acceptance tests (M1a)

1. HomeView widget catalog shows Turntable, Pause, Bedroom after placement
   (confirmed by Brett; controls are not yet behavior-tested)
2. Turntable ON → HomeView plays the turntable stream (no Safari, no iPhone)
3. Bedroom ON → both bedroom HomePods join, synchronized; widget state
   reflects reality even when changed elsewhere (MA UI / dashboard)
4. Pause ON → silence, latch holds through track gaps; OFF → live resumes
5. Turntable OFF → bedroom unjoined, HomeView stopped
6. Existing playback paths unaffected (proxy/MA/Listener untouched)
