"""Controller tests with a fake pyatv device (pyatv import required)."""

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import pyatv  # noqa: F401

    PYATV_AVAILABLE = True
except ImportError:
    PYATV_AVAILABLE = False

if PYATV_AVAILABLE:
    from pyatv.const import FeatureName, FeatureState, Protocol

    from grouping_poc import controller


def _run(coro):
    return asyncio.run(coro)


class FakeService:
    def __init__(self, properties):
        self.properties = properties


class FakeConf:
    def __init__(self, name, address, airplay_props):
        self.name = name
        self.address = address
        self._airplay_props = airplay_props

    def get_service(self, protocol):
        if protocol == Protocol.AirPlay and self._airplay_props is not None:
            return FakeService(self._airplay_props)
        return None


class FakeOutputDevice:
    def __init__(self, identifier, name=None):
        self.identifier = identifier
        self.name = name


class FakeAudio:
    def __init__(self, devices):
        self.output_devices = devices
        self.calls = []

    async def add_output_devices(self, *ids):
        self.calls.append(("add", ids))

    async def remove_output_devices(self, *ids):
        self.calls.append(("remove", ids))

    async def set_volume(self, level, output_device=None):
        self.calls.append(("volume", level, output_device))


class FakeFeatures:
    def __init__(self, available):
        self._available = set(available)

    def in_state(self, state, feature):
        return state == FeatureState.Available and feature in self._available


def fake_atv(devices=(), available=None):
    if available is None:
        available = {FeatureName.OutputDevices, FeatureName.SetOutputDevices}
    return SimpleNamespace(
        audio=FakeAudio(list(devices)),
        features=FakeFeatures(available),
    )


@unittest.skipUnless(PYATV_AVAILABLE, "pyatv is not installed")
class SpeakerDiscoveryTests(unittest.TestCase):
    def test_speakers_from_confs_prefers_psi_and_falls_back_to_pi(self):
        confs = [
            FakeConf("Bedroom", "10.0.0.2", {"psi": "aa11", "pi": "ignored", "model": "AudioAccessory5,1"}),
            FakeConf("Office", "10.0.0.3", {"pi": "bb22"}),
        ]
        speakers = controller.speakers_from_confs(confs)
        self.assertEqual([s.output_id for s in speakers], ["AA11", "BB22"])

    def test_skips_devices_without_airplay_or_id(self):
        confs = [
            FakeConf("NoAirPlay", "10.0.0.4", None),
            FakeConf("NoId", "10.0.0.5", {"model": "X"}),
            FakeConf("Living Room", "10.0.0.6", {"psi": "cc33"}),
        ]
        speakers = controller.speakers_from_confs(confs)
        self.assertEqual([s.name for s in speakers], ["Living Room"])

    def test_resolve_by_name_id_and_mac(self):
        speakers = controller.speakers_from_confs(
            [FakeConf("Bedroom HomePod", "10.0.0.2", {"psi": "aa11", "deviceid": "AA:BB:CC:00:11:22"})]
        )
        self.assertEqual(controller.resolve_speaker(speakers, "bedroom homepod").output_id, "AA11")
        self.assertEqual(controller.resolve_speaker(speakers, "aa11").output_id, "AA11")
        self.assertEqual(controller.resolve_speaker(speakers, "aa:bb:cc:00:11:22").output_id, "AA11")

    def test_resolve_unknown_raises_with_available_names(self):
        speakers = controller.speakers_from_confs(
            [FakeConf("Bedroom", "10.0.0.2", {"psi": "aa11"})]
        )
        with self.assertRaises(controller.SpeakerNotFound) as ctx:
            controller.resolve_speaker(speakers, "Kitchen")
        self.assertIn("Bedroom", str(ctx.exception))


@unittest.skipUnless(PYATV_AVAILABLE, "pyatv is not installed")
class GroupCommandTests(unittest.TestCase):
    def test_group_members_requires_feature(self):
        atv = fake_atv(available=set())
        with self.assertRaises(controller.FeatureUnavailable):
            controller.group_members(atv)

    def test_add_and_remove_send_output_device_commands(self):
        atv = fake_atv(devices=[FakeOutputDevice("SELF1", "HomeView")])
        _run(controller.add_speaker(atv, "AA11"))
        _run(controller.remove_speaker(atv, "AA11"))
        self.assertEqual(atv.audio.calls, [("add", ("AA11",)), ("remove", ("AA11",))])

    def test_mutations_require_set_output_devices_feature(self):
        atv = fake_atv(available={FeatureName.OutputDevices})
        with self.assertRaises(controller.FeatureUnavailable):
            _run(controller.add_speaker(atv, "AA11"))

    def test_set_speaker_volume_targets_group_member(self):
        device = FakeOutputDevice("AA11", "Bedroom")
        atv = fake_atv(devices=[device])
        _run(controller.set_speaker_volume(atv, "aa11", 0.3))
        self.assertEqual(atv.audio.calls, [("volume", 30.0, device)])

    def test_set_speaker_volume_rejects_out_of_range(self):
        atv = fake_atv(devices=[FakeOutputDevice("AA11")])
        with self.assertRaises(controller.GroupingError):
            _run(controller.set_speaker_volume(atv, "AA11", 1.5))

    def test_set_speaker_volume_rejects_non_member(self):
        atv = fake_atv(devices=[FakeOutputDevice("OTHER")])
        with self.assertRaises(controller.SpeakerNotFound):
            _run(controller.set_speaker_volume(atv, "AA11", 0.3))


if __name__ == "__main__":
    unittest.main()
