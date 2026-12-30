# Audit service

Append-only, hash-chained log and case evidence packages. Covers AUD-01 and AUD-02.

Status: the AUD-01 hash chain is in `packages/phase1` (`HashChainedAuditLog`, with the shared
`entry_digest`). AUD-02 evidence packages are implemented here (`aml_audit`). A durable,
database-backed audit sink and the API in front of exports are pending.

## Case evidence package (AUD-02, NFR-13)

`build_evidence_package` gathers one case's history into a single JSON document:

- the case record and its alerts, accounts and transaction evidence;
- every investigation run (with stop reasons and saved partial work);
- every state transition, draft version, review decision and SAR draft export;
- the approved model per agent and the pinned prompt and skill versions;
- the case's audit-log entries and its tool-call audit events;
- one timeline merged from all of these, in time order.

Only an `auditor` or the `mlro` may export one. Personal data is tokenized once over the
whole package with a protector that knows the case's names and IDs (NFR-09, EV-07); a final
check refuses the export if anything raw remains. Audit entries are kept exactly as logged
so their hashes still check; an entry whose payload holds personal data, such as a reason
naming someone, keeps its hashes but has its payload withheld.

A SHA-256 digest of the canonical package is embedded as `package_sha256`.
`verify_evidence_package` needs only the package bytes: it recomputes the digest and every
included audit entry's hash with the same `entry_digest` the log uses, so any change to the
package or a forged audit payload is detected without database access.
