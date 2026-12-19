"""Read-only Home Assistant discovery used by the Playback Devices view."""

import json
import os
from typing import List
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

class HomeAssistantDiscoveryError(Exception):
    """Home Assistant discovery could not be completed."""


def _websocket_lists(token: str) -> tuple[list[dict], list[dict], list[dict]]:
    from websocket import create_connection

    socket = create_connection(
        "ws://supervisor/core/api/websocket",
        timeout=10,
        header=[f"Authorization: Bearer {token}"],
    )
    try:
        auth = json.loads(socket.recv())
        if auth.get("type") != "auth_required":
            raise HomeAssistantDiscoveryError(
                "Home Assistant registry discovery did not request authentication."
            )
        socket.send(json.dumps({"type": "auth", "access_token": token}))
        result = json.loads(socket.recv())
        if result.get("type") != "auth_ok":
            raise HomeAssistantDiscoveryError(
                "Home Assistant registry discovery authentication failed."
            )
        results = {}
        for command_id, command in (
            (1, "config/entity_registry/list"),
            (2, "config/device_registry/list"),
            (3, "config/area_registry/list"),
        ):
            socket.send(json.dumps({"id": command_id, "type": command}))
            response = json.loads(socket.recv())
            if not response.get("success") or not isinstance(response.get("result"), list):
                raise HomeAssistantDiscoveryError(
                    f"Home Assistant registry command {command} failed."
                )
            results[command_id] = response["result"]
        return results[1], results[2], results[3]
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise HomeAssistantDiscoveryError(
            "Home Assistant registry discovery failed."
        ) from error
    finally:
        socket.close()


def _websocket_call_service(
    token: str, domain: str, service: str, target: dict, service_data: dict | None = None
) -> None:
    from websocket import create_connection

    socket = create_connection(
        "ws://supervisor/core/api/websocket",
        timeout=10,
        header=[f"Authorization: Bearer {token}"],
    )
    try:
        if json.loads(socket.recv()).get("type") != "auth_required":
            raise HomeAssistantDiscoveryError("Home Assistant service call was not challenged.")
        socket.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(socket.recv()).get("type") != "auth_ok":
            raise HomeAssistantDiscoveryError("Home Assistant service authentication failed.")
        message = {
            "id": 1,
            "type": "call_service",
            "domain": domain,
            "service": service,
            "target": target,
        }
        if service_data is not None:
            message["service_data"] = service_data
        socket.send(json.dumps(message))
        response = json.loads(socket.recv())
        if not response.get("success"):
            error = response.get("error", {})
            raise HomeAssistantDiscoveryError(
                str(error.get("message") or "Home Assistant service call failed.")
            )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        if isinstance(error, HomeAssistantDiscoveryError):
            raise
        raise HomeAssistantDiscoveryError("Home Assistant service call failed.") from error
    finally:
        socket.close()


def set_homeview_group(entity_id: str, joined: bool) -> None:
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    if not token:
        raise HomeAssistantDiscoveryError(
            "Home Assistant grouping is not available outside the add-on."
        )
    bedroom_pair_ids = [
        "media_player.living_room_living_room_2_2",
        "media_player.living_room_living_room_dual",
    ]
    entity_ids = bedroom_pair_ids if entity_id in bedroom_pair_ids else [entity_id]
    if joined:
        _websocket_call_service(
            token,
            "media_player",
            "join",
            {"entity_id": "media_player.living_room_homeview"},
            {"group_members": entity_ids},
        )
    else:
        for member_id in entity_ids:
            _websocket_call_service(
                token,
                "media_player",
                "unjoin",
                {"entity_id": member_id},
            )
        _websocket_call_service(
            token, "script", "turntable_restore_group_queues", {}, {"members": entity_ids}
        )

def _device_kind(name: str, manufacturer: str, model: str) -> str:
    text = " ".join((name, manufacturer, model)).casefold()
    if "homeview" in text:
        return "homeview"
    if "homepod" in text:
        return "homepod"
    if "apple tv" in text:
        return "apple_tv"
    if "macbook" in text or "mac (" in text or "imac" in text:
        return "computer"
    if "soundbar" in text or "sound bar" in text:
        return "soundbar"
    if any(value in text for value in ("webos", "television", "tv ", " tv", "oled", "ut8")):
        return "television"
    return "speaker"


def _room_from_name(name: str, entity_id: str) -> str | None:
    text = " ".join(
        f"{name} {entity_id.removeprefix('media_player.')} ".replace("_", " ").split()
    ).casefold()
    for room in ("guest room", "bedroom", "living room", "home office", "office"):
        if room in text:
            return "Home Office" if room == "home office" else room.title()
    if "homeview" in text:
        return "Living Room"
    if "macbook" in text or "imac" in text:
        return "Office"
    return None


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

    registry_result = _websocket_lists(token)
    registry_entities, registry_devices = registry_result[:2]
    registry_areas = registry_result[2] if len(registry_result) > 2 else []
    entity_records = {
        entity.get("entity_id"): entity
        for entity in registry_entities
        if isinstance(entity, dict)
    }
    devices = {
        device.get("id"): device
        for device in registry_devices
        if isinstance(device, dict)
    }
    areas = {
        area.get("area_id"): area.get("name")
        for area in registry_areas
        if isinstance(area, dict)
    }

    homeview = next(
        (
            entity
            for entity in payload
            if isinstance(entity, dict)
            and entity.get("entity_id") == "media_player.living_room_homeview"
        ),
        {},
    )
    homeview_members = homeview.get("attributes", {}).get("group_members") or []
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
        registry_entity = entity_records.get(entity_id, {})
        device = devices.get(registry_entity.get("device_id"), {})
        area_id = registry_entity.get("area_id") or device.get("area_id")
        room_name = _room_from_name(str(name), entity_id) or areas.get(area_id)
        manufacturer = str(device.get("manufacturer") or "")
        model = str(device.get("model") or "")
        music_assistant_player = attributes.get("mass_player_type") == "player"
        candidates.append(
            {
                "name": str(name),
                "room_name": str(room_name) if room_name else None,
                "home_assistant_entity_id": entity_id,
                "music_assistant_player_id": (
                    entity_id if music_assistant_player else None
                ),
                "discovery_source": "home_assistant",
                "discovered": True,
                "home_assistant_paired": True,
                "music_assistant_paired": music_assistant_player,
                "enabled": True,
                "in_homeview_group": entity_id in homeview_members,
                "device_type": _device_kind(str(name), manufacturer, model),
                "manufacturer": manufacturer or None,
                "model": model or None,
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

    bedroom_pair_ids = {
        "media_player.living_room_living_room_2_2",
        "media_player.living_room_living_room_dual",
    }
    bedroom_pair = [
        player
        for player in players
        if player["home_assistant_entity_id"] in bedroom_pair_ids
    ]
    if bedroom_pair:
        paired = bedroom_pair[0].copy()
        paired["name"] = "Bedroom HomePods"
        paired["home_assistant_entity_id"] = next(
            player["home_assistant_entity_id"]
            for player in bedroom_pair
            if player["home_assistant_entity_id"]
            == "media_player.living_room_living_room_2_2"
        )
        paired["music_assistant_player_id"] = (
            paired["home_assistant_entity_id"]
        )
        paired["member_entity_ids"] = [
            player["home_assistant_entity_id"] for player in bedroom_pair
        ]
        paired["in_homeview_group"] = all(
            player["in_homeview_group"] for player in bedroom_pair
        )
        players = [
            player
            for player in players
            if player["home_assistant_entity_id"] not in bedroom_pair_ids
        ]
        players.append(paired)
    return players
