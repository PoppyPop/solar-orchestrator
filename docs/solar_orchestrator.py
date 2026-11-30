"""Solar surplus orchestrator - routes available solar power to prioritized consumers."""

import json
import time
from pathlib import Path

import yaml

CONFIG_PATH = Path("/config/solar-energy/solar-orchestrator.config.yaml")
MQTT_DISCOVERY_PREFIX = "homeassistant"
MQTT_STATE_PREFIX = "pyscript/solar_orchestrator"

ENT_HEALTH = "binary_sensor.solar_orchestrator_health"
ENT_SURPLUS = "sensor.solar_orchestrator_surplus_distribuable"
ENT_SELECTED = "sensor.solar_orchestrator_selected_consumers"
ENT_LAST_DECISION = "sensor.solar_orchestrator_last_decision"

DEVICE_INFO = {
    "identifiers": ["pyscript_solar_orchestrator"],
    "name": "Solar Orchestrator",
    "manufacturer": "Pyscript",
    "model": "Solar Surplus Orchestrator",
}

ENTITY_META = {
    ENT_HEALTH: {
        "unique_id": "solar_orchestrator_health",
        "friendly_name": "Solar Orchestrator Health",
        "device_class": "connectivity",
    },
    ENT_SURPLUS: {
        "unique_id": "solar_orchestrator_surplus_distribuable",
        "friendly_name": "Solar Orchestrator Surplus Distribuable",
        "unit_of_measurement": "W",
        "device_class": "power",
        "state_class": "measurement",
    },
    ENT_SELECTED: {
        "unique_id": "solar_orchestrator_selected_consumers",
        "friendly_name": "Solar Orchestrator Selected Consumers",
        "icon": "mdi:format-list-bulleted",
    },
    ENT_LAST_DECISION: {
        "unique_id": "solar_orchestrator_last_decision",
        "friendly_name": "Solar Orchestrator Last Decision",
        "icon": "mdi:timeline-check",
    },
}

ENTITY_DOMAIN = {
    ENT_HEALTH: "binary_sensor",
    ENT_SURPLUS: "sensor",
    ENT_SELECTED: "sensor",
    ENT_LAST_DECISION: "sensor",
}

DEPRECATED_DISCOVERY_ENTITIES = (
    ("sensor", "sensor.solar_orchestrator_budget_restant"),
    ("sensor", "sensor.solar_orchestrator_tracked_consumers"),
)

_CONFIG_CACHE = None
_CONFIG_FINGERPRINT = None
_MQTT_DISCOVERY_PUBLISHED = False

# Anti-rebond state survives HA restarts
state.persist("pyscript.solar_orch_activation_since", default_value="{}")
state.persist("pyscript.solar_orch_deactivation_since", default_value="{}")
state.persist("pyscript.solar_orch_last_activated", default_value="{}")
state.persist("pyscript.solar_orch_manual_override_active", default_value="{}")


@pyscript_executor
def _load_config_with_fingerprint():
    st = CONFIG_PATH.stat()
    fingerprint = f"{st.st_mtime_ns}:{st.st_size}"
    with open(CONFIG_PATH, "r") as f:
        cfg = yaml.safe_load(f)
    return cfg, fingerprint


def _get_config():
    """Reload config only when file content likely changed (mtime+size fingerprint)."""
    global _CONFIG_CACHE
    global _CONFIG_FINGERPRINT

    try:
        cfg, fingerprint = _load_config_with_fingerprint()
    except Exception as exc:
        if _CONFIG_CACHE is not None:
            log.warning(f"[SolarOrch] config reload failed, using cached config: {exc}")
            return _CONFIG_CACHE
        log.error(
            f"[SolarOrch] config load failed and no cached config available: {exc}"
        )
        return None

    if fingerprint != _CONFIG_FINGERPRINT:
        _CONFIG_CACHE = cfg
        _CONFIG_FINGERPRINT = fingerprint
        log.info("[SolarOrch] config file changed, reloaded")
        _publish_mqtt_discovery()

    return _CONFIG_CACHE


def _resolve_power(val):
    """Accept either a numeric literal or an HA entity name returning a W value."""
    if isinstance(val, (int, float)):
        return float(val)
    raw = _state_get(str(val))
    if raw in (None, "unavailable", "unknown"):
        return None
    try:
        return float(raw)
    except ValueError, TypeError:
        return None


def _entity_object_id(entity_id):
    return entity_id.replace(".", "_")


def _entity_state_topic(entity_id):
    return f"{MQTT_STATE_PREFIX}/{_entity_object_id(entity_id)}/state"


def _entity_attr_topic(entity_id):
    return f"{MQTT_STATE_PREFIX}/{_entity_object_id(entity_id)}/attributes"


def _state_get(entity_id, default=None):
    """Read an entity state only when the entity exists."""
    if not entity_id:
        return default
    entity_id = str(entity_id)
    if not state.exist(entity_id):
        return default
    return state.get(entity_id)


def _publish_mqtt_discovery(force=False):
    global _MQTT_DISCOVERY_PUBLISHED

    if _MQTT_DISCOVERY_PUBLISHED and not force:
        return

    for component, entity_id in DEPRECATED_DISCOVERY_ENTITIES:
        object_id = _entity_object_id(entity_id)
        discovery_topic = f"{MQTT_DISCOVERY_PREFIX}/{component}/{object_id}/config"
        try:
            mqtt.publish(topic=discovery_topic, payload="", retain=True)
        except Exception as exc:
            log.warning(
                f"[SolarOrch] MQTT discovery cleanup failed for {entity_id}: {exc}"
            )

    for entity_id, meta in ENTITY_META.items():
        component = ENTITY_DOMAIN[entity_id]
        object_id = _entity_object_id(entity_id)
        discovery_topic = f"{MQTT_DISCOVERY_PREFIX}/{component}/{object_id}/config"

        payload = {
            "name": meta.get("friendly_name", object_id),
            "unique_id": meta["unique_id"],
            "state_topic": _entity_state_topic(entity_id),
            "json_attributes_topic": _entity_attr_topic(entity_id),
            "device": DEVICE_INFO,
            "object_id": object_id,
        }

        if component == "binary_sensor":
            payload["payload_on"] = "on"
            payload["payload_off"] = "off"

        for key in ("device_class", "icon", "unit_of_measurement", "state_class"):
            if key in meta:
                payload[key] = meta[key]

        try:
            mqtt.publish(
                topic=discovery_topic, payload=json.dumps(payload), retain=True
            )
        except Exception as exc:
            log.warning(
                f"[SolarOrch] MQTT discovery publish failed for {entity_id}: {exc}"
            )
            return

    _MQTT_DISCOVERY_PUBLISHED = True
    log.info("[SolarOrch] MQTT discovery published")


def _set_managed_entity(entity_id, value, new_attributes=None):
    attrs = {"device": DEVICE_INFO}
    attrs.update(ENTITY_META.get(entity_id, {}))
    if new_attributes:
        attrs.update(new_attributes)
    state.set(entity_id, value, new_attributes=attrs)

    # Publish mirror state over MQTT so discovered entities are fully managed in registry/device view.
    try:
        mqtt.publish(
            topic=_entity_state_topic(entity_id), payload=str(value), retain=True
        )
        mqtt.publish(
            topic=_entity_attr_topic(entity_id), payload=json.dumps(attrs), retain=True
        )
    except Exception as exc:
        log.warning(f"[SolarOrch] MQTT mirror publish failed for {entity_id}: {exc}")


def _selected_consumer_attributes(consumers, desired, reasons=None):
    attrs = {}
    for c in consumers:
        cid = c["id"]
        if reasons and cid in reasons:
            attrs[cid] = reasons[cid]
        else:
            attrs[cid] = "ON" if desired.get(cid, False) else "OFF"
    return attrs


@time_trigger("startup")
def solar_orchestrator_publish_discovery_startup():
    try:
        _publish_mqtt_discovery(force=True)
    except Exception as exc:
        log.warning(f"[SolarOrch] MQTT discovery publish failed at startup: {exc}")


def _action_domain(action):
    entity_id = action.get("entity_id", "")
    return entity_id.split(".", 1)[0] if "." in entity_id else ""


def _is_on(action):
    """Determine current ON/OFF state from the action entity."""
    entity_state = _state_get(action["entity_id"])
    if entity_state in (None, "unavailable", "unknown"):
        return False
    domain = _action_domain(action)
    if domain == "switch":
        return entity_state == "on"
    if domain == "input_number":
        try:
            return float(entity_state) == float(action["value_on"])
        except ValueError, TypeError:
            return False
    # select / script and other stateful domains: compare to value_on
    return entity_state == action["value_on"]


def _is_activable(consumer):
    """Return True if the consumer is eligible. Defaults to True if no is_activable_entity."""
    entity = consumer.get("is_activable_entity")
    if entity is None:
        return True
    val = _state_get(entity)
    return val not in (None, "off", "false", "unavailable", "unknown")


def _manual_override_entity(consumer):
    """Return manual override entity id for a consumer."""
    entity = consumer.get("manual_override_entity")
    if entity:
        return str(entity)
    return f"input_boolean.{consumer['id']}_manual_override"


def _is_manual_override_active(consumer):
    """Return True when manual override input boolean exists and is ON."""
    entity = _manual_override_entity(consumer)
    val = _state_get(entity)
    return val not in (None, "off", "false", "unavailable", "unknown")


def _consumer_group(consumer):
    """Return the group name normalized for a consumer, or None if ungrouped."""
    group = consumer.get("group")
    if group is None:
        return None
    group = str(group).strip()
    return group or None


def _enforce_group_exclusivity(consumers, desired, reasons=None, debug=False):
    """Ensure only one consumer per group can be active at a time."""
    groups = {}
    for consumer in consumers:
        group = _consumer_group(consumer)
        if not group:
            continue
        groups.setdefault(group, []).append(consumer)

    for group_name, members in groups.items():
        if len(members) < 2:
            continue

        active_candidates = []
        for consumer in members:
            cid = consumer["id"]
            if desired.get(cid, _is_on(consumer["action"])):
                active_candidates.append(consumer)

        if len(active_candidates) <= 1:
            continue

        winner = max(active_candidates, key=lambda c: (c.get("priority", 0), c["id"]))
        for consumer in active_candidates:
            cid = consumer["id"]
            if consumer is winner:
                continue
            desired[cid] = False
            if reasons is not None:
                reasons[cid] = f"OFF:group_exclusivity:{winner['id']}"
            if debug:
                log.info(
                    f"[SolarOrch] group={group_name}: {cid} dropped in favor of {winner['id']}"
                )

    return desired


def _has_active_variable_power(consumers):
    """Return True while any variable-power consumer is actively running."""
    for consumer in consumers:
        if consumer.get("variable_power") and _is_on(consumer["action"]):
            return True
    return False


def _apply_action(consumer, turn_on, dry_run):
    action = consumer["action"]
    entity_id = action["entity_id"]
    value = action["value_on"] if turn_on else action["value_off"]
    label = "ON" if turn_on else "OFF"
    log.info(
        f"[SolarOrch] {'[DRY] ' if dry_run else ''}{consumer['id']} -> {label} ({entity_id}={value})"
    )
    if dry_run:
        return
    domain = _action_domain(action)
    if domain == "switch":
        if turn_on:
            switch.turn_on(entity_id=entity_id)
        else:
            switch.turn_off(entity_id=entity_id)
    elif domain == "select":
        select.select_option(entity_id=entity_id, option=value)
    elif domain == "input_number":
        input_number.set_value(entity_id=entity_id, value=float(value))
    elif domain == "script":
        if turn_on:
            script.turn_on(entity_id=entity_id)
        else:
            script.turn_off(entity_id=entity_id)
    else:
        log.warning(
            f"[SolarOrch] Unsupported action entity domain for {consumer['id']}: {entity_id}"
        )


def _compute_surplus(consumers, net_consumption, batteries=None):
    """Compute current distributable surplus from net, active tracked consumers and battery discharge."""
    active_power_sum = 0.0
    for c in consumers:
        if _is_on(c["action"]):
            active_power_sum += _resolve_power(c["power_sensor"]) or 0.0

    battery_reintegration = 0.0
    for battery in batteries or []:
        action = battery.get("action", {})
        if not action:
            continue
        if not _is_on(action):
            continue

        sensor_name = battery.get("power_sensor", "sensor.battery_discharge_power")
        discharge_w = _resolve_power(sensor_name)
        if discharge_w is not None:
            battery_reintegration -= discharge_w  # min(0.0, discharge_w)

    surplus = max(
        0, round(-net_consumption + active_power_sum + battery_reintegration, 0)
    )
    return surplus, active_power_sum, battery_reintegration


def _budget_reservation_w(consumer, power_min, budget_mode, currently_on):
    """Return reservation power for budget accounting according to the selected mode.

    Modes:
    - "max" (default): reserve the measured power.
    - "min": reserve the power_min.

    For a consumer not currently ON, we keep power_min as reservation to avoid
    over-committing budget before real power is measurable.
    """
    measured_power = _resolve_power(consumer.get("power_sensor"))
    if measured_power is None or not currently_on:
        return power_min, measured_power

    if budget_mode == "min":
        return power_min, measured_power
    return measured_power, measured_power


def _candidate_wait_s(local_validation_s, global_validation_s):
    """Use the longest configured delay so activation/deactivation timing is aligned."""
    return max(float(local_validation_s), float(global_validation_s))


def _ensure_candidate(candidates, cid, now, wait_s):
    """Return a normalized candidate dict {start, wait}; create if missing.

    Backward-compatible with legacy numeric timestamp entries.
    """
    entry = candidates.get(cid)
    if isinstance(entry, dict):
        start = float(entry.get("start", now))
        wait = float(entry.get("wait", wait_s))
        normalized = {"start": start, "wait": wait}
        candidates[cid] = normalized
        return normalized, False

    if isinstance(entry, (int, float)):
        normalized = {"start": float(entry), "wait": float(wait_s)}
        candidates[cid] = normalized
        return normalized, False

    normalized = {"start": float(now), "wait": float(wait_s)}
    candidates[cid] = normalized
    return normalized, True


@time_trigger("period(now, 5s)")
def solar_orchestrator_surplus_cycle():
    cfg = _get_config()
    if not isinstance(cfg, dict):
        _set_managed_entity(ENT_HEALTH, "off")
        return

    g = cfg["global"]
    debug = _state_get(g.get("debug_entity", "")) == "on"

    net_consumption = _resolve_power("sensor.net_consumption")
    if net_consumption is None:
        _set_managed_entity(ENT_HEALTH, "off")
        return
    _set_managed_entity(ENT_HEALTH, "on")

    surplus, active_power_sum, battery_reintegration = _compute_surplus(
        cfg["consumers"], net_consumption, cfg.get("battery", [])
    )
    _set_managed_entity(ENT_SURPLUS, round(surplus, 1))

    # if debug:
    #     log.info(
    #         f"[SolarOrch] net={net_consumption}W active_sum={active_power_sum}W "
    #         f"battery_reintegration={battery_reintegration}W surplus={surplus}W"
    #     )


@time_trigger("period(now, 30s)")
def solar_orchestrator_cycle():
    cfg = _get_config()
    if not isinstance(cfg, dict):
        _set_managed_entity(ENT_HEALTH, "off")
        return

    g = cfg["global"]
    enabled_entity = g["enabled_entity"]

    if _state_get(enabled_entity) != "on":
        return

    dry_run = _state_get(g["dry_run_entity"]) == "on"
    debug = _state_get(g.get("debug_entity", "")) == "on"

    activation_since = json.loads(pyscript.solar_orch_activation_since)
    deactivation_since = json.loads(pyscript.solar_orch_deactivation_since)
    last_activated = json.loads(pyscript.solar_orch_last_activated)
    manual_override_was_active = json.loads(pyscript.solar_orch_manual_override_active)
    now = time.time()

    production_threshold = g.get("production_disable_threshold_w", 50)
    try:
        production_threshold = float(production_threshold)
    except TypeError, ValueError:
        production_threshold = 50.0
        if debug:
            log.warning(
                "[SolarOrch] invalid global.production_disable_threshold_w, fallback to 50W"
            )

    consumers = cfg["consumers"]
    production = _resolve_power("sensor.production")
    if production is not None and production < production_threshold:
        transitions_in_progress = bool(activation_since) or bool(deactivation_since)
        if not transitions_in_progress:
            _set_managed_entity(ENT_HEALTH, "on")
            _set_managed_entity(ENT_SURPLUS, 0)
            guard_override_selected = set()

            for c in consumers:
                cid = c["id"]
                override_active = _is_manual_override_active(c)
                currently_on = _is_on(c["action"])
                if override_active:
                    manual_override_was_active[cid] = True
                    guard_override_selected.add(cid)
                else:
                    manual_override_was_active.pop(cid, None)

                if override_active:
                    if currently_on:
                        if debug:
                            log.info(
                                f"[SolarOrch] {cid}: production guard keeps ON (manual override active)"
                            )
                    else:
                        _apply_action(c, True, dry_run)
                        last_activated[cid] = now
                        if debug:
                            log.info(
                                f"[SolarOrch] {cid}: production guard activates ON (manual override active)"
                            )
                elif currently_on:
                    _apply_action(c, False, dry_run)
                    last_activated.pop(cid, None)
                activation_since.pop(cid, None)
                deactivation_since.pop(cid, None)

            pyscript.solar_orch_activation_since = json.dumps(activation_since)
            pyscript.solar_orch_deactivation_since = json.dumps(deactivation_since)
            pyscript.solar_orch_last_activated = json.dumps(last_activated)
            pyscript.solar_orch_manual_override_active = json.dumps(
                manual_override_was_active
            )

            selected = []
            selected_attrs = {}
            for c in consumers:
                cid = c["id"]
                keep_on = cid in guard_override_selected or _is_on(c["action"])
                if cid in guard_override_selected:
                    selected_attrs[cid] = "ON:manual_override"
                elif keep_on:
                    selected_attrs[cid] = "ON:production_guard_exempt"
                else:
                    selected_attrs[cid] = "OFF:production_guard"
                if keep_on:
                    selected.append(cid)
            _set_managed_entity(ENT_SELECTED, json.dumps(selected), selected_attrs)
            summary = "production guard"
            _set_managed_entity(ENT_LAST_DECISION, summary, {"budget_restant_w": 0})
            if debug:
                log.info(f"[SolarOrch] {summary}")
            return
        if debug:
            log.info("[SolarOrch] production guard skipped (transition in progress)")

    net_consumption = _resolve_power("sensor.net_consumption")
    if net_consumption is None:
        log.warning("[SolarOrch] sensor.net_consumption unavailable, skipping cycle")
        _set_managed_entity(ENT_HEALTH, "off")
        return
    _set_managed_entity(ENT_HEALTH, "on")

    surplus, _, _ = _compute_surplus(
        cfg["consumers"], net_consumption, cfg.get("battery", [])
    )
    _set_managed_entity(ENT_SURPLUS, round(surplus, 1))

    global_hysteresis = float(g.get("off_hysteresis_w", 200))
    global_validation = float(g.get("validation_seconds", 300))
    allow_multiple_consumers = bool(g.get("allow_multiple_consumers", False))
    global_budget_mode = str(g.get("budget_reservation_mode", "max")).strip().lower()
    if global_budget_mode not in ("max", "min"):
        if debug:
            log.warning(
                f"[SolarOrch] invalid budget_reservation_mode='{global_budget_mode}', fallback to 'max'"
            )
        global_budget_mode = "max"

    if debug:
        log.info(
            f"[SolarOrch] surplus={surplus}W dry={dry_run} "
            f"budget_mode={global_budget_mode} allow_multiple={allow_multiple_consumers}"
        )

    sorted_consumers = sorted(
        consumers, key=lambda c: c.get("priority", 0), reverse=True
    )

    budget = surplus
    desired = {}  # consumer id -> bool
    decision_reasons = {}  # consumer id -> decision reason
    activations_planned = 0

    for c in sorted_consumers:
        cid = c["id"]
        power_min = _resolve_power(c.get("power_min_w", 0))
        hysteresis = float(c.get("off_hysteresis_w", global_hysteresis))
        validation_s = float(c.get("validation_seconds", global_validation))
        candidate_wait_s = _candidate_wait_s(validation_s, global_validation)
        budget_mode = (
            str(c.get("budget_reservation_mode", global_budget_mode)).strip().lower()
        )
        currently_on = _is_on(c["action"])
        manual_override_active = _is_manual_override_active(c)
        override_was_active = cid in manual_override_was_active
        activable = _is_activable(c)

        if manual_override_active:
            manual_override_was_active[cid] = True

        if budget_mode not in ("max", "min"):
            if debug:
                log.warning(
                    f"[SolarOrch] {cid}: invalid budget_reservation_mode='{budget_mode}', "
                    f"fallback to global '{global_budget_mode}'"
                )
            budget_mode = global_budget_mode

        if manual_override_active:
            measured_power = _resolve_power(c.get("power_sensor"))
            effective_power_min = (
                power_min if power_min is not None else (measured_power or 0.0)
            )
            budget_reserve, measured_power = _budget_reservation_w(
                c, effective_power_min, budget_mode, currently_on
            )
            desired[cid] = True
            decision_reasons[cid] = "ON:manual_override"
            budget -= budget_reserve
            activation_since.pop(cid, None)
            deactivation_since.pop(cid, None)
            if debug:
                log.info(
                    f"[SolarOrch] {cid}: forced ON (manual override active, "
                    f"override_entity={_manual_override_entity(c)}, measured={measured_power}W, "
                    f"reserved={round(budget_reserve, 1)}W)"
                )
            continue

        if not currently_on:
            manual_override_was_active.pop(cid, None)

        if power_min is None:
            log.warning(
                f"[SolarOrch] {cid}: power_min_w entity unavailable, keeping current state"
            )
            desired[cid] = currently_on
            if currently_on:
                decision_reasons[cid] = "ON:power_min_unavailable"
            else:
                decision_reasons[cid] = "OFF:power_min_unavailable"
            continue

        if not activable:
            if debug:
                log.info(f"[SolarOrch] {cid}: not activable -> forced OFF")
            desired[cid] = False
            decision_reasons[cid] = "OFF:non_activable"
            activation_since.pop(cid, None)
            deactivation_since.pop(cid, None)
            manual_override_was_active.pop(cid, None)
            continue

        if currently_on:
            activation_since.pop(cid, None)
            if override_was_active and budget + hysteresis < power_min:
                desired[cid] = False
                decision_reasons[cid] = "OFF:manual_override_exit_insufficient_solar"
                deactivation_since.pop(cid, None)
                manual_override_was_active.pop(cid, None)
                if debug:
                    log.info(
                        f"[SolarOrch] {cid}: manual override ended, switching OFF immediately "
                        f"(budget={round(budget)}W, hysteresis={hysteresis}W, "
                        f"power_min={power_min}W)"
                    )
                continue

            if override_was_active:
                manual_override_was_active.pop(cid, None)

            # Hysteresis: maintain if surplus covers load within hysteresis margin
            if budget + hysteresis >= power_min:
                budget_reserve, measured_power = _budget_reservation_w(
                    c, power_min, budget_mode, currently_on
                )
                desired[cid] = True
                decision_reasons[cid] = "ON:maintained"
                budget -= budget_reserve
                deactivation_since.pop(cid, None)
                if debug:
                    log.info(
                        f"[SolarOrch] {cid}: maintained ON "
                        f"(budget={round(budget + budget_reserve, 1)}W, hysteresis={hysteresis}W, "
                        f"power_min={power_min}W, measured={measured_power}W, reserved={round(budget_reserve, 1)}W)"
                    )
            else:
                candidate, created = _ensure_candidate(
                    deactivation_since, cid, now, candidate_wait_s
                )
                elapsed = now - candidate["start"]
                if elapsed >= candidate["wait"]:
                    desired[cid] = False
                    decision_reasons[cid] = "OFF:validated_deactivation"
                    deactivation_since.pop(cid, None)
                    if debug:
                        log.info(
                            f"[SolarOrch] {cid}: validated OFF "
                            f"(wait={int(candidate['wait'])}s)"
                        )
                else:
                    budget_reserve, measured_power = _budget_reservation_w(
                        c, power_min, budget_mode, currently_on
                    )
                    desired[cid] = True
                    decision_reasons[cid] = "ON:deactivation_validation"
                    # budget -= budget_reserve
                    if debug:
                        if created:
                            log.info(
                                f"[SolarOrch] {cid}: deactivation candidate started "
                                f"(wait={int(candidate['wait'])}s, measured={measured_power}W, "
                                f"reserved={round(budget_reserve, 1)}W)"
                            )
                        else:
                            remaining = int(max(0.0, candidate["wait"] - elapsed))
                            log.info(
                                f"[SolarOrch] {cid}: deactivation validation in progress "
                                f"({remaining}s remaining, measured={measured_power}W, "
                                f"reserved={round(budget_reserve, 1)}W)"
                            )
        else:
            deactivation_since.pop(cid, None)
            # Candidate for activation
            activation_candidate_active = cid in activation_since
            activation_threshold = (
                max(0.0, power_min - hysteresis)
                if activation_candidate_active
                else power_min
            )
            if budget >= activation_threshold:
                candidate, created = _ensure_candidate(
                    activation_since, cid, now, candidate_wait_s
                )
                elapsed = now - candidate["start"]
                if created:
                    desired[cid] = False
                    decision_reasons[cid] = "OFF:activation_validation"
                    if debug:
                        log.info(
                            f"[SolarOrch] {cid}: activation candidate started, need {int(candidate['wait'])}s"
                        )
                elif elapsed >= candidate["wait"]:
                    if not allow_multiple_consumers and activations_planned >= 1:
                        desired[cid] = False
                        decision_reasons[cid] = "OFF:activation_deferred"
                        if debug:
                            log.info(
                                f"[SolarOrch] {cid}: validated but deferred "
                                f"(allow_multiple_consumers=false)"
                            )
                    else:
                        budget_reserve, measured_power = _budget_reservation_w(
                            c, power_min, budget_mode, currently_on
                        )
                        desired[cid] = True
                        decision_reasons[cid] = "ON:validated_activation"
                        budget -= budget_reserve
                        activation_since.pop(cid, None)
                        activations_planned += 1
                        if debug:
                            log.info(
                                f"[SolarOrch] {cid}: validated ON "
                                f"(wait={int(candidate['wait'])}s, power_min={power_min}W, "
                                f"measured={measured_power}W, reserved={round(budget_reserve, 1)}W)"
                            )
                else:
                    desired[cid] = False
                    decision_reasons[cid] = "OFF:activation_validation"
                    if debug:
                        remaining = int(max(0.0, candidate["wait"] - elapsed))
                        log.info(
                            f"[SolarOrch] {cid}: validation in progress, {remaining}s remaining"
                        )
            else:
                # Not enough budget: skip and reset candidate timer
                desired[cid] = False
                decision_reasons[cid] = "OFF:not_enough_solar"
                activation_since.pop(cid, None)
                if debug:
                    log.info(
                        f"[SolarOrch] {cid}: skipped (budget {round(budget)}W < "
                        f"{round(activation_threshold)}W, power_min={round(power_min)}W, "
                        f"hysteresis={round(hysteresis)}W)"
                    )

    desired = _enforce_group_exclusivity(
        sorted_consumers, desired, reasons=decision_reasons, debug=debug
    )

    for c in sorted_consumers:
        cid = c["id"]
        if _is_on(c["action"]) and _is_manual_override_active(c):
            desired[cid] = True
            decision_reasons[cid] = "ON:manual_override"

    # Apply only actual state changes, grouped at end of cycle
    decision_log = []
    for c in consumers:
        cid = c["id"]
        target = desired.get(cid)
        if target is None:
            continue
        currently_on = _is_on(c["action"])
        if target and not currently_on:
            _apply_action(c, True, dry_run)
            last_activated[cid] = now
            decision_log.append(f"{cid}:ON")
        elif not target and currently_on:
            _apply_action(c, False, dry_run)
            last_activated.pop(cid, None)
            decision_log.append(f"{cid}:OFF")

    variable_power_active = False
    for c in consumers:
        if c.get("variable_power"):
            target_state = desired.get(c["id"], _is_on(c["action"]))
            if target_state:
                variable_power_active = True
                break

    for battery in cfg.get("battery", []):
        battery_action = battery.get("action", {})
        if not battery_action:
            continue

        excluded_state = battery.get("excluded_state")
        current_state = _state_get(battery_action.get("entity_id"))
        if excluded_state is not None and str(current_state) == str(excluded_state):
            if debug:
                log.info(
                    f"[SolarOrch] battery {battery.get('id', 'unknown')}: "
                    f"state={current_state} is excluded_state={excluded_state}, no action"
                )
            continue

        battery_on = battery.get("default_on", True) and not variable_power_active
        battery_target = (
            battery_action["value_on"] if battery_on else battery_action["value_off"]
        )
        battery_current = _is_on(battery_action)
        if debug:
            log.info(
                f"[SolarOrch] battery {battery.get('id', 'unknown')}: current={battery_current} "
                f"target={battery_on} variable_power_active={variable_power_active} "
                f"action={battery_action['entity_id']} value={battery_target}"
            )
        if battery_on != battery_current:
            if dry_run:
                log.info(
                    f"[SolarOrch] battery {battery.get('id', 'unknown')} -> {'ON' if battery_on else 'OFF'} "
                    f"({battery_action['entity_id']}={battery_target})"
                )
            else:
                _apply_action(
                    {"id": battery.get("id", "battery"), "action": battery_action},
                    battery_on,
                    dry_run,
                )
                decision_log.append(
                    f"{battery.get('id', 'battery')}:{'ON' if battery_on else 'OFF'}"
                )
            if debug:
                log.info(
                    f"[SolarOrch] battery {battery.get('id', 'unknown')} state adjusted to {battery_target} "
                    f"(variable_power_active={variable_power_active})"
                )

    # Persist updated anti-rebond state
    pyscript.solar_orch_activation_since = json.dumps(activation_since)
    pyscript.solar_orch_deactivation_since = json.dumps(deactivation_since)
    pyscript.solar_orch_last_activated = json.dumps(last_activated)

    selected = []
    for cid, on in desired.items():
        if on:
            selected.append(cid)
    _set_managed_entity(
        ENT_SELECTED,
        json.dumps(selected),
        _selected_consumer_attributes(consumers, desired, decision_reasons),
    )

    if decision_log:
        summary = ", ".join(decision_log)
        log.info(f"[SolarOrch] {summary}")
    else:
        summary = _state_get(ENT_LAST_DECISION)
        if summary in (None, "unknown", "unavailable"):
            summary = "no decision"

    _set_managed_entity(
        ENT_LAST_DECISION, summary, {"budget_restant_w": round(budget, 1)}
    )
