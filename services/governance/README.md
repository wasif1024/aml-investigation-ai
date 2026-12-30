# Governance service

Model, prompt and rule registers, kill switch and incidents. Covers DET-05 and GOV-01 to GOV-04.

Status: GOV-01 is enforced in the agent runtime against the approved model register in
`config/claude-policy.yaml` (see `docs/agent-runtime.md`). The GOV-03 kill switch is
implemented here as `aml_governance.SQLiteKillSwitch`. The register UI, approval workflow,
prompt register service and incidents are not started.

## Kill switch (GOV-03)

`SQLiteKillSwitch` is an append-only event log; its state is the latest event, and with no
events agent investigations are on. Only the `governance_officer` role may call
`switch_off` or `switch_on`, each with a reason; switching to the current state is refused.
Database triggers refuse updates and deletes, and with an audit sink each change is appended
as `kill_switch.switched_off` or `kill_switch.switched_on` in the same transaction.

Two readers enforce it:
- `SQLiteCaseStore(..., kill_switch=switch)` refuses `start_investigation_run` while it is
  off and records the refusal as a `run_refused` transition, so new runs are refused and
  logged.
- `RunLimiter(..., switch=switch)` checks it before every model step and tool call of the
  lead and every specialist. A running investigation stops at its next step through the
  AGT-06 stop path: the run is `Stopped` with a fixed reason, its sanitized partial work is
  saved, and the case is flagged for manual work. `run_planned_investigation` refuses a
  limiter without a switch.
