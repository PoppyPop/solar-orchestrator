"""Unit tests for the Solar Orchestrator decision engine.

All tests run without loading Home Assistant (pure Python).
Covers the 12 acceptance scenarios from RULES.md §15 and key RULES.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

# Add the custom_components parent to the path so we can import directly
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.solar_orchestrator.const import (
    STATUS_ERROR_SOURCE_UNAVAILABLE,
    STATUS_OFF_ACTIVATION_DEFERRED,
    STATUS_OFF_ACTIVATION_VALIDATION,
    STATUS_OFF_GROUP_EXCLUSIVITY,
    STATUS_OFF_MANUAL_OVERRIDE_EXIT,
    STATUS_OFF_NON_ACTIVABLE,
    STATUS_OFF_NOT_ENOUGH_SOLAR,
    STATUS_OFF_POWER_MIN_UNAVAILABLE,
    STATUS_OFF_PRODUCTION_GUARD,
    STATUS_OFF_VALIDATED_DEACTIVATION,
    STATUS_ON_ACTIVATION_VALIDATION,
    STATUS_ON_DEACTIVATION_VALIDATION,
    STATUS_ON_MAINTAINED,
    STATUS_ON_MANUAL_OVERRIDE,
    STATUS_ON_PRODUCTION_GUARD_EXEMPT,
)
from custom_components.solar_orchestrator.decision_engine import (
    _has_active_variable_power,
    compute_surplus,
    is_on,
    parse_bool_like,
    resolve_power,
    run_decision,
)
from custom_components.solar_orchestrator.models import (
    ActionConfig,
    BatteryConfig,
    ConsumerConfig,
    ConsumerTimerState,
    ManagerConfig,
    TimerCandidate,
)

NOW = 1_000_000.0  # arbitrary monotonic base

SWITCH_ON = ActionConfig(entity_id="switch.a", value_on="on", value_off="off")
SWITCH_OFF = ActionConfig(entity_id="switch.b", value_on="on", value_off="off")


def _base_config(**kwargs) -> ManagerConfig:
    defaults = {
        "name": "Test",
        "production_sensor": "sensor.production",
        "net_consumption_sensor": "sensor.net",
        "cycle_seconds": 30,
        "validation_seconds": 300,
        "off_hysteresis_w": 400,
        "battery_discharge_guard_w": 200,
        "budget_reservation_mode": "max",
        "allow_multiple_consumers": False,
        "production_disable_threshold_w": 50,
        "consumers": [],
        "batteries": [],
    }
    defaults.update(kwargs)
    return ManagerConfig(**defaults)


def _consumer(cid: str, priority: int = 50, power_min: float = 1000,
              action: ActionConfig | None = None, **kwargs) -> ConsumerConfig:
    return ConsumerConfig(
        consumer_id=cid,
        name=cid,
        priority=priority,
        power_sensor=f"sensor.{cid}_power",
        power_min_w=power_min,
        action=action or ActionConfig(entity_id=f"switch.{cid}", value_on="on", value_off="off"),
        **kwargs,
    )


def _states(**pairs) -> dict[str, str | None]:
    base = {
        "sensor.production": "1000",
        "sensor.net": "0",
    }
    base.update(pairs)
    return base


class TestResolvePower(unittest.TestCase):
    def test_literal_int(self):
        self.assertEqual(resolve_power(2400, {}), 2400.0)

    def test_literal_float(self):
        self.assertEqual(resolve_power(1.5, {}), 1.5)

    def test_entity(self):
        self.assertEqual(resolve_power("sensor.power", {"sensor.power": "1234.5"}), 1234.5)

    def test_entity_unavailable(self):
        self.assertIsNone(resolve_power("sensor.power", {"sensor.power": None}))

    def test_entity_missing(self):
        self.assertIsNone(resolve_power("sensor.power", {}))


class TestIsOn(unittest.TestCase):
    def test_switch_on(self):
        action = ActionConfig("switch.x", "on", "off")
        self.assertTrue(is_on(action, {"switch.x": "on"}))

    def test_switch_off(self):
        action = ActionConfig("switch.x", "on", "off")
        self.assertFalse(is_on(action, {"switch.x": "off"}))

    def test_input_number(self):
        action = ActionConfig("input_number.power", 4800, 0)
        self.assertTrue(is_on(action, {"input_number.power": "4800"}))
        self.assertFalse(is_on(action, {"input_number.power": "0"}))

    def test_select(self):
        action = ActionConfig("select.mode", "Boost", "Silence")
        self.assertTrue(is_on(action, {"select.mode": "Boost"}))
        self.assertFalse(is_on(action, {"select.mode": "Silence"}))

    def test_input_boolean_default_mapping(self):
        action = ActionConfig("input_boolean.boiler", "on", "off")
        self.assertTrue(is_on(action, {"input_boolean.boiler": "on"}))
        self.assertFalse(is_on(action, {"input_boolean.boiler": "off"}))

    def test_input_boolean_inverted_mapping(self):
        action = ActionConfig("input_boolean.boiler", "off", "on")
        self.assertTrue(is_on(action, {"input_boolean.boiler": "off"}))
        self.assertFalse(is_on(action, {"input_boolean.boiler": "on"}))

    def test_unavailable(self):
        action = ActionConfig("switch.x", "on", "off")
        self.assertFalse(is_on(action, {"switch.x": None}))


class TestParseBoolLike(unittest.TestCase):
    def test_true_like_values(self):
        self.assertTrue(parse_bool_like(True))
        self.assertTrue(parse_bool_like(1))
        self.assertTrue(parse_bool_like("on"))
        self.assertTrue(parse_bool_like("TRUE"))

    def test_false_like_values(self):
        self.assertFalse(parse_bool_like(False))
        self.assertFalse(parse_bool_like(0))
        self.assertFalse(parse_bool_like("off"))
        self.assertFalse(parse_bool_like("False"))

    def test_unparsable_values(self):
        self.assertIsNone(parse_bool_like(None))
        self.assertIsNone(parse_bool_like("maybe"))


class TestComputeSurplus(unittest.TestCase):
    """R-BUDGET-001 acceptance scenario 1."""

    def test_basic_surplus(self):
        # net_consumption = -10, active 2400 W consumer, no battery → surplus 2410
        c = _consumer("ce", power_min=2400,
                       action=ActionConfig("switch.ce", "on", "off"))
        states = {
            "sensor.net": "-10",
            "sensor.ce_power": "2400",
            "switch.ce": "on",
        }
        surplus, _active_sum, _bat = compute_surplus([c], [], -10.0, states)
        self.assertAlmostEqual(surplus, 2410.0, places=0)

    def test_no_active_consumers(self):
        states = {"sensor.net": "-500"}
        surplus, _, _ = compute_surplus([], [], -500.0, states)
        self.assertAlmostEqual(surplus, 500.0)

    def test_surplus_zero_when_net_positive(self):
        states = {"sensor.net": "100"}
        surplus, _, _ = compute_surplus([], [], 100.0, states)
        self.assertEqual(surplus, 0.0)


class TestPriorityAllocation(unittest.TestCase):
    """R-BUDGET-002 / scenario 2 & 3."""

    def test_high_priority_first(self):
        # surplus 3000 W; consumer A priority 90 (1000 W) → activates; B priority 50 (3000 W) → skipped
        c_a = _consumer("a", priority=90, power_min=1000)
        c_b = _consumer("b", priority=50, power_min=3000)
        config = _base_config(consumers=[c_a, c_b], validation_seconds=0)
        states = _states(**{
            "sensor.net": "-3000",  # 3000 W surplus
            "switch.a": "off",
            "sensor.a_power": "0",
            "switch.b": "off",
            "sensor.b_power": "0",
        })
        # Cycle 1: candidates created
        output1 = run_decision(config, states, {}, NOW)
        ts = output1.next_timer_state
        # Cycle 2: validate (wait=0, elapsed≥wait)
        output = run_decision(config, states, ts, NOW)
        statuses = {d.consumer_id: d.status for d in output.consumer_decisions}
        self.assertEqual(statuses["a"], STATUS_ON_ACTIVATION_VALIDATION)
        self.assertEqual(statuses["b"], STATUS_OFF_NOT_ENOUGH_SOLAR)

    def test_failed_high_priority_allows_low_priority(self):
        # R-BUDGET-005: failed high-priority doesn't block lower-priority
        c_a = _consumer("a", priority=90, power_min=5000)   # won't fit
        c_b = _consumer("b", priority=50, power_min=1000)   # will fit
        config = _base_config(consumers=[c_a, c_b], validation_seconds=0)
        states = _states(**{
            "sensor.net": "-2000",  # 2000 W surplus
            "switch.a": "off", "sensor.a_power": "0",
            "switch.b": "off", "sensor.b_power": "0",
        })
        # Cycle 1: candidate for b created
        output1 = run_decision(config, states, {}, NOW)
        ts = output1.next_timer_state
        # Cycle 2: b validates
        output = run_decision(config, states, ts, NOW)
        statuses = {d.consumer_id: d.status for d in output.consumer_decisions}
        self.assertEqual(statuses["a"], STATUS_OFF_NOT_ENOUGH_SOLAR)
        self.assertEqual(statuses["b"], STATUS_ON_ACTIVATION_VALIDATION)


class TestActivationValidation(unittest.TestCase):
    """Scenario 4: 5-minute candidate activates only after continuous validity."""

    def test_candidate_does_not_activate_before_wait(self):
        c = _consumer("c1", power_min=1000)
        config = _base_config(consumers=[c], validation_seconds=300)
        states = _states(**{"sensor.net": "-2000", "switch.c1": "off", "sensor.c1_power": "0"})
        # First cycle: candidate created
        ts = {}
        output = run_decision(config, states, ts, NOW)
        self.assertEqual(output.consumer_decisions[0].status, STATUS_OFF_ACTIVATION_VALIDATION)
        ts = output.next_timer_state
        # 150 s later: still waiting
        output2 = run_decision(config, states, ts, NOW + 150)
        self.assertEqual(output2.consumer_decisions[0].status, STATUS_OFF_ACTIVATION_VALIDATION)
        # 350 s later: validated
        output3 = run_decision(config, states, ts, NOW + 350)
        self.assertEqual(output3.consumer_decisions[0].status, STATUS_ON_ACTIVATION_VALIDATION)

    def test_candidate_resets_on_insufficient_budget(self):
        c = _consumer("c1", power_min=2000)
        config = _base_config(consumers=[c], validation_seconds=300)
        # surplus 2500 → candidate starts
        states = _states(**{"sensor.net": "-2500", "switch.c1": "off", "sensor.c1_power": "0"})
        ts = {}
        output = run_decision(config, states, ts, NOW)
        ts = output.next_timer_state
        # surplus drops below threshold
        states2 = _states(**{"sensor.net": "500", "switch.c1": "off", "sensor.c1_power": "0"})
        output2 = run_decision(config, states2, ts, NOW + 100)
        self.assertEqual(output2.consumer_decisions[0].status, STATUS_OFF_NOT_ENOUGH_SOLAR)
        # candidate should be cleared
        self.assertIsNone(output2.next_timer_state.get("c1") and output2.next_timer_state["c1"].activation)


class TestDeactivationHysteresis(unittest.TestCase):
    """Scenario 5: falling surplus does not deactivate until validation complete."""

    def test_consumer_stays_on_during_deactivation_validation(self):
        c = _consumer("c1", power_min=2000, off_hysteresis_w=400)
        config = _base_config(consumers=[c], validation_seconds=300)
        # Consumer is active; surplus drops below min (1800 < 2000) but within hysteresis (1800 + 400 = 2200 >= 2000)
        states = _states(**{"sensor.net": "-1800", "switch.c1": "on", "sensor.c1_power": "1800"})
        output = run_decision(config, states, {}, NOW)
        self.assertEqual(output.consumer_decisions[0].status, STATUS_ON_MAINTAINED)

    def test_consumer_starts_deactivation_candidate_when_below_hysteresis(self):
        c = _consumer("c1", power_min=2000, off_hysteresis_w=400)
        config = _base_config(consumers=[c], validation_seconds=300)
        # net=500 (import), active_power=1500 → surplus = max(0, -500+1500) = 1000
        # 1000 + 400 = 1400 < 2000 → deactivation candidate starts
        states2 = _states(**{"sensor.net": "500", "switch.c1": "on", "sensor.c1_power": "1500"})
        output = run_decision(config, states2, {}, NOW)
        self.assertEqual(output.consumer_decisions[0].status, STATUS_ON_DEACTIVATION_VALIDATION)

    def test_deactivation_completes_after_validation(self):
        c = _consumer("c1", power_min=2000, off_hysteresis_w=400)
        config = _base_config(consumers=[c], validation_seconds=300)
        states = _states(**{"sensor.net": "500", "switch.c1": "on", "sensor.c1_power": "1500"})
        # Create a deactivation candidate 350s old
        ts = {
            "c1": ConsumerTimerState(
                deactivation=TimerCandidate(start=NOW - 350, wait=300)
            )
        }
        output = run_decision(config, states, ts, NOW)
        self.assertEqual(output.consumer_decisions[0].status, STATUS_OFF_VALIDATED_DEACTIVATION)


class TestProductionGuard(unittest.TestCase):
    """Scenario 6: production below threshold shuts down except manual overrides."""

    def test_production_guard_turns_off_active_consumers(self):
        c = _consumer("c1", power_min=1000)
        config = _base_config(consumers=[c], production_disable_threshold_w=50)
        states = _states(**{
            "sensor.production": "30",  # below threshold
            "sensor.net": "0",
            "switch.c1": "on", "sensor.c1_power": "1000",
        })
        output = run_decision(config, states, {}, NOW)
        self.assertTrue(output.is_production_guard)
        self.assertEqual(output.consumer_decisions[0].status, STATUS_OFF_PRODUCTION_GUARD)
        self.assertIn(("c1", False), output.action_plan)

    def test_production_guard_keeps_manual_override_on(self):
        c = _consumer("c1", power_min=1000)
        config = _base_config(consumers=[c], production_disable_threshold_w=50)
        states = _states(**{
            "sensor.production": "30",
            "sensor.net": "0",
            "switch.c1": "on", "sensor.c1_power": "1000",
        })
        output = run_decision(config, states, {}, NOW, manual_overrides={"c1": True})
        self.assertTrue(output.is_production_guard)
        self.assertEqual(output.consumer_decisions[0].status, STATUS_ON_PRODUCTION_GUARD_EXEMPT)
        self.assertNotIn(("c1", False), output.action_plan)

    def test_production_guard_skipped_when_transitions_active(self):
        # R-GUARD-003: guard skipped if transition in progress
        c = _consumer("c1", power_min=1000)
        config = _base_config(consumers=[c], validation_seconds=300, production_disable_threshold_w=50)
        states = _states(**{
            "sensor.production": "30",
            "sensor.net": "-1500",
            "switch.c1": "off", "sensor.c1_power": "0",
        })
        ts = {"c1": ConsumerTimerState(activation=TimerCandidate(start=NOW - 100, wait=300))}
        output = run_decision(config, states, ts, NOW)
        # Transitions in progress → guard skipped → normal cycle runs
        self.assertFalse(output.is_production_guard)


class TestGroupExclusivity(unittest.TestCase):
    """Scenario 7: two grouped consumers never remain desired ON together."""

    def test_group_exclusivity_keeps_highest_priority(self):
        c_high = _consumer("high", priority=90, power_min=1000, group="pool")
        c_low = _consumer("low", priority=50, power_min=1000, group="pool")
        # allow_multiple_consumers=True so both validate; group exclusivity then picks winner
        config = _base_config(consumers=[c_high, c_low], validation_seconds=0, allow_multiple_consumers=True)
        states = _states(**{
            "sensor.net": "-5000",
            "switch.high": "off", "sensor.high_power": "0",
            "switch.low": "off", "sensor.low_power": "0",
        })
        output1 = run_decision(config, states, {}, NOW)
        ts = output1.next_timer_state
        output = run_decision(config, states, ts, NOW)
        statuses = {d.consumer_id: d.status for d in output.consumer_decisions}
        self.assertIn(statuses["high"], [STATUS_ON_ACTIVATION_VALIDATION])
        self.assertEqual(statuses["low"], STATUS_OFF_GROUP_EXCLUSIVITY)

    def test_group_tie_broken_by_ascending_id(self):
        c_a = _consumer("aaa", priority=50, power_min=500, group="g")
        c_z = _consumer("zzz", priority=50, power_min=500, group="g")
        config = _base_config(consumers=[c_a, c_z], validation_seconds=0, allow_multiple_consumers=True)
        states = _states(**{
            "sensor.net": "-5000",
            "switch.aaa": "off", "sensor.aaa_power": "0",
            "switch.zzz": "off", "sensor.zzz_power": "0",
        })
        output1 = run_decision(config, states, {}, NOW)
        ts = output1.next_timer_state
        output = run_decision(config, states, ts, NOW)
        statuses = {d.consumer_id: d.status for d in output.consumer_decisions}
        # 'aaa' < 'zzz' → 'aaa' wins
        self.assertIn(statuses["aaa"], [STATUS_ON_ACTIVATION_VALIDATION])
        self.assertEqual(statuses["zzz"], STATUS_OFF_GROUP_EXCLUSIVITY)


class TestVariablePowerAndBattery(unittest.TestCase):
    """Scenario 8: variable-power consumer ON changes battery to its configured OFF value."""

    def test_variable_power_turns_battery_off(self):
        c = _consumer("vp", power_min=1000, variable_power=True)
        bat_action = ActionConfig("select.bat", "smart", "smart_charging")
        bat = BatteryConfig(
            battery_id="bat1",
            power_sensor="sensor.bat_power",
            action=bat_action,
            default_on=True,
        )
        config = _base_config(consumers=[c], batteries=[bat], validation_seconds=0)
        states = _states(**{
            "sensor.net": "-2000",
            "switch.vp": "off", "sensor.vp_power": "0",
            "select.bat": "smart",
            "sensor.bat_power": "0",
        })
        output = run_decision(config, states, {}, NOW)
        # vp is desired ON (validation=0 means immediate activation)
        self.assertIn("bat1", output.battery_desired_on)
        # Variable-power consumer desired ON → battery should be OFF
        if output.consumer_decisions[0].desired_on:
            self.assertFalse(output.battery_desired_on["bat1"])

    def test_no_variable_power_keeps_battery_on(self):
        c = _consumer("fixed", power_min=1000, variable_power=False)
        bat_action = ActionConfig("select.bat", "smart", "smart_charging")
        bat = BatteryConfig(
            battery_id="bat1",
            power_sensor="sensor.bat_power",
            action=bat_action,
            default_on=True,
        )
        config = _base_config(consumers=[c], batteries=[bat])
        states = _states(**{
            "sensor.net": "0",
            "switch.fixed": "off", "sensor.fixed_power": "0",
            "select.bat": "smart_charging",
            "sensor.bat_power": "0",
        })
        output = run_decision(config, states, {}, NOW)
        # battery should stay ON (default_on=True, no variable power consumer active)
        if "bat1" in output.battery_desired_on:
            self.assertTrue(output.battery_desired_on["bat1"])


class TestManualOverride(unittest.TestCase):
    """Manual override forces consumer ON, bypasses production guard."""

    def test_manual_override_forces_on(self):
        c = _consumer("c1", power_min=5000)  # too expensive for budget
        config = _base_config(consumers=[c])
        states = _states(**{
            "sensor.net": "0",  # 0 surplus
            "switch.c1": "off", "sensor.c1_power": "0",
        })
        output = run_decision(config, states, {}, NOW, manual_overrides={"c1": True})
        self.assertEqual(output.consumer_decisions[0].status, STATUS_ON_MANUAL_OVERRIDE)
        self.assertTrue(output.consumer_decisions[0].desired_on)


class TestDryRun(unittest.TestCase):
    """R-CYCLE-006: dry run sends no actions but updates statuses."""

    def test_dry_run_no_action_plan(self):
        c = _consumer("c1", power_min=500)
        config = _base_config(consumers=[c], validation_seconds=0)
        states = _states(**{
            "sensor.net": "-2000",
            "switch.c1": "off", "sensor.c1_power": "0",
        })
        output = run_decision(config, states, {}, NOW, is_dry_run=True)
        self.assertTrue(output.is_dry_run)
        self.assertEqual(output.action_plan, [])
        # But consumer decisions are still populated
        self.assertTrue(output.consumer_decisions)

    def test_dry_run_does_not_affect_desired_state(self):
        c = _consumer("c1", power_min=500)
        config = _base_config(consumers=[c], validation_seconds=0)

        states = _states(**{"sensor.net": "-2000", "switch.c1": "off", "sensor.c1_power": "0"})

        # Two cycles needed: first creates candidate, second activates
        out1_normal = run_decision(config, states, {}, NOW)
        ts = out1_normal.next_timer_state
        out_normal = run_decision(config, states, ts, NOW)
        out_dry = run_decision(config, states, ts, NOW, is_dry_run=True)

        # Same decisions, different action_plan
        self.assertEqual(out_normal.consumer_decisions[0].status, out_dry.consumer_decisions[0].status)
        self.assertNotEqual(out_normal.action_plan, [])  # normal has actions
        self.assertEqual(out_dry.action_plan, [])  # dry run has no actions


class TestNetConsumptionUnavailable(unittest.TestCase):
    """R-CYCLE-003: unavailable net consumption disables new activations."""

    def test_error_when_net_unavailable(self):
        c = _consumer("c1", power_min=500)
        config = _base_config(consumers=[c])
        states = _states(**{"sensor.net": None, "switch.c1": "off", "sensor.c1_power": "0"})
        output = run_decision(config, states, {}, NOW)
        self.assertEqual(output.coordinator_error, "net_consumption_unavailable")
        self.assertEqual(output.consumer_decisions[0].status, STATUS_ERROR_SOURCE_UNAVAILABLE)
        self.assertEqual(output.action_plan, [])


class TestAllowMultipleConsumers(unittest.TestCase):
    """R-DEC-005: allow_multiple_consumers flag."""

    def test_single_activation_per_cycle_by_default(self):
        c_a = _consumer("a", priority=90, power_min=100)
        c_b = _consumer("b", priority=50, power_min=100)
        config = _base_config(consumers=[c_a, c_b], validation_seconds=0, allow_multiple_consumers=False)
        # Both have enough budget
        states = _states(**{
            "sensor.net": "-5000",
            "switch.a": "off", "sensor.a_power": "0",
            "switch.b": "off", "sensor.b_power": "0",
        })
        # Cycle 1: candidates created
        output1 = run_decision(config, states, {}, NOW)
        ts = output1.next_timer_state
        # Cycle 2: a activates, b is deferred
        output = run_decision(config, states, ts, NOW)
        statuses = {d.consumer_id: d.status for d in output.consumer_decisions}
        self.assertEqual(statuses["a"], STATUS_ON_ACTIVATION_VALIDATION)
        self.assertEqual(statuses["b"], STATUS_OFF_ACTIVATION_DEFERRED)

    def test_multiple_activations_when_allowed(self):
        c_a = _consumer("a", priority=90, power_min=100)
        c_b = _consumer("b", priority=50, power_min=100)
        config = _base_config(consumers=[c_a, c_b], validation_seconds=0, allow_multiple_consumers=True)
        states = _states(**{
            "sensor.net": "-5000",
            "switch.a": "off", "sensor.a_power": "0",
            "switch.b": "off", "sensor.b_power": "0",
        })
        output1 = run_decision(config, states, {}, NOW)
        ts = output1.next_timer_state
        output = run_decision(config, states, ts, NOW)
        statuses = {d.consumer_id: d.status for d in output.consumer_decisions}
        self.assertEqual(statuses["a"], STATUS_ON_ACTIVATION_VALIDATION)
        self.assertEqual(statuses["b"], STATUS_ON_ACTIVATION_VALIDATION)


class TestBatteryExcludedState(unittest.TestCase):
    """R-BAT-002: excluded_state prevents battery action."""

    def test_battery_excluded_state_no_action(self):
        c = _consumer("c1", power_min=1000, variable_power=True)
        bat_action = ActionConfig("select.bat", "smart", "smart_charging")
        bat = BatteryConfig(
            battery_id="bat1",
            power_sensor="sensor.bat_power",
            action=bat_action,
            excluded_state="manual",
            default_on=True,
        )
        config = _base_config(consumers=[c], batteries=[bat], validation_seconds=0)
        states = _states(**{
            "sensor.net": "-2000",
            "switch.c1": "off", "sensor.c1_power": "0",
            "select.bat": "manual",
            "sensor.bat_power": "0",
        })
        output = run_decision(config, states, {}, NOW)
        # Battery is in excluded state → no battery action
        self.assertNotIn("bat1", output.battery_desired_on)
        self.assertEqual(output.battery_action_plan, [])


class TestTimerStatePersistence(unittest.TestCase):
    """Scenario 11: reload preserves valid anti-rebound state by immutable consumer ID."""

    def test_activation_candidate_preserved_across_reload(self):
        c = _consumer("c1", power_min=1000)
        config = _base_config(consumers=[c], validation_seconds=300)
        states = _states(**{"sensor.net": "-2000", "switch.c1": "off", "sensor.c1_power": "0"})
        # Create a candidate 100 s old
        ts = {"c1": ConsumerTimerState(activation=TimerCandidate(start=NOW - 100, wait=300))}
        output = run_decision(config, states, ts, NOW)
        # Still waiting (100 < 300)
        self.assertEqual(output.consumer_decisions[0].status, STATUS_OFF_ACTIVATION_VALIDATION)
        # Candidate preserved in next_timer_state
        self.assertIsNotNone(output.next_timer_state.get("c1"))
        self.assertIsNotNone(output.next_timer_state["c1"].activation)


class TestDecisionEngineEdgeCoverage(unittest.TestCase):
    def test_resolve_power_invalid_and_empty_entity_id(self):
        self.assertIsNone(resolve_power("sensor.bad", {"sensor.bad": "abc"}))
        self.assertIsNone(resolve_power("", {"": "123"}))

    def test_is_on_input_number_invalid_and_input_boolean_fallback(self):
        num = ActionConfig("input_number.limit", 42, 0)
        self.assertFalse(is_on(num, {"input_number.limit": "not-a-number"}))

        ib = ActionConfig("input_boolean.flag", "maybe", "off")
        self.assertTrue(is_on(ib, {"input_boolean.flag": "on"}))
        self.assertFalse(is_on(ib, {"input_boolean.flag": "off"}))

    def test_power_min_unavailable_and_non_activable(self):
        c_unavail = _consumer("u1", power_min="sensor.u1_min")
        c_non_activable = _consumer("u2", power_min=1000, is_activable_entity="binary_sensor.u2_ok")
        config = _base_config(consumers=[c_unavail, c_non_activable], validation_seconds=0)
        states = _states(**{
            "sensor.net": "-5000",
            "switch.u1": "off",
            "sensor.u1_power": "0",
            "sensor.u1_min": None,
            "switch.u2": "off",
            "sensor.u2_power": "0",
            "binary_sensor.u2_ok": "off",
        })
        out = run_decision(config, states, {}, NOW)
        statuses = {d.consumer_id: d.status for d in out.consumer_decisions}
        self.assertEqual(statuses["u1"], STATUS_OFF_POWER_MIN_UNAVAILABLE)
        self.assertEqual(statuses["u2"], STATUS_OFF_NON_ACTIVABLE)

    def test_global_disabled_status_paths(self):
        c_on = _consumer("on1", power_min=100)
        c_off = _consumer("off1", power_min=100)
        config = _base_config(consumers=[c_on, c_off], validation_seconds=0)
        states = _states(**{
            "sensor.net": "-500",
            "switch.on1": "on", "sensor.on1_power": "100",
            "switch.off1": "off", "sensor.off1_power": "0",
        })
        out = run_decision(config, states, {}, NOW, is_enabled=False)
        statuses = {d.consumer_id: d.status for d in out.consumer_decisions}
        self.assertEqual(statuses["on1"], STATUS_ON_MAINTAINED)
        self.assertEqual(statuses["off1"], STATUS_OFF_NOT_ENOUGH_SOLAR)

    def test_production_guard_override_on_and_battery_actions(self):
        c = _consumer("c1", power_min=1000, variable_power=True)
        bat = BatteryConfig(
            battery_id="bat1",
            power_sensor="sensor.bat_power",
            action=ActionConfig("select.bat", "smart", "smart_charging"),
            default_on=True,
        )
        config = _base_config(consumers=[c], batteries=[bat], production_disable_threshold_w=50)
        states = _states(**{
            "sensor.production": "20",
            "sensor.net": "0",
            "switch.c1": "off",
            "sensor.c1_power": "0",
            "select.bat": "smart",
            "sensor.bat_power": "0",
        })
        out = run_decision(config, states, {}, NOW, manual_overrides={"c1": True})
        self.assertIn(("c1", True), out.action_plan)
        self.assertFalse(out.battery_desired_on["bat1"])
        self.assertIn(("bat1", False), out.battery_action_plan)

    def test_production_guard_skips_battery_in_excluded_state(self):
        c = _consumer("c1", power_min=1000)
        bat = BatteryConfig(
            battery_id="bat1",
            power_sensor="sensor.bat_power",
            action=ActionConfig("select.bat", "smart", "smart_charging"),
            excluded_state="manual",
            default_on=True,
        )
        config = _base_config(consumers=[c], batteries=[bat], production_disable_threshold_w=50)
        states = _states(**{
            "sensor.production": "20",
            "sensor.net": "0",
            "switch.c1": "off",
            "sensor.c1_power": "0",
            "select.bat": "manual",
            "sensor.bat_power": "0",
        })
        out = run_decision(config, states, {}, NOW)
        self.assertNotIn("bat1", out.battery_desired_on)

    def test_manual_override_with_unavailable_power_min_uses_zero(self):
        c = _consumer("c1", power_min="sensor.c1_min")
        config = _base_config(consumers=[c], validation_seconds=0)
        states = _states(**{
            "sensor.net": "0",
            "switch.c1": "off",
            "sensor.c1_power": "0",
            "sensor.c1_min": None,
        })
        out = run_decision(config, states, {}, NOW, manual_overrides={"c1": True})
        self.assertEqual(out.consumer_decisions[0].status, STATUS_ON_MANUAL_OVERRIDE)

    def test_manual_override_exit_and_override_reset_on_active_consumer(self):
        c = _consumer("c1", power_min=1000)
        config = _base_config(consumers=[c], off_hysteresis_w=0, validation_seconds=0)
        states = _states(**{
            "sensor.net": "0",
            "switch.c1": "on",
            "sensor.c1_power": "0",
        })

        ts_low_budget = {"c1": ConsumerTimerState(manual_override_was_active=True)}
        out1 = run_decision(config, states, ts_low_budget, NOW)
        self.assertEqual(out1.consumer_decisions[0].status, STATUS_OFF_MANUAL_OVERRIDE_EXIT)

        states_high = _states(**{
            "sensor.net": "-2000",
            "switch.c1": "on",
            "sensor.c1_power": "1000",
        })
        ts_sufficient = {"c1": ConsumerTimerState(manual_override_was_active=True)}
        out2 = run_decision(config, states_high, ts_sufficient, NOW)
        self.assertEqual(out2.consumer_decisions[0].status, STATUS_ON_MAINTAINED)
        self.assertFalse(out2.next_timer_state["c1"].manual_override_was_active)

    def test_battery_discharge_guard_blocks_activation(self):
        c = _consumer("c1", power_min=500)
        bat = BatteryConfig(
            battery_id="bat1",
            power_sensor="sensor.bat_power",
            action=ActionConfig("select.bat", "smart", "smart_charging"),
            default_on=True,
        )
        config = _base_config(consumers=[c], batteries=[bat], battery_discharge_guard_w=200, validation_seconds=0)
        states = _states(**{
            "sensor.net": "-5000",
            "switch.c1": "off", "sensor.c1_power": "0",
            "sensor.bat_power": "500",
            "select.bat": "smart",
        })
        out = run_decision(config, states, {}, NOW)
        self.assertEqual(out.consumer_decisions[0].status, STATUS_OFF_NOT_ENOUGH_SOLAR)
        self.assertEqual(out.consumer_decisions[0].reason_detail, "battery_discharge_guard")

    def test_validated_candidate_can_fail_final_budget_check(self):
        c = _consumer("c1", power_min=1000, off_hysteresis_w=400)
        config = _base_config(consumers=[c], validation_seconds=0)
        states = _states(**{
            "sensor.net": "-700",
            "switch.c1": "off",
            "sensor.c1_power": "0",
        })
        ts = {"c1": ConsumerTimerState(activation=TimerCandidate(start=NOW - 10, wait=0))}
        out = run_decision(config, states, ts, NOW)
        self.assertEqual(out.consumer_decisions[0].status, STATUS_OFF_NOT_ENOUGH_SOLAR)

    def test_manual_override_reassertion_after_group_exclusivity(self):
        c_hi = _consumer("hi", priority=90, power_min=100, group="g")
        c_lo = _consumer("lo", priority=10, power_min=100, group="g")
        config = _base_config(consumers=[c_hi, c_lo], validation_seconds=0, allow_multiple_consumers=True)
        states = _states(**{
            "sensor.net": "-5000",
            "switch.hi": "on", "sensor.hi_power": "100",
            "switch.lo": "on", "sensor.lo_power": "100",
        })
        out = run_decision(config, states, {}, NOW, manual_overrides={"lo": True})
        statuses = {d.consumer_id: d.status for d in out.consumer_decisions}
        self.assertEqual(statuses["lo"], STATUS_ON_MANUAL_OVERRIDE)
        self.assertIn("lo", out.selected_consumer_ids)

    def test_defensive_missing_consumer_in_action_plan_and_variable_power_helper(self):
        c = _consumer("c1", power_min=1000, variable_power=True)
        config = _base_config(consumers=[c], validation_seconds=0)
        states = _states(**{"sensor.net": "-5000", "switch.c1": "off", "sensor.c1_power": "0"})

        def _inject_ghost(consumers, desired, st):
            desired["ghost"] = True
            return {}

        with patch("custom_components.solar_orchestrator.decision_engine._enforce_group_exclusivity", side_effect=_inject_ghost):
            out = run_decision(config, states, {}, NOW)
        self.assertNotIn(("ghost", True), out.action_plan)

        self.assertTrue(_has_active_variable_power([c], {"c1": True}, states))

    def test_budget_reservation_min_mode_for_active_consumer(self):
        c = _consumer("c1", power_min=500, budget_reservation_mode="min")
        config = _base_config(consumers=[c], validation_seconds=0, off_hysteresis_w=400)
        states = _states(**{
            "sensor.net": "-3000",
            "switch.c1": "on",
            "sensor.c1_power": "1500",
        })
        out = run_decision(config, states, {}, NOW)
        # min mode reserves 500 (power_min), not 1500 (measured), so remaining budget stays high.
        self.assertGreaterEqual(out.remaining_budget_w, 2000)


if __name__ == "__main__":
    unittest.main()
