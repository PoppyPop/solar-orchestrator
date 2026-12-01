from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.solar_orchestrator.const import (
    CONF_ACTION_ENTITY_ID,
    CONF_ACTION_VALUE_OFF,
    CONF_ACTION_VALUE_ON,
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
    CONF_MANAGER_NAME,
    CONF_NET_CONSUMPTION_SENSOR,
    CONF_POWER_MIN_W,
    CONF_POWER_SENSOR,
    CONF_PRIORITY,
    CONF_PRODUCTION_SENSOR,
    CONF_VARIABLE_POWER,
)
from custom_components.solar_orchestrator.coordinator import (
    SolarOrchestratorCoordinator,
    _deserialize_timer_state,
    _serialize_state,
    build_manager_config,
)
import custom_components.solar_orchestrator.coordinator as coordinator_module
from custom_components.solar_orchestrator.models import (
    ActionConfig,
    ConsumerConfig,
    ConsumerDecision,
    ConsumerTimerState,
    DecisionOutput,
    ManagerConfig,
    TimerCandidate,
)


def _entry() -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="entry1",
        data={CONF_MANAGER_NAME: "Manager"},
        options={
            CONF_PRODUCTION_SENSOR: "sensor.prod",
            CONF_NET_CONSUMPTION_SENSOR: "sensor.net",
            CONF_CYCLE_SECONDS: 45,
            CONF_CONSUMERS: [
                {
                    CONF_CONSUMER_ID: "c1",
                    CONF_CONSUMER_NAME: "Consumer 1",
                    CONF_PRIORITY: 90,
                    CONF_POWER_SENSOR: "sensor.c1_power",
                    CONF_POWER_MIN_W: 1200,
                    CONF_ACTION_ENTITY_ID: "switch.c1",
                    CONF_ACTION_VALUE_ON: "on",
                    CONF_ACTION_VALUE_OFF: "off",
                    CONF_VARIABLE_POWER: True,
                }
            ],
            CONF_BATTERIES: [
                {
                    CONF_BATTERY_ID: "b1",
                    CONF_BATTERY_POWER_SENSOR: "sensor.b1_power",
                    CONF_BATTERY_ACTION_ENTITY_ID: "select.b1",
                    CONF_BATTERY_ACTION_VALUE_ON: "smart",
                    CONF_BATTERY_ACTION_VALUE_OFF: "off",
                    CONF_BATTERY_DEFAULT_ON: False,
                }
            ],
        },
    )


def _decision_output(**kwargs) -> DecisionOutput:
    base = DecisionOutput(
        surplus_w=200.0,
        remaining_budget_w=50.0,
        selected_consumer_ids=[],
        consumer_decisions=[
            ConsumerDecision(
                consumer_id="c1",
                desired_on=False,
                status="off_not_enough_solar",
                priority=90,
                action_target="switch.c1",
            )
        ],
        battery_desired_on={},
        is_dry_run=False,
        is_production_guard=False,
        action_plan=[("c1", True)],
        battery_action_plan=[("b1", False)],
        next_timer_state={},
        coordinator_error=None,
    )
    for key, value in kwargs.items():
        setattr(base, key, value)
    return base


class TestCoordinatorUtilities(unittest.TestCase):
    def test_build_manager_config(self):
        cfg = build_manager_config(_entry())
        self.assertEqual(cfg.name, "Manager")
        self.assertEqual(cfg.cycle_seconds, 45)
        self.assertEqual(cfg.consumers[0].consumer_id, "c1")
        self.assertTrue(cfg.consumers[0].variable_power)
        self.assertEqual(cfg.batteries[0].battery_id, "b1")
        self.assertFalse(cfg.batteries[0].default_on)

    def test_serialize_and_deserialize_state(self):
        timer_state = {
            "c1": ConsumerTimerState(
                activation=TimerCandidate(start=1.0, wait=2.0),
                deactivation=TimerCandidate(start=3.0, wait=4.0),
                last_activated=9.0,
                manual_override_was_active=True,
            )
        }
        toggles = {"enabled": True, "dry_run": False, "debug": True, "manual_overrides": {"c1": True}}
        raw = _serialize_state(timer_state, toggles)
        back = _deserialize_timer_state(raw["timers"])
        self.assertIn("c1", back)
        self.assertTrue(back["c1"].manual_override_was_active)
        self.assertEqual(back["c1"].activation.wait, 2.0)


class TestCoordinatorMethods(unittest.IsolatedAsyncioTestCase):
    def _coord(self) -> SolarOrchestratorCoordinator:
        coord = SolarOrchestratorCoordinator.__new__(SolarOrchestratorCoordinator)
        coord.entry = _entry()
        coord.config = ManagerConfig(
            name="m",
            production_sensor="sensor.prod",
            net_consumption_sensor="sensor.net",
            cycle_seconds=30,
            validation_seconds=300,
            off_hysteresis_w=300,
            battery_discharge_guard_w=200,
            budget_reservation_mode="max",
            allow_multiple_consumers=False,
            production_disable_threshold_w=50,
            consumers=[
                ConsumerConfig(
                    consumer_id="c1",
                    name="C1",
                    priority=90,
                    power_sensor="sensor.c1_power",
                    power_min_w="input_number.min_power",
                    action=ActionConfig("switch.c1", "on", "off"),
                    is_activable_entity="binary_sensor.c1_ok",
                )
            ],
            batteries=[],
        )
        coord._timer_state = {}
        coord._toggles = {"enabled": True, "dry_run": False, "debug": False, "manual_overrides": {}}
        coord._last_arbitration = 0.0
        coord._arbitration_cycle = 30
        coord.data = _decision_output()
        coord._store = SimpleNamespace(async_load=AsyncMock(), async_save=AsyncMock())
        coord._async_save_state = AsyncMock()
        return coord

    async def test_gather_states_and_load_state(self):
        coord = self._coord()
        states_map = {
            "sensor.prod": SimpleNamespace(state="3000"),
            "sensor.net": SimpleNamespace(state="-1000"),
            "sensor.c1_power": SimpleNamespace(state="900"),
            "switch.c1": SimpleNamespace(state="off"),
            "binary_sensor.c1_ok": SimpleNamespace(state="on"),
            "input_number.min_power": SimpleNamespace(state="1500"),
        }
        coord.hass = SimpleNamespace(states=SimpleNamespace(get=lambda eid: states_map.get(eid)))
        gathered = coord._gather_states()
        self.assertEqual(gathered["sensor.net"], "-1000")
        self.assertEqual(gathered["input_number.min_power"], "1500")

        coord._store.async_load.return_value = {
            "timers": {"c1": {"activation": {"start": 1, "wait": 2}}},
            "toggles": {"enabled": False, "manual_overrides": {"c1": True}},
        }
        await coord.async_load_state()
        self.assertFalse(coord.get_toggle("enabled"))
        self.assertTrue(coord.get_manual_override("c1"))

    async def test_init_and_toggle_mutators(self):
        cfg = build_manager_config(_entry())
        fake_store = SimpleNamespace(async_load=AsyncMock(), async_save=AsyncMock())
        with (
            patch.object(coordinator_module, "build_manager_config", return_value=cfg),
            patch.object(coordinator_module, "Store", return_value=fake_store),
            patch.object(coordinator_module.DataUpdateCoordinator, "__init__", return_value=None),
        ):
            coord = SolarOrchestratorCoordinator(SimpleNamespace(), _entry())

        coord.async_refresh = AsyncMock()
        await coord.async_set_toggle("debug", True)
        self.assertTrue(coord.get_toggle("debug"))
        await coord.async_set_manual_override("c1", True)
        self.assertTrue(coord.get_manual_override("c1"))
        await coord.async_load_timer_state()
        coord._timer_state = {"c1": ConsumerTimerState()}
        await coord._async_save_state()
        self.assertTrue(fake_store.async_save.await_count >= 1)

    async def test_call_action_domains(self):
        coord = self._coord()
        calls: list[tuple[str, str, dict]] = []

        async def _call(domain: str, service: str, data: dict, blocking: bool = True):
            calls.append((domain, service, data))

        coord.hass = SimpleNamespace(services=SimpleNamespace(async_call=_call))
        await coord._async_call_action(ActionConfig("switch.c1", "on", "off"), True)
        await coord._async_call_action(ActionConfig("select.mode", "eco", "boost"), False)
        await coord._async_call_action(ActionConfig("input_number.limit", 5, 1), True)
        await coord._async_call_action(ActionConfig("input_boolean.flag", "on", "off"), False)
        await coord._async_call_action(ActionConfig("script.demo", "run", "stop"), True)
        await coord._async_call_action(ActionConfig("light.demo", "on", "off"), True)
        await coord._async_call_action(ActionConfig("input_boolean.bad", "maybe", "off"), True)
        await coord._async_call_action(ActionConfig("input_boolean.amb", "on", "1"), True)

        self.assertTrue(any(c[0] == "switch" for c in calls))
        self.assertTrue(any(c[0] == "select" for c in calls))
        self.assertTrue(any(c[0] == "input_number" for c in calls))
        self.assertTrue(any(c[0] == "input_boolean" for c in calls))
        self.assertTrue(any(c[0] == "script" for c in calls))

    async def test_apply_actions(self):
        coord = self._coord()
        coord.config = build_manager_config(_entry())
        coord._async_call_action = AsyncMock()
        await coord._async_apply_actions(_decision_output(), {})
        self.assertEqual(coord._async_call_action.await_count, 2)

        coord._async_call_action.reset_mock()
        await coord._async_apply_actions(_decision_output(is_dry_run=True), {})
        coord._async_call_action.assert_not_awaited()

    async def test_update_data_paths(self):
        coord = self._coord()
        coord._async_apply_actions = AsyncMock()
        coord.hass = SimpleNamespace(states=SimpleNamespace(get=lambda eid: None))
        coord._gather_states = MagicMock(return_value={"sensor.net": "-1000"})
        coord.get_toggle = lambda key: False if key == "dry_run" else True

        with (
            patch("custom_components.solar_orchestrator.coordinator.time.monotonic", return_value=100.0),
            patch("custom_components.solar_orchestrator.coordinator.build_manager_config", return_value=coord.config),
            patch("custom_components.solar_orchestrator.coordinator.run_decision", return_value=_decision_output()),
            patch("custom_components.solar_orchestrator.coordinator.compute_surplus", return_value=(333.0, 0.0, 0.0)),
        ):
            out = await coord._async_update_data()
        self.assertEqual(out.surplus_w, 333.0)
        coord._async_apply_actions.assert_awaited_once()

        coord._async_apply_actions.reset_mock()
        coord._last_arbitration = 100.0
        coord.data = _decision_output(surplus_w=111.0)
        coord._gather_states.return_value = {"sensor.net": "bad"}
        with (
            patch("custom_components.solar_orchestrator.coordinator.time.monotonic", return_value=101.0),
            patch("custom_components.solar_orchestrator.coordinator.build_manager_config", return_value=coord.config),
        ):
            out2 = await coord._async_update_data()
        self.assertEqual(out2.surplus_w, 111.0)
        coord._async_apply_actions.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
