"""Config flow for Solar Orchestrator."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import (
    BUDGET_MODES,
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
    DEFAULT_MANAGER_NAME,
    DEFAULT_OFF_HYSTERESIS_W,
    DEFAULT_PRIORITY,
    DEFAULT_PRODUCTION_DISABLE_THRESHOLD_W,
    DEFAULT_VALIDATION_SECONDS,
    DOMAIN,
    SUPPORTED_ACTION_DOMAINS,
)

_CONSUMER_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _entity_selector(domain: str | None = None) -> selector.EntitySelector:
    if domain:
        return selector.EntitySelector(selector.EntitySelectorConfig(domain=domain))
    return selector.EntitySelector()


def _power_sensor_selector() -> selector.EntitySelector:
    """Sensor entity filtered to device_class=power (W, kW, mW …)."""
    return selector.EntitySelector(
        selector.EntitySelectorConfig(
            filter=[
                selector.EntityWithDeviceFilterSelectorConfig(
                    domain="sensor", device_class="power"
                ),
                selector.EntityWithDeviceFilterSelectorConfig(
                    domain="input_number", device_class="power"
                ),
            ]
        )
    )


def _power_min_entity_selector() -> selector.EntitySelector:
    """input_number or number entity that provides a power minimum value."""
    return selector.EntitySelector(
        selector.EntitySelectorConfig(
            filter=[
                selector.EntityWithDeviceFilterSelectorConfig(domain="input_number"),
                selector.EntityWithDeviceFilterSelectorConfig(domain="number"),
            ]
        )
    )


def _action_entity_selector() -> selector.EntitySelector:
    """Entity limited to the domains the action executor supports."""
    return selector.EntitySelector(
        selector.EntitySelectorConfig(
            filter=[
                selector.EntityWithDeviceFilterSelectorConfig(domain="switch"),
                selector.EntityWithDeviceFilterSelectorConfig(domain="select"),
                selector.EntityWithDeviceFilterSelectorConfig(domain="input_number"),
                selector.EntityWithDeviceFilterSelectorConfig(domain="input_boolean"),
                selector.EntityWithDeviceFilterSelectorConfig(domain="script"),
            ]
        )
    )


def _activability_entity_selector() -> selector.EntitySelector:
    """Boolean-like entity for activability checks."""
    return selector.EntitySelector(
        selector.EntitySelectorConfig(
            filter=[
                selector.EntityWithDeviceFilterSelectorConfig(domain="binary_sensor"),
                selector.EntityWithDeviceFilterSelectorConfig(domain="input_boolean"),
                selector.EntityWithDeviceFilterSelectorConfig(domain="switch"),
            ]
        )
    )


def _number_selector(
    min_val: float = 0,
    max_val: float = 100000,
    unit: str = "",
    mode: str = "box",
    step: float = 1,
) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=min_val,
            max=max_val,
            unit_of_measurement=unit,
            mode=selector.NumberSelectorMode(mode),
            step=step,
        )
    )


def _select_selector(options: list[str]) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options, mode=selector.SelectSelectorMode.DROPDOWN
        )
    )


def _opt_entity(key: str, defaults: dict) -> vol.Optional:
    """Return vol.Optional for an entity selector field.

    Sets ``default`` only when an existing entity ID is already configured.
    An empty default (`""`) causes EntitySelector to raise "not a valid entity
    ID", so we omit it entirely when there is no prior value — letting the
    field submit nothing (key absent) rather than an empty string.
    """
    value = defaults.get(key)
    if value and isinstance(value, str):
        return vol.Optional(key, default=value)
    return vol.Optional(key)


# ── Schema builders ────────────────────────────────────────────────────────


def _manager_sources_schema(defaults: dict) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_MANAGER_NAME,
                default=defaults.get(CONF_MANAGER_NAME, DEFAULT_MANAGER_NAME),
            ): selector.TextSelector(),
            vol.Required(
                CONF_PRODUCTION_SENSOR,
                default=defaults.get(CONF_PRODUCTION_SENSOR, ""),
            ): _power_sensor_selector(),
            vol.Required(
                CONF_NET_CONSUMPTION_SENSOR,
                default=defaults.get(CONF_NET_CONSUMPTION_SENSOR, ""),
            ): _power_sensor_selector(),
        }
    )


def _global_options_schema(defaults: dict) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_CYCLE_SECONDS,
                default=defaults.get(CONF_CYCLE_SECONDS, DEFAULT_CYCLE_SECONDS),
            ): _number_selector(5, 3600, "s"),
            vol.Required(
                CONF_VALIDATION_SECONDS,
                default=defaults.get(
                    CONF_VALIDATION_SECONDS, DEFAULT_VALIDATION_SECONDS
                ),
            ): _number_selector(0, 86400, "s"),
            vol.Required(
                CONF_OFF_HYSTERESIS_W,
                default=defaults.get(CONF_OFF_HYSTERESIS_W, DEFAULT_OFF_HYSTERESIS_W),
            ): _number_selector(0, 10000, "W"),
            vol.Required(
                CONF_BATTERY_DISCHARGE_GUARD_W,
                default=defaults.get(
                    CONF_BATTERY_DISCHARGE_GUARD_W, DEFAULT_BATTERY_DISCHARGE_GUARD_W
                ),
            ): _number_selector(0, 10000, "W"),
            vol.Required(
                CONF_BUDGET_RESERVATION_MODE,
                default=defaults.get(
                    CONF_BUDGET_RESERVATION_MODE, DEFAULT_BUDGET_RESERVATION_MODE
                ),
            ): _select_selector(BUDGET_MODES),
            vol.Required(
                CONF_ALLOW_MULTIPLE_CONSUMERS,
                default=defaults.get(
                    CONF_ALLOW_MULTIPLE_CONSUMERS, DEFAULT_ALLOW_MULTIPLE_CONSUMERS
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_PRODUCTION_DISABLE_THRESHOLD_W,
                default=defaults.get(
                    CONF_PRODUCTION_DISABLE_THRESHOLD_W,
                    DEFAULT_PRODUCTION_DISABLE_THRESHOLD_W,
                ),
            ): _number_selector(0, 10000, "W"),
        }
    )


def _consumer_schema(defaults: dict, is_new: bool = True) -> vol.Schema:
    schema: dict = {}
    if is_new:
        schema[
            vol.Required(CONF_CONSUMER_ID, default=defaults.get(CONF_CONSUMER_ID, ""))
        ] = selector.TextSelector()
    schema.update(
        {
            vol.Required(
                CONF_CONSUMER_NAME, default=defaults.get(CONF_CONSUMER_NAME, "")
            ): selector.TextSelector(),
            vol.Required(
                CONF_PRIORITY, default=defaults.get(CONF_PRIORITY, DEFAULT_PRIORITY)
            ): _number_selector(0, 1000),
            vol.Required(
                CONF_POWER_SENSOR, default=defaults.get(CONF_POWER_SENSOR, "")
            ): _power_sensor_selector(),
            vol.Optional(
                CONF_POWER_MIN_W, default=defaults.get(CONF_POWER_MIN_W, 0)
            ): _number_selector(0, 100000, "W"),
            _opt_entity(CONF_POWER_MIN_W_ENTITY, defaults): _power_min_entity_selector(),
            vol.Required(
                CONF_ACTION_ENTITY_ID, default=defaults.get(CONF_ACTION_ENTITY_ID, "")
            ): _action_entity_selector(),
            vol.Required(
                CONF_ACTION_VALUE_ON, default=defaults.get(CONF_ACTION_VALUE_ON, "on")
            ): selector.TextSelector(),
            vol.Required(
                CONF_ACTION_VALUE_OFF,
                default=defaults.get(CONF_ACTION_VALUE_OFF, "off"),
            ): selector.TextSelector(),
            vol.Optional(
                CONF_GROUP, default=defaults.get(CONF_GROUP, "")
            ): selector.TextSelector(),
            _opt_entity(CONF_IS_ACTIVABLE_ENTITY, defaults): _activability_entity_selector(),
            vol.Required(
                CONF_VARIABLE_POWER, default=defaults.get(CONF_VARIABLE_POWER, False)
            ): selector.BooleanSelector(),
            vol.Optional(CONF_VALIDATION_SECONDS): _number_selector(0, 86400, "s"),
            vol.Optional(CONF_OFF_HYSTERESIS_W): _number_selector(0, 10000, "W"),
            vol.Optional(
                CONF_BUDGET_RESERVATION_MODE,
                default=defaults.get(CONF_BUDGET_RESERVATION_MODE, ""),
            ): _select_selector(["", *BUDGET_MODES]),
        }
    )
    return vol.Schema(schema)


def _battery_schema(defaults: dict, is_new: bool = True) -> vol.Schema:
    schema: dict = {}
    if is_new:
        schema[
            vol.Required(CONF_BATTERY_ID, default=defaults.get(CONF_BATTERY_ID, ""))
        ] = selector.TextSelector()
    schema.update(
        {
            vol.Required(
                CONF_BATTERY_POWER_SENSOR,
                default=defaults.get(CONF_BATTERY_POWER_SENSOR, ""),
            ): _power_sensor_selector(),
            vol.Required(
                CONF_BATTERY_ACTION_ENTITY_ID,
                default=defaults.get(CONF_BATTERY_ACTION_ENTITY_ID, ""),
            ): _action_entity_selector(),
            vol.Required(
                CONF_BATTERY_ACTION_VALUE_ON,
                default=defaults.get(CONF_BATTERY_ACTION_VALUE_ON, "on"),
            ): selector.TextSelector(),
            vol.Required(
                CONF_BATTERY_ACTION_VALUE_OFF,
                default=defaults.get(CONF_BATTERY_ACTION_VALUE_OFF, "off"),
            ): selector.TextSelector(),
            vol.Optional(
                CONF_BATTERY_EXCLUDED_STATE,
                default=defaults.get(CONF_BATTERY_EXCLUDED_STATE, ""),
            ): selector.TextSelector(),
            vol.Required(
                CONF_BATTERY_DEFAULT_ON,
                default=defaults.get(CONF_BATTERY_DEFAULT_ON, True),
            ): selector.BooleanSelector(),
        }
    )
    return vol.Schema(schema)


# ── Validators ─────────────────────────────────────────────────────────────


def _validate_consumer_id(value: str) -> str:
    if not _CONSUMER_ID_RE.match(value):
        raise vol.Invalid(
            "consumer_id must start with a letter and contain only lowercase letters, digits, and underscores"
        )
    return value


def _normalize_consumer(data: dict) -> dict:
    """Normalize consumer data: strip empty strings, coerce numerics."""
    out = dict(data)
    for key in (
        CONF_GROUP,
        CONF_IS_ACTIVABLE_ENTITY,
        CONF_POWER_MIN_W_ENTITY,
        CONF_BUDGET_RESERVATION_MODE,
    ):
        if not out.get(key):
            out.pop(key, None)
    # Cast numeric fields
    out[CONF_PRIORITY] = int(out.get(CONF_PRIORITY, DEFAULT_PRIORITY))
    out[CONF_POWER_MIN_W] = float(out.get(CONF_POWER_MIN_W, 0))
    # Cast optional overrides
    for key in (CONF_VALIDATION_SECONDS, CONF_OFF_HYSTERESIS_W):
        if key in out and out[key] is not None:
            out[key] = float(out[key])
    # Validate action domain
    action_entity = out.get(CONF_ACTION_ENTITY_ID, "")
    domain = action_entity.split(".", 1)[0] if "." in action_entity else ""
    if domain not in SUPPORTED_ACTION_DOMAINS:
        raise vol.Invalid(
            f"Unsupported action domain '{domain}'; must be one of {sorted(SUPPORTED_ACTION_DOMAINS)}"
        )
    return out


def _normalize_battery(data: dict) -> dict:
    out = dict(data)
    for key in (CONF_BATTERY_EXCLUDED_STATE,):
        if not out.get(key):
            out.pop(key, None)
    return out


# ── Config flow ────────────────────────────────────────────────────────────


class SolarOrchestratorConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Solar Orchestrator."""

    VERSION = 1

    def __init__(self) -> None:
        self._manager_data: dict[str, Any] = {}

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> SolarOrchestratorOptionsFlow:
        """Return the options flow handler."""
        return SolarOrchestratorOptionsFlow(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Step 1: Manager sources and name."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_PRODUCTION_SENSOR):
                errors[CONF_PRODUCTION_SENSOR] = "required"
            elif not user_input.get(CONF_NET_CONSUMPTION_SENSOR):
                errors[CONF_NET_CONSUMPTION_SENSOR] = "required"
            if not errors:
                self._manager_data = dict(user_input)
                return await self.async_step_global_options()

        return self.async_show_form(
            step_id="user",
            data_schema=_manager_sources_schema(self._manager_data),
            errors=errors,
        )

    async def async_step_global_options(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Step 2: Global arbitration options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            # Coerce numeric values from selectors (may be returned as float)
            user_input[CONF_CYCLE_SECONDS] = int(
                user_input.get(CONF_CYCLE_SECONDS, DEFAULT_CYCLE_SECONDS)
            )
            user_input[CONF_VALIDATION_SECONDS] = float(
                user_input.get(CONF_VALIDATION_SECONDS, DEFAULT_VALIDATION_SECONDS)
            )
            user_input[CONF_OFF_HYSTERESIS_W] = float(
                user_input.get(CONF_OFF_HYSTERESIS_W, DEFAULT_OFF_HYSTERESIS_W)
            )
            user_input[CONF_BATTERY_DISCHARGE_GUARD_W] = float(
                user_input.get(
                    CONF_BATTERY_DISCHARGE_GUARD_W, DEFAULT_BATTERY_DISCHARGE_GUARD_W
                )
            )
            user_input[CONF_PRODUCTION_DISABLE_THRESHOLD_W] = float(
                user_input.get(
                    CONF_PRODUCTION_DISABLE_THRESHOLD_W,
                    DEFAULT_PRODUCTION_DISABLE_THRESHOLD_W,
                )
            )

            manager_name = self._manager_data.pop(
                CONF_MANAGER_NAME, DEFAULT_MANAGER_NAME
            )
            # Merge sources into options
            options = {
                **self._manager_data,
                **user_input,
                CONF_CONSUMERS: [],
                CONF_BATTERIES: [],
            }

            return self.async_create_entry(
                title=manager_name,
                data={CONF_MANAGER_NAME: manager_name},
                options=options,
            )

        return self.async_show_form(
            step_id="global_options",
            data_schema=_global_options_schema({}),
            errors=errors,
        )


# ── Options flow ───────────────────────────────────────────────────────────


class SolarOrchestratorOptionsFlow(config_entries.OptionsFlowWithConfigEntry):
    """Options flow for editing manager settings and consumers."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        super().__init__(config_entry)
        self._pending_consumer: dict[str, Any] = {}
        self._edit_consumer_id: str | None = None
        self._pending_battery: dict[str, Any] = {}
        self._edit_battery_id: str | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=["manager_settings", "consumer_menu", "battery_menu"],
        )

    # ── Manager settings ─────────────────────────────────────────────────

    async def async_step_manager_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Edit all manager-level settings."""
        opts = self.config_entry.options
        errors: dict[str, str] = {}

        if user_input is not None:
            if not user_input.get(CONF_PRODUCTION_SENSOR):
                errors[CONF_PRODUCTION_SENSOR] = "required"
            elif not user_input.get(CONF_NET_CONSUMPTION_SENSOR):
                errors[CONF_NET_CONSUMPTION_SENSOR] = "required"
            if not errors:
                user_input[CONF_CYCLE_SECONDS] = int(
                    user_input.get(CONF_CYCLE_SECONDS, DEFAULT_CYCLE_SECONDS)
                )
                user_input[CONF_VALIDATION_SECONDS] = float(
                    user_input.get(CONF_VALIDATION_SECONDS, DEFAULT_VALIDATION_SECONDS)
                )
                user_input[CONF_OFF_HYSTERESIS_W] = float(
                    user_input.get(CONF_OFF_HYSTERESIS_W, DEFAULT_OFF_HYSTERESIS_W)
                )
                user_input[CONF_BATTERY_DISCHARGE_GUARD_W] = float(
                    user_input.get(
                        CONF_BATTERY_DISCHARGE_GUARD_W,
                        DEFAULT_BATTERY_DISCHARGE_GUARD_W,
                    )
                )
                user_input[CONF_PRODUCTION_DISABLE_THRESHOLD_W] = float(
                    user_input.get(
                        CONF_PRODUCTION_DISABLE_THRESHOLD_W,
                        DEFAULT_PRODUCTION_DISABLE_THRESHOLD_W,
                    )
                )
                new_opts = {**opts, **user_input}
                return self.async_create_entry(data=new_opts)

        defaults = {
            **opts,
            CONF_MANAGER_NAME: self.config_entry.data.get(
                CONF_MANAGER_NAME, DEFAULT_MANAGER_NAME
            ),
        }
        combined_schema = vol.Schema(
            {
                **_manager_sources_schema(defaults).schema,
                **_global_options_schema(defaults).schema,
            }
        )

        return self.async_show_form(
            step_id="manager_settings",
            data_schema=combined_schema,
            errors=errors,
        )

    # ── Consumer menu ─────────────────────────────────────────────────────

    async def async_step_consumer_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        return self.async_show_menu(
            step_id="consumer_menu",
            menu_options=["add_consumer", "edit_consumer_pick", "remove_consumer_pick"],
        )

    async def async_step_add_consumer(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Add a new consumer."""
        opts = self.config_entry.options
        consumers: list[dict] = list(opts.get(CONF_CONSUMERS, []))
        errors: dict[str, str] = {}

        if user_input is not None:
            cid = user_input.get(CONF_CONSUMER_ID, "")
            try:
                _validate_consumer_id(cid)
            except vol.Invalid as exc:
                errors[CONF_CONSUMER_ID] = str(exc)
            else:
                if any(c[CONF_CONSUMER_ID] == cid for c in consumers):
                    errors[CONF_CONSUMER_ID] = "consumer_id_exists"
                else:
                    try:
                        normalized = _normalize_consumer(user_input)
                    except vol.Invalid as exc:
                        errors["base"] = str(exc)
                    else:
                        consumers.append(normalized)
                        new_opts = {**opts, CONF_CONSUMERS: consumers}
                        return self.async_create_entry(data=new_opts)

        return self.async_show_form(
            step_id="add_consumer",
            data_schema=_consumer_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_edit_consumer_pick(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Pick which consumer to edit."""
        opts = self.config_entry.options
        consumers: list[dict] = opts.get(CONF_CONSUMERS, [])
        if not consumers:
            return self.async_abort(reason="no_consumers")

        if user_input is not None:
            self._edit_consumer_id = user_input.get("consumer_id")
            return await self.async_step_edit_consumer()

        consumer_options = [c[CONF_CONSUMER_ID] for c in consumers]
        return self.async_show_form(
            step_id="edit_consumer_pick",
            data_schema=vol.Schema(
                {
                    vol.Required("consumer_id"): _select_selector(consumer_options),
                }
            ),
        )

    async def async_step_edit_consumer(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Edit the selected consumer."""
        opts = self.config_entry.options
        consumers: list[dict] = list(opts.get(CONF_CONSUMERS, []))
        cid = self._edit_consumer_id
        existing = next((c for c in consumers if c[CONF_CONSUMER_ID] == cid), None)
        if existing is None:
            return self.async_abort(reason="consumer_not_found")

        errors: dict[str, str] = {}
        if user_input is not None:
            # Preserve immutable consumer_id
            user_input[CONF_CONSUMER_ID] = cid
            try:
                normalized = _normalize_consumer(user_input)
            except vol.Invalid as exc:
                errors["base"] = str(exc)
            else:
                updated = [
                    normalized if c[CONF_CONSUMER_ID] == cid else c for c in consumers
                ]
                new_opts = {**opts, CONF_CONSUMERS: updated}
                return self.async_create_entry(data=new_opts)

        return self.async_show_form(
            step_id="edit_consumer",
            data_schema=_consumer_schema(existing, is_new=False),
            errors=errors,
        )

    async def async_step_remove_consumer_pick(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Pick which consumer to remove."""
        opts = self.config_entry.options
        consumers: list[dict] = opts.get(CONF_CONSUMERS, [])
        if not consumers:
            return self.async_abort(reason="no_consumers")

        if user_input is not None:
            self._edit_consumer_id = user_input.get("consumer_id")
            return await self.async_step_remove_consumer_confirm()

        consumer_options = [c[CONF_CONSUMER_ID] for c in consumers]
        return self.async_show_form(
            step_id="remove_consumer_pick",
            data_schema=vol.Schema(
                {
                    vol.Required("consumer_id"): _select_selector(consumer_options),
                }
            ),
        )

    async def async_step_remove_consumer_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Confirm removal of a consumer."""
        opts = self.config_entry.options
        consumers: list[dict] = list(opts.get(CONF_CONSUMERS, []))
        cid = self._edit_consumer_id

        if user_input is not None:
            updated = [c for c in consumers if c[CONF_CONSUMER_ID] != cid]
            new_opts = {**opts, CONF_CONSUMERS: updated}
            return self.async_create_entry(data=new_opts)

        return self.async_show_form(
            step_id="remove_consumer_confirm",
            data_schema=vol.Schema({}),
            description_placeholders={"consumer_id": cid or ""},
        )

    # ── Battery menu ──────────────────────────────────────────────────────

    async def async_step_battery_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        return self.async_show_menu(
            step_id="battery_menu",
            menu_options=["add_battery", "edit_battery_pick", "remove_battery_pick"],
        )

    async def async_step_add_battery(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Add a new battery."""
        opts = self.config_entry.options
        batteries: list[dict] = list(opts.get(CONF_BATTERIES, []))
        errors: dict[str, str] = {}

        if user_input is not None:
            bid = user_input.get(CONF_BATTERY_ID, "")
            if any(b[CONF_BATTERY_ID] == bid for b in batteries):
                errors[CONF_BATTERY_ID] = "battery_id_exists"
            else:
                normalized = _normalize_battery(user_input)
                batteries.append(normalized)
                new_opts = {**opts, CONF_BATTERIES: batteries}
                return self.async_create_entry(data=new_opts)

        return self.async_show_form(
            step_id="add_battery",
            data_schema=_battery_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_edit_battery_pick(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        opts = self.config_entry.options
        batteries: list[dict] = opts.get(CONF_BATTERIES, [])
        if not batteries:
            return self.async_abort(reason="no_batteries")

        if user_input is not None:
            self._edit_battery_id = user_input.get("battery_id")
            return await self.async_step_edit_battery()

        battery_options = [b[CONF_BATTERY_ID] for b in batteries]
        return self.async_show_form(
            step_id="edit_battery_pick",
            data_schema=vol.Schema(
                {
                    vol.Required("battery_id"): _select_selector(battery_options),
                }
            ),
        )

    async def async_step_edit_battery(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        opts = self.config_entry.options
        batteries: list[dict] = list(opts.get(CONF_BATTERIES, []))
        bid = self._edit_battery_id
        existing = next((b for b in batteries if b[CONF_BATTERY_ID] == bid), None)
        if existing is None:
            return self.async_abort(reason="battery_not_found")

        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_BATTERY_ID] = bid
            normalized = _normalize_battery(user_input)
            updated = [
                normalized if b[CONF_BATTERY_ID] == bid else b for b in batteries
            ]
            new_opts = {**opts, CONF_BATTERIES: updated}
            return self.async_create_entry(data=new_opts)

        return self.async_show_form(
            step_id="edit_battery",
            data_schema=_battery_schema(existing, is_new=False),
            errors=errors,
        )

    async def async_step_remove_battery_pick(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        opts = self.config_entry.options
        batteries: list[dict] = opts.get(CONF_BATTERIES, [])
        if not batteries:
            return self.async_abort(reason="no_batteries")

        if user_input is not None:
            self._edit_battery_id = user_input.get("battery_id")
            return await self.async_step_remove_battery_confirm()

        battery_options = [b[CONF_BATTERY_ID] for b in batteries]
        return self.async_show_form(
            step_id="remove_battery_pick",
            data_schema=vol.Schema(
                {
                    vol.Required("battery_id"): _select_selector(battery_options),
                }
            ),
        )

    async def async_step_remove_battery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        opts = self.config_entry.options
        batteries: list[dict] = list(opts.get(CONF_BATTERIES, []))
        bid = self._edit_battery_id

        if user_input is not None:
            updated = [b for b in batteries if b[CONF_BATTERY_ID] != bid]
            new_opts = {**opts, CONF_BATTERIES: updated}
            return self.async_create_entry(data=new_opts)

        return self.async_show_form(
            step_id="remove_battery_confirm",
            data_schema=vol.Schema({}),
            description_placeholders={"battery_id": bid or ""},
        )
