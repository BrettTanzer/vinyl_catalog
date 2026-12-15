import unittest
from pathlib import Path

from ruamel.yaml import YAML


PACKAGE = Path(__file__).resolve().parents[1] / "home_assistant" / "turntable_control.yaml"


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
            "input_boolean.turntable_intent",
            "input_boolean.turntable_owned",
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
        waiting_on = next(
            item for item in actions
            if item.get("action") == "input_boolean.turn_on"
            and item.get("target", {}).get("entity_id") == "input_boolean.turntable_auto_runout_waiting"
        )
        self.assertLess(actions.index(waiting_on), pause_index)
        completed = actions[-1]["choose"][0]
        self.assertTrue(any("wait.completed" in item.get("value_template", "")
                            for item in completed["conditions"]))
        self.assertTrue(any("manual_pause_revision" in item.get("value_template", "")
                            for item in completed["conditions"]))

    def test_resume_requires_owned_pause_fresh_music_and_no_manual_pause(self):
        automation = self.automations["turntable_experimental_runout_resume"]
        self.assertTrue(any(item["entity_id"] == "input_boolean.turntable_auto_runout_waiting"
                            for item in automation["trigger"]))
        guards = state_conditions(automation["condition"])
        self.assertEqual(guards["input_boolean.turntable_auto_runout_waiting"], "on")
        self.assertEqual(guards["input_boolean.turntable_auto_runout"], "on")
        self.assertEqual(guards["input_boolean.turntable_intent"], "on")
        self.assertEqual(guards["input_boolean.turntable_owned"], "on")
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
        self.assertEqual(triggers["input_boolean.turntable_intent"], "off")
        self.assertEqual(triggers["input_boolean.turntable_owned"], "off")
        self.assertEqual(triggers["input_boolean.turntable_auto_runout"], "off")
        self.assertIn("unavailable", triggers["sensor.vinyl_listener_vinyl_source_state"])
        self.assertIn("unavailable", triggers["media_player.living_room_homeview"])
        self.assertEqual(automation["action"][0]["target"]["entity_id"],
                         "input_boolean.turntable_auto_runout_waiting")

    def test_momentary_start_arms_intent_and_adopts_existing_turntable_queue(self):
        self.assertIn("turntable_intent", self.package["input_boolean"])
        self.assertIn("turntable_owned", self.package["input_boolean"])
        self.assertIn("turntable_start", self.package["input_button"])
        script = self.package["script"]["turntable_play_homeview"]
        script_text = str(script)
        self.assertIn("input_boolean.turntable_intent", script_text)
        self.assertIn("media_album_name", script_text)
        self.assertIn("Turntable", script_text)
        start = self.automations["turntable_start_button"]
        self.assertEqual(start["trigger"][0]["entity_id"], "input_button.turntable_start")
        self.assertEqual(start["action"][0]["action"], "script.turntable_play_homeview")

    def test_native_pause_and_other_source_are_preserved_as_user_intent(self):
        pause = self.automations["turntable_native_manual_pause"]
        self.assertEqual(pause["trigger"][0]["from"], "playing")
        self.assertIn("paused", pause["trigger"][0]["to"])
        self.assertEqual(
            pause["action"][0]["target"]["entity_id"],
            "input_boolean.turntable_pause",
        )
        handoff = self.automations["turntable_other_source_handoff"]
        self.assertIn("media_album_name", str(handoff["condition"]))
        self.assertIn("turntable", str(handoff["condition"]).lower())
        self.assertEqual(handoff["action"][0]["action"], "input_boolean.turn_off")
        self.assertTrue({"input_boolean.turntable_intent", "input_boolean.turntable_owned"} <=
                        set(handoff["action"][0]["target"]["entity_id"]))

    def test_legacy_switch_automation_is_disabled_at_startup(self):
        automation = self.automations["turntable_legacy_switch_disabled"]
        self.assertEqual(automation["trigger"][0]["event"], "start")
        self.assertEqual(
            automation["action"][0]["target"]["entity_id"],
            "automation.homeview_turntable_control",
        )


if __name__ == "__main__":
    unittest.main()
