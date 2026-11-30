# Solar Orchestrator Integration Rules

## 1. Normative behavior

`MUST` rules in this file are the compatibility and acceptance contract for
the new integration. Current Pyscript behavior is the initial reference, except
where this document intentionally replaces attributes or MQTT with native
devices and entities.

## 2. Identity and ownership

### R-IDENT-001

There must be one Manager device with stable identifier
`(solar_orchestrator, "manager")`.

### R-IDENT-002

The Manager device must not be removable while its config entry exists.

### R-IDENT-003

A consumer must have one immutable `consumer_id`. Changing the display name must
not change the consumer's unique IDs, device identifier, helper, or persisted
timer state.

### R-IDENT-004

A consumer device is removable. Removing it must:

1. Remove it from active arbitration.
2. Remove integration-owned entities.
3. Delete its persistent timer state.
4. Remove its manual-override helper only when that helper was created by the
   integration.
5. Leave all external action, power, eligibility, and user-owned helper entities
   untouched.

## 3. Helpers

### R-HELP-001

Manager setup must create or reuse the three requested global `input_boolean`
helpers:

- enabled
- dry run
- debug

### R-HELP-002

A new consumer must create or reuse one `input_boolean` manual-override helper.
The default entity ID is
`input_boolean.<consumer_id>_manual_override`.

### R-HELP-003

A missing helper configured at runtime is an explicit configuration fault. It
must set Manager health to unavailable or unhealthy as appropriate and create a
Repair issue; it must not silently be treated as always Off.

## 4. Entity contract

### R-ENT-001

MQTT must not be required for the integration's own entity lifecycle or state.

### R-ENT-002

The selected-consumers sensor state is a JSON array of consumer IDs. It must not
carry consumer decision statuses as attributes.

### R-ENT-003

Every consumer must expose one status sensor. Its state is exactly one of the
following:

```text
on_manual_override
on_production_guard_exempt
on_maintained
on_activation_validation
on_deactivation_validation
off_production_guard
off_non_activable
off_not_enough_solar
off_activation_deferred
off_activation_validation
off_group_exclusivity
off_validated_deactivation
off_manual_override_exit_insufficient_solar
off_power_min_unavailable
error_source_unavailable
```

The coordinator may expose `reason_detail`, `remaining_seconds`, `priority`,
and `action_target` attributes for UI/debugging, but any consumer-level logic
must use the status state or the decision engine output.

### R-ENT-004

Manager health must be `on` only when all critical manager inputs can be read
and a decision cycle completed. Consumer-specific faults do not necessarily
make Manager health `off`; they must mark that consumer status with an error.

### R-ENT-005

The Manager must expose remaining budget as a sensor rather than only as an
attribute of last-decision.

## 5. Configuration validation

### R-CFG-001

Consumer IDs must:

- Be non-empty slugs matching a stable, conservative identifier pattern.
- Be unique in the config entry.
- Not be editable after creation.

Recommended pattern: lowercase letters, digits, and underscore, with a letter
first.

### R-CFG-002

Priority is an integer. A higher value has higher priority. Equal priority is
resolved by consumer ID in ascending lexical order for reproducibility.

### R-CFG-003

`power_min_w` must resolve to a finite, non-negative number:

- Literal numbers are stored as numbers.
- Entity references are resolved at runtime.
- `unknown`, `unavailable`, `NaN`, and negative values are invalid input for a
  cycle.

### R-CFG-004

`off_hysteresis_w` and `production_disable_threshold_w` must be finite and
non-negative. Validation durations and coordinator intervals must be positive.

### R-CFG-005

`budget_reservation_mode` accepts only `max` or `min`.

### R-CFG-006

Action target values must be compatible with the selected domain:

- Switch: ON and OFF states represented by the integration's switch operations.
- Select: both values must exist in the target select options.
- Input number: both values must be finite and within target min/max if
  available.
- Script: no configured numeric/select ON/OFF values are required; ON means run
  and OFF means stop. If the migration has explicit values, retain them. If
  values are omitted, normalize them to `on` and `off` for state comparison.

Reject unsupported domains at config save time.

### R-CFG-007

An omitted activability entity means the consumer is always activable. If an
activability entity is configured, the consumer is eligible only when its state
is not `off`, `false`, `unknown`, or `unavailable`.

## 6. Cycles and source failure

### R-CYCLE-001

Arbitration runs every 30 seconds by default and surplus telemetry refreshes
every 5 seconds by default.

### R-CYCLE-002

If the enabled helper is Off, do not evaluate new actions. Keep telemetry
updated, and publish a no-action Manager decision without activating consumers.

### R-CYCLE-003

If production or net consumption is unavailable, do not start a new consumer.
An active consumer may continue under its prior desired state only if that does
not conflict with a production guard, invalid critical action state, or another
explicit safety rule.

### R-CYCLE-004

If a consumer power sensor or power minimum is unavailable, do not activate that
consumer. Preserve an already-active consumer unless another explicit rule
forces it Off. Set the consumer status to the corresponding unavailable state.

### R-CYCLE-005

Debug mode changes logging/diagnostics only. It must not change desired state or
service calls.

### R-CYCLE-006

Dry-run mode must execute the complete calculation, state updates, and consumer
status updates, but it must send no action services. Last-decision must clearly
mark the plan as dry run.

## 7. Surplus and budget

### R-BUDGET-001

Base distributable surplus is:

```text
max(
  0,
  -net_consumption
  + measured power of active managed consumers
  - discharge power reintegration from active batteries
)
```

This preserves the sign and battery treatment of the existing Pyscript.

### R-BUDGET-002

Consumers are evaluated by descending priority.

### R-BUDGET-003

For an inactive consumer, the reservation is its resolved `power_min_w`.

### R-BUDGET-004

For an active consumer:

- `max` mode reserves measured power when available, otherwise minimum power.
- `min` mode reserves minimum power.

The reservation mode may be global or overridden per consumer.

### R-BUDGET-005

Insufficient budget for one consumer must skip that consumer and continue with
the next. Priority does not imply that a failed consumer blocks lower-priority
consumers.

## 8. Activation, deactivation, and stability

### R-DEC-001

An inactive consumer may start activation validation when the remaining budget
is at least its minimum power.

### R-DEC-002

Validation wait is the maximum of global and consumer validation durations.
The candidate must remain valid continuously. Any failure resets that
candidate.

### R-DEC-003

While activation validation is active, the activation threshold may be
`max(0, power_min_w - off_hysteresis_w)`, matching the current hysteresis
treatment. A fresh candidate always starts at the full minimum-power threshold.

### R-DEC-004

When validation completes, activate only if budget is still sufficient.

### R-DEC-005

If `allow_multiple_consumers` is false, at most one newly activated consumer may
be applied in a cycle. Other validated consumers become
`off_activation_deferred` and retain or restart their candidate according to a
single deterministic policy. The implementation must document and test its
chosen policy; default to retaining a still-valid candidate.

### R-DEC-006

An active consumer remains ON when:

```text
remaining_budget + off_hysteresis_w >= power_min_w
```

Otherwise start a deactivation candidate.

### R-DEC-007

Deactivation is applied only after continuous validation, using the same global
or consumer maximum wait rule.

### R-DEC-008

All desired states are computed before any service call. Apply action changes
only once at the end of a decision cycle.

## 9. Production guard

### R-GUARD-001

When production is available and below
`production_disable_threshold_w` (default 50 W), no normal activation may
start.

### R-GUARD-002

If production guard starts and no transition candidate is in progress:

- Active consumers without manual override are turned Off immediately.
- Active or inactive consumers with manual override are kept or activated On.
- Activation and deactivation timers are cleared.
- Consumer statuses report manual override or `off_production_guard`.

### R-GUARD-003

If activation or deactivation is already in progress, the production-guard
shortcut is skipped for that cycle and the normal cycle handles the current
state. This must be reconsidered on the next cycle.

## 10. Manual override

### R-OVR-001

Manual override is active only when the configured helper exists and is On.

### R-OVR-002

When override is active:

- Desired state is On.
- The consumer may bypass production guard.
- Its reservation is still accounted for in the budget.
- Current activation/deactivation candidates are cleared.
- The status is `on_manual_override`.

### R-OVR-003

On the first normal cycle after an active consumer's manual override ends:

- If budget plus hysteresis is still sufficient, normal active-ON handling
  resumes.
- Otherwise it is turned Off immediately, without deactivation validation,
  unless another explicit safety exception applies.

### R-OVR-004

The integration must remember whether override was active across restart, or
conservatively re-evaluate using the current override state and current budget.

## 11. Group exclusivity

### R-GROUP-001

Consumers with the same non-empty trimmed group string are mutually exclusive.

### R-GROUP-002

When multiple group members are desired On, the winner is the highest priority.
Ties are broken by consumer ID in ascending lexical order.

### R-GROUP-003

The loser is desired Off and receives a group-exclusivity reason. Apply the
group rule to the complete desired-state map after budget decisions and before
the final manual-override reassertion.

### R-GROUP-004

An active manual override is reasserted after group exclusivity and therefore
wins over the group constraint. This matches the current orchestrator's final
override handling. Two manual overrides in one group may consequently remain
On; this is intentional and must be visible in diagnostics.

## 12. Battery rules

### R-BAT-001

A battery is evaluated after consumer desired states and is not a consumer
device.

### R-BAT-002

If the battery action entity's current state equals `excluded_state`, send no
battery command.

### R-BAT-003

If at least one variable-power consumer has desired state On, battery desired
state is Off (`value_off`). Otherwise battery desired state uses `default_on`.

### R-BAT-004

The orchestrator must never command a battery to discharge in order to serve
managed consumers. The implementation must prove this from the action mapping
and tests.

### R-BAT-005

When configured battery discharge exceeds
`battery_discharge_guard_w` (default 200 W), no new consumer may activate.
Active consumers and manual overrides are handled by normal state and safety
rules. The integration must document the configured power sensor's sign
convention in the flow and normalize it before evaluating this guard.

## 13. Action semantics

### R-ACT-001

Read action state from the configured target entity. A switch is On only for
state `on`; input-number equality uses numeric comparison; select/script and
other approved stateful domains compare with `value_on`.

### R-ACT-002

Never call a service when current state already equals the desired state.

### R-ACT-003

A failed service call must:

1. Mark the affected consumer with an error status on the next coordinator
   refresh.
2. Preserve the previous confirmed state where required by Home Assistant.
3. Log the target and action without exposing sensitive service data.
4. Not report the requested target as successfully applied.

## 14. Migration parity

### M-001

The importer must support every key in the current YAML:

```text
global:
  cycle_seconds
  enabled_entity
  dry_run_entity
  debug_entity
  validation_seconds
  off_hysteresis_w
  battery_discharge_guard_w
  budget_reservation_mode
  allow_multiple_consumers
  production_disable_threshold_w
consumers[]:
  id
  name
  priority
  power_sensor
  power_min_w
  group
  is_activable_entity
  manual_override_entity
  action
  variable_power
  validation_seconds
  off_hysteresis_w
  budget_reservation_mode
battery[]:
  id
  power_sensor
  excluded_state
  action
  default_on
```

### M-002

Migration must retain:

- Numeric versus entity `power_min_w` representation.
- Consumer and battery `action.value_on/value_off` types.
- Existing helper entity IDs.
- Manager options and per-consumer overrides.

### M-003

Unknown future YAML keys must produce a warning and be shown in diagnostics;
they must not be silently dropped if the import is committed.

### M-004

Legacy selected-consumer attributes and MQTT discovery are not part of the
destination data model. No migration test may require consumer decision
attributes to remain.

## 15. Acceptance scenarios

1. Example surplus: net consumption `-10 W`, an active `2400 W` consumer, and
   no battery reintegration produces `2410 W`.
2. A 90-priority consumer gets first budget allocation before a 50-priority
   consumer.
3. A failed high-priority allocation allows the next lower-priority consumer.
4. A 5-minute candidate activates only after continuous validity.
5. A falling surplus does not deactivate until validation is complete.
6. Production below threshold shuts down managed consumers except manual
   overrides.
7. Two grouped consumers never remain desired On together.
8. A variable-power consumer On changes the battery to its configured Off value.
9. Manager device removal is rejected while a consumer device can be removed.
10. Removing a consumer deletes only integration-created helper state.
11. Reloading preserves valid timer candidates by immutable consumer ID.
12. Per-consumer status is available as a dedicated sensor, not in selected
    sensor attributes.
