"""Pure decision engine for Solar Orchestrator.

This module has *no* Home Assistant dependencies. All inputs are plain Python
values so the engine can be fully unit-tested without loading HA.

Inputs:
    config           – ManagerConfig snapshot
    states           – dict[entity_id, state_str | None]  (None = unavailable)
    timer_state      – dict[consumer_id, ConsumerTimerState]
    now              – monotonic seconds (float)
    is_enabled       – orchestrator global enable toggle (default True)
    is_dry_run       – dry-run mode toggle (default False)
    manual_overrides – dict[consumer_id, bool] override states (default all False)

Output: DecisionOutput  (see models.py)
"""

from __future__ import annotations

import copy

from .const import (
    BUDGET_MODE_MAX,
    BUDGET_MODE_MIN,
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
from .models import (
    ActionConfig,
    BatteryConfig,
    ConsumerConfig,
    ConsumerDecision,
    ConsumerTimerState,
    DecisionOutput,
    ManagerConfig,
    TimerCandidate,
)

# State values treated as "off / unavailable"
_OFF_STATES = frozenset({"off", "false", "unavailable", "unknown", None})
_BOOL_TRUE_STATES = frozenset({"1", "true", "on", "yes"})
_BOOL_FALSE_STATES = frozenset({"0", "false", "off", "no", ""})


# ── Low-level state helpers ────────────────────────────────────────────────


def _get_state(states: dict[str, str | None], entity_id: str | None) -> str | None:
    if not entity_id:
        return None
    return states.get(entity_id)


def resolve_power(val: float | str, states: dict[str, str | None]) -> float | None:
    """Resolve power_min_w: literal W or entity returning a W value."""
    if isinstance(val, (int, float)):
        return float(val)
    raw = _get_state(states, str(val))
    if raw in (None, "unavailable", "unknown"):
        return None
    try:
        f = float(raw)
    except ValueError, TypeError:
        return None
    return f


def _action_domain(action: ActionConfig) -> str:
    entity_id = action.entity_id or ""
    return entity_id.split(".", 1)[0] if "." in entity_id else ""


def parse_bool_like(value: str | float | bool | None) -> bool | None:
    """Parse common Home Assistant boolean-style values.

    Returns ``None`` for values that cannot be interpreted as a boolean.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if normalized in _BOOL_TRUE_STATES:
        return True
    if normalized in _BOOL_FALSE_STATES:
        return False
    return None


def is_on(action: ActionConfig, states: dict[str, str | None]) -> bool:
    """Return True when the action target is currently ON."""
    state = _get_state(states, action.entity_id)
    if state in (None, "unavailable", "unknown"):
        return False
    domain = _action_domain(action)
    if domain == "switch":
        return state == "on"
    if domain == "input_number":
        try:
            return float(state) == float(action.value_on)
        except ValueError, TypeError:
            return False
    if domain == "input_boolean":
        value_on = parse_bool_like(action.value_on)
        if value_on is None:
            return state == "on"
        return (state == "on") == value_on
    return state == str(action.value_on)


def _is_activable(consumer: ConsumerConfig, states: dict[str, str | None]) -> bool:
    if not consumer.is_activable_entity:
        return True
    return _get_state(states, consumer.is_activable_entity) not in _OFF_STATES


def _consumer_group(consumer: ConsumerConfig) -> str | None:
    if not consumer.group:
        return None
    g = consumer.group.strip()
    return g or None


# ── Budget helpers ─────────────────────────────────────────────────────────


def _budget_reservation(
    consumer: ConsumerConfig,
    power_min: float,
    budget_mode: str,
    currently_on: bool,
    states: dict[str, str | None],
) -> tuple[float, float | None]:
    """Return (reservation_w, measured_w).

    For an OFF consumer, always reserve power_min regardless of mode.
    For an ON consumer:
      max mode → reserve measured_power (or power_min if unavailable)
      min mode → reserve power_min
    """
    measured: float | None = resolve_power(consumer.power_sensor, states)
    if not currently_on or measured is None:
        return power_min, measured
    if budget_mode == BUDGET_MODE_MIN:
        return power_min, measured
    return measured, measured


def _effective_budget_mode(consumer: ConsumerConfig, global_mode: str) -> str:
    mode = consumer.budget_reservation_mode or global_mode
    return mode if mode in (BUDGET_MODE_MAX, BUDGET_MODE_MIN) else global_mode


def _candidate_wait(local: float | None, global_val: float) -> float:
    """Use the longest of local and global validation durations."""
    return max(float(local if local is not None else global_val), float(global_val))


def _ensure_candidate(
    candidate: TimerCandidate | None, now: float, wait: float
) -> tuple[TimerCandidate, bool]:
    """Return (candidate, created). Creates a new candidate if None."""
    if candidate is None:
        return TimerCandidate(start=now, wait=wait), True
    return candidate, False


# ── Surplus computation ────────────────────────────────────────────────────


def compute_surplus(
    consumers: list[ConsumerConfig],
    batteries: list[BatteryConfig],
    net_consumption: float,
    states: dict[str, str | None],
) -> tuple[float, float, float]:
    """Return (surplus_w, active_consumer_power_w, battery_reintegration_w).

    surplus = max(0, -net_consumption + active_consumer_power - battery_discharge)

    Battery power sensor sign convention: positive = discharging (providing
    power to the home/grid). We subtract discharging battery power to avoid
    double-counting it in the apparent solar surplus.
    """
    active_power = 0.0
    for c in consumers:
        if is_on(c.action, states):
            measured = resolve_power(c.power_sensor, states)
            if measured is not None:
                active_power += measured

    battery_reintegration = 0.0
    for bat in batteries:
        if not is_on(bat.action, states):
            continue
        discharge_w = resolve_power(bat.power_sensor, states)
        if discharge_w is not None:
            battery_reintegration -= discharge_w  # subtract positive discharge

    surplus = max(
        0.0, round(-net_consumption + active_power + battery_reintegration, 1)
    )
    return surplus, active_power, battery_reintegration


def _has_active_variable_power(
    consumers: list[ConsumerConfig],
    desired: dict[str, bool],
    states: dict[str, str | None],
) -> bool:
    for c in consumers:
        if not c.variable_power:
            continue
        target = desired.get(c.consumer_id, is_on(c.action, states))
        if target:
            return True
    return False


# ── Battery discharge guard ────────────────────────────────────────────────


def _battery_discharge_exceeds_guard(
    batteries: list[BatteryConfig],
    guard_w: float,
    states: dict[str, str | None],
) -> bool:
    """Return True if any battery's discharge exceeds the guard threshold."""
    for bat in batteries:
        discharge_w = resolve_power(bat.power_sensor, states)
        if discharge_w is not None and discharge_w > guard_w:
            return True
    return False


# ── Group exclusivity ──────────────────────────────────────────────────────


def _enforce_group_exclusivity(
    consumers: list[ConsumerConfig],
    desired: dict[str, bool],
    states: dict[str, str | None],
) -> dict[str, str]:
    """Return dict[consumer_id → group exclusivity loser reason_detail].

    Mutates desired in place: losers are set to False.
    """
    groups: dict[str, list[ConsumerConfig]] = {}
    for c in consumers:
        g = _consumer_group(c)
        if g:
            groups.setdefault(g, []).append(c)

    group_losers: dict[str, str] = {}
    for members in groups.values():
        active = [
            c for c in members if desired.get(c.consumer_id, is_on(c.action, states))
        ]
        if len(active) <= 1:
            continue
        # Descending priority; ties broken by ascending consumer_id (R-GROUP-002)
        active_sorted = sorted(active, key=lambda c: (-c.priority, c.consumer_id))
        winner = active_sorted[0]
        for loser in active_sorted[1:]:
            desired[loser.consumer_id] = False
            group_losers[loser.consumer_id] = winner.consumer_id

    return group_losers


# ── Production-guard cycle ─────────────────────────────────────────────────


def _run_production_guard(
    config: ManagerConfig,
    states: dict[str, str | None],
    old_timer: dict[str, ConsumerTimerState],
    now: float,
    is_dry_run: bool,
    manual_overrides: dict[str, bool],
) -> DecisionOutput:
    """Handle the production-guard shortcut (R-GUARD-002)."""
    new_timer: dict[str, ConsumerTimerState] = {}
    decisions: list[ConsumerDecision] = []
    selected: list[str] = []
    action_plan: list[tuple[str, bool]] = []

    for c in config.consumers:
        cid = c.consumer_id
        override_active = manual_overrides.get(cid, False)
        currently_on = is_on(c.action, states)

        ts = ConsumerTimerState(
            manual_override_was_active=override_active,
        )
        new_timer[cid] = ts

        if override_active:
            status = STATUS_ON_PRODUCTION_GUARD_EXEMPT
            selected.append(cid)
            if not currently_on:
                action_plan.append((cid, True))
        else:
            status = STATUS_OFF_PRODUCTION_GUARD
            if currently_on:
                action_plan.append((cid, False))

        decisions.append(
            ConsumerDecision(
                consumer_id=cid,
                desired_on=override_active,
                status=status,
                priority=c.priority,
                action_target=c.action.entity_id,
            )
        )

    # Battery: no new activations during guard, but still apply default battery state
    battery_desired: dict[str, bool] = {}
    battery_action_plan: list[tuple[str, bool]] = []
    for bat in config.batteries:
        excl = bat.excluded_state
        current_bat_state = _get_state(states, bat.action.entity_id)
        if excl is not None and str(current_bat_state) == str(excl):
            continue
        # During production guard, variable-power consumers are off (overrides force on)
        variable_on = any(
            c.variable_power
            for c in config.consumers
            if manual_overrides.get(c.consumer_id, False)
        )
        bat_on = bat.default_on and not variable_on
        battery_desired[bat.battery_id] = bat_on
        if is_on(bat.action, states) != bat_on:
            battery_action_plan.append((bat.battery_id, bat_on))

    return DecisionOutput(
        surplus_w=0.0,
        remaining_budget_w=0.0,
        selected_consumer_ids=selected,
        consumer_decisions=decisions,
        battery_desired_on=battery_desired,
        is_dry_run=is_dry_run,
        is_production_guard=True,
        action_plan=[] if is_dry_run else action_plan,
        battery_action_plan=[] if is_dry_run else battery_action_plan,
        next_timer_state=new_timer,
    )


# ── Normal arbitration cycle ───────────────────────────────────────────────


def run_decision(
    config: ManagerConfig,
    states: dict[str, str | None],
    timer_state: dict[str, ConsumerTimerState],
    now: float,
    *,
    is_enabled: bool = True,
    is_dry_run: bool = False,
    manual_overrides: dict[str, bool] | None = None,
) -> DecisionOutput:
    """Run one full arbitration cycle and return the decision output.

    This function is pure: it reads from ``states`` but never writes to HA.
    Toggle states (enabled, dry_run, manual overrides) are passed explicitly
    rather than looked up as entity states, so the engine has no knowledge of
    helper entity IDs.
    """
    _overrides = manual_overrides or {}

    # ── 1. Production guard check ─────────────────────────────────────────
    production = resolve_power(config.production_sensor, states)
    transitions_in_progress = any(
        (ts.activation is not None or ts.deactivation is not None)
        for ts in timer_state.values()
    )

    if (
        production is not None
        and production < config.production_disable_threshold_w
        and not transitions_in_progress
    ):
        return _run_production_guard(
            config, states, timer_state, now, is_dry_run, _overrides
        )

    # ── 2. Net consumption / health check ────────────────────────────────
    net_consumption = resolve_power(config.net_consumption_sensor, states)
    if net_consumption is None:
        return DecisionOutput(
            surplus_w=0.0,
            remaining_budget_w=0.0,
            selected_consumer_ids=[],
            consumer_decisions=[
                ConsumerDecision(
                    consumer_id=c.consumer_id,
                    desired_on=is_on(c.action, states),
                    status=STATUS_ERROR_SOURCE_UNAVAILABLE,
                    priority=c.priority,
                    action_target=c.action.entity_id,
                )
                for c in config.consumers
            ],
            battery_desired_on={},
            is_dry_run=is_dry_run,
            is_production_guard=False,
            action_plan=[],
            battery_action_plan=[],
            next_timer_state=copy.deepcopy(timer_state),
            coordinator_error="net_consumption_unavailable",
        )

    surplus, _, _ = compute_surplus(
        config.consumers, config.batteries, net_consumption, states
    )

    # ── 3. Global enable check ────────────────────────────────────────────
    global_hysteresis = config.off_hysteresis_w
    global_validation = config.validation_seconds
    global_budget_mode = config.budget_reservation_mode
    allow_multiple = config.allow_multiple_consumers
    discharge_guard = config.battery_discharge_guard_w

    battery_guard_active = _battery_discharge_exceeds_guard(
        config.batteries, discharge_guard, states
    )

    sorted_consumers = sorted(
        config.consumers, key=lambda c: (-c.priority, c.consumer_id)
    )

    budget = surplus
    desired: dict[str, bool] = {}
    new_timer: dict[str, ConsumerTimerState] = {}
    decisions: list[ConsumerDecision] = []
    activations_planned = 0

    for c in sorted_consumers:
        cid = c.consumer_id
        old_ts = timer_state.get(cid) or ConsumerTimerState()
        hysteresis = (
            c.off_hysteresis_w if c.off_hysteresis_w is not None else global_hysteresis
        )
        wait_s = _candidate_wait(c.validation_seconds, global_validation)
        budget_mode = _effective_budget_mode(c, global_budget_mode)
        currently_on = is_on(c.action, states)
        manual_override_active = _overrides.get(cid, False)
        override_was_active = old_ts.manual_override_was_active
        activable = _is_activable(c, states)

        ts = ConsumerTimerState(
            last_activated=old_ts.last_activated,
            manual_override_was_active=manual_override_active,
        )

        # ── Manual override ──────────────────────────────────────────────
        if manual_override_active:
            power_min = resolve_power(c.power_min_w, states)
            if power_min is None:
                power_min = 0.0
            reservation, _ = _budget_reservation(
                c, power_min, budget_mode, currently_on, states
            )
            desired[cid] = True
            budget -= reservation
            ts.activation = None
            ts.deactivation = None
            new_timer[cid] = ts
            decisions.append(
                ConsumerDecision(
                    consumer_id=cid,
                    desired_on=True,
                    status=STATUS_ON_MANUAL_OVERRIDE,
                    priority=c.priority,
                    action_target=c.action.entity_id,
                )
            )
            continue

        # Clear override flag when consumer is off and override ended
        if not currently_on:
            ts.manual_override_was_active = False

        # ── power_min_w unavailable ──────────────────────────────────────
        power_min = resolve_power(c.power_min_w, states)
        if power_min is None:
            desired[cid] = currently_on
            ts.activation = old_ts.activation
            ts.deactivation = old_ts.deactivation
            new_timer[cid] = ts
            decisions.append(
                ConsumerDecision(
                    consumer_id=cid,
                    desired_on=currently_on,
                    status=STATUS_OFF_POWER_MIN_UNAVAILABLE,
                    priority=c.priority,
                    action_target=c.action.entity_id,
                )
            )
            continue

        # ── Not activable ────────────────────────────────────────────────
        if not activable:
            desired[cid] = False
            ts.activation = None
            ts.deactivation = None
            ts.manual_override_was_active = False
            new_timer[cid] = ts
            decisions.append(
                ConsumerDecision(
                    consumer_id=cid,
                    desired_on=False,
                    status=STATUS_OFF_NON_ACTIVABLE,
                    priority=c.priority,
                    action_target=c.action.entity_id,
                )
            )
            continue

        # ── Disabled global orchestrator ─────────────────────────────────
        if not is_enabled:
            desired[cid] = currently_on
            ts.activation = old_ts.activation
            ts.deactivation = old_ts.deactivation
            new_timer[cid] = ts
            decisions.append(
                ConsumerDecision(
                    consumer_id=cid,
                    desired_on=currently_on,
                    status=STATUS_ON_MAINTAINED
                    if currently_on
                    else STATUS_OFF_NOT_ENOUGH_SOLAR,
                    priority=c.priority,
                    action_target=c.action.entity_id,
                )
            )
            continue

        # ── Active consumer logic ────────────────────────────────────────
        if currently_on:
            ts.activation = None  # already on, no pending activation

            # Manual override just ended: immediate off when budget insufficient
            if override_was_active and budget + hysteresis < power_min:
                desired[cid] = False
                ts.deactivation = None
                ts.manual_override_was_active = False
                new_timer[cid] = ts
                decisions.append(
                    ConsumerDecision(
                        consumer_id=cid,
                        desired_on=False,
                        status=STATUS_OFF_MANUAL_OVERRIDE_EXIT,
                        priority=c.priority,
                        action_target=c.action.entity_id,
                    )
                )
                continue

            if override_was_active:
                ts.manual_override_was_active = False

            # Hysteresis check: maintain if budget is sufficient
            if budget + hysteresis >= power_min:
                reservation, _ = _budget_reservation(
                    c, power_min, budget_mode, True, states
                )
                desired[cid] = True
                budget -= reservation
                ts.deactivation = None
                new_timer[cid] = ts
                decisions.append(
                    ConsumerDecision(
                        consumer_id=cid,
                        desired_on=True,
                        status=STATUS_ON_MAINTAINED,
                        priority=c.priority,
                        action_target=c.action.entity_id,
                    )
                )
            else:
                # Start / continue deactivation validation
                deact_cand, created = _ensure_candidate(
                    old_ts.deactivation, now, wait_s
                )
                elapsed = now - deact_cand.start
                if elapsed >= deact_cand.wait:
                    desired[cid] = False
                    ts.deactivation = None
                    new_timer[cid] = ts
                    decisions.append(
                        ConsumerDecision(
                            consumer_id=cid,
                            desired_on=False,
                            status=STATUS_OFF_VALIDATED_DEACTIVATION,
                            priority=c.priority,
                            action_target=c.action.entity_id,
                        )
                    )
                else:
                    # Keep ON during deactivation validation
                    reservation, _ = _budget_reservation(
                        c, power_min, budget_mode, True, states
                    )
                    desired[cid] = True
                    # Note: budget is NOT deducted during deactivation validation
                    ts.deactivation = deact_cand
                    new_timer[cid] = ts
                    remaining = max(0.0, deact_cand.wait - elapsed)
                    decisions.append(
                        ConsumerDecision(
                            consumer_id=cid,
                            desired_on=True,
                            status=STATUS_ON_DEACTIVATION_VALIDATION,
                            remaining_seconds=remaining,
                            priority=c.priority,
                            action_target=c.action.entity_id,
                        )
                    )

        # ── Inactive consumer logic ──────────────────────────────────────
        else:
            ts.deactivation = None

            # Activation threshold: use hysteresis reduction if candidate exists
            activation_candidate_active = old_ts.activation is not None
            activation_threshold = (
                max(0.0, power_min - hysteresis)
                if activation_candidate_active
                else power_min
            )

            # Battery discharge guard blocks new activations
            if battery_guard_active:
                desired[cid] = False
                ts.activation = None
                new_timer[cid] = ts
                decisions.append(
                    ConsumerDecision(
                        consumer_id=cid,
                        desired_on=False,
                        status=STATUS_OFF_NOT_ENOUGH_SOLAR,
                        reason_detail="battery_discharge_guard",
                        priority=c.priority,
                        action_target=c.action.entity_id,
                    )
                )
                continue

            if budget >= activation_threshold:
                act_cand, created = _ensure_candidate(old_ts.activation, now, wait_s)
                elapsed = now - act_cand.start
                if created:
                    # First cycle: candidate just created, wait for validation
                    desired[cid] = False
                    ts.activation = act_cand
                    new_timer[cid] = ts
                    decisions.append(
                        ConsumerDecision(
                            consumer_id=cid,
                            desired_on=False,
                            status=STATUS_OFF_ACTIVATION_VALIDATION,
                            remaining_seconds=act_cand.wait,
                            priority=c.priority,
                            action_target=c.action.entity_id,
                        )
                    )
                elif elapsed >= act_cand.wait:
                    # Validation complete
                    if not allow_multiple and activations_planned >= 1:
                        desired[cid] = False
                        ts.activation = act_cand  # retain validated candidate
                        new_timer[cid] = ts
                        decisions.append(
                            ConsumerDecision(
                                consumer_id=cid,
                                desired_on=False,
                                status=STATUS_OFF_ACTIVATION_DEFERRED,
                                priority=c.priority,
                                action_target=c.action.entity_id,
                            )
                        )
                    else:
                        # Double-check budget is still sufficient
                        if budget >= power_min:
                            reservation, _ = _budget_reservation(
                                c, power_min, budget_mode, False, states
                            )
                            desired[cid] = True
                            budget -= reservation
                            ts.activation = None
                            ts.last_activated = now
                            activations_planned += 1
                            new_timer[cid] = ts
                            decisions.append(
                                ConsumerDecision(
                                    consumer_id=cid,
                                    desired_on=True,
                                    status=STATUS_ON_ACTIVATION_VALIDATION,
                                    priority=c.priority,
                                    action_target=c.action.entity_id,
                                )
                            )
                        else:
                            desired[cid] = False
                            ts.activation = None
                            new_timer[cid] = ts
                            decisions.append(
                                ConsumerDecision(
                                    consumer_id=cid,
                                    desired_on=False,
                                    status=STATUS_OFF_NOT_ENOUGH_SOLAR,
                                    priority=c.priority,
                                    action_target=c.action.entity_id,
                                )
                            )
                else:
                    # Validation in progress
                    desired[cid] = False
                    ts.activation = act_cand
                    new_timer[cid] = ts
                    remaining = max(0.0, act_cand.wait - elapsed)
                    decisions.append(
                        ConsumerDecision(
                            consumer_id=cid,
                            desired_on=False,
                            status=STATUS_OFF_ACTIVATION_VALIDATION,
                            remaining_seconds=remaining,
                            priority=c.priority,
                            action_target=c.action.entity_id,
                        )
                    )
            else:
                # Not enough budget: reset activation candidate
                desired[cid] = False
                ts.activation = None
                new_timer[cid] = ts
                decisions.append(
                    ConsumerDecision(
                        consumer_id=cid,
                        desired_on=False,
                        status=STATUS_OFF_NOT_ENOUGH_SOLAR,
                        priority=c.priority,
                        action_target=c.action.entity_id,
                    )
                )

    # ── 4. Group exclusivity (R-GROUP-001–003) ────────────────────────────
    group_losers = _enforce_group_exclusivity(sorted_consumers, desired, states)
    for cid, winner_id in group_losers.items():
        # Update decision for group losers
        for i, d in enumerate(decisions):
            if d.consumer_id == cid:
                decisions[i] = ConsumerDecision(
                    consumer_id=cid,
                    desired_on=False,
                    status=STATUS_OFF_GROUP_EXCLUSIVITY,
                    reason_detail=winner_id,
                    priority=d.priority,
                    action_target=d.action_target,
                )
                break

    # ── 5. Manual override reassertion (R-GROUP-004) ─────────────────────
    for c in sorted_consumers:
        cid = c.consumer_id
        if is_on(c.action, states) and _overrides.get(cid, False):
            desired[cid] = True
            for i, d in enumerate(decisions):
                if d.consumer_id == cid:
                    decisions[i] = ConsumerDecision(
                        consumer_id=cid,
                        desired_on=True,
                        status=STATUS_ON_MANUAL_OVERRIDE,
                        priority=d.priority,
                        action_target=d.action_target,
                    )
                    break

    # ── 6. Build action plan (only actual changes) ─────────────────────
    action_plan: list[tuple[str, bool]] = []
    cid_to_consumer = {c.consumer_id: c for c in config.consumers}
    for cid, target_on in desired.items():
        consumer = cid_to_consumer.get(cid)
        if consumer is None:
            continue
        if is_on(consumer.action, states) != target_on:
            action_plan.append((cid, target_on))

    # ── 7. Battery logic (R-BAT-001–005) ──────────────────────────────
    variable_power_on = _has_active_variable_power(config.consumers, desired, states)
    battery_desired: dict[str, bool] = {}
    battery_action_plan: list[tuple[str, bool]] = []
    for bat in config.batteries:
        excl = bat.excluded_state
        current_bat_state = _get_state(states, bat.action.entity_id)
        if excl is not None and str(current_bat_state) == str(excl):
            continue
        bat_on = bat.default_on and not variable_power_on
        battery_desired[bat.battery_id] = bat_on
        if is_on(bat.action, states) != bat_on:
            battery_action_plan.append((bat.battery_id, bat_on))

    selected = [cid for cid, on in desired.items() if on]

    return DecisionOutput(
        surplus_w=surplus,
        remaining_budget_w=max(0.0, budget),
        selected_consumer_ids=selected,
        consumer_decisions=decisions,
        battery_desired_on=battery_desired,
        is_dry_run=is_dry_run,
        is_production_guard=False,
        action_plan=[] if is_dry_run else action_plan,
        battery_action_plan=[] if is_dry_run else battery_action_plan,
        next_timer_state=new_timer,
    )
