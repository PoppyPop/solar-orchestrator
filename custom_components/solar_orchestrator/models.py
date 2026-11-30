"""Data models for the Solar Orchestrator integration.

All models are plain dataclasses with no Home Assistant dependencies so the
decision engine can be unit-tested without loading HA.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ── Action / consumer / battery configuration ──────────────────────────────


@dataclass(frozen=True)
class ActionConfig:
    """Configured action for a consumer or battery."""

    entity_id: str
    value_on: str | int | float
    value_off: str | int | float


@dataclass(frozen=True)
class ConsumerConfig:
    """Immutable configuration snapshot for one consumer."""

    consumer_id: str
    name: str
    priority: int
    power_sensor: str
    # Either a numeric literal or an entity_id string that returns W
    power_min_w: float | str
    action: ActionConfig
    group: str | None = None
    is_activable_entity: str | None = None
    variable_power: bool = False
    # None → inherit global value
    validation_seconds: float | None = None
    off_hysteresis_w: float | None = None
    budget_reservation_mode: str | None = None


@dataclass(frozen=True)
class BatteryConfig:
    """Immutable configuration snapshot for one battery."""

    battery_id: str
    power_sensor: str
    action: ActionConfig
    excluded_state: str | None = None
    default_on: bool = True


@dataclass(frozen=True)
class ManagerConfig:
    """Full configuration snapshot passed to the decision engine each cycle."""

    name: str
    production_sensor: str
    net_consumption_sensor: str
    total_consumption_sensor: str | None
    cycle_seconds: int
    validation_seconds: float
    off_hysteresis_w: float
    battery_discharge_guard_w: float
    budget_reservation_mode: str
    allow_multiple_consumers: bool
    production_disable_threshold_w: float
    consumers: list[ConsumerConfig] = field(default_factory=list)
    batteries: list[BatteryConfig] = field(default_factory=list)


# ── Timer / persistence state ──────────────────────────────────────────────


@dataclass
class TimerCandidate:
    """Activation or deactivation candidate timer."""

    start: float
    wait: float


@dataclass
class ConsumerTimerState:
    """Per-consumer anti-rebound state persisted across restarts."""

    activation: TimerCandidate | None = None
    deactivation: TimerCandidate | None = None
    last_activated: float | None = None
    manual_override_was_active: bool = False


# ── Decision engine outputs ────────────────────────────────────────────────


@dataclass
class ConsumerDecision:
    """Decision for a single consumer in one arbitration cycle."""

    consumer_id: str
    desired_on: bool
    status: str
    reason_detail: str | None = None
    remaining_seconds: float | None = None
    priority: int = 0
    action_target: str | None = None


@dataclass
class DecisionOutput:
    """Complete output of one decision-engine run."""

    surplus_w: float
    remaining_budget_w: float
    selected_consumer_ids: list[str]
    consumer_decisions: list[ConsumerDecision]
    # battery_id → desired_on
    battery_desired_on: dict[str, bool]
    is_dry_run: bool
    is_production_guard: bool
    # (consumer_id, turn_on) – only actual state changes
    action_plan: list[tuple[str, bool]]
    # (battery_id, turn_on) – only actual state changes
    battery_action_plan: list[tuple[str, bool]]
    next_timer_state: dict[str, ConsumerTimerState]
    coordinator_error: str | None = None
