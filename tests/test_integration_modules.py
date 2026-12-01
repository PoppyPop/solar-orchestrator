from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from homeassistant.helpers.entity import EntityCategory

integration = importlib.import_module("custom_components.solar_orchestrator")
from custom_components.solar_orchestrator.binary_sensor import (
    ManagerHealthBinarySensor,
)
from custom_components.solar_orchestrator.binary_sensor import (
    async_setup_entry as binary_setup_entry,
)
from custom_components.solar_orchestrator.const import (
    CONF_CONSUMER_ID,
    CONF_CONSUMER_NAME,
    CONF_CONSUMERS,
    DATA_COORDINATOR,
    DOMAIN,
)
from custom_components.solar_orchestrator.diagnostics import (
    _safe_state,
    _timer_state_diag,
    async_get_config_entry_diagnostics,
)
from custom_components.solar_orchestrator.entity import SolarOrchestratorEntity
from custom_components.solar_orchestrator.helpers import (
    _entity_domain,
    async_associate_entity_with_device,
    async_ensure_helper,
    async_verify_helper,
)
from custom_components.solar_orchestrator.models import (
    ActionConfig,
    ConsumerDecision,
    ConsumerTimerState,
    DecisionOutput,
    TimerCandidate,
)
from custom_components.solar_orchestrator.sensor import (
    ConsumerStatusSensor,
    ManagerLastDecisionSensor,
    ManagerRemainingBudgetSensor,
    ManagerSelectedConsumersSensor,
    ManagerSurplusSensor,
)
from custom_components.solar_orchestrator.sensor import (
    async_setup_entry as sensor_setup_entry,
)
from custom_components.solar_orchestrator.switch import (
    ConsumerManualOverrideSwitch,
    ManagerDebugSwitch,
    ManagerDryRunSwitch,
    ManagerEnabledSwitch,
)
from custom_components.solar_orchestrator.switch import (
    async_setup_entry as switch_setup_entry,
)


def _decision_output(**kwargs) -> DecisionOutput:
    base = DecisionOutput(
        surplus_w=1200.0,
        remaining_budget_w=200.0,
        selected_consumer_ids=["c1"],
        consumer_decisions=[
            ConsumerDecision(
                consumer_id="c1",
                desired_on=True,
                status="on_maintained",
                reason_detail="ok",
                remaining_seconds=3.4,
                priority=90,
                action_target="switch.c1",
            )
        ],
        battery_desired_on={},
        is_dry_run=False,
        is_production_guard=False,
        action_plan=[],
        battery_action_plan=[],
        next_timer_state={},
        coordinator_error=None,
    )
    for key, value in kwargs.items():
        setattr(base, key, value)
    return base


def _coordinator(data: DecisionOutput | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        data=data,
        config=SimpleNamespace(
            name="m",
            production_sensor="sensor.prod",
            net_consumption_sensor="sensor.net",
            cycle_seconds=30,
            validation_seconds=300,
            off_hysteresis_w=300,
            budget_reservation_mode="max",
            allow_multiple_consumers=False,
            production_disable_threshold_w=50,
            enabled_entity=None,
            dry_run_entity=None,
            debug_entity=None,
            consumers=[
                SimpleNamespace(
                    consumer_id="c1",
                    name="C1",
                    priority=90,
                    group=None,
                    variable_power=False,
                    power_sensor="sensor.c1_power",
                    action=ActionConfig("switch.c1", "on", "off"),
                    manual_override_entity=None,
                )
            ],
        ),
        _timer_state={},
        _toggles={"manual_overrides": {}},
        last_update_success=True,
        get_toggle=lambda key: key == "enabled",
        async_set_toggle=AsyncMock(),
        get_manual_override=lambda cid: cid == "c1",
        async_set_manual_override=AsyncMock(),
        _async_save_state=AsyncMock(),
    )


class TestIntegrationInit(unittest.IsolatedAsyncioTestCase):
    async def test_async_setup_returns_true(self):
        self.assertTrue(await integration.async_setup(SimpleNamespace(), {}))

    async def test_async_setup_entry_registers_devices_and_forward_platforms(self):
        fake_coordinator = SimpleNamespace(
            async_load_timer_state=AsyncMock(),
            async_config_entry_first_refresh=AsyncMock(),
        )
        entry = SimpleNamespace(
            entry_id="entry1",
            data={"name": "Manager"},
            options={
                CONF_CONSUMERS: [
                    {CONF_CONSUMER_ID: "c1", CONF_CONSUMER_NAME: "C1"},
                    {CONF_CONSUMER_ID: "c2"},
                ]
            },
            add_update_listener=lambda cb: cb,
            async_on_unload=MagicMock(),
        )
        dev_registry = SimpleNamespace(async_get_or_create=MagicMock())
        hass = SimpleNamespace(
            data={},
            config_entries=SimpleNamespace(
                async_forward_entry_setups=AsyncMock(),
            ),
        )

        with (
            patch.object(integration, "SolarOrchestratorCoordinator", return_value=fake_coordinator),
            patch.object(integration.dr, "async_get", return_value=dev_registry),
        ):
            result = await integration.async_setup_entry(hass, entry)

        self.assertTrue(result)
        fake_coordinator.async_load_timer_state.assert_awaited_once()
        fake_coordinator.async_config_entry_first_refresh.assert_awaited_once()
        hass.config_entries.async_forward_entry_setups.assert_awaited_once()
        self.assertEqual(dev_registry.async_get_or_create.call_count, 3)
        self.assertIn(DOMAIN, hass.data)
        self.assertIn(entry.entry_id, hass.data[DOMAIN])

    async def test_async_unload_entry_paths(self):
        entry = SimpleNamespace(entry_id="entry1")
        hass = SimpleNamespace(
            data={DOMAIN: {"entry1": {"x": 1}}},
            config_entries=SimpleNamespace(async_unload_platforms=AsyncMock(return_value=True)),
        )
        self.assertTrue(await integration.async_unload_entry(hass, entry))
        self.assertNotIn("entry1", hass.data[DOMAIN])

        hass2 = SimpleNamespace(
            data={DOMAIN: {"entry1": {"x": 1}}},
            config_entries=SimpleNamespace(async_unload_platforms=AsyncMock(return_value=False)),
        )
        self.assertFalse(await integration.async_unload_entry(hass2, entry))
        self.assertIn("entry1", hass2.data[DOMAIN])

    async def test_async_remove_device_paths(self):
        entry = SimpleNamespace(entry_id="entry1")
        hass = SimpleNamespace()
        manager_device = SimpleNamespace(identifiers={(DOMAIN, "manager")})
        self.assertFalse(await integration.async_remove_config_entry_device(hass, entry, manager_device))

        consumer_device = SimpleNamespace(identifiers={(DOMAIN, "consumer:c1")})
        with patch.object(integration, "_async_remove_consumer", new=AsyncMock()) as remove_mock:
            self.assertTrue(await integration.async_remove_config_entry_device(hass, entry, consumer_device))
            remove_mock.assert_awaited_once_with(hass, entry, "c1")

    async def test_async_remove_consumer_updates_options_and_state(self):
        coordinator = SimpleNamespace(
            _timer_state={"c1": ConsumerTimerState()},
            _toggles={"manual_overrides": {"c1": True}},
            _async_save_state=AsyncMock(),
        )
        entry = SimpleNamespace(
            entry_id="entry1",
            options={CONF_CONSUMERS: [{CONF_CONSUMER_ID: "c1"}, {CONF_CONSUMER_ID: "c2"}]},
        )
        hass = SimpleNamespace(
            data={DOMAIN: {"entry1": {DATA_COORDINATOR: coordinator}}},
            config_entries=SimpleNamespace(async_update_entry=MagicMock()),
        )

        await integration._async_remove_consumer(hass, entry, "c1")
        hass.config_entries.async_update_entry.assert_called_once()
        self.assertNotIn("c1", coordinator._timer_state)
        self.assertNotIn("c1", coordinator._toggles["manual_overrides"])
        coordinator._async_save_state.assert_awaited_once()


class TestDiagnosticsAndHelpers(unittest.IsolatedAsyncioTestCase):
    async def test_safe_state_and_timer_state_diag(self):
        hass = SimpleNamespace(states=SimpleNamespace(get=lambda eid: SimpleNamespace(state="on") if eid == "x" else None))
        self.assertEqual(_safe_state(hass, "x"), "on")
        self.assertIsNone(_safe_state(hass, "y"))
        self.assertIsNone(_safe_state(hass, None))

        coordinator = SimpleNamespace(
            _timer_state={
                "c1": ConsumerTimerState(
                    activation=TimerCandidate(start=1.0, wait=2.0),
                    deactivation=TimerCandidate(start=3.0, wait=4.0),
                    last_activated=9.0,
                    manual_override_was_active=True,
                )
            }
        )
        diag = _timer_state_diag(coordinator, "c1")
        self.assertEqual(diag["activation"]["start"], 1.0)
        self.assertEqual(diag["deactivation"]["wait"], 4.0)
        self.assertEqual(diag["last_activated"], 9.0)

    async def test_async_get_config_entry_diagnostics(self):
        decision = _decision_output()
        coordinator = _coordinator(data=decision)
        coordinator._timer_state = {"c1": ConsumerTimerState(manual_override_was_active=True)}
        entry = SimpleNamespace(entry_id="e1", version=1)
        state_map = {
            "sensor.prod": SimpleNamespace(state="5000"),
            "sensor.net": SimpleNamespace(state="-1000"),
            "switch.c1": SimpleNamespace(state="on"),
            "sensor.c1_power": SimpleNamespace(state="1000"),
            "input_boolean.c1_manual_override": SimpleNamespace(state="off"),
        }
        hass = SimpleNamespace(
            data={DOMAIN: {"e1": {DATA_COORDINATOR: coordinator}}},
            states=SimpleNamespace(get=lambda eid: state_map.get(eid)),
        )

        out = await async_get_config_entry_diagnostics(hass, entry)
        self.assertEqual(out["entry_id"], "e1")
        self.assertEqual(out["helpers"]["enabled"]["entity_id"], None)
        self.assertEqual(out["consumers"][0]["consumer_id"], "c1")
        self.assertIn("consumer_statuses", out["last_decision"])

    async def test_async_ensure_helper_and_verify_helper(self):
        existing_hass = SimpleNamespace(states=SimpleNamespace(get=lambda eid: object()))
        self.assertTrue(await async_ensure_helper(existing_hass, "input_boolean.x", "X"))

        non_creatable = SimpleNamespace(states=SimpleNamespace(get=lambda eid: None))
        self.assertFalse(await async_ensure_helper(non_creatable, "switch.x", "X"))

        class FakeCollection:
            def __init__(self) -> None:
                self.created: list[dict] = []

            async def async_create_item(self, item: dict) -> None:
                self.created.append(item)

        ws_obj = SimpleNamespace(storage_collection=FakeCollection())
        handler = ws_obj.__getattribute__
        hass = SimpleNamespace(
            states=SimpleNamespace(get=lambda eid: None),
            async_ensure_loaded=AsyncMock(),
            data={"websocket_api": {"input_boolean/create": (handler, None)}},
        )
        self.assertTrue(await async_ensure_helper(hass, "input_boolean.helper", "Helper"))

        hass_verify = SimpleNamespace(states=SimpleNamespace(get=lambda eid: None))
        with (
            patch("custom_components.solar_orchestrator.helpers.async_ensure_helper", new=AsyncMock(return_value=False)),
            patch("custom_components.solar_orchestrator.helpers.ir.async_create_issue") as issue_mock,
        ):
            ok = await async_verify_helper(hass_verify, "switch.x", "X", "entry")
        self.assertFalse(ok)
        issue_mock.assert_called_once()

        class BadCollection:
            async def async_create_item(self, item: dict) -> None:
                raise RuntimeError("fail")

        bad_ws_obj = SimpleNamespace(storage_collection=BadCollection())
        bad_handler = bad_ws_obj.__getattribute__
        hass_bad = SimpleNamespace(
            states=SimpleNamespace(get=lambda eid: None),
            async_ensure_loaded=AsyncMock(),
            data={"websocket_api": {"input_boolean/create": (bad_handler, None)}},
        )
        self.assertFalse(await async_ensure_helper(hass_bad, "input_boolean.bad", "Bad"))

    def test_entity_domain_and_association(self):
        self.assertEqual(_entity_domain("input_boolean.a"), "input_boolean")
        self.assertEqual(_entity_domain("bad"), "")

        entry = SimpleNamespace(device_id="old")
        registry = SimpleNamespace(
            async_get=lambda eid: entry,
            async_update_entity=MagicMock(),
        )
        hass = SimpleNamespace()
        with patch("custom_components.solar_orchestrator.helpers.er.async_get", return_value=registry):
            async_associate_entity_with_device(hass, "switch.a", "new", "entry")
        registry.async_update_entity.assert_called_once_with("switch.a", device_id="new")

        registry_same = SimpleNamespace(
            async_get=lambda eid: SimpleNamespace(device_id="same"),
            async_update_entity=MagicMock(),
        )
        with patch("custom_components.solar_orchestrator.helpers.er.async_get", return_value=registry_same):
            async_associate_entity_with_device(hass, "switch.a", "same", "entry")
        registry_same.async_update_entity.assert_not_called()

        registry_none = SimpleNamespace(
            async_get=lambda eid: None,
            async_update_entity=MagicMock(),
        )
        with patch("custom_components.solar_orchestrator.helpers.er.async_get", return_value=registry_none):
            async_associate_entity_with_device(hass, "switch.a", "new", "entry")
        registry_none.async_update_entity.assert_not_called()


class TestEntitiesAndPlatforms(unittest.IsolatedAsyncioTestCase):
    async def test_base_entity_available(self):
        coordinator = _coordinator(data=_decision_output())
        entity = SolarOrchestratorEntity(coordinator, "u1", {"identifiers": {(DOMAIN, "manager")}})
        self.assertTrue(entity.available)
        coordinator.data = None
        self.assertFalse(entity.available)

    async def test_binary_sensor_and_setup(self):
        coordinator = _coordinator(data=None)
        entry = SimpleNamespace(entry_id="e1")
        sensor = ManagerHealthBinarySensor(coordinator, entry)
        self.assertTrue(sensor.is_on)
        coordinator.data = _decision_output(coordinator_error=None)
        self.assertFalse(sensor.is_on)
        coordinator.data = _decision_output(coordinator_error="x")
        self.assertTrue(sensor.is_on)

        added: list = []
        hass = SimpleNamespace(data={DOMAIN: {"e1": {DATA_COORDINATOR: coordinator}}})
        await binary_setup_entry(hass, entry, lambda ents: added.extend(ents))
        self.assertEqual(len(added), 1)

    async def test_manager_sensors_and_consumer_sensor(self):
        coordinator = _coordinator(data=_decision_output())
        entry = SimpleNamespace(entry_id="e1", options={CONF_CONSUMERS: [{CONF_CONSUMER_ID: "c1"}]})

        surplus = ManagerSurplusSensor(coordinator, entry)
        selected = ManagerSelectedConsumersSensor(coordinator, entry)
        last = ManagerLastDecisionSensor(coordinator, entry)
        remaining = ManagerRemainingBudgetSensor(coordinator, entry)
        consumer = ConsumerStatusSensor(coordinator, entry, "c1")

        self.assertEqual(surplus.native_value, 1200.0)
        self.assertEqual(selected.native_value, '["c1"]')
        self.assertEqual(last.native_value, "ok:c1")
        self.assertEqual(remaining.native_value, 200.0)
        self.assertEqual(consumer.native_value, "on_maintained")
        self.assertIn("priority", consumer.extra_state_attributes)

        coordinator.data = _decision_output(is_dry_run=True, coordinator_error="boom")
        self.assertEqual(last.native_value, "[DRY] error:boom")

        coordinator.data = None
        self.assertIsNone(surplus.native_value)
        self.assertEqual(selected.native_value, "[]")
        self.assertEqual(last.native_value, "unknown")
        self.assertEqual(remaining.native_value, None)
        self.assertEqual(consumer.extra_state_attributes, {})

        added: list = []
        hass = SimpleNamespace(data={DOMAIN: {"e1": {DATA_COORDINATOR: _coordinator(data=_decision_output())}}})
        await sensor_setup_entry(hass, entry, lambda ents: added.extend(ents))
        self.assertEqual(len(added), 5)

    async def test_switches_and_setup(self):
        coordinator = _coordinator(data=_decision_output())
        entry = SimpleNamespace(
            entry_id="e1",
            options={CONF_CONSUMERS: [{CONF_CONSUMER_ID: "c1"}, {CONF_CONSUMER_ID: "c2"}]},
        )
        enabled = ManagerEnabledSwitch(coordinator, entry)
        dry = ManagerDryRunSwitch(coordinator, entry)
        debug = ManagerDebugSwitch(coordinator, entry)
        manual = ConsumerManualOverrideSwitch(coordinator, entry, "c1")

        self.assertTrue(enabled.available)
        self.assertTrue(enabled.is_on)
        self.assertFalse(dry.is_on)
        self.assertFalse(debug.is_on)
        self.assertEqual(dry.entity_category, EntityCategory.DIAGNOSTIC)
        self.assertEqual(debug.entity_category, EntityCategory.DIAGNOSTIC)
        self.assertFalse(dry.entity_registry_enabled_default)
        self.assertFalse(debug.entity_registry_enabled_default)
        self.assertTrue(manual.is_on)
        await enabled.async_turn_off()
        await dry.async_turn_on()
        await debug.async_turn_on()
        await manual.async_turn_off()

        added: list = []
        hass = SimpleNamespace(data={DOMAIN: {"e1": {DATA_COORDINATOR: coordinator}}})
        await switch_setup_entry(hass, entry, lambda ents: added.extend(ents))
        self.assertEqual(len(added), 5)


if __name__ == "__main__":
    unittest.main()
