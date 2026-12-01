from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.solar_orchestrator.config_flow import (
    SolarOrchestratorConfigFlow,
    SolarOrchestratorOptionsFlow,
    _battery_schema,
    _consumer_schema,
    _global_options_schema,
    _manager_sources_schema,
)
from custom_components.solar_orchestrator.const import (
    CONF_BATTERIES,
    CONF_BATTERY_ACTION_ENTITY_ID,
    CONF_BATTERY_ACTION_VALUE_OFF,
    CONF_BATTERY_ACTION_VALUE_ON,
    CONF_BATTERY_DEFAULT_ON,
    CONF_BATTERY_ID,
    CONF_BATTERY_POWER_SENSOR,
    CONF_CONSUMER_ID,
    CONF_CONSUMER_NAME,
    CONF_CONSUMERS,
    CONF_CYCLE_SECONDS,
    CONF_NET_CONSUMPTION_SENSOR,
    CONF_OFF_HYSTERESIS_W,
    CONF_POWER_MIN_W,
    CONF_POWER_SENSOR,
    CONF_PRIORITY,
    CONF_PRODUCTION_SENSOR,
    CONF_VALIDATION_SECONDS,
)


class TestConfigFlowBranches(unittest.IsolatedAsyncioTestCase):
    async def test_config_flow_user_and_global_steps(self):
        flow = SolarOrchestratorConfigFlow()
        flow._async_current_entries = lambda: [object()]
        flow.async_abort = lambda **kwargs: {"type": "abort", **kwargs}
        out = await flow.async_step_user()
        self.assertEqual(out["reason"], "single_instance_allowed")

        flow = SolarOrchestratorConfigFlow()
        flow._async_current_entries = lambda: []
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = MagicMock()
        flow.async_show_form = lambda **kwargs: {"type": "form", **kwargs}
        out = await flow.async_step_user({CONF_PRODUCTION_SENSOR: "", CONF_NET_CONSUMPTION_SENSOR: ""})
        self.assertEqual(out["errors"][CONF_PRODUCTION_SENSOR], "required")

        flow = SolarOrchestratorConfigFlow()
        flow._async_current_entries = lambda: []
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = MagicMock()
        flow.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}
        flow.async_step_global_options = AsyncMock(return_value={"type": "global"})
        out = await flow.async_step_user(
            {
                "name": "Manager",
                CONF_PRODUCTION_SENSOR: "sensor.prod",
                CONF_NET_CONSUMPTION_SENSOR: "sensor.net",
            }
        )
        self.assertEqual(out["type"], "global")

        flow2 = SolarOrchestratorConfigFlow()
        flow2._manager_data = {"name": "Manager", CONF_PRODUCTION_SENSOR: "sensor.prod", CONF_NET_CONSUMPTION_SENSOR: "sensor.net"}
        flow2.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}
        out2 = await flow2.async_step_global_options(
            {
                CONF_CYCLE_SECONDS: 30.0,
                CONF_VALIDATION_SECONDS: 300,
                CONF_OFF_HYSTERESIS_W: 400,
                "battery_discharge_guard_w": 200,
                "budget_reservation_mode": "max",
                "allow_multiple_consumers": False,
                "production_disable_threshold_w": 50,
            }
        )
        self.assertEqual(out2["type"], "create_entry")
        self.assertEqual(out2["options"][CONF_CYCLE_SECONDS], 30)

    async def test_options_flow_consumer_and_battery_paths(self):
        entry = SimpleNamespace(
            data={"name": "Manager"},
            options={
                CONF_PRODUCTION_SENSOR: "sensor.prod",
                CONF_NET_CONSUMPTION_SENSOR: "sensor.net",
                CONF_CONSUMERS: [],
                CONF_BATTERIES: [],
            },
        )
        with unittest.mock.patch("homeassistant.config_entries.report_usage"):
            flow = SolarOrchestratorOptionsFlow(entry)
        flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}
        flow.async_show_form = lambda **kwargs: {"type": "form", **kwargs}
        flow.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}
        flow.async_abort = lambda **kwargs: {"type": "abort", **kwargs}

        menu = await flow.async_step_init()
        self.assertEqual(menu["type"], "menu")

        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            add_consumer = await flow.async_step_add_consumer(
                {
                    CONF_CONSUMER_ID: "c1",
                    CONF_CONSUMER_NAME: "C1",
                    CONF_PRIORITY: 50,
                    CONF_POWER_SENSOR: "sensor.c1_power",
                    CONF_POWER_MIN_W: 1000,
                    "action_entity_id": "switch.c1",
                    "action_value_on": "on",
                    "action_value_off": "off",
                    "variable_power": False,
                }
            )
        self.assertEqual(add_consumer["type"], "create_entry")

        entry2 = SimpleNamespace(
            data={"name": "Manager"},
            options={
                CONF_PRODUCTION_SENSOR: "sensor.prod",
                CONF_NET_CONSUMPTION_SENSOR: "sensor.net",
                CONF_CONSUMERS: [{CONF_CONSUMER_ID: "c1", "action_entity_id": "switch.c1"}],
                CONF_BATTERIES: [{CONF_BATTERY_ID: "b1"}],
            },
        )
        with unittest.mock.patch("homeassistant.config_entries.report_usage"):
            flow2 = SolarOrchestratorOptionsFlow(entry2)
        flow2.async_show_form = lambda **kwargs: {"type": "form", **kwargs}
        flow2.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}
        flow2.async_abort = lambda **kwargs: {"type": "abort", **kwargs}

        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry2,
        ):
            pick = await flow2.async_step_edit_consumer_pick()
        self.assertEqual(pick["type"], "form")
        flow2._edit_consumer_id = "missing"
        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry2,
        ):
            self.assertEqual((await flow2.async_step_edit_consumer())["reason"], "consumer_not_found")

        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry2,
        ):
            rem_pick = await flow2.async_step_remove_consumer_pick({"consumer_id": "c1"})
        self.assertEqual(rem_pick["type"], "form")

        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            add_battery = await flow.async_step_add_battery(
                {
                    CONF_BATTERY_ID: "b1",
                    CONF_BATTERY_POWER_SENSOR: "sensor.b1_power",
                    CONF_BATTERY_ACTION_ENTITY_ID: "select.b1",
                    CONF_BATTERY_ACTION_VALUE_ON: "smart",
                    CONF_BATTERY_ACTION_VALUE_OFF: "off",
                    CONF_BATTERY_DEFAULT_ON: True,
                }
            )
        self.assertEqual(add_battery["type"], "create_entry")

    async def test_options_flow_additional_branches(self):
        entry = SimpleNamespace(
            data={"name": "Manager"},
            options={
                CONF_PRODUCTION_SENSOR: "sensor.prod",
                CONF_NET_CONSUMPTION_SENSOR: "sensor.net",
                CONF_CONSUMERS: [
                    {
                        CONF_CONSUMER_ID: "c1",
                        CONF_CONSUMER_NAME: "C1",
                        CONF_PRIORITY: 10,
                        CONF_POWER_SENSOR: "sensor.c1_power",
                        CONF_POWER_MIN_W: 500,
                        "action_entity_id": "switch.c1",
                        "action_value_on": "on",
                        "action_value_off": "off",
                        "variable_power": False,
                    }
                ],
                CONF_BATTERIES: [
                    {
                        CONF_BATTERY_ID: "b1",
                        CONF_BATTERY_POWER_SENSOR: "sensor.b1_power",
                        CONF_BATTERY_ACTION_ENTITY_ID: "select.b1",
                        CONF_BATTERY_ACTION_VALUE_ON: "smart",
                        CONF_BATTERY_ACTION_VALUE_OFF: "off",
                        CONF_BATTERY_DEFAULT_ON: True,
                    }
                ],
            },
        )
        with unittest.mock.patch("homeassistant.config_entries.report_usage"):
            flow = SolarOrchestratorOptionsFlow(entry)
        flow.async_show_form = lambda **kwargs: {"type": "form", **kwargs}
        flow.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}
        flow.async_abort = lambda **kwargs: {"type": "abort", **kwargs}
        flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}

        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            manager_form = await flow.async_step_manager_settings(
                {
                    CONF_PRODUCTION_SENSOR: "sensor.prod",
                    CONF_NET_CONSUMPTION_SENSOR: "sensor.net",
                    CONF_CYCLE_SECONDS: 31,
                    CONF_VALIDATION_SECONDS: 200,
                    CONF_OFF_HYSTERESIS_W: 100,
                    "battery_discharge_guard_w": 150,
                    "budget_reservation_mode": "max",
                    "allow_multiple_consumers": False,
                    "production_disable_threshold_w": 40,
                }
            )
        self.assertEqual(manager_form["type"], "create_entry")

        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            dup = await flow.async_step_add_consumer(
                {
                    CONF_CONSUMER_ID: "c1",
                    CONF_CONSUMER_NAME: "Duplicate",
                    CONF_PRIORITY: 50,
                    CONF_POWER_SENSOR: "sensor.p",
                    CONF_POWER_MIN_W: 100,
                    "action_entity_id": "switch.x",
                    "action_value_on": "on",
                    "action_value_off": "off",
                    "variable_power": False,
                }
            )
        self.assertEqual(dup["type"], "form")
        self.assertIn(CONF_CONSUMER_ID, dup["errors"])

        flow._edit_consumer_id = "c1"
        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            edited = await flow.async_step_edit_consumer(
                {
                    CONF_CONSUMER_NAME: "C1 edit",
                    CONF_PRIORITY: 11,
                    CONF_POWER_SENSOR: "sensor.c1_power",
                    CONF_POWER_MIN_W: 600,
                    "action_entity_id": "switch.c1",
                    "action_value_on": "on",
                    "action_value_off": "off",
                    "variable_power": False,
                }
            )
        self.assertEqual(edited["type"], "create_entry")

        flow._edit_consumer_id = "c1"
        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            removed = await flow.async_step_remove_consumer_confirm({"confirm": True})
        self.assertEqual(removed["type"], "create_entry")

        flow._edit_battery_id = "b1"
        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            edited_battery = await flow.async_step_edit_battery(
                {
                    CONF_BATTERY_POWER_SENSOR: "sensor.b1_power",
                    CONF_BATTERY_ACTION_ENTITY_ID: "select.b1",
                    CONF_BATTERY_ACTION_VALUE_ON: "smart",
                    CONF_BATTERY_ACTION_VALUE_OFF: "off",
                    CONF_BATTERY_DEFAULT_ON: False,
                }
            )
        self.assertEqual(edited_battery["type"], "create_entry")

        flow._edit_battery_id = "b1"
        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            removed_battery = await flow.async_step_remove_battery_confirm({"confirm": True})
        self.assertEqual(removed_battery["type"], "create_entry")

        empty_entry = SimpleNamespace(data={"name": "Manager"}, options={CONF_CONSUMERS: [], CONF_BATTERIES: []})
        with unittest.mock.patch("homeassistant.config_entries.report_usage"):
            empty_flow = SolarOrchestratorOptionsFlow(empty_entry)
        empty_flow.async_abort = lambda **kwargs: {"type": "abort", **kwargs}
        with unittest.mock.patch.object(
            SolarOrchestratorOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=empty_entry,
        ):
            self.assertEqual((await empty_flow.async_step_edit_consumer_pick())["reason"], "no_consumers")
            self.assertEqual((await empty_flow.async_step_remove_consumer_pick())["reason"], "no_consumers")
            self.assertEqual((await empty_flow.async_step_edit_battery_pick())["reason"], "no_batteries")
            self.assertEqual((await empty_flow.async_step_remove_battery_pick())["reason"], "no_batteries")

    def test_schema_builders(self):
        self.assertTrue(_manager_sources_schema({}).schema)
        self.assertTrue(_global_options_schema({}).schema)
        self.assertTrue(_consumer_schema({}, is_new=True).schema)
        self.assertTrue(_consumer_schema({}, is_new=False).schema)
        self.assertTrue(_battery_schema({}, is_new=True).schema)
        self.assertTrue(_battery_schema({}, is_new=False).schema)


if __name__ == "__main__":
    unittest.main()
