"""Base entity class for Solar Orchestrator."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import SolarOrchestratorCoordinator


class SolarOrchestratorEntity(CoordinatorEntity[SolarOrchestratorCoordinator]):
    """Base class for all Solar Orchestrator entities."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SolarOrchestratorCoordinator,
        unique_id: str,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = unique_id
        self._attr_device_info = device_info

    @property
    def available(self) -> bool:
        """Mark unavailable when coordinator has no data."""
        return self.coordinator.data is not None and super().available
