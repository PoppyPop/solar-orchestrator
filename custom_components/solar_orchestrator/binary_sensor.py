"""Binary sensor platform for Solar Orchestrator.

Provides the Manager health binary sensor (R-ENT-004).
"""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DATA_COORDINATOR, DOMAIN, ENTITY_MANAGER_HEALTH
from .coordinator import SolarOrchestratorCoordinator
from .entity import SolarOrchestratorEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensor entities from a config entry."""
    coordinator: SolarOrchestratorCoordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
    async_add_entities([ManagerHealthBinarySensor(coordinator, entry)])


class ManagerHealthBinarySensor(SolarOrchestratorEntity, BinarySensorEntity):
    """Represents the operational health of the Solar Orchestrator manager.

    ON when all critical sources are readable and a decision cycle completed.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "manager_health"

    def __init__(
        self,
        coordinator: SolarOrchestratorCoordinator,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator=coordinator,
            unique_id=f"{entry.entry_id}:manager:{ENTITY_MANAGER_HEALTH}",
            device_info=DeviceInfo(
                identifiers={(DOMAIN, "manager")},
            ),
        )

    @property
    def is_on(self) -> bool | None:
        """Return True (problem) when manager health is degraded.

        Device class PROBLEM: True = there is a problem, False = healthy.
        We invert: healthy coordinator (data present, no error) → False (no problem).
        """
        if self.coordinator.data is None:
            return True
        return bool(self.coordinator.data.coordinator_error)
