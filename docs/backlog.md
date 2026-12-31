# Backlog

Every SRS requirement, by the phase that delivers it. "Review" numbers refer to [srs-review.md](srs-review.md).

## Phase 1, weeks 1-2: foundation and data
- [x] Local infrastructure bootstrap imports the Keycloak realm with the six SRS roles (NFR-06)
- [ ] NFR-16 One-command setup starts the full application stack; current `make up` starts local infrastructure only
- [x] Seeded data generator with ground truth, near-misses and injection memos (SRS 6.1; review 1, 10)
- [x] DET-01 Ingest and validate
- [x] DET-02 Rules R1 to R5 in Python (NFR-01, NFR-05)
- [x] DET-03 Alerts
- [x] DET-04 Group alerts into cases
- [x] DET-05 Approved rule versions only
- [x] AUD-01 Hash-chained audit log, moved from phase 3 because DET-05 and AGT-08 must log refusals; adapt WindOps `audit-service` (review 11)
- [x] NFR-08 Local-only secret hygiene: ignored/private `.env`, value-free template, and automated checks
- [x] NFR-14 CI, including the deterministic Phase 1 evaluation
- [x] Initial governance scope draft (SRS 8.1; governance review and approval pending)

**Gate M1:** EV-01 passes in CI: every planted typology is detected, all planted near-misses
are rejected, and the controlled synthetic set meets 100% precision and recall.

## Phase 2, weeks 3-4: agents and tools

The governed runtime foundation is implemented. The allowlist, approved prompt/skill loader,
plan-before-tools helper, privacy guards, and JWT MCP server have tests, but Phase 2 is not
complete until all seven application-backed tools, token issuance, run controls, and
end-to-end behavior are integrated. The local synthetic backend implements all seven tools
when configured with a persistent draft store; reviewer workflow and application wiring
remain incomplete.

- [x] MCP gateway with seven case-scoped tools (local synthetic adapter; SRS 5.2, 5.3; NFR-07, NFR-12; review 3, 5, 6)
- [x] Spending caps per run and for the project, reserved before planner, lead, and specialist model calls; draft pricing remains blocked until governance approval (NFR-04)
- [x] Free rehearsal mode with a deterministic scripted model and no API key or spending reservation
- [x] Deep Agents restricted to the allowlist, with a test (review 2)
- [x] CASE-01 Case states, role-authorized transitions, stopped-run flag, and open/terminal case alert policy (review 4)
- [x] CASE-02 Assignment: persistent owner, L2 reassignment, queues, and audit history
- [x] AGT-01 Owner starts a run: assigned-L1 owner, persisted run record, atomic state transition
- [x] AGT-02 Stored plan foundation; persist before invoking the lead
- [x] AGT-03 Delegation, with data only through MCP: fixed specialist targets and objective-only task calls
- [x] AGT-04 Typed evidence claims; validate citations and amount/date/direction/rule values, then render the summary
- [x] AGT-05 Recommendation, confidence, limitations: required schema fields, at least one limitation code, fixed-text conclusion
- [x] AGT-06 Run limits (NFR-11): steps, tool calls, wall clock, tokens and cost; stop, save sanitized partial work, flag the case
- [x] AGT-08 Agents stop at Pending review
- [x] GOV-01 Approved models only: per-agent register, refused before any API call and logged
- [x] GOV-02 Approved prompts and preloaded skills only
- [x] NFR-09 Only tokenized data reaches Claude (review 6): known names and IDs redacted from all gateway results, memos included
- [ ] Three real runs, at most $0.30: measure cost and time (NFR-02)

**Gate M2:** a cited draft, built through MCP tools only. Keep LangSmith off until OBS-01 passes.

## Phase 3, weeks 5-6: review and control
- [x] HIT-01 Accept, edit or reject, with edits re-checked (review 7): reasons required, versioned drafts, append-only decisions
- [x] HIT-02 Close as false positive: L1 owner alone, on an accepted close draft; records user, time, reason, draft version
- [x] HIT-03 Four-eyes approval: owner proposes on an accepted escalate draft; only an L2 who did not investigate or review decides
- [x] HIT-04 SAR draft export: MLRO after an independent L2; JSON and PDF; recorded and audited; nothing filed
- [x] GOV-03 Kill switch: governance officer only; new runs refused and logged; running ones stop at the next step
- [x] AUD-02 Evidence package (NFR-13): tokenized full case history with digest; verifies offline
- [x] OBS-01 Trace redaction (NFR-10): anonymizer covers inputs, outputs, metadata and errors; leakage-tested on captured request bodies
- [x] OBS-02 Trace tags: case, run, model and prompt version on every trace; fails closed without an anonymizing client
- [ ] Core evaluation set, 15 runs, at most $1.50

**Gate M3:** one case runs end to end, to SAR draft export.

## Phase 4, weeks 7-8: dashboard, tests, release
- [x] UI-01 Queue (NFR-03): queue API (filters, counts, JWT and role checks) and the dashboard queue page with Keycloak PKCE sign-in
- [ ] UI-02 Case workspace
- [ ] UI-03 Approval center
- [ ] Full evaluation set, 60 runs, at most $6.00, EV-01 to EV-09
- [ ] Risk register and impact assessment, each risk linked to a test (SRS 8.2, 8.3)
- [ ] Acceptance scenario (SRS 9.3), demo and walkthrough

P1, cut these first:
- [ ] CASE-03 Age timer
- [ ] AGT-07 Resume after a crash
- [ ] GOV-04 Incidents
- [ ] UI-04 Governance center
- [ ] UI-05 Audit viewer
- [ ] NFR-15 Accessibility

**Gate M4:** every evaluation target met, and the demo is reproducible.
