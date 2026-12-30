# Approval service

Draft review, four-eyes approval and SAR draft export. Covers HIT-01 to HIT-04.

Status: HIT-01 draft review, HIT-02 false-positive closure and HIT-03 four-eyes escalation
are implemented as a SQLite foundation (`aml_approval`). HIT-04, the API in front of it and
production persistence are not started.

## Draft review (HIT-01)

`SQLiteDraftReviewStore` keeps every version of a case's draft and every review decision.

- The agent's submitted draft is imported once as version 1 (`import_agent_draft`).
- Only the case's assigned L1 investigator may decide, and only while the case is
  `Pending review` (checked through the case store).
- `accept`, `edit` and `reject` each need a non-empty reason; a decision without one is
  refused, and the database also rejects an empty reason.
- An edit is a typed draft, like the agent's. It goes through the same `render_draft` check
  the agent's `submit_draft` uses: schema, citations to current-case evidence, amount, date,
  direction and rule values, the recommendation, confidence and limitations, and the privacy
  check. A failing edit stores nothing. A passing edit becomes the next version, rendered with
  the original run's tokens (SRS review 7).
- Each decision records the actor, role, action, reason, draft version, time, and whether
  the recommendation changed. A reject always counts as a change.
- An accepted version is final. A rejected version can be replaced by an edit, which can
  then be accepted.
- Draft versions and decisions are append-only: database triggers refuse updates and
  deletes. When an audit sink such as `HashChainedAuditLog` is given, each decision is
  appended as a `draft.decision` event in the same transaction, before it is committed.

## False-positive closure (HIT-02)

`close_false_positive` lets the case's assigned L1 close a `Pending review` case alone. It
needs a reason, and the latest draft version must be accepted and recommend `close`. To
close against a draft that recommends something else, the L1 first edits the draft, with a
reason, and accepts the edit; a rejected draft is never the basis for closure. The case
store records the user, role, time, reason and draft version atomically. With an audit sink,
a `case.closed_false_positive` event follows the case write; the two stores are separate
databases, so the persistent audit wiring (AUD-01 sink) must make this durable.

## Four-eyes escalation (HIT-03)

`propose_escalation` lets the L1 owner propose escalation, with a reason, on an accepted
draft version that recommends `escalate`; like closure, a different recommendation must be
edited first. `approve_escalation` and `reject_escalation` pass `reviewers(case_id)`
(everyone who decided on or wrote a draft version) to the case store, which refuses any L2
who investigated or reviewed the case. Self-approval is therefore refused whatever role the
person signs in with. Each step appends an `escalation.*` audit event when a sink is given.
