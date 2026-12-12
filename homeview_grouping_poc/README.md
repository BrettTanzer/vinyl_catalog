# PT-002: HomeView Native AirPlay Grouping POC

## Purpose

Determine whether Home Assistant Green can control HomeView's **native**
AirPlay speaker grouping through an authenticated MediaRemote connection —
expanding a **HomeView-owned** playback session (for example the A2D2 stream
playing in Safari on the HomeView) to additional HomeViews or AirPlay
speakers, without OwnTone, without an iPhone, and without touching the
existing playback architecture.

This experiment is **control-plane only**. It contains no audio sender and no
session management. It never modifies the Turntable Metadata Proxy, Music
Assistant, Vinyl Listener, Vinyl Catalog data, Home Assistant automations, or
the OwnTone POC.

## Architecture

```text
A2D2 stream ──► Safari on HomeView ──► native AirPlay group ──► speakers
   (unchanged; the HomeView owns and leads the playback session)

grouping_poc CLI ──► authenticated AirPlay connection (HAP credentials)
                 ──► MRP-over-AirPlay tunnel (MediaRemote)
                 ──► output-device commands (add / remove / volume)
```

Key design facts, taken from `simplytoast1/ha-homeview` (commit `c57acfa`,
Apache-2.0) and pyatv 0.18:

- **Pairing** (`grouping_poc/pairing.py`): HomeView only shows its pairing
  PIN when pair-setup requests carry an `X-Apple-Client-Name` header, which
  pyatv 0.18 does not send. The HAP pair-setup exchange is therefore run
  directly (ports: AirPlay 7000), using pyatv's SRP and TLV8 helpers. The
  result is a normal pyatv credentials string.
- **Control** (`grouping_poc/controller.py`): pyatv only opens its
  MediaRemote tunnel for models it recognises; the tunnel is forced on with
  per-connection settings (`MrpTunnel.Force`). pyatv itself is not patched.
- **Grouping**: speakers are identified by their AirPlay group id (mDNS
  property `psi`, fallback `pi`). Group commands are
  `atv.audio.add_output_devices / remove_output_devices / set_volume`,
  the same MediaRemote commands an iPhone's AirPlay menu sends.

## Dependencies

- Python 3.10+ and `pyatv>=0.18.0` (see `requirements.txt`).
- **POC-only**: do not add pyatv to `src/requirements.txt` or any
  production manifest. Home Assistant already ships pyatv.
- Windows ARM64 note: `miniaudio` (pyatv's audio dependency) has no wheel
  for this PC, so the validation venv used `pip install --no-deps pyatv`,
  its non-audio dependencies, a source-built `zeroconf`, and a `miniaudio`
  import stub. Audio code paths are never used by this POC. On HA Green
  (aarch64 Linux) pyatv installs normally.

## Configuration (no secrets in Git)

All machine-local files live in `homeview_grouping_poc/local/`, which is
gitignored. Configuration sources, in order of precedence:

| Setting | Environment variable | `local/config.json` key | Default |
| --- | --- | --- | --- |
| HomeView IP | `PT002_HOMEVIEW_ADDRESS` | `address` | none — must be configured |
| Client name | `PT002_CLIENT_NAME` | `client_name` | `HA Green PT-002` |
| Credentials file | `PT002_CREDENTIALS_FILE` | `credentials_file` | `local/credentials.txt` |
| Credentials value | `PT002_CREDENTIALS` | — | read from credentials file |

The client name appears on the HomeView pairing screen and in its paired
devices list, so the pairing is identifiable and revocable.

## Pairing requirements

- Home Assistant Green (or the test PC) and the HomeView on the same
  network, with mDNS and TCP port 7000 reachable.
- Someone standing where the HomeView screen is visible (a 4-digit PIN
  appears on it).
- In the Apple Home app, *Allow Speaker and TV Access* may need to be
  *Everyone* or *Anyone on the same network* if pairing is refused.
- One PIN entry per HomeView; afterwards the stored credentials reconnect
  without interaction.

## Control-plane interfaces (CLI)

Run from `homeview_grouping_poc/`:

```powershell
python -m grouping_poc scan                      # read-only: list AirPlay speakers
python -m grouping_poc pair --address <ip>       # one-time PIN pairing
python -m grouping_poc status                    # read-only: features, now playing, group
python -m grouping_poc add --speaker "<name>"            # DRY RUN only
python -m grouping_poc add --speaker "<name>" --yes      # performs the change
python -m grouping_poc remove --speaker "<name>" --yes
python -m grouping_poc volume --speaker "<name>" --level 0.2 --yes
python -m grouping_poc play --url http://192.168.4.33:8001/listen --yes   # PT-002b
```

`play` starts a HomeView-owned AVPlayer-queue session that fetches the URL
itself (no Safari needed; `grouping_poc/avsession.py`, adapted from
ha-homeview's `video.py`). The process stays attached while the session is
open; stopping it ends playback. **PT-002b finding:** this works for
single-room playback with Now Playing, but adding a speaker downgrades the
session (`handleSessionDowngrade` reason 5) and stops all audio — native
multiroom fan-out only happens for sessions the HomeView's own player
coordinates (Music, iPhone AirPlay, Safari). See `PT-002-TEST-RESULTS.md` §D.

Safety model:

- Read-only discovery is the default; `scan` and `status` change nothing.
- Group modification requires an explicit subcommand **and** `--yes`;
  without it the command prints a dry-run plan and exits with code 2.
- Nothing joins automatically on startup; there are no automations.
- PINs and credentials are never printed or logged; credentials are stored
  only in the gitignored `local/` directory.

## Test instructions

### Local (no HomeView required)

```powershell
# from the repository root
python -m compileall homeview_grouping_poc
python -m unittest discover -s homeview_grouping_poc/tests -v
```

pyatv-dependent tests skip automatically when pyatv is not installed; with
pyatv available all 32 tests run.

### Live test procedure (requires approval — do not run unattended)

Prerequisites: HomeView IP known; `pair` completed; a second AirPlay
speaker powered on; second speaker volume preset low
(`volume --speaker <name> --level 0.2 --yes` once it is in the group).

| Step | Action | Verify |
| --- | --- | --- |
| A | Open `http://192.168.4.33:8001/listen` in Safari on the HomeView | Audio plays |
| B | Check the HomeView's native Now Playing | Metadata visible |
| C | `python -m grouping_poc status` | Connects; `OutputDevices`/`SetOutputDevices` report Available; group lists the HomeView |
| D | `python -m grouping_poc scan` | Target speaker appears with its group id |
| E | `python -m grouping_poc add --speaker "<name>" --yes` | Command accepted |
| F1 | `status` again | Group membership includes the new speaker |
| F2 | Listen at the second speaker | It audibly reproduces the stream |
| F3 | Listen at both | Playback is synchronized (walk between rooms) |
| F4 | Check HomeView screen | Now Playing unchanged |
| F5 | Listen at the HomeView | Original playback continues |
| G | `python -m grouping_poc remove --speaker "<name>" --yes` | Command accepted |
| H | Listen at the HomeView | Original playback continues; second speaker silent |
| I | Exit the CLI (each command disconnects when done) | No controller connection remains |
| J | `status`, and check the iPhone AirPlay menu later | No unwanted group state persists |

Reported membership (step F1) is **not** success; only audible, synchronized
output with intact Now Playing (F2–F5) is. Record every step's outcome in
`PT-002-TEST-RESULTS.md`.

## Safety precautions

- Never run `add`/`remove`/`volume` without reading the dry-run output first.
- Preset the second speaker's volume low before adding it.
- Do not test while Music Assistant or OwnTone is actively playing to the
  same speakers (PT-001 showed PTP port conflicts between AirPlay 2 senders;
  this POC sends no audio, but keep variables separated).
- Stop at the first unexpected behavior and record it.

## Rollback

The POC leaves nothing running and installs nothing on HA Green.

1. Remove the speaker from the group (`remove ... --yes`), or simply deselect
   it in the HomeView/iPhone AirPlay menu — groups are HomeView state, not
   POC state.
2. Delete `homeview_grouping_poc/local/` to discard credentials.
3. On the HomeView, remove the paired client (`HA Green PT-002`) from its
   paired-devices list to revoke access entirely.
4. The Git branch `experiment/homeview-native-grouping` can be deleted;
   nothing outside `homeview_grouping_poc/` and the documented PLAN.md log
   entry was changed.

## Credits

Pairing and connection technique adapted from
[`simplytoast1/ha-homeview`](https://github.com/simplytoast1/ha-homeview)
(Apache License 2.0), built on [pyatv](https://github.com/postlund/pyatv).
