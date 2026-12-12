"""AV session helper tests (pyatv import required; no network)."""

import plistlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import pyatv  # noqa: F401

    PYATV_AVAILABLE = True
except ImportError:
    PYATV_AVAILABLE = False

if PYATV_AVAILABLE:
    from grouping_poc import avsession


@unittest.skipUnless(PYATV_AVAILABLE, "pyatv is not installed")
class CmTimeTests(unittest.TestCase):
    def test_roundtrip(self):
        self.assertAlmostEqual(avsession.cmtime_seconds(avsession.cmtime(42.5)), 42.5)

    def test_invalid_values(self):
        self.assertIsNone(avsession.cmtime_seconds(None))
        self.assertIsNone(avsession.cmtime_seconds({"timescale": 0}))
        self.assertIsNone(
            avsession.cmtime_seconds({"timescale": 10, "value": 5, "flags": 0})
        )


@unittest.skipUnless(PYATV_AVAILABLE, "pyatv is not installed")
class DecodeCommandTests(unittest.TestCase):
    def test_plain_plist(self):
        body = plistlib.dumps({"type": "playbackState", "name": "playing"}, fmt=plistlib.FMT_BINARY)
        self.assertEqual(
            avsession.decode_command(body),
            {"type": "playbackState", "name": "playing"},
        )

    def test_wrapped_params_data(self):
        inner = plistlib.dumps({"type": "playbackInfo"}, fmt=plistlib.FMT_BINARY)
        body = plistlib.dumps({"params": {"data": inner}}, fmt=plistlib.FMT_BINARY)
        self.assertEqual(avsession.decode_command(body), {"type": "playbackInfo"})

    def test_garbage_returns_none(self):
        self.assertIsNone(avsession.decode_command(None))
        self.assertIsNone(avsession.decode_command(b""))
        self.assertIsNone(avsession.decode_command(b"not a plist"))


if __name__ == "__main__":
    unittest.main()
