# Source-to-output timing: diagnostic proposal

Status: evening checkpoint, 2026-12-12. The first bounded diagnostic was
rolled back; offline analysis verified its captured Listener-to-MA PCM join.
A subsequent simplified native-pause observation found the HA Runout update
13.063 seconds after the reported pause, which Brett made after about four
audible runout revolutions. Speaker-output alignment remains unverified.
No second diagnostic build or main acoustic capture was performed. The
original audio path is retained; automatic Runout behavior remains gated.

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

The initial offline prototype stage was followed by the separately approved
temporary-build experiment documented below. That approval covered one
bounded diagnostic and rollback, not a production timing learner or further
deployments. No new branch or permanent provider fork was created.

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

No keys were generated or installed. During this earlier preflight, no
MA/Listener/proxy restart, playback control, configuration change or
instrumentation deployment occurred.
HomeView remained reported playing at volume 0.54, manual pause off. Its title
changed from Am I Blue to Listening during the read-only checks; this does not
establish acoustic content or a diagnostic-triggered state change.
The named temporary API-response file was removed. The rejected host-access
route was not retried. Brett subsequently approved a temporary app build,
which used supported app APIs without host SSH or a protection change.

## Approved live diagnostic: completed, acceptance not met

### Approval, recovery and build evidence

Brett approved one temporary MA diagnostic app based on 2.10.16, a private
backup/data copy, a necessary playback interruption, exclusive ownership
(never both MA instances running), identity checks before playback, and
restoration of the original builds afterward.

- Local partial backup `2983c739` contains original MA and the active local
  Listener. Its completed job reported no errors; the retained backup is
  422,174,720 bytes. No Home Assistant Core restore was requested.
- The diagnostic used immutable official ARM64 image
  `sha256:e4ff8447c8260d64b0fa14a7d6b37977c7411c75cc5bf52b84c17ce98c3dc702`.
  Build-time SHA guards verified the two version-pinned MA source files
  before patching. This establishes the diagnostic image's hooks, NOT
  byte-for-byte parity with the inaccessible original installed image.
- MA observations were default-off and one-shot. Listener copied its existing
  PCM ring outside the buffer lock; it did not add another decoder. Existing
  Listener requirements and the proxy playback path were unchanged.
- Two Listener attempts using a local image as the build base failed because
  the builder tried resolving that local-only name through Docker Hub. The
  original Listener was restored and verified before the successful standard
  source build, temporary version `1.6.7-metadata1-clock1`.
- MA `2.10.16-clock1` refused startup before importing any data: Supervisor
  reported original MA as `error` rather than `stopped`. The reason for that
  original stop-state classification was not established. Explicit stop,
  already-disabled original watchdog, and refused HTTP port were verified.
  Tested revision `2.10.16-clock2` required an inactive `stopped`/`error` state,
  watchdog false, and a refused TCP connection to port 8095. A running state,
  enabled watchdog, occupied port, or other connection error still blocked
  startup. The original server identity and HomeView player were verified
  before playback; volume remained 54%.

The diagnostic started a stream through the existing proxy using MA's native
queue API. HA's original MA entity was unavailable while its original app
was inactive; its integration configuration was not changed to point at the
clone. No TV, grouping, volume or manual-pause command was sent.

### Completed captures and their limits

Brett confirmed music audible, and later clarified that music was present
during capture; runout began afterward. Chat receipt times were not used as
acoustic timestamps. The arm file was created at 20:47:22 Green local time.

| Observation | Recorded result |
| --- | --- |
| Listener PCM | Complete 60-second signed-16-bit stereo WAV, 44.1 kHz; 10,584,044 bytes including header |
| Listener frame origin | Generation 1, frames 40,283,746 through 42,929,746 |
| MA PCM | Complete 30-second float32 stereo feed, 44.1 kHz; 10,584,000 bytes |
| MA feed origin | First byte 89,963,872; 651 feed observations, contiguous counters |
| MA elapsed observations | 60 binary elapsed reports; media position 250.788 through 309.830 seconds |
| MA cycle/member checks | Same START, stream/member identity and progress generation; no cumulative shift during capture |
| Diagnostic active route | `AirPlay 2 (raop-compat, NTP)`, one HomeView |

`AirPlayStream._handle_status_line` calls `_update_elapsed` for the binary's
`elapsed_ms` status (`stream.py`, lines 1607-1612 and 1725-1734). These are MA's
AirPlay binary elapsed observations, not independent acoustic measurements
or proof of the speaker's actual rendered sample. The route label likewise
does not verify protocol negotiation or synchronized multiroom in this test.

Both probes reported `complete`, meaning their capture-integrity guards
passed. That status does NOT mean the source/output mapping was accepted.
The four files were transferred only to the local PC and independently
SHA-256 checked against Green. Captures and copied credentials were never
placed in Git or an external audio-analysis service.

### Initial content comparison: rejected, not a playback failure

MA float32 was converted offline to signed-16-bit WAV at the same rate and
frame count. Its measured peak was 0.793889, with no non-finite or
over-full-scale samples: this conversion did not clip or retime the capture.

The original 20 ms grid rejected the first window (best correlation 0.9463).
Offline refinement then searched all approximately 1 ms phases while
preserving the same 20 ms RMS integration windows. Competition was evaluated
globally across phases, not by choosing an apparently successful phase in
isolation. The required correlation **0.97** and margin **0.08** were never
lowered. Eight matcher tests pass, including a half-grid cut and rejection of
a duplicate passage on a different phase.

| Non-overlapping window | Best correlation | Competing correlation | Correlation gate |
| --- | --- | --- | --- |
| MA file 0-10 seconds | 0.964673 | 0.676152 | FAIL |
| MA file 20-30 seconds | 0.952176 | 0.411040 | FAIL |

Both best candidates shared file-relative offset 11.088004535 seconds, but
**neither passed the correlation gate**. This is a provisional candidate,
not an accepted anchor. That offset is between these two file origins, NOT
needle-to-speaker delay or MA buffering; it must not be hard-coded.

The conservative prototype's failure does not prove the recordings contain
different music. The cause of the remaining envelope mismatch is unknown.
No source-frame/MA-position mapping or uncertainty bound was accepted.
No acoustic validation, pause/resume, reconnect, announcement or multiroom
timing validation was performed in this run.

### Verified rollback and next boundary

- Original MA `2.10.16` is started, with original server identity, options,
  automatic boot and watchdog false unchanged. Original persistent data was
  not overwritten or replaced with the diagnostic copy.
- Listener alone was restored from backup; its restore job completed at
  100% with no errors. Original version `1.6.7-metadata1` is started.
  Original Dockerfile, manifest and `run.py` SHA-256 fingerprints match.
  The two added source-probe helper files were removed.
- The normal HA MA service resumed the existing proxy stream only after
  HomeView was idle, available, volume 54%, turntable on and manual pause off.
  HA and native MA reported playback; the queue clock advanced. Speaker
  output after rollback was not separately acoustically timed.
- The temporary MA app/image and its local source folder were uninstalled/
  removed and the app store reloaded. Installed diagnostic count is zero.
  Its private MA backup extraction and Green capture/arm files were removed
  after transfer verification; the recovery backup and private PC evidence
  remain. No experimental data was copied back.
- The restored Listener subsequently reported source `runout`, consistent
  with Brett's observation. This is source detection, not implementation of
  five delivered seconds, automatic waiting/pause, End of Side artwork or
  the reminder. Those features remain unimplemented.
- Full suites pass **90 Catalog + 80 Listener**. Private build/probe tests
  pass **12**, matcher tests **8**. No packages were installed on the PC.

At rollback, next was bounded offline examination of the retained waveforms
to explain the metric failure; the completed follow-up is below.
A further live/acoustic
experiment requires preparation and approval after that review. Do not
install a continuous timing learner or enable automatic Runout actions.
The independently committed gap corrections still await push/deployment
approval; the supplied End of Side image remains in HA media.

## Offline follow-up: captured content mapping verified

### Measured reason for the comparison limitation

The saved audio, not another live experiment, showed the same waveform with
time-varying relative gain:

- A sample-level local search around each provisional position selected
  exactly the same offset, 488,981 source-file frames, for both windows.
- All twenty one-second mono waveform comparisons in the two fixed
  ten-second windows had correlation at least **0.994262**.
- The fitted MA/source gain varied approximately **1.18 to 2.46** across
  those seconds. A single gain for a whole window therefore does not
  describe the samples; long-window raw correlation was 0.962956/0.972233.
  This explains why absolute amplitude-envelope similarity was a poor
  content criterion here, without establishing which component produced
  the gain modulation.

Listener's inspected `NetworkAudioSource._read_stream` command
(`vinyl_listener/run.py`, lines 119-128) decodes to s16le/44.1 kHz/stereo
without a gain filter. MA's per-player output-plan filters are applied
**after** the observed session PCM in `_start_player_ffmpeg`
(`stream_session.py`, lines 1425-1464), so those downstream filters cannot
explain the difference already present in the captured feed. MA's
version-pinned `helpers/audio.py`, `get_normalization_mode`, permits dynamic
normalization for eligible streams, but the actual upstream filter arguments
were not captured. Do not attribute the gain variation to a specific MA
setting, A2D2 behavior, or speaker volume without that evidence.

### Tested gain-resistant comparison

The private offline matcher now optionally compares **first differences of
log power**, retaining the original 20 ms RMS windows. Comparing changes
reduces constant-level differences and slow gain modulation; it is
gain-resistant, not guaranteed invariant to arbitrary processing or the
fixed low-power floor. Neither recording was altered to manufacture a match.

The original matcher remains available and its earlier failures remain
valid results. This is a justified alternative feature, not a lowered
threshold or a claim that the first method passed.

Acceptance remained:
- Two fixed, non-overlapping ten-second windows: MA file 0-10 and 20-30 s.
- Correlation at least **0.97**, margin at least **0.08**.
- Global competition across all approximately 1 ms phases, excluding only
  the same half-second neighborhood.
- Agreement of the independently located offsets.

| Window | Correlation | Competing correlation | MA file start frame | Source file start frame |
| --- | --- | --- | --- | --- |
| 0-10 s | 0.999155 | 0.182846 | 0 | 488,981 |
| 20-30 s | 0.999557 | 0.238292 | 882,000 | 1,370,981 |

Both pass. The sample-level local waveform checks independently support
these positions. Search-grid spacing is at most **1.020408 ms** at 44.1 kHz;
that is resolution, NOT an acoustic timing uncertainty bound.

Nine private matcher tests pass. They cover slow gain modulation that fails
the original method but passes this feature; rate/channel/gain changes;
unrelated audio; silence/constant envelopes; duplicated passages, including
copies on different phases; offset discontinuities; and invalid/short input.
The negative cases still reject. No package was installed and no playback,
normalization, integration or runtime configuration was changed.

### Verified frame join and still-unverified speaker clock

The capture metadata and both independently matched positions give:

```text
Listener generation frame = MA session feed frame + 29,527,243
```

For the first window, Listener frame 40,772,727 matches MA feed frame
11,245,484. The second window produces exactly the same integer offset.
This verifies the content/frame join for these recorded windows in Listener
generation 1 and the captured MA START/member/progress cycle. It is not a
constant for the system: rollback already restarted MA, invalidating this
recorded cycle for current playback. Never hard-code the offset.

The captured feed's coordinate led an interpolated **binary-reported** MA
clock by 4.153-5.269 s (median 4.673 s). This calculation uses nearby elapsed
reports and their monotonic receipt times; it is a software feed/clock
observation, NOT total needle-to-speaker delay or proof that audible latency
varied by that amount. The earlier user-reported 7.5 s remains a separate
physical observation, not a calibration constant.

**Captured source-to-MA feed mapping: verified. Actual speaker-output
alignment: UNKNOWN.** No acoustic measurement was added, and no pause,
reconnect, announcement, group change or runout detector latency was tested
in this follow-up. Per-player processing and actual rendered timing still
matter. Automatic announcements, five-delivered-second pause/waiting and
reminders remain gated.

Next is a prepared, separately approved acoustic/output-clock validation
using the working path and the now-tested content matcher. It must establish
actual speaker timing and the runout detector's evidence/emission latency,
not reuse the stale offset or chat timestamps. No new audio-path project,
permanent timing learner, or further live build is authorized by this
offline milestone.

## Evening checkpoint: simplified audible pause observation

### Preparation and scope

Brett approved a bounded local acoustic experiment and one temporary build,
then requested a simpler approach. Preparation was paused; the actual
follow-up used the existing playback path and a read-only browser observer,
not another build or a new timing subsystem.

- Brett explicitly requested **25% HomeView volume**. HA independently
  reported 0.25. The earlier 54% setting is historical, not the rollback target.
- A five-second local microphone preflight succeeded: mono, 48 kHz, signed
  16-bit PCM, measured duration 4.997208 seconds. This verified recording
  availability only. No main acoustic recording was made and no audio was
  uploaded externally. The preflight process completed.
- Twelve causal HA/PC clock comparisons bounded HA-minus-PC offset to
  [-1.106427, -1.092795] seconds, width 13.631 milliseconds. Neither clock
  changed. This does not bound microphone hardware/driver latency or prove
  acoustic timing. The bounded clock helper completed.
- Supported partial-backup job `2cf1c7015af242689f910146fba43f10` finished
  at 100% with no errors, reference **`fbc92aee`**. It covers original MA and
  the active Listener, not Catalog data. Preserve it and the earlier
  `2983c739` recovery backup.
- No second diagnostic app was installed, no grouping/TV action occurred,
  and the working proxy was not replaced.

### Observed events

The five-minute browser observer subscribed to HA state changes and read the
existing native MA queue. HA's media-player position was zero during playback,
so it was not used as a substitute for MA's clock. Native queue advancement
was observed over 1.5 seconds; a preliminary 300 ms comparison was too short
to observe a status update.

The retained initial `runout` sensor state was ignored. A fresh music state
preceded the following events. Times below are HA event times converted to
Green local time, UTC-05:00, on 2026-12-12:

| Observation | Local time | Evidence |
| --- | --- | --- |
| Source changed from runout to music | 21:56:35.367 | HA `sensor.vinyl_listener_vinyl_source_state` event |
| Source changed from music to quiet | 21:57:53.761 | Same HA sensor event |
| HomeView changed from playing to paused | 21:58:20.253 | HA `media_player.living_room_homeview` event |
| Source changed from quiet to runout | 21:58:33.317 | Fresh HA sensor event, after observed music |
| HomeView changed from paused to idle | 21:58:51.423 | HA media-player event; cause not established |

Brett confirmed that he pressed native Now Playing Pause **after about four
audible runout revolutions**, not at the first click. RPM and the exact
first-click time were not measured; four revolutions are not four seconds.

The HA Runout update occurred **13.063289 seconds after HA reported paused**.
Given the confirmed user marker, this update was late relative to audible
runout in this trial. This is a coarse observation, not a sample-level delay
measurement or a verified speaker-clock mapping.

A supported read-only Listener log request also returned:

```text
2026-12-12T21:57:53-05:00 Focused Listener: source state quiet.
2026-12-12T21:58:33-05:00 Focused Listener: source state runout.
```

The Listener's own runout publication log agrees with the HA update to its
one-second timestamp resolution. The 13-second difference is therefore not
explained solely by late HA display/delivery. The first evidence frame and
actual candidate-emission time were not captured: detection, gating and
pre-publication delay still need to be distinguished.

Relevant existing interfaces, not new implementation:
- [`focused_main_loop`](../../vinyl_listener/vinyl_listener/run.py), local
  lines 800-817: `publish` logs source-state changes and sets
  `source_updated_at`; `refresh_source` publishes state changes immediately
  when reached, otherwise on its heartbeat.
- [`FocusedPlayback.observe`](../../vinyl_listener/vinyl_listener/focused_playback.py),
  local lines 116-141: runout is gated by an existing projection near side
  end, quiet evidence and consecutive click-candidate checks. Inspection
  identifies gates to review, not proof of today's failure cause.

Confidence is high for the recorded event order, user clarification and
matching publication-log second; acoustic timing and root cause remain
unknown. This trial does not supersede the earlier verified early
source-timed announcement: different trials can expose different timing
failures, and announcement timing was not measured here.

### Clock and manual-pause limitations

The first queue read after HA reported paused still returned MA state
`playing`, elapsed 613.165296. A later read at the Runout update returned
`paused`, elapsed 612.989. The first read was not an exact frozen pause
position; do not use their difference as an audio-frame alignment.

The HA manual-pause helper `input_boolean.turntable_pause` remained **off**
despite this deliberate native pause. Future automatic resume must preserve
native manual-pause intent as well as helper-based pause. No automatic resume
was enabled, and playback was not restarted after the user's pause.

Last observed HomeView state was **idle, volume 0.25**. The later paused-to-idle
transition is recorded, not attributed to a timeout or failure without
evidence. Original deployed versions last verified were MA 2.10.16 and
Listener 1.6.7-metadata1. A final app-info recheck returned HTTP 401; current
app health was not re-verified and no permissions or services were changed
to work around it.

The observer stopped collecting and its five-minute unsubscribe timer
expired; cleanup was verified. Its trace and microphone/clock preflight
evidence are retained privately in the session workspace, not in Git.

### Where to resume

1. Read existing deployed Listener recognition/projection/runout logs and
   confirm its side-end/click gates before another playback test. Establish
   first evidence versus candidate emission versus publication; the current
   trace does not identify which stage caused the late update.
2. Review native manual-pause handling before wiring automatic next-side
   resume. Do not interpret the helper remaining off as permission to resume.
3. Only if needed, prepare one simple first-audible-click marker experiment.
   No new build, microphone recording or needle-drop request is pending.
   Confirm baseline health and authorization before further live actions.
4. Keep speaker-output alignment, five-delivered-second automatic pause,
   waiting artwork and the reminder gated. Do not reuse the old capture's
   frame offset or hard-code either a 7.5-second delay or this trial's gap.
5. The separately committed gap fixes still need push/deployment approval.
   The original End of Side image remains in HA `/media`; no image was added
   to Git during this checkpoint.

Validation at this checkpoint: full unittest suites passed **90 Catalog**
and **80 Listener** tests. No application code changed. Documentation is
committed locally only; pushing or deploying is not authorized.

## Read-only follow-up: deployed artwork mapping and runout gates

On 2026-12-13 Brett reported that the last test switched to Listening artwork
while music was still audible. This is a failed transition, not evidence that
the separately committed gap fixes have been tested on Green.

### Deployed code verified

Read-only inspection of `/local_apps/turntable_metadata/app.py` found:
- Line 99 maps `listening`, **`quiet`**, **`runout`**, and `paused` to static
  status artwork. Line 100 chooses Listening for all but paused.
- Line 200 also makes those source states override recognized ICY metadata.

This is the old mapping that the local proxy correction in Catalog
`0d7d5b3` removes. The deployed behavior can therefore replace valid album
artwork merely because the independent source detector says quiet or runout,
without establishing what is audible at the speaker. It directly supports
the reported symptom; the exact on-screen change time was not recorded.
The prepared 1.3.3 correction retains metadata through quiet/source-runout.
It does not implement speaker-timed automatic Runout artwork or pause.

Deployed Listener source files were also inspected by SHA-256. All three
match the `efdd729` baseline with Windows CRLF line endings:

| File under `/local_apps/vinyl_listener_metadata/` | SHA-256 |
| --- | --- |
| `focused_playback.py` | `dfb87b66fe82b5deacf858874c569821b39abd4f06c61164bba40b9008a69cdd` |
| `runout.py` | `807f2df0127606a7d44de579c37abc8eff3ff8a344bfe88ac4a05f21574b2a82` |
| `projected_playback.py` | `57f23b740fd44d25a2a09babdd61140705f997bcf3c48693a79e5421cec676ca` |

This verifies the inspected app-folder sources, not a new inspection of
loaded container modules. Listener `9d36ae5` remains a local, undeployed
20-second Listening-reset correction.

### What the runout logs narrow down

The authorized Core log endpoint and HA history returned:

```text
2026-12-12T21:56:54-05:00 Recognized (unconfirmed): Bette Midler - Am I Blue
2026-12-12T21:57:53-05:00 Focused Listener: source state quiet.
2026-12-12T21:57:54-05:00 Projection stopped: projected side ended; runout is not confirmed.
2026-12-12T21:58:33-05:00 Possible runout: repeating clicks near the expected side end; not confirmed.
2026-12-12T21:58:33-05:00 Focused Listener: source state runout.
```

HA history confirms fresh recognition at 21:56:54 after the new music event,
rather than reuse of the initial retained candidate. The projected side
ended about 39 seconds before candidate publication. In the inspected
`Projection.advance`/`near_side_end` implementation, that stop reason retains
side-end eligibility; it does not disable runout checks.

Remaining candidate gates in `FocusedPlayback.observe`, lines 116-141:
- A valid selected-side projection must remain available.
- `quiet_for` must reach two seconds, based on RMS below 30% of the learned
  baseline. This is not equivalent to the independent display-quiet state:
  that state uses `max(threshold * 0.25, baseline * 0.3)`.
- Checks run at most once per second and need two consecutive positives.
- `RunoutClicks.candidate`, `runout.py` lines 35-73, requires a filled
  ten-second peak window, four or more qualifying impulses, and a periodic
  chain at 1.70-1.90 seconds, with extra-event and faster-pattern rejection.
  This code is not a generic detector for every record speed.

No per-check RMS/baseline, impulse decisions or first evidence frame were
recorded. The logs narrow the late publication to the existing candidate
path, not an MA transport command or merely delayed HA rendering. They do
not establish which remaining gate delayed it. Do not tune thresholds or
claim a fixed 13-second correction from this evidence.

### Native pause and current boundary

Read-only `/config/automations.yaml` inspection found:
- Lines 34-65, `Turntable Pause Control`, trigger only on
  `input_boolean.turntable_pause`, then call HomeView media pause/play.
- Lines 66-94, `turntable_runout_announcement`, require turntable on, the
  helper off and HomeView reporting playing. There is no native-pause
  feedback trigger in the inspected pause-control automation.

That explains why the user's native Pause did not set this helper. The
existing announcement's playing-state guard is important; do not remove it.
Any future automatic-resume implementation must account for native intent.

Morning HA reads reported idle HomeView at 0.25, helper off and source
listening; no playback action followed. Retained logs show a source-unavailable
and listening transition at 00:41:03, but its cause was not investigated.
Terminal API log access returned 403, app-info paths returned 404, and a
subsequent CLI health check timed out. These are diagnostic access failures,
not proof the audio apps failed. No permission changes or service restarts
were attempted. Core log/history reads succeeded.

**Smallest separately actionable correction:** deploy the already-tested
proxy gap/artwork fix after checking app identity and recovery backup, with
separate deployment approval. Keep the existing audio path and automatic
Runout actions unchanged. This can address premature Listening mapping
without first building another clock diagnostic; it cannot solve the
remaining speaker-output/detector timing contract.

Full suites rerun for this follow-up: **90 Catalog and 80 Listener tests
passed**. No application code or live configuration changed.

## Source click qualifier correction (2026-12-13)

Brett requested finishing source runout detection and explicitly approved each
of three separate, bounded 60-second captures from A2D2. They used the existing
PC FFmpeg package, signed 16-bit/44.1 kHz/stereo PCM, private session storage
and no microphone, external upload, speaker control, new app or integration.
Every capture completed; no recording process remains running.

The first capture was mostly low-level audio with stronger activity only near
the end. It provided no qualifying repeating runout and was not used to tune
the detector. For the second, Brett confirmed the needle was already in
runout before capture. Its stable pattern repeated around **1.33 seconds**,
with grouped threshold crossings **60-80 ms** apart. Brett then confirmed
the turntable had accidentally been set to **45 RPM**, changed it to 33,
and explicitly requested the third capture.

### Measured failure and correction

The old `RunoutClicks.candidate` searched only approximately 1.8-second
rotation periods. It also counted each ringing threshold crossing as a
separate impulse, often exceeding its event limit. These are actual
qualifier deficiencies reproduced independently of the projection/quiet gates.
This does not establish the physical speed or complete cause of the earlier
21:58 pause/report timing failure.

Listener local version **1.7.2**:
- Groups threshold crossings into one burst when adjacent crossings are
  at most 100 ms apart, justified by the recorded ringing.
- Searches both 33 1/3- and 45-RPM period families.
- Retains the ten-second window, minimum four-impulse chain, extra-event
  limits, faster-pattern rejection, side-end projection, relative quiet
  requirement and two consecutive positive checks.
- Calculates average spacing in the accepted chain instead of reporting
  merely the search-grid lag.

The same stored PCM was replayed against old and corrected implementations,
at 0.1-second observation intervals. Each recording has **501 eligible
checks from 10.0 through 60.0 seconds**; cold-window checks are excluded:

| Confirmed capture | Old first positive | Old eligible positives | Corrected first positive | Corrected eligible positives |
| --- | --- | --- | --- | --- |
| 45-RPM runout | None | 0/501 | 10.0 s | 501/501 |
| Corrected 33-RPM runout | 19.2 s | 174/501 | 10.0 s | 501/501 |

On these accepted windows, estimated chain periods differed from the
user-confirmed nominal periods by at most 0.013334 seconds (45 RPM) and
0.016 seconds (33 1/3 RPM). These are differences from nominal, not hardware
measurement uncertainty bounds.

This is a successful source click-qualifier regression, not acoustic delay
calibration or a promise of ten seconds from the first physical runout click.
During continuous monitoring, the window already contains preceding audio.

The saved full Listener replay, using its existing reconstructed recognition
anchor, still recognizes/projects at the same times and emits exactly the
original runout candidate at **692.8 seconds**, now with period **1.8 seconds**.
No new candidate occurs during that replay's music. The separate raw click
detector remains insufficient to classify quiet music by itself.

### Advisory speed metadata

The gated `runout_candidate` event now carries its estimated repeat period.
`focused_main_loop` publishes:
- `runout_period_seconds`: average spacing in the qualifying chain.
- `runout_speed_hint`: `33_1_3_rpm` or `45_rpm`, an advisory pattern class.

A 45-RPM candidate logs: "Possible 45 RPM runout pattern; check the record
speed. This is not a verified speed mismatch." Fields persist through
candidate heartbeats and clear when source runout ends. Tests cover both
families and clearing on music resumption.

This implements source metadata/logging only. It is not a spoken warning,
new HA notification, verified platter-speed sensor or assertion that a
legitimate 45-RPM record is being played incorrectly. Expected physical-record
speed and UI warning wiring are not implemented; any future mismatch alert
needs authoritative expected-speed information or explicit user selection.

### Verification and release boundary

- New focused cases cover 45-RPM periodic clicks, ringing at both speeds,
  irregular bursts, faster harmonic rejection, period propagation, retained
  advisory heartbeats and clearing on resumption.
- Full suites: **84 Listener and 90 Catalog tests pass**.
- The corrected source, matching manifest 1.7.2 and directly related Listener
  documentation are committed and pushed as **`3e8a4d4`**; no dependency was added.
- No app was rebuilt/deployed and no live HA configuration or working audio
  path changed. Preserve `local_vinyl_listener_metadata` identity and saved
  options in any approved deployment; do not start the stopped original
  Listener or replace MA.
- Proxy 1.3.3 artwork/gap correction is also still pending deployment.
- Source correctness is not speaker-clock alignment. Five-delivered-second
  automatic pause, waiting artwork, reminder and native manual-pause feedback
  remain gated. Brett subsequently approved the narrow Listener/proxy deployment,
  but prepared playback validation still requires a separate cue; do not
  substitute a fixed source-event delay.
- Approved release preflight (2026-12-13): both repositories were pushed and
  exact remote hashes verified. Green's authenticated frontend app-list request
  returned HTTP 401 before and after one browser-only reload. Deployment stopped
  before any backup, file transfer, rebuild or restart; current app health,
  options and recoverable backups remain unverified. The cause of this access
  failure is unknown. Do not bypass the denied API or infer that an app failed.

### App-management access investigation (2026-12-13)

**Finding: the initial REST access blocker is resolved; recovery checks are
still pending. Confidence: high for the observed API behavior and reported
runtime state.** No deployment took place in this read-only follow-up.

- Normal Settings > Apps loads the installed app list. The browser's existing
  authenticated `hass.callWS({type: "supervisor/api", endpoint: "/addons",
  method: "get"})` succeeds, as do individual `/addons/<slug>/info` reads.
  This is authorized access, not a token or permission workaround.
- Core's REST `config` read succeeds and reports **2026.11.2**; Listener log
  reads through the HTTP proxy also succeed. These observations do not support
  an expired account session as the cause of the previous app-list 401.
- The [published Core 2026.11.2 HTTP proxy source](https://github.com/home-assistant/core/blob/2026.11.2/homeassistant/components/hassio/http.py)
  defines `PATHS_ADMIN` and checks it in `HassIOView._handle`. It excludes
  `addons` and `addons/<slug>/info`, returning HTTP 401 for those requests even
  for an authenticated administrator, but permits `addons/<slug>/logs`.
  This explains the observed route-dependent behavior. The published version
  matches the reported Core version; loaded Core source bytes were not inspected.
- Supervisor reports these active identities unchanged:
  `local_vinyl_listener_metadata` **1.6.7-metadata1**,
  `local_turntable_metadata` **1.3.2**,
  `d5369777_music_assistant` **2.10.16**, and
  `local_vinyl_catalog` **0.1.0**, all `started`.
  Both other installed Listeners report `stopped`. These are management-state
  observations, not new proof of recognition or audible playback.
- Active Listener info confirms `debug_mode`, `gap_shadow_enabled`,
  `focused_playback_enabled` and `catalog_enabled` are true, with network-stream
  input. Preserve saved options during the approved narrow deployment; do not
  apply repository defaults or silently disable existing debug/shadow settings.
  Secret option values were neither returned in the tool result nor changed.
- Backup list and info reads succeed. The two newest recovery backups,
  **`fbc92aee`** and **`2983c739`**, contain only MA and the active Listener,
  no folders and no Home Assistant data; both report unprotected. The inspected
  older **`11641cc5`** contains only MA. These are metadata observations, not
  archive-content or restore validation. They do not satisfy current
  proxy/Catalog/media recovery coverage.
- The user's Terminal readability request was handled only in the browser:
  viewport **1000x760** rather than **876x7000**, font **18 px** rather than
  **13 px**, and fitted terminal **79x32** rather than **83x436**. No shell
  command was entered. No credential, permission, HA option, playback, volume
  or service was changed; no fresh backup or source transfer was started.
- Full suites still pass **90 Catalog / 84 Listener**. Next: complete the
  already-approved fresh recovery and current-source backup checks, then update
  only Listener **1.7.2** and proxy **1.3.3**. MA and Catalog remain untouched;
  prepared live playback validation still requires a separate cue.

### Narrow Listener and proxy deployment (2026-12-13)

- After Brett's approval, HA created local encrypted backup **`f703a9f3`**;
  Supervisor reported its job complete at 100%, with HA, media, share,
  local apps source and all installed apps including Catalog, Listener, proxy
  and MA listed. The corresponding 1.3 GiB archive was present in `/backup`.
  Restore and independent off-device recovery were not tested.
- Separately archived both original local app source directories to
  `/backup/turntable_source_before_20261213.tar.gz`. Gzip integrity and hashes
  of the six files subsequently changed matched their pre-update sources.
  The archive is local and should be retained for rollback.
- Compared all 17 deployed Listener runtime/build files to `efdd729` and proxy
  app/Dockerfile to `0d7d5b3^`, normalizing line endings; all matched. Staged
  pinned Listener `3e8a4d4` and Catalog `aea489a` source. The Listener's local
  manifest omits the repository's optional timing-assist option and uses its
  own slug; kept the actual manifest and changed only its version. The proxy
  manifest was likewise preserved except version and line-ending normalization.
- Supervisor reports `local_vinyl_listener_metadata` **1.7.2** and
  `local_turntable_metadata` **1.3.3** started. In-memory pre/post comparisons
  of the complete saved options, boot, watchdog and auto-update settings matched
  for both apps; values were not printed. Listener logs show Catalog and MQTT
  connected and audio source recovered after an initial startup-unavailable
  message. Proxy `/metadata` returned HTTP 200 and `/artwork/runout.png` returned
  HTTP 200, image/png, 2,141,910 bytes.
- Each update WebSocket request returned `unknown_error` while the Supervisor
  job continued; no duplicate update was issued. Subsequent Supervisor info
  established each requested version started. MA **2.10.16** and Catalog
  **0.1.0** remained started; both older Listeners remained stopped. HomeView
  reported playing at **25%**, manual-pause helper off. The state does not
  establish audible continuity or physical runout timing.
- No new recording, playback command, live needle-drop/runout check, automatic
  pause, reminder or speed-mismatch announcement was initiated. Source-timed
  announcement remains as previously configured. Full suites pass **90 Catalog
  / 84 Listener**. A prepared live validation requires a separate cue; the
  output-clock and five-delivered-second requirements remain unresolved.
