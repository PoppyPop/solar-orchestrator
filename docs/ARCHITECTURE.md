# Solar Orchestrator Integration Architecture

## 1. Purpose

This document is an implementation specification for moving the Solar
Orchestrator from Pyscript plus YAML into a dedicated Home Assistant custom
integration repository.

The integration must preserve the existing arbitration behavior while replacing
MQTT discovery and Pyscript state with native Home Assistant config entries,
devices, entities, helpers, and update coordinators.

Rules marked **MUST** are acceptance requirements. Rules marked **MAY** are
optional implementation choices.

## 2. Non-goals

- This specification does not require changes to the existing Pyscript or YAML
  during development of the integration.
- The integration does not infer power, action, priority, or validation settings
  from entity names.
- It does not provide a generic automation or energy-management engine.
- MQTT discovery is a migration source only; the final integration must not
  depend on MQTT.

## 3. Suggested repository layout

```text
custom_components/solar_orchestrator/
  __init__.py
  const.py
  config_flow.py
  coordinator.py
  device.py
  diagnostics.py
  entity.py
  helpers.py
  manifest.json
  models.py
  number.py
  sensor.py
  binary_sensor.py
  switch.py
  services.yaml
  strings.json
  translations/
    en.json
    fr.json
tests/
ARCHITECTURE.md
RULES.md
README.md
```

The exact module split may change, but business logic must remain independent
from Home Assistant entities so it can be unit tested without loading Home
Assistant.

## 4. Core concepts

### 4.1 Config entry: the manager

The integration must have exactly one logical manager per Home Assistant
installation:

- A single config entry owns the manager configuration and all consumers.
- The first installation creates the permanent **Manager** device.
- Re-running the config flow may edit manager settings or add consumers; it must
  not create a second manager.
- The manager device must not be removable from the Home Assistant UI.
- Deleting the integration's final config entry is the only supported way to
  delete the manager and all of its integration-owned devices and entities.

The integration must implement the Home Assistant config-entry device-removal
hook:

- Return `False` for the device whose identifier is the manager.
- Permit removal for a consumer device after the required cleanup completes.
- Uninstalling the whole config entry must remain valid.

### 4.2 Devices: one manager and zero or more consumers

Use stable device identifiers:

```text
(DOMAIN, "manager")
(DOMAIN, "consumer:<consumer_id>")
```

Do not use names, entity IDs, or action targets as device identifiers.
`consumer_id` is an immutable slug created once and may not be edited later.

The consumer device is a logical Home Assistant device. Its entities and
helpers are children of that device. It may reference entities from other
integrations, but it must not claim those external entities as its own.

### 4.3 Manager-owned entities

The Manager device owns these native integration entities:

| Domain | Key | Compatibility / purpose |
| --- | --- | --- |
| `binary_sensor` | `health` | Replaces the Pyscript health entity |
| `sensor` | `surplus_distributable` | Replaces `sensor.solar_orchestrator_surplus_distribuable` |
| `sensor` | `selected_consumers` | JSON-compatible list of selected consumer IDs; no decision attributes |
| `sensor` | `last_decision` | Summary of actual state transitions |
| `sensor` | `remaining_budget` | Replaces the current last-decision attribute `budget_restant_w` |

The entity unique IDs must be config-entry stable, for example:

```text
<entry_id>:manager:health
<entry_id>:manager:surplus
<entry_id>:manager:selected_consumers
<entry_id>:manager:last_decision
<entry_id>:manager:remaining_budget
```

Manager sensors must not use MQTT, and no consumer-specific status may be stored
only in their attributes.

### 4.4 Manager helpers

Every global boolean control requested during setup must be backed by an actual
Home Assistant `input_boolean` helper and must be associated with the Manager
device in the entity registry.

The required helper keys are:

| Config key | Default helper entity ID | Default state |
| --- | --- | --- |
| `enabled_entity` | `input_boolean.solar_orchestrator_enabled` | On |
| `dry_run_entity` | `input_boolean.solar_orchestrator_dry_run` | Off |
| `debug_entity` | `input_boolean.solar_orchestrator_debug` | Off |

If the initial/migration setup already selects an existing `input_boolean`, the
integration must reuse it rather than create a duplicate. If a requested helper
is absent, the integration must create it. The selected helper entity IDs are
stored in manager options and are the only source used at runtime.

Native helper entity creation must be implemented through a supported Home
Assistant API. Do not edit `.storage`, call private storage files directly, or
silently recreate a user-deleted helper under a new identity. If an integration
must target a Home Assistant version that cannot attach helper entities to a
device, preserve the helper and expose the association as a Manager link in
integration diagnostics; device ownership must still be added when supported.

### 4.5 Consumer-owned entities

Each consumer device owns:

1. One `sensor` status entity, unique ID
   `<entry_id>:consumer:<consumer_id>:status`.
2. One auto-created `input_boolean` manual-override helper, unique and stable for
   the consumer.

The manual-override helper defaults to:

```text
input_boolean.<consumer_id>_manual_override
```

The consumer status sensor must replace the per-consumer status attributes
currently attached to the selected-consumers sensor. Its state is the canonical
machine-readable status code from [RULES.md](RULES.md). It may additionally
expose human-oriented data such as configured priority, target entity, and
remaining validation seconds, but consumers must not depend on its attributes.

The consumer helper is part of the consumer lifecycle. Removing a consumer must
remove its manual-override helper only if the integration created it. A
pre-existing helper selected by the user must never be deleted.

## 5. Configuration flow

### 5.1 Initial manager flow

Step 1, manager sources, must request:

| Field | Required | Type |
| --- | --- | --- |
| Manager name | Yes | Text, default `Solar Orchestrator` |
| Production sensor | Yes | Power/energy-domain entity selector |
| Net consumption sensor | Yes | Power-domain entity selector, negative means export |
| Total consumption sensor | No | Power-domain entity selector |
| Enabled helper | No | `input_boolean` selector or auto-create |
| Dry-run helper | No | `input_boolean` selector or auto-create |
| Debug helper | No | `input_boolean` selector or auto-create |

Step 2, global options, must expose:

| Field | Default |
| --- | --- |
| Decision interval | 30 seconds |
| Validation duration | 300 seconds |
| OFF hysteresis | 400 W (migration default from current YAML) |
| Battery discharge guard | 200 W |
| Reservation mode | `max` |
| Allow multiple activations per cycle | Off |
| Production-disable threshold | 50 W |

The flow must allow editing these values through Options Flow. Values must be
validated before saving.

### 5.2 Add-consumer flow

The user must be able to add a consumer from the integration entry. The flow
must present all supported options rather than requiring a YAML object or
hidden defaults:

| Group | Fields |
| --- | --- |
| Identity | Consumer ID, name, priority |
| Power | Power sensor, minimum power as literal W or entity |
| Eligibility | Optional activability entity |
| Action | Target entity; ON value; OFF value |
| Behavior | Variable power, global or local validation duration, OFF hysteresis, reservation mode |
| Coordination | Optional group name; manual override helper or auto-create |

Field behavior:

- Action target is an entity selector limited to supported command domains:
  `switch`, `select`, `input_number`, and `script`, unless a new domain is
  deliberately added with tests.
- `value_on` and `value_off` must be rendered with the right selector for the
  action target: boolean action for a switch, target options for a select,
  numeric value for an input number, and an explicit no-value/turn-on action for
  a script.
- `power_min_w` must support both a non-negative literal and an entity that
  yields W. It must not store an entity ID as an unvalidated text field.
- Manual override must offer “auto-create” or an existing `input_boolean`.
- All optional settings must show the effective inherited manager value.
- Saving must create the consumer device, status entity, and helper atomically
  enough that a validation failure leaves no partial orphan.

The Options Flow must also allow:

- Editing a consumer with the same fields.
- Removing a consumer.
- Editing all manager options.
- Editing battery targets.

## 6. Battery model

Each battery configuration remains distinct from consumers and contains:

```text
id
power_sensor
action.entity_id
action.value_on
action.value_off
excluded_state
default_on
```

Battery configuration is managed from the manager options flow. Battery entities
do not create consumer devices. The manager remains responsible for the
“variable-power consumer active” battery mode transition.

## 7. Runtime components

### 7.1 Coordinator

The coordinator is the only owner of periodic orchestration. It:

1. Reads all configured sources and action states.
2. Updates manager telemetry.
3. Evaluates one pure decision for all consumers.
4. Persists anti-rebound state before returning to the caller.
5. Applies only actual state changes, once, at the end of a cycle.
6. Notifies entities through Home Assistant's coordinator pattern.

Recommended timing:

- Manager telemetry refresh: every 5 seconds, or the nearest supported common
  coordinator interval.
- Arbitration: every 30 seconds.
- Both timings must be configurable through constants for tests, but the
  production defaults must match the current script.

Avoid separate coordinators that can independently apply actions or hold
inconsistent desired state.

### 7.2 Decision engine

`decision_engine` must be a pure or mostly pure module. Inputs are immutable
snapshots:

```text
global configuration
consumer configuration
battery configuration
current Home Assistant states
persisted timer state
monotonic/current evaluation time
```

Outputs:

```text
manager telemetry
per-consumer status
desired consumer states
desired battery states
action plan
next persisted timer state
structured reasons
```

The engine must not call Home Assistant services. The coordinator applies the
returned plan. This separation is essential for deterministic tests and dry-run
parity.

### 7.3 Action executor

Action dispatch is domain-specific:

- `switch`: call turn on/off services.
- `select`: call select-option with configured values.
- `input_number`: call set-value with numeric configured values.
- `script`: call turn on/off without inventing a payload; treat omitted
  `value_on`/`value_off` as the conventional `on`/`off` states for status
  comparison.

Unsupported domains, invalid values, and unavailable target states must fail
explicitly in diagnostics and consumer status. Never log and continue as if the
action succeeded.

## 8. Persistence

The integration persists these anti-rebound maps per consumer:

- activation candidate start and wait.
- deactivation candidate start and wait.
- last activation timestamp.
- whether manual override was active in the previous cycle.

Use config-entry storage or another Home Assistant-supported persistent store.
Do not use Pyscript variables. On restart:

- Preserve valid timer state by stable consumer ID.
- Discard timer state that references deleted consumers.
- Recreate missing manager helpers safely and report any unresolved helper
  deletion through a Repair issue.

## 9. Migration

Migration must be explicit and opt-in, never destructive.

1. Read the current YAML into the config flow's import step.
2. Map globals, consumers, groups, actions, and batteries.
3. Offer existing global helpers for reuse.
4. Reuse existing manual-override helpers for consumers by their default IDs
   when present.
5. Migrate timer state if a supported key exists; otherwise start timers cleanly.
6. Keep Pyscript dry-run/off while validating the native entities.
7. Mark old MQTT-discovery entities as legacy in migration documentation.
8. Remove MQTT/Pyscript only after the native integration is confirmed.

Migration must not rename or delete user helpers without confirmation.

## 10. Diagnostics and repair

Diagnostics must redact credentials and external entity metadata not needed for
debugging. Include:

- config-entry version and sanitized configuration.
- manager helper state/availability.
- consumer IDs, statuses, timer state, and target entity availability.
- last decision and coordinator error.

Create Repair issues for:

- Missing or duplicate helper identity.
- Missing required source entity.
- Unsupported or deleted action target.
- Consumer configuration removed from device registry.
- Failed timer-store migration.

## 11. Required tests

- Config flow: first manager, duplicate manager rejection, all consumer
  fields, edit, and remove.
- Device removal: manager rejected, consumer accepted with cleanup.
- Entity setup: native manager entities, consumer helper, and status sensor.
- Action routing for all supported domains.
- Surplus, priority, reservations, hysteresis, timers, group exclusivity,
  production guard, manual override, variable power, and battery behavior.
- Dry run produces exactly the same state/reasons but sends no services.
- Restart/reload preserves valid anti-rebound state.
- Migration maps every field in the current YAML without data loss.
