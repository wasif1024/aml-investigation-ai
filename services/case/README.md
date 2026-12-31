# Case service

Case states, assignment and alert grouping. Covers DET-04 and CASE-01 to CASE-03.

Status: CASE-01 state transitions and persistent SQLite foundation are implemented.

## State and role model

The service defines:

- `New`, `Assigned`, `In review`, `Pending review`, `Info requested`, `L2 review`,
  `MLRO review`, and three terminal states.
- Explicit role-authorized transitions. `manual_work` is a flag, not a state; a stopped
  run preserves the prior case state.
- Escalation is four-eyes (HIT-03): the L1 owner proposes it with `propose_escalation`, and
  only an L2 who did not investigate the case may `approve_escalation` or
  `reject_escalation`. L2 rejection returns the case to `Pending review`. MLRO rejection also
  returns it to `Pending review`.
- MLRO approval closes the case as `Closed escalated`. Only the case's assigned L1 may close
  it as a false positive, through `close_false_positive` (HIT-02); the generic `transition`
  refuses that action. L1/L2 may close a reviewed case as closed without escalation.
- A new alert stays on the existing open case. A new alert on a terminal case is rejected
  and must create a separate case.

State transitions are serialized atomically and append an immutable transition-history row.

## Queue (UI-01)

Each case records its `typologies` (from its alerts' rules; `add_alert` adds new ones) and
`opened_at`. `queue(...)` filters by state, owner or unassigned, typology, and minimum or
maximum age in days, and returns a `QueueResult` with the matching cases and counts by state,
typology and owner over exactly those cases.

## Assignment

An L1 or L2 assigning a new case sets `Assigned` and records the assigned L1. L2 may reassign
an open case to another L1, and reassignment leaves the case in its current state. Assignment
queues are available for a specific assignee and for unassigned cases. Assignment history
records the actor, action, time, reason, and assignee. Terminal cases cannot be reassigned.

## Investigation runs

The assigned L1 investigator is the only owner allowed to start a case run. Starting a run
is atomic: the run record is inserted, the case moves from `Assigned` to `In review`, and
the state-transition history is appended in the same SQLite transaction. A duplicate run ID,
an unassigned case, a non-owner caller, or a second active run is rejected.

`stop_investigation_run` records a run that hit an AGT-06 limit or failed. Atomically, it
marks the run `Stopped` with its reason, time, and already-sanitized partial work; sets the
case's `manual_work` flag while keeping its state (NFR-11); and appends a `stop_run`
transition by the `system` role. Only a `Running` run can be stopped.

## False-positive closure (HIT-02)

`close_false_positive` closes a `Pending review` case. Only its assigned L1 investigator may
do it, with a non-empty reason and the positive draft version the decision rests on. The
transition row records the user, role, time, reason and draft version in one write, and
`closure(case_id)` reads it back. The approval service calls it only for an accepted
version that recommends `close`.

## Four-eyes escalation (HIT-03)

`propose_escalation` is for the case's assigned L1, from `Pending review`, with a reason and
the draft version, and moves the case to `L2 review`. `approve_escalation` (to `MLRO review`)
and `reject_escalation` (back to `Pending review`) need the L2 role, a reason, and an actor
who is not an investigator of the case. `investigators(case_id)` lists everyone ever
assigned the case, every run owner, and everyone who started a run, submitted a draft,
requested or returned information, proposed the escalation or closed the case. A caller can
add people only it knows about through `other_investigators`; the approval service passes
its draft reviewers. An L2 who only assigned or reassigned the case stays independent. Each
decision row records the proposal's draft version. The generic `transition` refuses all
three actions.

## MLRO approval (HIT-04)

`approve_sar` (to `Closed escalated`) and `reject_sar` (to `Pending review`) need the MLRO
role, a reason, an actor who is not an investigator, and an L2 approval after the latest
proposal by a different person. `transitions(case_id)` returns the full history, including
draft versions. The generic `transition` refuses both actions.
