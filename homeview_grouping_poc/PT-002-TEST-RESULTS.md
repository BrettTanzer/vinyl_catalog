# PT-002 Test Results

Status date: 2026-12-11. Local preparation complete **and the live test
(steps A–J) was performed and passed** against the Living Room HomeView
(`HomeAccessory17,1`, firmware 27.2.2, 192.168.4.41) with Brett verifying
every audible step.

Classifications:

- **VALIDATED** — verified by a test executed in this environment.
- **IMPLEMENTED BUT UNTESTED** — code exists and passes local checks, but has
  never run against a real HomeView.
- **FAILED** — tested and did not work.
- **UNKNOWN** — no implementation-independent evidence either way.

Documentation claims (from `simplytoast1/ha-homeview` or pyatv docs) are
listed separately and are **not** test results.

## A. Local validation (no HomeView involved)

| Item | Result | Evidence |
| --- | --- | --- |
| Python syntax of all POC modules | VALIDATED | `python -m compileall homeview_grouping_poc` clean (2026-12-11) |
| Unit tests without pyatv | VALIDATED | 32 tests, 15 ran / 17 skipped, OK |
| Unit tests with real pyatv 0.18.0 | VALIDATED | 32 tests ran, 0 skipped, OK (venv, Python 3.15.2) |
| pyatv 0.18.0 exposes every API the POC calls (`FeatureName.OutputDevices`, `SetOutputDevices`, `MrpTunnel.Force`, `MemoryStorage`, `SRPAuthHandler`, TLV8 helpers, `http_connect`, `Audio.add/remove/set_output_devices`, `Audio.set_volume(..., output_device=)`) | VALIDATED | import + `inspect.signature` checks in the venv |
| Read-only default; mutation gated behind explicit command + `--yes` | VALIDATED | `tests/test_cli_safety.py` (gate runs before any network import) |
| Credentials excluded from Git | VALIDATED | `git check-ignore` matches `homeview_grouping_poc/.gitignore:2` |
| No production files changed; production suite intact | VALIDATED | `git status` shows only `homeview_grouping_poc/` (+ PLAN.md log entry); Catalog suite 77 tests OK |
| Branch isolation | VALIDATED | work on `experiment/homeview-native-grouping`; `catalog-listener-integration` untouched at `7d542ae` |
| Dependency install on this PC (Windows ARM64, Python 3.15) | PARTIAL | `miniaudio` has no wheel; pyatv installed `--no-deps` with a test-only miniaudio stub; audio paths unused. Normal install expected on HA Green (aarch64 Linux) but **UNTESTED** there |

Mocked tests establish API compatibility and safety behavior only. They do
**not** establish real HomeView compatibility.

## B. Capabilities tested against the real HomeView (2026-12-11)

| Capability | Status | Notes |
| --- | --- | --- |
| PIN appears on HomeView via HAP pair-setup with `X-Apple-Client-Name` | VALIDATED | PIN shown on screen on every `begin()`; pairing completed on attempt 5 |
| Pairing completes; credentials accepted on reconnect | VALIDATED | Multiple later connects succeeded with stored credentials |
| MRP-over-AirPlay tunnel opens with `MrpTunnel.Force` | VALIDATED | Device info, features, Now Playing and group state all readable |
| `OutputDevices` / `SetOutputDevices` Available | VALIDATED | Both reported Available on firmware 27.2.2 |
| Read current group membership | VALIDATED | `[Living Room]` before, `[Living Room, Bedroom 1]` after add |
| Add a speaker to a HomeView-owned (Safari) session | **VALIDATED** | **The core PT-002 question: YES.** Bedroom 1 joined the native group of a Safari-originated A2D2 session |
| Added speaker audibly reproduces the stream | VALIDATED | Brett confirmed Bedroom 1 audio |
| Synchronized playback across speakers | VALIDATED | Brett confirmed sync walking between rooms |
| Now Playing preserved while speakers change | VALIDATED | Brett accessed Now Playing with native multiroom control on the HomeView; Living Room playback never interrupted |
| Remove a speaker; original playback continues | VALIDATED | Bedroom 1 went silent; HomeView kept playing |
| No persistent unwanted group state after disconnect | VALIDATED | AirPlay menu showed only Living Room selected afterwards |
| Per-speaker volume | **FAILED (POC bug)** | `set_volume` rejected: the grouped `OutputDevice.identifier` for Bedroom 1 did not match its mDNS `psi` id (`20D3DC15-…`); identifier mapping needs fixing before volume control works |

### Additional findings

- The Safari session is visible over MediaRemote: media type Video, title
  `192.168.4.33`, device state Playing with a live position — a potential
  future Now Playing/timing read channel.
- `pyatv 0.18.0` is incompatible with `srptools 2.0.0` (keyword-only
  `private`); pairing fails with a `TypeError`. Pinned `srptools<2.0`.
- One transient `no AirPlay device answered` scan miss occurred while the
  HomeView was playing; an immediate retry succeeded.
- Two earlier pairing attempts failed for PC-local reasons (a PowerShell
  `Set-Content` parameter-binding mistake wrote the PIN handoff file to the
  wrong path — fixed by using `[IO.File]::WriteAllText`; and the srptools
  2.0 bug), not because of the HomeView.

## C. Live test log (2026-12-11, Brett + PT-002 CLI from the PC)

| Step | Result | Evidence |
| --- | --- | --- |
| A — A2D2 in Safari on HomeView | VALIDATED | Brett confirmed audio |
| B — Now Playing on HomeView | VALIDATED | Brett confirmed |
| C — Controller connects, features Available | VALIDATED | `status`: OutputDevices/SetOutputDevices Available |
| D — Speakers discovered | VALIDATED | 5 devices incl. HomeView (`psi` ids) |
| E — `add --speaker "Bedroom 1" --yes` | VALIDATED | Membership `[Living Room]` → `[Living Room, Bedroom 1]` (one scan-miss retry) |
| F2 — Second speaker audible | VALIDATED | Brett confirmed |
| F3 — Synchronized | VALIDATED | Brett confirmed between rooms |
| F4 — Now Playing correct | VALIDATED | Brett reached Now Playing with native multiroom control |
| F5 — Original HomeView continues | VALIDATED | Brett confirmed |
| (extra) per-speaker volume | FAILED | Identifier mismatch; see §B |
| G — `remove --speaker "Bedroom 1" --yes` | VALIDATED | Membership back to `[Living Room]` |
| H — Bedroom silent, HomeView continues | VALIDATED | Brett confirmed |
| I — Controller disconnects | VALIDATED | Each CLI command disconnects on completion |
| J — No leftover group state | VALIDATED | Brett confirmed AirPlay menu shows only Living Room |

**PT-002b outcome (same evening): PARTIAL.** The `play` command eliminates
the Safari step for single-room playback, but a third-party AVPlayer-queue
session does not fan audio out to added group members. See §E.

## D. PT-002b: controller-initiated session (no Safari), 2026-12-11 evening

Goal: eliminate the manual Safari step by having the controller queue the
A2D2 stream on the HomeView itself (AVPlayer-queue flow adapted from
ha-homeview `video.py`; `grouping_poc/avsession.py`, CLI `play`).

| Result | Status | Evidence |
| --- | --- | --- |
| Controller starts a HomeView-owned session playing the A2D2 stream; audible; screen shows our "Turntable" title | **VALIDATED** | `insertPlayQueueItem` + `setRate 1.0`; events: `readyToPlay`, `playbackState playing`, position advancing; Brett confirmed audio and screen |
| Raw A2D2 audio stream URL is AVPlayer-compatible | VALIDATED | 48 kHz buffers in `loadedTimeRanges`; endless stream, duration flag invalid as expected |
| Live position/state readable from the session | VALIDATED | periodic `playbackInfo` responses |
| Adding a speaker to this session keeps audio playing | **FAILED** | `handleSessionDowngrade` reasonCode 5 arrives on group change; ALL audio stops (reproduced twice) |
| Re-queue on the downgraded session recovers audio | FAILED | commands accepted but no playback; both rooms silent |
| "Group first, then play" | FAILED | starting a new AV session resets the formed group to the leader only |
| Joining the receiver's existing mDNS `gid` as `groupUUID` preserves the formed group and fans out audio | FAILED (partial) | group membership stayed `[Living Room, Bedroom 1]` and no downgrade occurred, but Bedroom 1 stayed silent; HomeView audible |

### PT-002b conclusions

- HomeView fans group audio out only for sessions its **native player
  coordinates** (Music app, iPhone AirPlay, Safari). A third-party
  AVPlayer-queue session is downgraded (reason 5) on any group change and
  never routes audio to members.
- Single-room, Safari-free start **works today** via `play`; multiroom via
  the native picker still requires a natively-originated session (Safari),
  as validated in PT-002.

## E. PT-002c: route change over the session's own MediaRemote channel

Hypothesis: the downgrade happens because the group change came from the
separate paired connection; an iPhone changes outputs through its own
session. Implemented `HomeViewAVSession.add/remove_group_devices` — the same
`ModifyOutputContextRequest` (`SharedAudioPresentation`) pyatv sends, but
pushed through the play session's own MediaRemote data channel, triggered by
a command file while `play` runs.

| Result | Status | Evidence |
| --- | --- | --- |
| Command accepted and group modified | VALIDATED | after the in-session add, paired-connection status showed `[Living Room, Bedroom 1]` |
| Session survives the route change | **FAILED** | `handleSessionDowngrade` reasonCode 5 arrived immediately; both rooms silent (Brett-verified); re-queue did not recover |
| HomeView replies on the session's MediaRemote channel | Not observed | zero inbound protobufs during the whole session |

**PT-002c conclusion:** the downgrade is not channel-dependent. HomeView
honors the output-context change but demotes a third-party AVPlayer-queue
session on *any* output-route change. Hypothesis rejected; the remaining
plausible route to Safari-free multiroom is sending **buffered AirPlay 2
audio** to the HomeView so it leads the group as a receiver (the iPhone
audio model) — a real audio-sender experiment, out of PT-002 scope.

## F. PT-002d/e: multiroom resolution (2026-12-11 evening)

**PT-002d** — grouping an incoming Music Assistant (RAOP) session on the
HomeView via MediaRemote: **FAILED** the same way as PT-002b/c. The add was
honored but the MA session died and the group collapsed. Conclusion extended:
the HomeView tears down *any* third-party-fed session (AVPlayer queue or
incoming RAOP) on an output-route change; only native-player sessions
(Music/iPhone/Safari) survive grouping.

**PT-002e — Music Assistant's own sync group: SUCCESS.**

| Step | Evidence |
| --- | --- |
| `media_player.join` targeting `media_player.living_room_homeview` with `group_members: [media_player.living_room_living_room_2_2]` (Bedroom 1) | Performed via HA Developer Tools; accepted |
| Brett started the turntable stream in MA to the HomeView player | Playback began |
| **Both rooms audible and "yes - perfectly" synchronized** | Brett verified, walking between rooms |

MA performs its own AirPlay 2 clock-synced fan-out (it owns UDP 319/320 —
the PTP conflict PT-001 observed with OwnTone). PT-001 had dismissed "merely
Music Assistant grouping" on native-picker UX grounds without a listening
test; automation makes the picker irrelevant.

**Resulting architecture for synchronized multiroom from Green (no new
components):**

```text
turntable boolean ─► automation ─► media_player.join (MA players)
                                 ─► MA plays proxy stream to the group
A2D2 ─► Turntable Metadata Proxy ─► Music Assistant ─► synced AirPlay 2 ─► HomeView + HomePods
```

Open items: recreate the deleted `script.turntable` to join + play;
objective sync listening over longer sessions; MA UI did not visibly show
the group even while synced output was audible (reported state vs audio,
note the project rule).

## G. Success criteria status

Per PT-002, the experiment succeeds only if 1–8 all hold:

1. Green authenticates with HomeView — **MET** (from the PC; HA Green install itself still untested)
2. Green reads available AirPlay outputs — **MET**
3. Green adds a second speaker — **MET**
4. Second speaker audibly reproduces the stream — **MET**
5. Playback remains synchronized — **MET** (Brett's ears; no instrumented measurement)
6. The speaker can be removed — **MET**
7. The original HomeView continues playing — **MET**
8. Existing playback architecture remains intact — **MET** (nothing on HA Green or the proxy/MA/Listener/OwnTone paths was touched)

**PT-002 outcome: SUCCESS.** Native synchronized multiroom playback of a
HomeView-owned session was controlled from an external authenticated
MediaRemote connection, without OwnTone, an iPhone or a Mac. Caveats: the
controller ran on the PC, not on HA Green itself; per-speaker volume has a
known identifier bug; and starting the Safari session still requires manual
action on the HomeView (Brett wants this step eliminated — out of PT-002
scope, relevant to PT-003).
