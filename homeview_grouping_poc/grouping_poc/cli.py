"""Command line for the PT-002 HomeView grouping experiment.

Safety model:

* Read-only discovery (``scan``, ``status``) is the default behavior.
* Group modification requires an explicit mutating subcommand (``add``,
  ``remove``, ``volume``) **and** the ``--yes`` flag. Without ``--yes`` the
  command only prints what it would do and exits with code 2.
* Nothing joins automatically on startup.
* Credentials and PINs are never printed or logged.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from typing import List, Optional

from . import config

_LOGGER = logging.getLogger("grouping_poc")

MUTATING_COMMANDS = {"add", "remove", "volume"}

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NOT_CONFIRMED = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="grouping_poc",
        description="PT-002: control HomeView-native AirPlay grouping (no audio sender).",
    )
    parser.add_argument("--address", help="HomeView IP address (or set PT002_HOMEVIEW_ADDRESS)")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command")

    scan = sub.add_parser("scan", help="read-only: list AirPlay speakers on the network")
    scan.add_argument("--timeout", type=int, default=5)

    sub.add_parser("pair", help="pair with the HomeView (shows a PIN on its screen)")

    sub.add_parser("status", help="read-only: connection state, features, now playing, group")

    add = sub.add_parser("add", help="add one speaker to the HomeView's group")
    add.add_argument("--speaker", required=True, help="speaker name, AirPlay group id or MAC")
    add.add_argument("--yes", action="store_true", help="actually perform the change")

    remove = sub.add_parser("remove", help="remove one speaker from the HomeView's group")
    remove.add_argument("--speaker", required=True)
    remove.add_argument("--yes", action="store_true", help="actually perform the change")

    volume = sub.add_parser("volume", help="set one grouped speaker's volume (live-test safety)")
    volume.add_argument("--speaker", required=True)
    volume.add_argument("--level", required=True, type=float, help="0.0 to 1.0")
    volume.add_argument("--yes", action="store_true", help="actually perform the change")

    return parser


def _describe_mutation(args: argparse.Namespace) -> str:
    if args.command == "add":
        return f"add speaker {args.speaker!r} to the HomeView's AirPlay group"
    if args.command == "remove":
        return f"remove speaker {args.speaker!r} from the HomeView's AirPlay group"
    return f"set volume of {args.speaker!r} to {args.level:.2f}"


def _require_address(cfg: config.PocConfig, args: argparse.Namespace) -> str:
    address = args.address or cfg.address
    if not address:
        raise SystemExit(
            "No HomeView address configured. Pass --address, set "
            f"{config.ENV_ADDRESS}, or put 'address' in local/config.json."
        )
    return address


def _require_credentials(cfg: config.PocConfig) -> str:
    credentials = config.load_credentials(cfg)
    if not credentials:
        raise SystemExit("Not paired yet. Run the 'pair' command first.")
    return credentials


async def _close_atv(atv) -> None:
    pending = atv.close()
    try:
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    except TypeError:
        pass  # older pyatv close() returns None


def _print_speakers(speakers) -> None:
    if not speakers:
        print("No AirPlay speakers found.")
        return
    print(f"{len(speakers)} AirPlay speaker(s) found:")
    for s in speakers:
        details = ", ".join(
            part for part in (s.model, s.address, f"id {s.output_id}") if part
        )
        print(f"  - {s.name} ({details})")


async def _cmd_scan(args, cfg) -> int:
    from . import controller

    loop = asyncio.get_running_loop()
    confs = await controller.scan_airplay(loop, timeout=args.timeout)
    _print_speakers(controller.speakers_from_confs(confs))
    return EXIT_OK


async def _cmd_pair(args, cfg) -> int:
    from . import pairing

    address = _require_address(cfg, args)
    session = pairing.HomeViewPairing(address, pairing.AIRPLAY_PORT, cfg.client_name)
    try:
        await session.begin()
        print(f"A PIN should now be visible on the HomeView at {address}.")
        pin = input("Enter the 4-digit PIN: ").strip()
        credentials = await session.finish(pin)
    finally:
        session.close()
    path = config.save_credentials(cfg, credentials)
    print(f"Pairing complete. Credentials stored at {path} (gitignored; value not shown).")
    return EXIT_OK


async def _cmd_status(args, cfg) -> int:
    from pyatv.const import FeatureName, FeatureState

    from . import controller

    loop = asyncio.get_running_loop()
    address = _require_address(cfg, args)
    credentials = _require_credentials(cfg)
    atv = await controller.connect_homeview(loop, address, credentials, cfg.client_name)
    try:
        print(f"Connected to {address}.")
        info = atv.device_info
        print(f"Device: model={info.raw_model or info.model}, version={info.version}")
        for feature in (FeatureName.OutputDevices, FeatureName.SetOutputDevices):
            state = atv.features.get_feature(feature).state
            print(f"Feature {feature.name}: {state.name}")
        try:
            playing = await atv.metadata.playing()
            print(f"Now playing: {playing}")
        except Exception as err:
            print(f"Now playing: unavailable ({err})")
        if atv.features.in_state(FeatureState.Available, FeatureName.OutputDevices):
            devices = controller.group_members(atv)
            print(f"Group members ({len(devices)}):")
            for d in devices:
                print(f"  - {d.name or d.identifier} (id {d.identifier})")
        else:
            print("Group membership: feature not available on this connection.")
        confs = await controller.scan_airplay(loop)
        _print_speakers(controller.speakers_from_confs(confs))
    finally:
        await _close_atv(atv)
    return EXIT_OK


async def _mutate(args, cfg) -> int:
    from . import controller

    loop = asyncio.get_running_loop()
    address = _require_address(cfg, args)
    credentials = _require_credentials(cfg)

    confs = await controller.scan_airplay(loop)
    speakers = controller.speakers_from_confs(confs)
    target = controller.resolve_speaker(speakers, args.speaker)

    atv = await controller.connect_homeview(loop, address, credentials, cfg.client_name)
    try:
        before = controller.group_members(atv)
        before_ids = {d.identifier.upper() for d in before if d.identifier}
        print("Group before:", [d.name or d.identifier for d in before])

        if args.command == "add":
            await controller.add_speaker(atv, target.output_id)
        elif args.command == "remove":
            await controller.remove_speaker(atv, target.output_id)
        else:  # volume
            await controller.set_speaker_volume(atv, target.output_id, args.level)
            print(f"Volume command sent for {target.name}.")
            return EXIT_OK

        after = await controller.wait_for_membership_change(atv, before_ids)
        print("Group after: ", [d.name or d.identifier for d in after])
        after_ids = {d.identifier.upper() for d in after if d.identifier}
        if after_ids == before_ids:
            print(
                "WARNING: reported membership did not change within the wait window. "
                "This is not proof of failure or success; verify audibly."
            )
        print(
            "NOTE: reported membership is not proof of audible, synchronized output. "
            "Verify by listening."
        )
    finally:
        await _close_atv(atv)
    return EXIT_OK


_HANDLERS = {
    "scan": _cmd_scan,
    "pair": _cmd_pair,
    "status": _cmd_status,
    "add": _mutate,
    "remove": _mutate,
    "volume": _mutate,
}


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if args.command is None:
        parser.print_help()
        return EXIT_OK

    # Safety gate: no group mutation without an explicit --yes. This check
    # runs before any network code is even imported.
    if args.command in MUTATING_COMMANDS and not getattr(args, "yes", False):
        print(f"DRY RUN: would {_describe_mutation(args)}.")
        print("Re-run with --yes to perform this change.")
        return EXIT_NOT_CONFIRMED

    cfg = config.load_config()
    handler = _HANDLERS[args.command]
    try:
        return asyncio.run(handler(args, cfg))
    except SystemExit as err:
        print(err)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("Interrupted.")
        return EXIT_ERROR
    except Exception as err:  # report, never traceback-spam the console
        _LOGGER.debug("Command failed", exc_info=True)
        print(f"ERROR: {err}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
