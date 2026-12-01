"""Coordinator for Solar Orchestrator.

One coordinator per config entry manages:
- Telemetry refresh every 5 s (surplus sensor)
- Full arbitration every 30 s (or configured cycle_seconds)
- Action execution (service calls)
- Toggle state persistence (enabled, dry_run, debug, manual overrides)
- Timer-state persistence (activation / deactivation candidates)
"""

from __future__ import annotations

import dataclasses
import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    CONF_ACTION_ENTITY_ID,
    CONF_ACTION_VALUE_OFF,
    CONF_ACTION_VALUE_ON,
    CONF_ALLOW_MULTIPLE_CONSUMERS,
    CONF_BATTERIES,
    CONF_BATTERY_ACTION_ENTITY_ID,
    CONF_BATTERY_ACTION_VALUE_OFF,
    CONF_BATTERY_ACTION_VALUE_ON,
    CONF_BATTERY_DEFAULT_ON,
    CONF_BATTERY_DISCHARGE_GUARD_W,
    CONF_BATTERY_EXCLUDED_STATE,
    CONF_BATTERY_ID,
    CONF_BATTERY_POWER_SENSOR,
    CONF_BUDGET_RESERVATION_MODE,
    CONF_CONSUMER_ID,
    CONF_CONSUMER_NAME,
    CONF_CONSUMERS,
    CONF_CYCLE_SECONDS,
    CONF_GROUP,
    CONF_IS_ACTIVABLE_ENTITY,
    CONF_MANAGER_NAME,
    CONF_NET_CONSUMPTION_SENSOR,
    CONF_OFF_HYSTERESIS_W,
    CONF_POWER_MIN_W,
    CONF_POWER_MIN_W_ENTITY,
    CONF_POWER_SENSOR,
    CONF_PRIORITY,
    CONF_PRODUCTION_DISABLE_THRESHOLD_W,
    CONF_PRODUCTION_SENSOR,
    CONF_VALIDATION_SECONDS,
    CONF_VARIABLE_POWER,
    DEFAULT_ALLOW_MULTIPLE_CONSUMERS,
    DEFAULT_BATTERY_DISCHARGE_GUARD_W,
    DEFAULT_BUDGET_RESERVATION_MODE,
    DEFAULT_CYCLE_SECONDS,
    DEFAULT_OFF_HYSTERESIS_W,
    DEFAULT_PRODUCTION_DISABLE_THRESHOLD_W,
    DEFAULT_TELEMETRY_SECONDS,
    DEFAULT_VALIDATION_SECONDS,
    DOMAIN,
    STORAGE_KEY,
    STORAGE_VERSION,
    SUPPORTED_ACTION_DOMAINS,
)
from .decision_engine import compute_surplus, parse_bool_like, run_decision
from .models import (
    ActionConfig,
    BatteryConfig,
    ConsumerConfig,
    ConsumerTimerState,
    DecisionOutput,
    ManagerConfig,
    TimerCandidate,
)

_LOGGER = logging.getLogger(__name__)

_UNAVAIL_STATES = frozenset({STATE_UNAVAILABLE, STATE_UNKNOWN, None})


def build_manager_config(entry: ConfigEntry) -> ManagerConfig:
    """Build a ManagerConfig snapshot from the config entry."""
    data = entry.data
    opts = entry.options

    consumers: list[ConsumerConfig] = []
    for c in opts.get(CONF_CONSUMERS, []):
        raw_power_min = c.get(CONF_POWER_MIN_W_ENTITY) or c.get(CONF_POWER_MIN_W, 0)
        try:
            if isinstance(raw_power_min, str):
                raw_power_min = float(raw_power_min)
        except ValueError, TypeError:
            pass

        action = ActionConfig(
            entity_id=c[CONF_ACTION_ENTITY_ID],
            value_on=c[CONF_ACTION_VALUE_ON],
            value_off=c[CONF_ACTION_VALUE_OFF],
        )
        consumers.append(
            ConsumerConfig(
                consumer_id=c[CONF_CONSUMER_ID],
                name=c.get(CONF_CONSUMER_NAME, c[CONF_CONSUMER_ID]),
                priority=c.get(CONF_PRIORITY, 50),
                power_sensor=c[CONF_POWER_SENSOR],
                power_min_w=raw_power_min,
                action=action,
                group=c.get(CONF_GROUP) or None,
                is_activable_entity=c.get(CONF_IS_ACTIVABLE_ENTITY) or None,
                variable_power=bool(c.get(CONF_VARIABLE_POWER, False)),
                validation_seconds=c.get(CONF_VALIDATION_SECONDS),
                off_hysteresis_w=c.get(CONF_OFF_HYSTERESIS_W),
                budget_reservation_mode=c.get(CONF_BUDGET_RESERVATION_MODE) or None,
            )
        )

    batteries: list[BatteryConfig] = []
    for b in opts.get(CONF_BATTERIES, []):
        bat_action = ActionConfig(
            entity_id=b[CONF_BATTERY_ACTION_ENTITY_ID],
            value_on=b[CONF_BATTERY_ACTION_VALUE_ON],
            value_off=b[CONF_BATTERY_ACTION_VALUE_OFF],
        )
        batteries.append(
            BatteryConfig(
                battery_id=b[CONF_BATTERY_ID],
                power_sensor=b[CONF_BATTERY_POWER_SENSOR],
                action=bat_action,
                excluded_state=b.get(CONF_BATTERY_EXCLUDED_STATE) or None,
                default_on=bool(b.get(CONF_BATTERY_DEFAULT_ON, True)),
            )
        )

    return ManagerConfig(
        name=data.get(CONF_MANAGER_NAME, "Solar Orchestrator"),
        production_sensor=opts[CONF_PRODUCTION_SENSOR],
        net_consumption_sensor=opts[CONF_NET_CONSUMPTION_SENSOR],
        cycle_seconds=int(opts.get(CONF_CYCLE_SECONDS, DEFAULT_CYCLE_SECONDS)),
        validation_seconds=float(
            opts.get(CONF_VALIDATION_SECONDS, DEFAULT_VALIDATION_SECONDS)
        ),
        off_hysteresis_w=float(
            opts.get(CONF_OFF_HYSTERESIS_W, DEFAULT_OFF_HYSTERESIS_W)
        ),
        battery_discharge_guard_w=float(
            opts.get(CONF_BATTERY_DISCHARGE_GUARD_W, DEFAULT_BATTERY_DISCHARGE_GUARD_W)
        ),
        budget_reservation_mode=opts.get(
            CONF_BUDGET_RESERVATION_MODE, DEFAULT_BUDGET_RESERVATION_MODE
        ),
        allow_multiple_consumers=bool(
            opts.get(CONF_ALLOW_MULTIPLE_CONSUMERS, DEFAULT_ALLOW_MULTIPLE_CONSUMERS)
        ),
        production_disable_threshold_w=float(
            opts.get(
                CONF_PRODUCTION_DISABLE_THRESHOLD_W,
                DEFAULT_PRODUCTION_DISABLE_THRESHOLD_W,
            )
        ),
        consumers=consumers,
        batteries=batteries,
    )


def _serialize_state(
    timer_state: dict[str, ConsumerTimerState],
    toggles: dict[str, Any],
) -> dict:
    timers: dict = {}
    for cid, s in timer_state.items():
        entry: dict[str, Any] = {
            "manual_override_was_active": s.manual_override_was_active,
        }
        if s.activation:
            entry["activation"] = {
                "start": s.activation.start,
                "wait": s.activation.wait,
            }
        if s.deactivation:
            entry["deactivation"] = {
                "start": s.deactivation.start,
                "wait": s.deactivation.wait,
            }
        if s.last_activated is not None:
            entry["last_activated"] = s.last_activated
        timers[cid] = entry
    return {"timers": timers, "toggles": toggles}


def _deserialize_timer_state(raw: dict) -> dict[str, ConsumerTimerState]:
    out: dict[str, ConsumerTimerState] = {}
    for cid, entry in raw.items():
        act = entry.get("activation")
        deact = entry.get("deactivation")
        out[cid] = ConsumerTimerState(
            activation=TimerCandidate(
                start=float(act["start"]), wait=float(act["wait"])
            )
            if act
            else None,
            deactivation=TimerCandidate(
                start=float(deact["start"]), wait=float(deact["wait"])
            )
            if deact
            else None,
            last_activated=entry.get("last_activated"),
            manual_override_was_active=bool(
                entry.get("manual_override_was_active", False)
            ),
        )
    return out


class SolarOrchestratorCoordinator(DataUpdateCoordinator[DecisionOutput]):
    """Coordinator managing telemetry and arbitration cycles."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.config = build_manager_config(entry)
        self._store: Store = Store(
            hass, STORAGE_VERSION, f"{STORAGE_KEY}_{entry.entry_id}"
        )
        self._timer_state: dict[str, ConsumerTimerState] = {}
        self._toggles: dict[str, Any] = {
            "enabled": True,
            "dry_run": False,
            "debug": False,
            "manual_overrides": {},
        }
        self._last_arbitration: float = 0.0
        self._telemetry_cycle = DEFAULT_TELEMETRY_SECONDS
        self._arbitration_cycle = self.config.cycle_seconds

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=self._telemetry_cycle),
        )

    # ── Toggle state API (used by switch entities) ─────────────────────────

    def get_toggle(self, key: str) -> bool:
        """Return the current value of a manager toggle (enabled/dry_run/debug)."""
        return bool(self._toggles.get(key, key == "enabled"))

    async def async_set_toggle(self, key: str, value: bool) -> None:
        """Set a manager toggle and persist + refresh."""
        self._toggles[key] = value
        await self._async_save_state()
        await self.async_refresh()

    def get_manual_override(self, consumer_id: str) -> bool:
        """Return the current manual-override state for a consumer."""
        return bool(self._toggles.get("manual_overrides", {}).get(consumer_id, False))

    async def async_set_manual_override(self, consumer_id: str, value: bool) -> None:
        """Set a consumer manual-override state and persist + refresh."""
        self._toggles.setdefault("manual_overrides", {})[consumer_id] = value
        await self._async_save_state()
        await self.async_refresh()

    # ── Storage ────────────────────────────────────────────────────────────

    async def async_load_state(self) -> None:
        """Load persisted timer and toggle state from storage."""
        raw = await self._store.async_load()
        if not isinstance(raw, dict):
            return

        valid_ids = {c.consumer_id for c in self.config.consumers}

        # Timer state (may be top-level dict for backward compat)
        timer_raw = raw.get("timers", raw if "timers" not in raw else {})
        self._timer_state = {
            cid: ts
            for cid, ts in _deserialize_timer_state(timer_raw).items()
            if cid in valid_ids
        }

        # Toggle state
        stored_toggles = raw.get("toggles", {})
        self._toggles = {
            "enabled": bool(stored_toggles.get("enabled", True)),
            "dry_run": bool(stored_toggles.get("dry_run", False)),
            "debug": bool(stored_toggles.get("debug", False)),
            "manual_overrides": {
                cid: bool(v)
                for cid, v in stored_toggles.get("manual_overrides", {}).items()
                if cid in valid_ids
            },
        }

    # Keep old name for callers that use the previous API
    async def async_load_timer_state(self) -> None:
        await self.async_load_state()

    async def _async_save_state(self) -> None:
        await self._store.async_save(_serialize_state(self._timer_state, self._toggles))

    # ── State gathering ────────────────────────────────────────────────────

    def _gather_states(self) -> dict[str, str | None]:
        """Snapshot all relevant entity states from HA."""
        states: dict[str, str | None] = {}
        entity_ids: set[str] = {
            self.config.production_sensor,
            self.config.net_consumption_sensor,
        }
        for c in self.config.consumers:
            entity_ids.update(
                filter(
                    None,
                    [
                        c.power_sensor,
                        c.action.entity_id,
                        c.is_activable_entity,
                        c.power_min_w if isinstance(c.power_min_w, str) else None,
                    ],
                )
            )
        for b in self.config.batteries:
            entity_ids.update([b.power_sensor, b.action.entity_id])

        for eid in entity_ids:
            if not eid:
                continue
            state_obj = self.hass.states.get(eid)
            if state_obj is None or state_obj.state in (
                STATE_UNAVAILABLE,
                STATE_UNKNOWN,
            ):
                states[eid] = None
            else:
                states[eid] = state_obj.state

        return states

    # ── Main update loop ───────────────────────────────────────────────────

    async def _async_update_data(self) -> DecisionOutput:
        """Called every telemetry_cycle seconds. Runs arbitration every cycle_seconds.

        Surplus is always recomputed from current net consumption so it reflects
        real-time production even when the arbitration path (e.g. production guard)
        would otherwise freeze it at 0 W.  This mirrors the original Pyscript design
        that had a dedicated 5-second surplus cycle independent of the 30-second
        decision cycle.
        """
        self.config = build_manager_config(self.entry)
        states = self._gather_states()
        now = time.monotonic()

        should_arbitrate = (now - self._last_arbitration) >= self._arbitration_cycle

        if should_arbitrate or self.data is None:
            self._last_arbitration = now
            output = run_decision(
                self.config,
                states,
                self._timer_state,
                now,
                is_enabled=self.get_toggle("enabled"),
                is_dry_run=self.get_toggle("dry_run"),
                manual_overrides=dict(self._toggles.get("manual_overrides", {})),
            )
            self._timer_state = output.next_timer_state
            await self._async_save_state()
            await self._async_apply_actions(output, states)
            base = output
        else:
            base = self.data

        # Always refresh surplus from live net-consumption every tick so the sensor
        # stays current regardless of which path ran above.
        net = states.get(self.config.net_consumption_sensor)
        if net not in _UNAVAIL_STATES:
            try:
                surplus, _, _ = compute_surplus(
                    self.config.consumers,
                    self.config.batteries,
                    float(net),  # type: ignore[arg-type]
                    states,
                )
                return dataclasses.replace(base, surplus_w=surplus)
            except ValueError, TypeError:
                pass
        return base

    async def _async_apply_actions(
        self,
        output: DecisionOutput,
        states: dict[str, str | None],
    ) -> None:
        """Execute all action changes from the decision output."""
        if output.is_dry_run:
            return

        cid_to_consumer = {c.consumer_id: c for c in self.config.consumers}
        for cid, turn_on in output.action_plan:
            consumer = cid_to_consumer.get(cid)
            if consumer is None:
                continue
            await self._async_call_action(consumer.action, turn_on)

        bid_to_battery = {b.battery_id: b for b in self.config.batteries}
        for bid, turn_on in output.battery_action_plan:
            battery = bid_to_battery.get(bid)
            if battery is None:
                continue
            await self._async_call_action(battery.action, turn_on)

    async def _async_call_action(self, action: ActionConfig, turn_on: bool) -> None:
        """Call the HA service for a single action."""
        domain = action.entity_id.split(".", 1)[0] if "." in action.entity_id else ""
        if domain not in SUPPORTED_ACTION_DOMAINS:
            _LOGGER.warning(
                "Unsupported action domain '%s' for %s", domain, action.entity_id
            )
            return

        try:
            if domain == "switch":
                await self.hass.services.async_call(
                    "switch",
                    "turn_on" if turn_on else "turn_off",
                    {"entity_id": action.entity_id},
                    blocking=True,
                )
            elif domain == "select":
                value = str(action.value_on if turn_on else action.value_off)
                await self.hass.services.async_call(
                    "select",
                    "select_option",
                    {"entity_id": action.entity_id, "option": value},
                    blocking=True,
                )
            elif domain == "input_number":
                value = float(action.value_on if turn_on else action.value_off)
                await self.hass.services.async_call(
                    "input_number",
                    "set_value",
                    {"entity_id": action.entity_id, "value": value},
                    blocking=True,
                )
            elif domain == "input_boolean":
                value_on = parse_bool_like(action.value_on)
                value_off = parse_bool_like(action.value_off)
                if value_on is None or value_off is None:
                    _LOGGER.error(
                        "Invalid input_boolean action values for %s (value_on=%r, value_off=%r)",
                        action.entity_id,
                        action.value_on,
                        action.value_off,
                    )
                    return
                if value_on == value_off:
                    _LOGGER.error(
                        "Ambiguous input_boolean action values for %s: value_on and value_off resolve to %s",
                        action.entity_id,
                        value_on,
                    )
                    return
                value = value_on if turn_on else value_off
                await self.hass.services.async_call(
                    "input_boolean",
                    "turn_on" if value else "turn_off",
                    {"entity_id": action.entity_id},
                    blocking=True,
                )
            elif domain == "script":
                await self.hass.services.async_call(
                    "script",
                    "turn_on" if turn_on else "turn_off",
                    {"entity_id": action.entity_id},
                    blocking=True,
                )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.error(
                "Failed to call action on %s (turn_on=%s): %s",
                action.entity_id,
                turn_on,
                exc,
            )
