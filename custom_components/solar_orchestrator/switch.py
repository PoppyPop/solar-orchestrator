"""Switch platform for Solar Orchestrator.

Provides native toggle switches that live on integration devices:

Manager device:
  - Enabled       – global orchestrator on/off
  - Dry Run       – execute logic but send no actions
  - Debug         – verbose coordinator logging

Consumer device:
  - Manual Override – keep this consumer forced ON regardless of budget

All state is persisted through the coordinator's storage so it survives
restarts without depending on external helper entities.
"""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_CONSUMERS,
    DATA_COORDINATOR,
    DOMAIN,
    ENTITY_CONSUMER_MANUAL_OVERRIDE,
    ENTITY_MANAGER_DEBUG,
    ENTITY_MANAGER_DRY_RUN,
    ENTITY_MANAGER_ENABLED,
)
from .coordinator import SolarOrchestratorCoordinator
from .entity import SolarOrchestratorEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up switch entities from a config entry."""
    coordinator: SolarOrchestratorCoordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]

    entities: list[SolarOrchestratorEntity] = [
        ManagerEnabledSwitch(coordinator, entry),
        ManagerDryRunSwitch(coordinator, entry),
        ManagerDebugSwitch(coordinator, entry),
    ]

    for consumer in entry.options.get(CONF_CONSUMERS, []):
        entities.append(ConsumerManualOverrideSwitch(coordinator, entry, consumer["consumer_id"]))

    async_add_entities(entities)


# ── Base class ─────────────────────────────────────────────────────────────


class _SolarSwitch(SolarOrchestratorEntity, SwitchEntity):
    """Base switch that reads/writes coordinator toggle state."""

    _attr_has_entity_name = True

    @property
    def available(self) -> bool:
        """Available as soon as coordinator has been initialized."""
        return True

    def _coordinator_get(self) -> bool:
        raise NotImplementedError

    async def _coordinator_set(self, value: bool) -> None:
        raise NotImplementedError

    @property
    def is_on(self) -> bool | None:
        return self._coordinator_get()

    async def async_turn_on(self, **kwargs: object) -> None:
        await self._coordinator_set(True)

    async def async_turn_off(self, **kwargs: object) -> None:
        await self._coordinator_set(False)


# ── Manager switches ───────────────────────────────────────────────────────


class _ManagerToggleSwitch(_SolarSwitch):
    """Manager switch shared by enabled, dry-run, and debug toggles."""

    _toggle_key: str

    def _coordinator_get(self) -> bool:
        return self.coordinator.get_toggle(self._toggle_key)

    async def _coordinator_set(self, value: bool) -> None:
        await self.coordinator.async_set_toggle(self._toggle_key, value)


class ManagerEnabledSwitch(_ManagerToggleSwitch):
    """Global orchestrator enable toggle."""

    _attr_translation_key = "manager_enabled"
    _attr_icon = "mdi:power"
    _toggle_key = "enabled"

    def __init__(self, coordinator: SolarOrchestratorCoordinator, entry: ConfigEntry) -> None:
        super().__init__(
            coordinator=coordinator,
            unique_id=f"{entry.entry_id}:manager:{ENTITY_MANAGER_ENABLED}",
            device_info=DeviceInfo(identifiers={(DOMAIN, "manager")}),
        )


class ManagerDryRunSwitch(_ManagerToggleSwitch):
    """Dry-run mode: runs the full decision cycle but sends no service calls."""

    _attr_translation_key = "manager_dry_run"
    _attr_icon = "mdi:test-tube"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _toggle_key = "dry_run"

    def __init__(self, coordinator: SolarOrchestratorCoordinator, entry: ConfigEntry) -> None:
        super().__init__(
            coordinator=coordinator,
            unique_id=f"{entry.entry_id}:manager:{ENTITY_MANAGER_DRY_RUN}",
            device_info=DeviceInfo(identifiers={(DOMAIN, "manager")}),
        )


class ManagerDebugSwitch(_ManagerToggleSwitch):
    """Debug logging toggle."""

    _attr_translation_key = "manager_debug"
    _attr_icon = "mdi:bug"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _toggle_key = "debug"

    def __init__(self, coordinator: SolarOrchestratorCoordinator, entry: ConfigEntry) -> None:
        super().__init__(
            coordinator=coordinator,
            unique_id=f"{entry.entry_id}:manager:{ENTITY_MANAGER_DEBUG}",
            device_info=DeviceInfo(identifiers={(DOMAIN, "manager")}),
        )


# ── Consumer switch ────────────────────────────────────────────────────────


class ConsumerManualOverrideSwitch(_SolarSwitch):
    """Manual override for a single consumer – forces it ON regardless of budget."""

    _attr_translation_key = "consumer_manual_override"
    _attr_icon = "mdi:hand-back-right"

    def __init__(
        self,
        coordinator: SolarOrchestratorCoordinator,
        entry: ConfigEntry,
        consumer_id: str,
    ) -> None:
        self._consumer_id = consumer_id
        super().__init__(
            coordinator=coordinator,
            unique_id=f"{entry.entry_id}:consumer:{consumer_id}:{ENTITY_CONSUMER_MANUAL_OVERRIDE}",
            device_info=DeviceInfo(identifiers={(DOMAIN, f"consumer:{consumer_id}")}),
        )

    def _coordinator_get(self) -> bool:
        return self.coordinator.get_manual_override(self._consumer_id)

    async def _coordinator_set(self, value: bool) -> None:
        await self.coordinator.async_set_manual_override(self._consumer_id, value)
