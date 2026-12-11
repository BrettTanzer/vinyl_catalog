"""AirPlay control-plane operations for the PT-002 experiment.

Connection and grouping patterns follow ``simplytoast1/ha-homeview``
(``manager.py``, ``speakers.py`` and ``media_player.py`` at commit c57acfa,
Apache License 2.0), with every Home Assistant dependency removed.

This module deliberately contains **no audio sender** and **no session
management**: group commands ride the MediaRemote (MRP-over-AirPlay) tunnel
and act on whatever playback session the HomeView itself owns.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Iterable, List, Optional

from pyatv import connect as pyatv_connect, scan as pyatv_scan
from pyatv.const import FeatureName, FeatureState, Protocol
from pyatv.settings import MrpTunnel
from pyatv.storage.memory_storage import MemoryStorage

DEFAULT_AIRPLAY_PORT = 7000
SCAN_TIMEOUT = 5


class GroupingError(Exception):
    """Base error for the experiment's control-plane operations."""


class DeviceNotFound(GroupingError):
    """The configured HomeView did not answer an AirPlay scan."""


class SpeakerNotFound(GroupingError):
    """A requested speaker is not visible on the network."""


class FeatureUnavailable(GroupingError):
    """The connected device does not expose the needed MediaRemote feature."""


@dataclass(frozen=True)
class SpeakerInfo:
    """One AirPlay receiver on the network (HomePod, HomeView, Apple TV...)."""

    name: str
    output_id: str
    device_id: Optional[str]
    model: Optional[str]
    address: Optional[str]


def speakers_from_confs(confs: Iterable) -> List[SpeakerInfo]:
    """Extract AirPlay speakers from pyatv scan results.

    Speakers are identified by their AirPlay group id (mDNS property ``psi``,
    falling back to ``pi``), the same id MediaRemote group commands use.
    """
    found = {}
    for conf in confs:
        service = conf.get_service(Protocol.AirPlay)
        if service is None:
            continue
        props = service.properties
        output_id = props.get("psi") or props.get("pi")
        if not output_id:
            continue
        info = SpeakerInfo(
            name=conf.name,
            output_id=output_id.upper(),
            device_id=(props.get("deviceid") or "").upper() or None,
            model=props.get("model"),
            address=str(conf.address) if conf.address else None,
        )
        found[info.output_id] = info
    return sorted(found.values(), key=lambda s: s.name.casefold())


def resolve_speaker(speakers: List[SpeakerInfo], key: str) -> SpeakerInfo:
    """Find a speaker by name, AirPlay group id or device id (MAC)."""
    wanted = key.strip()
    folded = wanted.casefold()
    for speaker in speakers:
        if speaker.output_id == wanted.upper():
            return speaker
    for speaker in speakers:
        if speaker.name.casefold() == folded:
            return speaker
        if speaker.device_id and speaker.device_id.casefold() == folded:
            return speaker
    available = ", ".join(s.name for s in speakers) or "none"
    raise SpeakerNotFound(f"speaker {key!r} not found; available: {available}")


async def scan_airplay(loop, address: Optional[str] = None,
                       identifier: Optional[str] = None,
                       timeout: int = SCAN_TIMEOUT) -> list:
    """Scan the network (or one host) for AirPlay/RAOP devices."""
    return list(
        await pyatv_scan(
            loop,
            timeout=timeout,
            identifier=identifier,
            protocol={Protocol.AirPlay, Protocol.RAOP},
            hosts=[address] if address else None,
        )
    )


async def connect_homeview(loop, address: str, credentials: str, client_name: str):
    """Connect to the HomeView with stored credentials over a forced MRP tunnel.

    pyatv only opens its remote control tunnel for models it recognises, so
    the tunnel is forced on through per-connection settings. pyatv itself is
    not patched (same approach as ha-homeview's ``async_connect_device``).
    """
    confs = await scan_airplay(loop, address=address)
    conf = next(
        (c for c in confs if c.get_service(Protocol.AirPlay) is not None), None
    )
    if conf is None:
        raise DeviceNotFound(f"no AirPlay device answered at {address}")
    storage = MemoryStorage()
    settings = await storage.get_settings(conf)
    settings.info.name = client_name
    settings.protocols.airplay.mrp_tunnel = MrpTunnel.Force
    settings.protocols.airplay.credentials = credentials
    settings.protocols.raop.credentials = credentials
    return await pyatv_connect(conf, loop, storage=storage)


def require_feature(atv, feature) -> None:
    """Raise FeatureUnavailable unless the device reports the feature available."""
    if not atv.features.in_state(FeatureState.Available, feature):
        raise FeatureUnavailable(
            f"{getattr(feature, 'name', feature)} is not available on this connection"
        )


def group_members(atv) -> list:
    """Return the current output devices (group membership) of the session."""
    require_feature(atv, FeatureName.OutputDevices)
    return list(atv.audio.output_devices)


async def add_speaker(atv, output_id: str) -> None:
    """Add one speaker (by AirPlay group id) to the HomeView's group."""
    require_feature(atv, FeatureName.SetOutputDevices)
    await atv.audio.add_output_devices(output_id)


async def remove_speaker(atv, output_id: str) -> None:
    """Remove one speaker (by AirPlay group id) from the HomeView's group."""
    require_feature(atv, FeatureName.SetOutputDevices)
    await atv.audio.remove_output_devices(output_id)


async def set_speaker_volume(atv, output_id: str, level: float) -> None:
    """Set one grouped speaker's volume (0..1). Safety helper for live tests."""
    if not 0.0 <= level <= 1.0:
        raise GroupingError("volume level must be between 0 and 1")
    device = next(
        (
            d
            for d in group_members(atv)
            if d.identifier and d.identifier.upper() == output_id.upper()
        ),
        None,
    )
    if device is None:
        raise SpeakerNotFound(f"speaker {output_id} is not in the group")
    await atv.audio.set_volume(level * 100.0, output_device=device)


async def wait_for_membership_change(atv, before_ids: set, timeout: float = 5.0) -> list:
    """Poll group membership until it differs from ``before_ids`` or times out.

    Group updates are pushed asynchronously after a MediaRemote command, so an
    unchanged list immediately after a command is not proof of failure.
    """
    deadline = asyncio.get_event_loop().time() + timeout
    while True:
        devices = group_members(atv)
        if {d.identifier.upper() for d in devices if d.identifier} != before_ids:
            return devices
        if asyncio.get_event_loop().time() >= deadline:
            return devices
        await asyncio.sleep(0.5)
