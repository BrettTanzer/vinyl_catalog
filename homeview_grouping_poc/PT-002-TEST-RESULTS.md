# PT-002 Test Results

Status date: 2026-12-11 (local preparation complete; no live HomeView test
has been performed).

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

## B. Capabilities requiring real HomeView hardware

| Capability | Status | Notes |
| --- | --- | --- |
| PIN appears on HomeView via HAP pair-setup with `X-Apple-Client-Name` | IMPLEMENTED BUT UNTESTED | Documentation claim: works per ha-homeview README and postlund/pyatv#2894 |
| Pairing completes; credentials accepted on reconnect | IMPLEMENTED BUT UNTESTED | |
| MRP-over-AirPlay tunnel opens with `MrpTunnel.Force` on a HomeView | IMPLEMENTED BUT UNTESTED | Documentation claim: ha-homeview uses exactly this |
| `OutputDevices` / `SetOutputDevices` report Available on our HomeView | UNKNOWN | |
| Read current group membership | IMPLEMENTED BUT UNTESTED | |
| Add a speaker to a HomeView-owned (Safari) session | UNKNOWN | **The core PT-002 question.** ha-homeview documents grouping for sessions "the HomeView plays" incl. iPhone AirPlay; a Safari-originated session is analogous but unverified |
| Added speaker audibly reproduces the stream | UNKNOWN | Reported membership is explicitly not success (cf. PT-001: OwnTone showed active playback while HomeView stayed silent) |
| Synchronized playback across speakers | UNKNOWN | |
| Now Playing preserved while speakers change | UNKNOWN | |
| Remove a speaker; original playback continues | IMPLEMENTED BUT UNTESTED | |
| Per-speaker volume | IMPLEMENTED BUT UNTESTED | |
| No persistent unwanted group state after disconnect | UNKNOWN | |

## C. Live test log

*(empty — live testing requires explicit approval; see README "Live test
procedure". Record each step A–J here with VALIDATED / FAILED and evidence.)*

## D. Success criteria status

Per PT-002, the experiment succeeds only if 1–8 all hold:

1. Green authenticates with HomeView — UNTESTED
2. Green reads available AirPlay outputs — UNTESTED (scan logic VALIDATED locally)
3. Green adds a second speaker — UNTESTED
4. Second speaker audibly reproduces the stream — UNTESTED
5. Playback remains synchronized — UNTESTED
6. The speaker can be removed — UNTESTED
7. The original HomeView continues playing — UNTESTED
8. Existing playback architecture remains intact — VALIDATED so far (nothing
   outside this directory and the PLAN.md session log was changed; no HA
   changes made)
