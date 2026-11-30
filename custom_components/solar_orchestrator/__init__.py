"""The Solar Orchestrator integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .config_flow import SolarOrchestratorOptionsFlow as SolarOrchestratorOptionsFlow
from .const import (
    CONF_CONSUMER_ID,
    CONF_CONSUMER_NAME,
    CONF_CONSUMERS,
    CONF_MANAGER_NAME,
    DATA_COORDINATOR,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import SolarOrchestratorCoordinator

_LOGGER = logging.getLogger(__name__)

type SolarOrchestratorConfig = dict[str, object]


async def async_setup(hass: HomeAssistant, config: SolarOrchestratorConfig) -> bool:
    """Set up the Solar Orchestrator integration."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Solar Orchestrator from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    coordinator = SolarOrchestratorCoordinator(hass, entry)
    await coordinator.async_load_timer_state()

    # Perform first refresh to populate data before entities subscribe
    await coordinator.async_config_entry_first_refresh()

    hass.data[DOMAIN][entry.entry_id] = {DATA_COORDINATOR: coordinator}

    # ── Register devices ──────────────────────────────────────────────────
    dev_registry = dr.async_get(hass)
    dev_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "manager")},
        name=entry.data.get(CONF_MANAGER_NAME, "Solar Orchestrator"),
        manufacturer="Solar Orchestrator",
        model="Solar Surplus Manager",
    )

    for consumer in entry.options.get(CONF_CONSUMERS, []):
        cid = consumer[CONF_CONSUMER_ID]
        dev_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"consumer:{cid}")},
            name=consumer.get(CONF_CONSUMER_NAME, cid),
            manufacturer="Solar Orchestrator",
            model="Consumer",
        )

    # ── Forward entity setup to platforms (includes switch platform) ──────
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update: reload the entry."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    device_entry: dr.DeviceEntry,
) -> bool:
    """Handle device removal requests (R-IDENT-002, R-IDENT-004)."""
    if (DOMAIN, "manager") in device_entry.identifiers:
        return False

    for domain, identifier in device_entry.identifiers:
        if domain == DOMAIN and identifier.startswith("consumer:"):
            consumer_id = identifier.removeprefix("consumer:")
            await _async_remove_consumer(hass, config_entry, consumer_id)
            return True

    return True


async def _async_remove_consumer(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    consumer_id: str,
) -> None:
    """Clean up a removed consumer device (R-IDENT-004)."""
    opts = dict(config_entry.options)
    consumers = [c for c in opts.get(CONF_CONSUMERS, []) if c[CONF_CONSUMER_ID] != consumer_id]
    opts[CONF_CONSUMERS] = consumers
    hass.config_entries.async_update_entry(config_entry, options=opts)

    # Clean up persisted timer and override state
    coordinator: SolarOrchestratorCoordinator | None = (
        hass.data.get(DOMAIN, {}).get(config_entry.entry_id, {}).get(DATA_COORDINATOR)
    )
    if coordinator is not None:
        coordinator._timer_state.pop(consumer_id, None)
        coordinator._toggles.get("manual_overrides", {}).pop(consumer_id, None)
        await coordinator._async_save_state()

