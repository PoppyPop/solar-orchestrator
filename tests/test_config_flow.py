"""Tests for Solar Orchestrator config flow data structures and validation."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Import homeassistant first so it can install probatio as voluptuous
# before any other voluptuous import creates a stale reference.
import homeassistant  # noqa: F401
import voluptuous as vol

from custom_components.solar_orchestrator.config_flow import (
    _normalize_battery,
    _normalize_consumer,
    _validate_consumer_id,
)
from custom_components.solar_orchestrator.const import (
    CONF_ACTION_ENTITY_ID,
    CONF_ACTION_VALUE_OFF,
    CONF_ACTION_VALUE_ON,
    CONF_BATTERY_ACTION_ENTITY_ID,
    CONF_BATTERY_ACTION_VALUE_OFF,
    CONF_BATTERY_ACTION_VALUE_ON,
    CONF_BATTERY_ID,
    CONF_BATTERY_POWER_SENSOR,
    CONF_CONSUMER_ID,
    CONF_CONSUMER_NAME,
    CONF_POWER_MIN_W,
    CONF_POWER_SENSOR,
    CONF_PRIORITY,
    CONF_VARIABLE_POWER,
)

MINIMAL_CONSUMER = {
    CONF_CONSUMER_ID: "my_consumer",
    CONF_CONSUMER_NAME: "My Consumer",
    CONF_PRIORITY: 50,
    CONF_POWER_SENSOR: "sensor.power",
    CONF_POWER_MIN_W: 1000,
    CONF_ACTION_ENTITY_ID: "switch.load",
    CONF_ACTION_VALUE_ON: "on",
    CONF_ACTION_VALUE_OFF: "off",
    CONF_VARIABLE_POWER: False,
}

MINIMAL_BATTERY = {
    CONF_BATTERY_ID: "bat1",
    CONF_BATTERY_POWER_SENSOR: "sensor.bat_power",
    CONF_BATTERY_ACTION_ENTITY_ID: "select.bat",
    CONF_BATTERY_ACTION_VALUE_ON: "smart",
    CONF_BATTERY_ACTION_VALUE_OFF: "smart_charging",
}


class TestConsumerIdValidation(unittest.TestCase):
    def test_valid_id(self):
        self.assertEqual(_validate_consumer_id("my_consumer"), "my_consumer")
        self.assertEqual(_validate_consumer_id("ve_borne"), "ve_borne")
        self.assertEqual(_validate_consumer_id("a123"), "a123")

    def test_invalid_starts_with_digit(self):
        with self.assertRaises(vol.Invalid):
            _validate_consumer_id("1bad")

    def test_invalid_uppercase(self):
        with self.assertRaises(vol.Invalid):
            _validate_consumer_id("MyConsumer")

    def test_invalid_hyphen(self):
        with self.assertRaises(vol.Invalid):
            _validate_consumer_id("my-consumer")

    def test_empty(self):
        with self.assertRaises(vol.Invalid):
            _validate_consumer_id("")

    def test_valid_single_letter(self):
        self.assertEqual(_validate_consumer_id("a"), "a")


class TestNormalizeConsumer(unittest.TestCase):
    def test_minimal_consumer(self):
        result = _normalize_consumer(MINIMAL_CONSUMER.copy())
        self.assertEqual(result[CONF_CONSUMER_ID], "my_consumer")
        self.assertEqual(result[CONF_PRIORITY], 50)
        self.assertAlmostEqual(result[CONF_POWER_MIN_W], 1000.0)

    def test_unsupported_domain_raises(self):
        data = MINIMAL_CONSUMER.copy()
        data[CONF_ACTION_ENTITY_ID] = "light.living_room"
        with self.assertRaises(vol.Invalid):
            _normalize_consumer(data)

    def test_all_supported_domains_accepted(self):
        for domain in ["switch", "select", "input_number", "script"]:
            data = MINIMAL_CONSUMER.copy()
            data[CONF_ACTION_ENTITY_ID] = f"{domain}.test"
            result = _normalize_consumer(data)
            self.assertEqual(result[CONF_ACTION_ENTITY_ID], f"{domain}.test")

    def test_empty_optional_fields_stripped(self):
        data = MINIMAL_CONSUMER.copy()
        data["group"] = ""
        data["is_activable_entity"] = ""
        result = _normalize_consumer(data)
        self.assertNotIn("group", result)
        self.assertNotIn("is_activable_entity", result)

    def test_optional_validation_seconds_cast(self):
        data = MINIMAL_CONSUMER.copy()
        data["validation_seconds"] = "120"
        result = _normalize_consumer(data)
        self.assertEqual(result["validation_seconds"], 120.0)

    def test_priority_cast_to_int(self):
        data = MINIMAL_CONSUMER.copy()
        data[CONF_PRIORITY] = "75"
        result = _normalize_consumer(data)
        self.assertEqual(result[CONF_PRIORITY], 75)


class TestNormalizeBattery(unittest.TestCase):
    def test_minimal_battery(self):
        result = _normalize_battery(MINIMAL_BATTERY.copy())
        self.assertEqual(result[CONF_BATTERY_ID], "bat1")

    def test_empty_excluded_state_stripped(self):
        data = MINIMAL_BATTERY.copy()
        data["battery_excluded_state"] = ""
        result = _normalize_battery(data)
        self.assertNotIn("battery_excluded_state", result)

    def test_excluded_state_preserved(self):
        data = MINIMAL_BATTERY.copy()
        data["battery_excluded_state"] = "manual"
        result = _normalize_battery(data)
        self.assertEqual(result["battery_excluded_state"], "manual")


class TestRepositoryStructure(unittest.TestCase):
    """Verify that all required integration files are present."""

    def _path(self, *parts) -> Path:
        return Path(__file__).resolve().parents[1] / "custom_components" / "solar_orchestrator" / Path(*parts)

    def test_required_modules_exist(self):
        required = [
            "__init__.py",
            "const.py",
            "config_flow.py",
            "coordinator.py",
            "decision_engine.py",
            "diagnostics.py",
            "entity.py",
            "helpers.py",
            "models.py",
            "binary_sensor.py",
            "sensor.py",
            "manifest.json",
            "strings.json",
        ]
        for name in required:
            with self.subTest(file=name):
                self.assertTrue(self._path(name).exists(), f"Missing: {name}")

    def test_translations_exist(self):
        for lang in ["en", "fr"]:
            with self.subTest(lang=lang):
                self.assertTrue(
                    self._path("translations", f"{lang}.json").exists(),
                    f"Missing translation: {lang}.json",
                )

    def test_missing_helper_translation_placeholders_match(self):
        import json
        import re

        for filename in ["strings.json", "translations/en.json", "translations/fr.json"]:
            with self.subTest(filename=filename):
                data = json.loads(self._path(filename).read_text())
                description = data["issues"]["missing_helper"]["description"]
                placeholders = set(re.findall(r"\{([^}]+)\}", description))
                self.assertEqual(placeholders, {"entity_id", "name", "domain"})

    def test_manifest_has_platinum_quality(self):
        import json
        manifest = json.loads(self._path("manifest.json").read_text())
        self.assertEqual(manifest["quality_scale"], "platinum")
        self.assertTrue(manifest["config_flow"])
        self.assertEqual(manifest["domain"], "solar_orchestrator")


if __name__ == "__main__":
    unittest.main()
