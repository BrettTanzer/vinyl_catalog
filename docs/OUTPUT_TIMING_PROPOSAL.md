# Source-to-output timing: diagnostic proposal

Status: offline diagnostic prototype validated, 2026-12-12. No live
instrumentation implemented, no Music Assistant (MA) patch installed, and
no new playback test performed. Live preparation subsequently reached an
access-permission blocker; see below.

## Finding

The existing public clocks do not establish which Listener sample is audible.
Listener and the metadata proxy independently connect to A2D2. A source
heartbeat is a publication time, not an audio-frame timestamp. MA's queue
position is not sufficient to join these independent timelines.

A bounded read-only A2D2 request with `Icy-MetaData: 1` returned
`Content-Type: audio/mpeg`, Icecast 2.3.2 and `icy-metaint: 16000`.
Three consecutive metadata blocks contained `StreamTitle='Unknown - Unknown';`,
then two empty blocks. No source timestamp header was observed. This sample
provides no timing marker; it does not prove that every possible A2D2 response
lacks one. The proxy uses its own 16384-byte interval and requests upstream
metadata off. Neither interval defines a shared frame origin.

Confidence: high for the inspected implementation and sampled responses;
source/output alignment remains unverified. Brett's approximate 7.5-second
steady-stream needle-to-speaker measurement is supporting evidence, not a
constant to use in code.

## Smallest concrete candidate identified

Temporarily observe existing decoded audio at two points and match the actual
content offline. Keep A2D2 -> proxy -> MA -> HomeView unchanged. Do not insert
another decoder, redirect Listener, add a shared stream service, alter the
working playback wrapper, or introduce a production timing learner.

This is a candidate diagnostic, not a proven minimal implementation. It needs
an explicitly approved temporary MA patch or an upstream-supported equivalent.
Our two application repositories alone cannot expose MA's private PCM buffer
and anchor through its currently inspected public API.

| Observation point | Existing hook | Proposed bounded observation |
| --- | --- | --- |
| Listener decoded source | `vinyl_listener/run.py`, `NetworkAudioSource._read_stream`, lines 151-173; `read_available`, lines 266-281 | A short copy from the existing ring, with capture identity, decoder generation, absolute start/end frames and actual PCM format. Do not perform analysis or disk I/O while holding the audio-buffer lock. |
| Listener event | `focused_main_loop` observation/event handling in `vinyl_listener/run.py`, lines 863-924; `FocusedPlayback.observe` in `focused_playback.py`, lines 61-139 | Record the observation's frame range and the frame at which the detector emits its candidate. Separately retain the evidence window; candidate emission is NOT the first physical runout sample. |
| MA decoded feed | MA 2.10.16 `AirPlayStreamSession._write_chunk_to_all_players`, `stream_session.py`, lines 932-956 | A short bounded sample of existing session PCM, tagged with a diagnostic session/cycle identity, format and absolute feed frame range derived from `_pcm_total_fed`. The existing counter advances before member writes; it is NOT evidence that a speaker played those samples. |
| MA output timeline | `AirPlayStreamSession._start_members`, lines 1334-1408; `AirPlayStream._update_elapsed`, `stream.py`, lines 1725-1734 | Capture START position/acknowledged instant, per-player raw elapsed reports and their receipt times, state, active route, content cuts and re-anchor shifts. Record actual group members rather than assuming one global output clock. |

MA references are version-tagged public source, not a byte-for-byte inspection
of the installed container:
- [stream_session.py, version 2.10.16](https://github.com/music-assistant/server/blob/2.10.16/music_assistant/providers/airplay/stream_session.py#L932)
- [stream.py, version 2.10.16](https://github.com/music-assistant/server/blob/2.10.16/music_assistant/providers/airplay/stream.py#L1725)

Before any patch, verify the installed source matches these hooks. Normal
verbose logging must remain off; the diagnostic must be explicitly enabled,
bounded in duration/storage, and disabled by default. Overrun or missing data
must produce an explicit invalid diagnostic, not stall playback or fabricate
an anchor. Keep captures private and out of Git; no external recognition or
audio-upload service is needed.

## How the evidence would be joined

1. Copy a proposed 10-second music window from each existing buffer, with
   complete frame coordinates. Repeat with a later, non-overlapping window.
2. Offline, normalize the actual formats and compare the audio to locate
   matching content. Do not correlate network arrival times or assume
   independent MP3 decoder starts share sample zero. Require a unique match
   and report residual error and competing matches; silence and repetitive
   runout clicks alone are unsuitable anchors.
3. Use the paired frame coordinates to translate a Listener event into MA's
   feed coordinate. Then establish how that feed coordinate maps to the
   current START/media-position cycle and each player's reported timeline.
   Do not assume `seconds_streamed - elapsed` is total end-to-end delay.
4. Account for per-player processing: MA feeds a further FFmpeg output plan
   in `_start_player_ffmpeg` (lines 1425-1464). Resampling, filters, trimming,
   late-join skips, content cuts, announcements and re-anchors can invalidate
   a naive one-to-one feed/output mapping. If the observations cannot account
   for these, report UNKNOWN and stop; a deeper tap requires another review.

Content matching is diagnostic analysis only. A successful one-off match does
not specify a reliable continuous production mapping. That design decision
comes back for review after the diagnostic, not as an implicit new subsystem.

## Acceptance gates before automatic actions

- First validate matching offline against known offsets, differing decoder
  starts, ambiguous/silent inputs and discontinuities. Reject ambiguity.
- In a separately approved bounded live test, obtain at least two independent
  content matches and quantify drift/uncertainty. Proposed review target:
  no more than 0.5 seconds mapping uncertainty; this is not yet demonstrated.
- Verify the predicted passage against actual speaker sound with a locally
  timestamped user action or an explicitly approved acoustic measurement.
  Chat receipt times and a separate announcement ding are not sufficient.
- Repeat across pause/resume, a stream reconnect and an announcement before
  claiming those transitions are supported. Invalidate the mapping on any
  unaccounted cycle/generation change. Do not carry an old offset forward.
- Establish the runout evidence's actual start frame and detector latency.
  If the candidate is emitted after the output has already passed the desired
  action point, clock alignment alone cannot meet the contract. Do not turn
  candidate emission into certainty or count five seconds from its arrival.
- For multiroom, validate each relevant member and audible synchronization;
  HomeView alone does not establish every speaker's delivered position.

Throughout this experiment: no automatic announcement, pause, resume, artwork
change or reminder is driven by the new observations.

## Completed offline prototype

After review, Brett said to proceed and explain what to expect. The first
stage was explicitly bounded to offline work, with no audible/live change.
Private session files `match_clock_audio.py` and `test_match_clock_audio.py`
implement a standard-library-only WAV envelope matcher, not app/runtime code.
It requires two non-overlapping 10-second windows, a high correlation and a
margin over competing locations. Invalid/ambiguous inputs produce an explicit
failure; even a successful result states `output_alignment_verified: false`.
Its 20 ms search grid is resolution, NOT a measured uncertainty bound.

Verification:
- Six automated tests pass: known offset with gain/channel/rate differences,
  unrelated audio, duplicated passages, discontinuous offsets, silence/constant
  envelopes, and short/unsupported inputs.
- An offline excerpt from the earlier private recording was cut at 120.137 s,
  reduced to 40% gain, converted from stereo 44.1 kHz to mono 48 kHz, and
  compared against the original. The two windows both found 120.140 s:
  **3 ms error for this known excerpt**, correlations 0.996358 and 0.998180.
  The existing local FFmpeg binary performed this file-only transformation;
  no installation, stream request or playback command was involved.
- Temporary transformed/test WAVs were cleaned up. Original captures remain
  untouched and private. Full app suites also pass: 90 Catalog + 80 Listener.

This verifies the prototype on synthetic cases and a transformed copy of one
recording, NOT independent Listener/MA recordings, independent MP3 decoder
starts, actual output timing, or a continuous production solution. Thresholds
are conservative prototype gates, not calibrated confidence probabilities.

## Scope, approval and rollback

The offline prototype stage is complete. Next is exact live-instrumentation
patch review and installation planning, not automatic deployment. No test
branches, new service, permanent provider fork or dependency installation
is proposed at this stage.

Any later MA deployment requires separate approval, a recoverable original
image/configuration, verified installed-source compatibility, a planned
interruption when Brett is not listening, and a bounded test harness that never
stops a session it did not start. Rollback restores the original MA build and
disables/removes the diagnostic taps; the proxy audio path remains unchanged.

The tested local gap fixes are independent and still await push/deployment
approval. Automatic Runout/waiting, reminders and output-timed artwork remain
blocked until the evidence above exists.

## Live access preflight: blocked, no runtime changes

Brett approved proceeding and permitted a playback interruption if necessary.
The installed MA app reports version 2.10.16, started, protected, with
`full_access: false` and `docker_api: false`. The existing browser Terminal is
the standard `core_ssh` app, not a host shell; no Docker command was found there.
It is the only installed SSH app. A non-interactive SSH check on the documented
host developer port 22222 returned connection refused. No host keys were
accepted or protection settings changed.

Brett then explicitly approved checking the supported host-SSH key-management
API and temporary key access if available, with a stop on unavailable/denied
access. Supervisor reports 2026.12.2, healthy and supported, but
`GET /os/ssh/authorized_keys` from Terminal returned HTTP 403. The
[Supervisor API documentation](https://contributors.home-assistant.io/apps/supervisor-api/#never-from-an-app)
limits this endpoint to Home Assistant Core, excluding app tokens. This is
an access boundary, not evidence that the endpoint itself is absent. No
alternate identity, privilege change or key-installation attempt followed.

No keys were generated or installed. No MA/Listener/proxy restart, playback
control, configuration change or instrumentation deployment occurred.
HomeView remained reported playing at volume 0.54, manual pause off. Its title
changed from Am I Blue to Listening during the read-only checks; this does not
establish acoustic content or a diagnostic-triggered state change.
The named temporary API-response file was removed. Next requires an explicitly
approved administrator/host access procedure outside the rejected app-token
route, before inspecting or patching the installed MA source.
