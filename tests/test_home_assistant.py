import unittest
from unittest.mock import patch

from vinyl_catalog.home_assistant import discover_media_players


class HomeAssistantDiscoveryTests(unittest.TestCase):
    def test_virtual_groups_are_ignored_and_ma_player_replaces_native_duplicate(self):
        states = [
            {
                "entity_id": "media_player.living_room_dual",
                "state": "idle",
                "attributes": {
                    "friendly_name": "Living Room Dual",
                    "mass_player_type": "group",
                },
            },
            {
                "entity_id": "media_player.bedroom_bedroom_2",
                "state": "idle",
                "attributes": {"friendly_name": "Bedroom"},
            },
            {
                "entity_id": "media_player.bedroom_bedroom",
                "state": "playing",
                "attributes": {
                    "friendly_name": "Bedroom",
                    "mass_player_type": "player",
                },
            },
            {
                "entity_id": "media_player.jennys_macbook_air",
                "state": "unavailable",
                "attributes": {"friendly_name": "Jenny's MacBook Air"},
            },
        ]



        registry_entities = [
            {
                "entity_id": "media_player.bedroom_bedroom",
                "device_id": "bedroom",
                "area_id": "bedroom_area",
            },
        ]
        registry_devices = [
            {
                "id": "bedroom",
                "manufacturer": "Apple",
                "model": "Apple TV 4K Gen2",
            },
        ]
        registry_areas = [{"area_id": "bedroom_area", "name": "Bedroom"}]
        with patch(
            "vinyl_catalog.home_assistant._websocket_lists",
            return_value=(registry_entities, registry_devices, registry_areas),
        ), patch("vinyl_catalog.home_assistant.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value = type(
                "Response",
                (),
                {"read": lambda self: __import__("json").dumps(states).encode()},
            )()
            with patch.dict("os.environ", {"SUPERVISOR_TOKEN": "token"}):
                players = discover_media_players()

        self.assertEqual(
            [player["home_assistant_entity_id"] for player in players],
            ["media_player.bedroom_bedroom"],
        )
        self.assertEqual(players[0]["device_type"], "apple_tv")
        self.assertEqual(players[0]["manufacturer"], "Apple")
        self.assertEqual(players[0]["room_name"], "Bedroom")

    def test_room_fallback_uses_entity_and_friendly_name(self):
        states = [
            {
                "entity_id": "media_player.living_room_webos_tv_oled65g1pua",
                "state": "idle",
                "attributes": {
                    "friendly_name": "[LG] webOS TV OLED65G1PUA",
                    "mass_player_type": "player",
                },
            },
            {
                "entity_id": "media_player.maxs_macbook_pro",
                "state": "idle",
                "attributes": {
                    "friendly_name": "Max's MacBook Pro",
                    "mass_player_type": "player",
                },
            },
        ]
        with patch(
            "vinyl_catalog.home_assistant._websocket_lists",
            return_value=([], [], []),
        ), patch("vinyl_catalog.home_assistant.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value = type(
                "Response",
                (),
                {"read": lambda self: __import__("json").dumps(states).encode()},
            )()
            with patch.dict("os.environ", {"SUPERVISOR_TOKEN": "token"}):
                players = discover_media_players()

        self.assertEqual(
            {player["room_name"] for player in players},
            {"Living Room", "Office"},
        )

    def test_bedroom_homepods_are_one_stereo_player(self):
        states = [
            {
                "entity_id": entity_id,
                "state": "idle",
                "attributes": {
                    "friendly_name": name,
                    "mass_player_type": "player",
                },
            }
            for entity_id, name in (
                ("media_player.living_room_living_room_2_2", "Bedroom 1"),
                ("media_player.living_room_living_room_dual", "Bedroom 1 (2)"),
            )
        ]
        with patch(
            "vinyl_catalog.home_assistant._websocket_lists",
            return_value=([], []),
        ), patch("vinyl_catalog.home_assistant.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value = type(
                "Response",
                (),
                {"read": lambda self: __import__("json").dumps(states).encode()},
            )()
            with patch.dict("os.environ", {"SUPERVISOR_TOKEN": "token"}):
                players = discover_media_players()
        self.assertEqual(len(players), 1)
        self.assertEqual(players[0]["name"], "Bedroom HomePods")
        self.assertEqual(players[0]["room_name"], "Bedroom")
        self.assertEqual(
            set(players[0]["member_entity_ids"]),
            {
                "media_player.living_room_living_room_2_2",
                "media_player.living_room_living_room_dual",
            },
        )


if __name__ == "__main__":
    unittest.main()
