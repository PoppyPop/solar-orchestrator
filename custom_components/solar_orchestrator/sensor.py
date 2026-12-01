"""Sensor platform for Solar Orchestrator.

Manager sensors:
  - surplus_distributable  (W)
  - selected_consumers     (JSON array of active consumer IDs)
  - last_decision          (summary string)
  - remaining_budget       (W)

Consumer sensor:
  - status                 (machine-readable status code, see R-ENT-003)
"""

from __future__ import annotations

import json
from typing import Any, ClassVar

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_CONSUMERS,
    DATA_COORDINATOR,
    DOMAIN,
    ENTITY_CONSUMER_STATUS,
    ENTITY_MANAGER_LAST_DECISION,
    ENTITY_MANAGER_REMAINING_BUDGET,
    ENTITY_MANAGER_SELECTED_CONSUMERS,
    ENTITY_MANAGER_SURPLUS,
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
from .coordinator import SolarOrchestratorCoordinator
from .entity import SolarOrchestratorEntity
from .models import ConsumerDecision


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensor entities from a config entry."""
    coordinator: SolarOrchestratorCoordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]

    entities: list[SolarOrchestratorEntity] = [
        ManagerSurplusSensor(coordinator, entry),
        ManagerSelectedConsumersSensor(coordinator, entry),
        ManagerLastDecisionSensor(coordinator, entry),
        ManagerRemainingBudgetSensor(coordinator, entry),
    ]

    for consumer in entry.options.get(CONF_CONSUMERS, []):
        consumer_id = consumer["consumer_id"]
        entities.append(ConsumerStatusSensor(coordinator, entry, consumer_id))

    async_add_entities(entities)


# ── Manager sensors ────────────────────────────────────────────────────────


class _ManagerSensor(SolarOrchestratorEntity, SensorEntity):
    """Base class for manager-level sensors."""

    def __init__(
        self,
        coordinator: SolarOrchestratorCoordinator,
        entry: ConfigEntry,
        entity_key: str,
    ) -> None:
        super().__init__(
            coordinator=coordinator,
            unique_id=f"{entry.entry_id}:manager:{entity_key}",
            device_info=DeviceInfo(
                identifiers={(DOMAIN, "manager")},
            ),
        )


class ManagerSurplusSensor(_ManagerSensor):
    """Distributable solar surplus in Watts (R-ENT-005 / architecture 4.3)."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "manager_surplus"
    _attr_icon = "mdi:solar-power"

    def __init__(self, coordinator: SolarOrchestratorCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, ENTITY_MANAGER_SURPLUS)

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.surplus_w


class ManagerSelectedConsumersSensor(_ManagerSensor):
    """JSON array of currently-selected consumer IDs (R-ENT-002)."""

    _attr_translation_key = "manager_selected_consumers"
    _attr_icon = "mdi:format-list-bulleted"

    def __init__(self, coordinator: SolarOrchestratorCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, ENTITY_MANAGER_SELECTED_CONSUMERS)

    @property
    def native_value(self) -> str:
        if self.coordinator.data is None:
            return "[]"
        return json.dumps(self.coordinator.data.selected_consumer_ids)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {}  # R-ENT-002: no consumer decision statuses as attributes


class ManagerLastDecisionSensor(_ManagerSensor):
    """Summary of the last arbitration cycle."""

    _attr_translation_key = "manager_last_decision"
    _attr_icon = "mdi:timeline-check"

    def __init__(self, coordinator: SolarOrchestratorCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, ENTITY_MANAGER_LAST_DECISION)

    @property
    def native_value(self) -> str:
        if self.coordinator.data is None:
            return "unknown"
        d = self.coordinator.data
        prefix = "[DRY] " if d.is_dry_run else ""
        if d.coordinator_error:
            return f"{prefix}error:{d.coordinator_error}"
        if d.is_production_guard:
            return f"{prefix}production_guard"
        return f"{prefix}ok:{','.join(d.selected_consumer_ids) or 'none'}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self.coordinator.data is None:
            return {}
        d = self.coordinator.data
        return {
            "is_dry_run": d.is_dry_run,
            "is_production_guard": d.is_production_guard,
            "surplus_w": d.surplus_w,
            "remaining_budget_w": d.remaining_budget_w,
            "selected_consumers": d.selected_consumer_ids,
        }


class ManagerRemainingBudgetSensor(_ManagerSensor):
    """Remaining distributable budget after all consumer reservations (R-ENT-005)."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "manager_remaining_budget"
    _attr_icon = "mdi:gauge"

    def __init__(self, coordinator: SolarOrchestratorCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, ENTITY_MANAGER_REMAINING_BUDGET)

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.remaining_budget_w


# ── Consumer sensor ────────────────────────────────────────────────────────


class ConsumerStatusSensor(SolarOrchestratorEntity, SensorEntity):
    """Per-consumer status sensor (R-ENT-003)."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_translation_key = "consumer_status"
    _attr_icon = "mdi:power-plug"
    _attr_options: ClassVar[list[str]] = [
        STATUS_ON_MANUAL_OVERRIDE,
        STATUS_ON_PRODUCTION_GUARD_EXEMPT,
        STATUS_ON_MAINTAINED,
        STATUS_ON_ACTIVATION_VALIDATION,
        STATUS_ON_DEACTIVATION_VALIDATION,
        STATUS_OFF_PRODUCTION_GUARD,
        STATUS_OFF_NON_ACTIVABLE,
        STATUS_OFF_NOT_ENOUGH_SOLAR,
        STATUS_OFF_ACTIVATION_DEFERRED,
        STATUS_OFF_ACTIVATION_VALIDATION,
        STATUS_OFF_GROUP_EXCLUSIVITY,
        STATUS_OFF_VALIDATED_DEACTIVATION,
        STATUS_OFF_MANUAL_OVERRIDE_EXIT,
        STATUS_OFF_POWER_MIN_UNAVAILABLE,
        STATUS_ERROR_SOURCE_UNAVAILABLE,
    ]

    def __init__(
        self,
        coordinator: SolarOrchestratorCoordinator,
        entry: ConfigEntry,
        consumer_id: str,
    ) -> None:
        self._consumer_id = consumer_id
        super().__init__(
            coordinator=coordinator,
            unique_id=f"{entry.entry_id}:consumer:{consumer_id}:{ENTITY_CONSUMER_STATUS}",
            device_info=DeviceInfo(
                identifiers={(DOMAIN, f"consumer:{consumer_id}")},
            ),
        )

    def _get_decision(self) -> ConsumerDecision | None:
        if self.coordinator.data is None:
            return None
        for d in self.coordinator.data.consumer_decisions:
            if d.consumer_id == self._consumer_id:
                return d
        return None

    @property
    def native_value(self) -> str | None:
        d = self._get_decision()
        if d is None:
            return None
        return d.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._get_decision()
        if d is None:
            return {}
        attrs: dict[str, Any] = {
            "priority": d.priority,
            "action_target": d.action_target,
        }
        if d.reason_detail is not None:
            attrs["reason_detail"] = d.reason_detail
        if d.remaining_seconds is not None:
            attrs["remaining_seconds"] = round(d.remaining_seconds)
        return attrs
