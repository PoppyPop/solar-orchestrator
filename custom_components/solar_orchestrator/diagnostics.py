"""Diagnostics support for Solar Orchestrator."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    DATA_COORDINATOR,
    DOMAIN,
)
from .coordinator import SolarOrchestratorCoordinator


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics for the config entry."""
    coordinator: SolarOrchestratorCoordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
    cfg = coordinator.config

    helpers = {
        "enabled": {
            "entity_id": cfg.enabled_entity,
            "state": _safe_state(hass, cfg.enabled_entity),
        },
        "dry_run": {
            "entity_id": cfg.dry_run_entity,
            "state": _safe_state(hass, cfg.dry_run_entity),
        },
        "debug": {
            "entity_id": cfg.debug_entity,
            "state": _safe_state(hass, cfg.debug_entity),
        },
    }

    consumers_diag = []
    for c in cfg.consumers:
        override_entity = c.manual_override_entity or f"input_boolean.{c.consumer_id}_manual_override"
        consumers_diag.append({
            "consumer_id": c.consumer_id,
            "name": c.name,
            "priority": c.priority,
            "group": c.group,
            "variable_power": c.variable_power,
            "action_entity": c.action.entity_id,
            "action_entity_available": _safe_state(hass, c.action.entity_id) is not None,
            "power_sensor_available": _safe_state(hass, c.power_sensor) is not None,
            "manual_override_entity": override_entity,
            "manual_override_state": _safe_state(hass, override_entity),
            "timer_state": _timer_state_diag(coordinator, c.consumer_id),
        })

    decision_diag: dict[str, Any] = {}
    if coordinator.data is not None:
        d = coordinator.data
        decision_diag = {
            "surplus_w": d.surplus_w,
            "remaining_budget_w": d.remaining_budget_w,
            "selected_consumers": d.selected_consumer_ids,
            "is_dry_run": d.is_dry_run,
            "is_production_guard": d.is_production_guard,
            "coordinator_error": d.coordinator_error,
            "consumer_statuses": {
                dec.consumer_id: dec.status
                for dec in d.consumer_decisions
            },
        }

    return {
        "entry_id": entry.entry_id,
        "version": entry.version,
        "config": {
            "name": cfg.name,
            "production_sensor": cfg.production_sensor,
            "net_consumption_sensor": cfg.net_consumption_sensor,
            "cycle_seconds": cfg.cycle_seconds,
            "validation_seconds": cfg.validation_seconds,
            "off_hysteresis_w": cfg.off_hysteresis_w,
            "budget_reservation_mode": cfg.budget_reservation_mode,
            "allow_multiple_consumers": cfg.allow_multiple_consumers,
            "production_disable_threshold_w": cfg.production_disable_threshold_w,
        },
        "helpers": helpers,
        "source_states": {
            "production": _safe_state(hass, cfg.production_sensor),
            "net_consumption": _safe_state(hass, cfg.net_consumption_sensor),
        },
        "consumers": consumers_diag,
        "last_decision": decision_diag,
    }


def _safe_state(hass: HomeAssistant, entity_id: str | None) -> str | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    return state.state if state else None


def _timer_state_diag(
    coordinator: SolarOrchestratorCoordinator,
    consumer_id: str,
) -> dict[str, Any]:
    ts = coordinator._timer_state.get(consumer_id)
    if ts is None:
        return {}
    out: dict[str, Any] = {
        "manual_override_was_active": ts.manual_override_was_active,
    }
    if ts.activation:
        out["activation"] = {"start": ts.activation.start, "wait": ts.activation.wait}
    if ts.deactivation:
        out["deactivation"] = {"start": ts.deactivation.start, "wait": ts.deactivation.wait}
    if ts.last_activated is not None:
        out["last_activated"] = ts.last_activated
    return out
