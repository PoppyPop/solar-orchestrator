"""Helper entity management for Solar Orchestrator.

Handles creation and verification of helper entities required by the integration.
Creation is attempted via HA's internal storage collection API (the same path used
by the UI) so no .storage file is touched directly.

Supported entity domains
------------------------
input_boolean / input_number / input_select / input_text
    These legacy helper domains all expose a DictStorageCollectionWebsocket and
    support programmatic creation via their ``{domain}/create`` websocket handler.

switch / number / select / text  (modern HA helper domains)
    These domains do not expose a storage-collection creation API.  Entities in
    these domains must exist before the integration starts; if they are absent the
    integration raises a Repair issue instead of trying to create them.
"""

from __future__ import annotations

import logging

from homeassistant.components.websocket_api import DOMAIN as WS_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Domains that expose a DictStorageCollectionWebsocket and support
# programmatic creation via ``{domain}/create``.
_CREATABLE_DOMAINS = frozenset(
    {"input_boolean", "input_number", "input_select", "input_text", "input_datetime", "input_button"}
)


def _entity_domain(entity_id: str) -> str:
    return entity_id.split(".", 1)[0] if "." in entity_id else ""


async def async_ensure_helper(
    hass: HomeAssistant,
    entity_id: str,
    name: str,
    extra_fields: dict | None = None,
) -> bool:
    """Ensure a helper entity exists, creating it via HA's storage API if absent.

    Works for any ``input_*`` domain.  For modern domains (switch, number, …)
    it only checks existence — creation must be done by the user.

    Returns True when the entity exists (or was successfully created).
    """
    if hass.states.get(entity_id) is not None:
        return True

    domain = _entity_domain(entity_id)

    if domain not in _CREATABLE_DOMAINS:
        _LOGGER.debug(
            "Domain '%s' does not support programmatic creation; entity %s must exist",
            domain,
            entity_id,
        )
        return False

    # Ensure the integration is loaded so its websocket handlers are registered.
    await hass.async_ensure_loaded(domain)

    object_id = entity_id.removeprefix(f"{domain}.")

    # Access the storage collection via the registered websocket handler.
    # DictStorageCollectionWebsocket stores self.storage_collection;
    # functools.wraps preserves __wrapped__ through each decorator layer.
    ws_handlers: dict = hass.data.get(WS_DOMAIN, {})
    handler_info = ws_handlers.get(f"{domain}/create")
    if handler_info is not None:
        handler, _ = handler_info
        unwrapped = handler
        for _ in range(4):
            inner = getattr(unwrapped, "__wrapped__", None)
            if inner is None:
                break
            unwrapped = inner
        ws_obj = getattr(unwrapped, "__self__", None)
        collection = getattr(ws_obj, "storage_collection", None)
        if collection is not None:
            item: dict = {"id": object_id, "name": name, **(extra_fields or {})}
            try:
                await collection.async_create_item(item)
                _LOGGER.debug("Created %s helper %s", domain, entity_id)
                return True
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "Could not create %s helper %s via storage API: %s",
                    domain,
                    entity_id,
                    exc,
                )

    _LOGGER.warning("Could not create helper %s – create it manually", entity_id)
    return False


async def async_verify_helper(
    hass: HomeAssistant,
    entity_id: str,
    name: str,
    entry_id: str,
    extra_fields: dict | None = None,
) -> bool:
    """Verify a helper exists, attempt creation if absent, raise a Repair issue on failure."""
    if hass.states.get(entity_id) is not None:
        return True

    created = await async_ensure_helper(hass, entity_id, name, extra_fields)
    if created:
        return True

    domain = _entity_domain(entity_id)
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"missing_helper_{entity_id.replace('.', '_')}",
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="missing_helper",
        translation_placeholders={"entity_id": entity_id, "name": name, "domain": domain},
    )
    return False


def async_associate_entity_with_device(
    hass: HomeAssistant,
    entity_id: str,
    device_id: str,
    config_entry_id: str,
) -> None:
    """Associate a helper entity with a device in the entity registry."""
    registry = er.async_get(hass)
    entry = registry.async_get(entity_id)
    if entry is None:
        return
    if entry.device_id == device_id:
        return
    registry.async_update_entity(entity_id, device_id=device_id)
