"""Constants for the Solar Orchestrator integration."""

DOMAIN = "solar_orchestrator"

# ── Config entry data keys (set once at setup, immutable) ──────────────────
CONF_MANAGER_NAME = "name"

# ── Options keys (editable via options flow) ───────────────────────────────
CONF_PRODUCTION_SENSOR = "production_sensor"
CONF_NET_CONSUMPTION_SENSOR = "net_consumption_sensor"
CONF_TOTAL_CONSUMPTION_SENSOR = "total_consumption_sensor"
CONF_CYCLE_SECONDS = "cycle_seconds"
CONF_VALIDATION_SECONDS = "validation_seconds"
CONF_OFF_HYSTERESIS_W = "off_hysteresis_w"
CONF_BATTERY_DISCHARGE_GUARD_W = "battery_discharge_guard_w"
CONF_BUDGET_RESERVATION_MODE = "budget_reservation_mode"
CONF_ALLOW_MULTIPLE_CONSUMERS = "allow_multiple_consumers"
CONF_PRODUCTION_DISABLE_THRESHOLD_W = "production_disable_threshold_w"
CONF_CONSUMERS = "consumers"
CONF_BATTERIES = "batteries"

# ── Consumer config dict keys ──────────────────────────────────────────────
CONF_CONSUMER_ID = "consumer_id"
CONF_CONSUMER_NAME = "consumer_name"
CONF_PRIORITY = "priority"
CONF_POWER_SENSOR = "power_sensor"
CONF_POWER_MIN_W = "power_min_w"
CONF_POWER_MIN_W_ENTITY = "power_min_w_entity"
CONF_GROUP = "group"
CONF_IS_ACTIVABLE_ENTITY = "is_activable_entity"
CONF_ACTION_ENTITY_ID = "action_entity_id"
CONF_ACTION_VALUE_ON = "action_value_on"
CONF_ACTION_VALUE_OFF = "action_value_off"
CONF_VARIABLE_POWER = "variable_power"

# ── Battery config dict keys ───────────────────────────────────────────────
CONF_BATTERY_ID = "battery_id"
CONF_BATTERY_POWER_SENSOR = "battery_power_sensor"
CONF_BATTERY_EXCLUDED_STATE = "battery_excluded_state"
CONF_BATTERY_ACTION_ENTITY_ID = "battery_action_entity_id"
CONF_BATTERY_ACTION_VALUE_ON = "battery_action_value_on"
CONF_BATTERY_ACTION_VALUE_OFF = "battery_action_value_off"
CONF_BATTERY_DEFAULT_ON = "battery_default_on"

# ── Default values ─────────────────────────────────────────────────────────
DEFAULT_MANAGER_NAME = "Solar Orchestrator"
DEFAULT_CYCLE_SECONDS = 30
DEFAULT_TELEMETRY_SECONDS = 5
DEFAULT_VALIDATION_SECONDS = 300
DEFAULT_OFF_HYSTERESIS_W = 400
DEFAULT_BATTERY_DISCHARGE_GUARD_W = 200
DEFAULT_BUDGET_RESERVATION_MODE = "max"
DEFAULT_ALLOW_MULTIPLE_CONSUMERS = False
DEFAULT_PRODUCTION_DISABLE_THRESHOLD_W = 50.0
DEFAULT_PRIORITY = 50

# ── Entity keys (for unique IDs) ───────────────────────────────────────────
# Manager sensors / binary sensors
ENTITY_MANAGER_HEALTH = "health"
ENTITY_MANAGER_SURPLUS = "surplus_distributable"
ENTITY_MANAGER_SELECTED_CONSUMERS = "selected_consumers"
ENTITY_MANAGER_LAST_DECISION = "last_decision"
ENTITY_MANAGER_REMAINING_BUDGET = "remaining_budget"
# Manager toggle switches (native integration entities)
ENTITY_MANAGER_ENABLED = "enabled"
ENTITY_MANAGER_DRY_RUN = "dry_run"
ENTITY_MANAGER_DEBUG = "debug"
# Consumer entities
ENTITY_CONSUMER_STATUS = "status"
ENTITY_CONSUMER_MANUAL_OVERRIDE = "manual_override"

# ── Platforms ──────────────────────────────────────────────────────────────
PLATFORMS = ["binary_sensor", "sensor", "switch"]

# ── Action domains ─────────────────────────────────────────────────────────
SUPPORTED_ACTION_DOMAINS = frozenset(["switch", "select", "input_number", "script"])

# ── Budget reservation modes ───────────────────────────────────────────────
BUDGET_MODE_MAX = "max"
BUDGET_MODE_MIN = "min"
BUDGET_MODES = [BUDGET_MODE_MAX, BUDGET_MODE_MIN]

# ── Consumer status codes (R-ENT-003) ─────────────────────────────────────
STATUS_ON_MANUAL_OVERRIDE = "on_manual_override"
STATUS_ON_PRODUCTION_GUARD_EXEMPT = "on_production_guard_exempt"
STATUS_ON_MAINTAINED = "on_maintained"
STATUS_ON_ACTIVATION_VALIDATION = "on_activation_validation"
STATUS_ON_DEACTIVATION_VALIDATION = "on_deactivation_validation"
STATUS_OFF_PRODUCTION_GUARD = "off_production_guard"
STATUS_OFF_NON_ACTIVABLE = "off_non_activable"
STATUS_OFF_NOT_ENOUGH_SOLAR = "off_not_enough_solar"
STATUS_OFF_ACTIVATION_DEFERRED = "off_activation_deferred"
STATUS_OFF_ACTIVATION_VALIDATION = "off_activation_validation"
STATUS_OFF_GROUP_EXCLUSIVITY = "off_group_exclusivity"
STATUS_OFF_VALIDATED_DEACTIVATION = "off_validated_deactivation"
STATUS_OFF_MANUAL_OVERRIDE_EXIT = "off_manual_override_exit_insufficient_solar"
STATUS_OFF_POWER_MIN_UNAVAILABLE = "off_power_min_unavailable"
STATUS_ERROR_SOURCE_UNAVAILABLE = "error_source_unavailable"

# ── Persistence ────────────────────────────────────────────────────────────
STORAGE_KEY = f"{DOMAIN}_state"
STORAGE_VERSION = 1

# ── hass.data key ─────────────────────────────────────────────────────────
DATA_COORDINATOR = "coordinator"
