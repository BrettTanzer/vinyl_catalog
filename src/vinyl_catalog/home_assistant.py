"""Read-only Home Assistant discovery used by the Playback Devices view."""

import json
import os
from typing import List
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class HomeAssistantDiscoveryError(Exception):
    """Home Assistant discovery could not be completed."""


def discover_media_players() -> List[dict]:
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    if not token:
        raise HomeAssistantDiscoveryError(
            "Home Assistant device discovery is not available outside the add-on."
        )
    request = Request(
        "http://supervisor/core/api/states",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.load(response)
    except HTTPError as error:
        raise HomeAssistantDiscoveryError(
            f"Home Assistant device discovery returned HTTP {error.code}."
        ) from error
    except (URLError, TimeoutError, json.JSONDecodeError) as error:
        raise HomeAssistantDiscoveryError(
            "Home Assistant device discovery failed."
        ) from error
    if not isinstance(payload, list):
        raise HomeAssistantDiscoveryError(
            "Home Assistant device discovery returned malformed data."
        )

    candidates = []
    for entity in payload:
        if not isinstance(entity, dict):
            continue
        entity_id = entity.get("entity_id")
        if not isinstance(entity_id, str) or not entity_id.startswith("media_player."):
            continue
        if entity_id.startswith("media_player.owntone_"):
            continue
        attributes = entity.get("attributes")
        if not isinstance(attributes, dict):
            attributes = {}
        if entity.get("state") in ("unknown", "unavailable"):
            continue
        if attributes.get("mass_player_type") == "group":
            continue
        name = attributes.get("friendly_name") or entity_id.removeprefix("media_player.")
        if entity_id == "media_player.maxs_macbook_pro":
            name = "Max's MacBook Pro"
        music_assistant_player = attributes.get("mass_player_type") == "player"
        candidates.append(
            {
                "name": str(name),
                "home_assistant_entity_id": entity_id,
                "music_assistant_player_id": (
                    entity_id if music_assistant_player else None
                ),
                "discovery_source": "home_assistant",
                "discovered": True,
                "home_assistant_paired": True,
                "music_assistant_paired": music_assistant_player,
                "enabled": True,
                "notes": (
                    "Ready in Home Assistant and Music Assistant."
                    if music_assistant_player
                    else "Discovered in Home Assistant; pair in Music Assistant to make it usable."
                ),
            }
        )

    by_name = {}
    for player in candidates:
        key = " ".join(player["name"].casefold().split())
        by_name.setdefault(key, []).append(player)

    players = []
    for matches in by_name.values():
        music_assistant = [
            player for player in matches if player["music_assistant_paired"]
        ]
        players.extend(music_assistant or matches)
    return players
