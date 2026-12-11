"""Safety-gate tests for the PT-002 CLI (no pyatv needed)."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from grouping_poc import cli  # noqa: E402


def _forbidden_handler(*args, **kwargs):
    raise AssertionError("handler must not run without --yes")


class MutationGateTests(unittest.TestCase):
    """Group modification must require an explicit command plus --yes."""

    def test_add_without_yes_is_dry_run(self):
        with mock.patch.dict(cli._HANDLERS, {"add": _forbidden_handler}):
            self.assertEqual(cli.main(["add", "--speaker", "Bedroom"]), cli.EXIT_NOT_CONFIRMED)

    def test_remove_without_yes_is_dry_run(self):
        with mock.patch.dict(cli._HANDLERS, {"remove": _forbidden_handler}):
            self.assertEqual(cli.main(["remove", "--speaker", "Bedroom"]), cli.EXIT_NOT_CONFIRMED)

    def test_volume_without_yes_is_dry_run(self):
        with mock.patch.dict(cli._HANDLERS, {"volume": _forbidden_handler}):
            self.assertEqual(
                cli.main(["volume", "--speaker", "Bedroom", "--level", "0.2"]),
                cli.EXIT_NOT_CONFIRMED,
            )

    def test_add_with_yes_reaches_handler(self):
        async def ok_handler(args, cfg):
            self.assertTrue(args.yes)
            return cli.EXIT_OK

        with mock.patch.dict(cli._HANDLERS, {"add": ok_handler}):
            self.assertEqual(cli.main(["add", "--speaker", "Bedroom", "--yes"]), cli.EXIT_OK)

    def test_every_mutating_subcommand_is_gated(self):
        """Each subcommand that accepts --yes must be behind the gate."""
        parser = cli.build_parser()
        gated = set()
        for action in parser._subparsers._group_actions:
            for name, subparser in action.choices.items():
                flags = {s for a in subparser._actions for s in a.option_strings}
                if "--yes" in flags:
                    gated.add(name)
        self.assertEqual(gated, cli.MUTATING_COMMANDS)


class ReadOnlyDefaultTests(unittest.TestCase):
    def test_no_command_prints_help_and_does_nothing(self):
        with mock.patch.dict(
            cli._HANDLERS, {name: _forbidden_handler for name in cli._HANDLERS}
        ):
            self.assertEqual(cli.main([]), cli.EXIT_OK)

    def test_scan_and_status_are_not_gated(self):
        """Read-only commands run without --yes (handlers mocked out)."""

        async def ok_handler(args, cfg):
            return cli.EXIT_OK

        for command in ("scan", "status"):
            with mock.patch.dict(cli._HANDLERS, {command: ok_handler}):
                self.assertEqual(cli.main([command]), cli.EXIT_OK)


if __name__ == "__main__":
    unittest.main()
