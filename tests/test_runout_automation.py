import unittest
from pathlib import Path

from ruamel.yaml import YAML


PACKAGE = Path(__file__).resolve().parents[1] / "home_assistant" / "turntable_runout.yaml"


def state_conditions(items):
    return {
        item["entity_id"]: item["state"]
        for item in items
        if item.get("condition") == "state"
    }


class RunoutAutomationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        parser = YAML(typ="safe")
        parser.version = (1, 1)
        with PACKAGE.open(encoding="utf-8") as file:
            cls.package = parser.load(file)
        cls.automations = {item["id"]: item for item in cls.package["automation"]}

    def test_pause_is_opt_in_and_aborts_for_intervening_user_or_source_changes(self):
        self.assertFalse(self.package["input_boolean"]["turntable_auto_runout"]["initial"])
        self.assertFalse(self.package["input_boolean"]["turntable_auto_runout_waiting"]["initial"])
        automation = self.automations["turntable_experimental_runout_pause"]
        trigger = automation["trigger"][0]
        self.assertEqual((trigger["attribute"], trigger["to"]), ("runout_status", "candidate"))
        wait = next(item for item in automation["action"] if "wait_for_trigger" in item)
        self.assertEqual(wait["timeout"], "00:00:05")
        interrupted = {item["entity_id"] for item in wait["wait_for_trigger"]}
        self.assertTrue({
            "input_boolean.turntable_auto_runout",
            "input_boolean.turntable_on",
            "input_boolean.turntable_pause",
            "media_player.living_room_homeview",
            "sensor.vinyl_listener_vinyl_source_state",
        } <= interrupted)
        self.assertTrue(any("not wait.completed" in item.get("value_template", "")
                            for item in automation["action"]))
        guards = state_conditions(automation["action"])
        self.assertEqual(guards["input_boolean.turntable_pause"], "off")
        self.assertEqual(guards["media_player.living_room_homeview"], "playing")
        self.assertEqual(guards["sensor.vinyl_listener_vinyl_source_state"], "runout")
        self.assertTrue(any("source_updated_at" in item.get("value_template", "")
                            for item in automation["action"]))
        actions = automation["action"]
        pause_index = next(i for i, item in enumerate(actions)
                           if item.get("action") == "media_player.media_pause")
        self.assertLess(pause_index, next(i for i, item in enumerate(actions) if "wait_template" in item))
        waiting = actions[-1]["choose"][0]
        self.assertTrue(any("wait.completed" in item.get("value_template", "")
                            for item in waiting["conditions"]))
        self.assertTrue(any("manual_pause_revision" in item.get("value_template", "")
                            for item in waiting["conditions"]))
        self.assertEqual(waiting["sequence"][0]["target"]["entity_id"],
                         "input_boolean.turntable_auto_runout_waiting")

    def test_resume_requires_owned_pause_fresh_music_and_no_manual_pause(self):
        automation = self.automations["turntable_experimental_runout_resume"]
        self.assertTrue(any(item["entity_id"] == "input_boolean.turntable_auto_runout_waiting"
                            for item in automation["trigger"]))
        guards = state_conditions(automation["condition"])
        self.assertEqual(guards["input_boolean.turntable_auto_runout_waiting"], "on")
        self.assertEqual(guards["input_boolean.turntable_auto_runout"], "on")
        self.assertEqual(guards["input_boolean.turntable_on"], "on")
        self.assertEqual(guards["input_boolean.turntable_pause"], "off")
        self.assertEqual(guards["sensor.vinyl_listener_vinyl_source_state"], "music")
        templates = " ".join(item.get("value_template", "") for item in automation["condition"])
        self.assertIn("source_updated_at", templates)
        self.assertIn("['paused', 'idle']", templates)
        self.assertEqual(automation["action"][0]["action"], "media_player.media_play")
        failed = automation["action"][-1]["default"]
        self.assertEqual(failed[0]["target"]["entity_id"], "input_boolean.turntable_auto_runout_waiting")
        self.assertEqual(failed[1]["action"], "persistent_notification.create")

    def test_cancel_drops_resume_ownership_on_manual_pause_or_source_loss(self):
        automation = self.automations["turntable_experimental_runout_cancel"]
        triggers = {item["entity_id"]: item["to"] for item in automation["trigger"]}
        self.assertEqual(triggers["input_boolean.turntable_pause"], "on")
        self.assertEqual(triggers["input_boolean.turntable_on"], "off")
        self.assertEqual(triggers["input_boolean.turntable_auto_runout"], "off")
        self.assertIn("unavailable", triggers["sensor.vinyl_listener_vinyl_source_state"])
        self.assertIn("playing", triggers["media_player.living_room_homeview"])
        self.assertEqual(automation["action"][0]["target"]["entity_id"],
                         "input_boolean.turntable_auto_runout_waiting")


if __name__ == "__main__":
    unittest.main()
