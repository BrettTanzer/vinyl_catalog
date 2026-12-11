"""Pairing-error mapping tests (pyatv import required; no network)."""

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
    from pyatv.auth.hap_tlv8 import TlvValue

    from grouping_poc import pairing


@unittest.skipUnless(PYATV_AVAILABLE, "pyatv is not installed")
class TlvErrorMappingTests(unittest.TestCase):
    def test_no_error_passes(self):
        pairing.check_tlv_error({})
        pairing.check_tlv_error({TlvValue.Salt: b"\x00"})

    def test_wrong_pin(self):
        with self.assertRaises(pairing.InvalidPinError):
            pairing.check_tlv_error({TlvValue.Error: bytes([0x02])})

    def test_backoff_with_delay(self):
        with self.assertRaises(pairing.PairingBackoffError) as ctx:
            pairing.check_tlv_error(
                {TlvValue.Error: bytes([0x03]), TlvValue.BackOff: (90).to_bytes(4, "little")}
            )
        self.assertEqual(ctx.exception.retry_after, 90)

    def test_backoff_without_delay(self):
        with self.assertRaises(pairing.PairingBackoffError) as ctx:
            pairing.check_tlv_error({TlvValue.Error: bytes([0x03])})
        self.assertIsNone(ctx.exception.retry_after)

    def test_rejections(self):
        for code in (0x04, 0x05, 0x06, 0x07):
            with self.assertRaises(pairing.PairingRejectedError):
                pairing.check_tlv_error({TlvValue.Error: bytes([code])})

    def test_unknown_code_is_generic_error(self):
        with self.assertRaises(pairing.PairingError):
            pairing.check_tlv_error({TlvValue.Error: bytes([0x7F])})


@unittest.skipUnless(PYATV_AVAILABLE, "pyatv is not installed")
class PairingHeaderTests(unittest.TestCase):
    def test_client_name_header_is_sent(self):
        """The PIN only appears when X-Apple-Client-Name is present."""
        session = pairing.HomeViewPairing("192.0.2.1", name="HA Green PT-002")
        headers = session._headers
        self.assertEqual(headers["X-Apple-Client-Name"], "HA Green PT-002")
        self.assertEqual(headers["X-Apple-HKP"], "3")


if __name__ == "__main__":
    unittest.main()
