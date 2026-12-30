# MCP gateway

The seven agent tools: allowlist, schema checks and audit on every call (SRS sections 5.2 and 5.3).

`SyntheticDatasetToolBackend` implements the six read-only tools from immutable,
case-scoped projections of the label-free Phase 1 dataset. Profile and graph summaries use
only alert-linked transactions; the graph reports a one-hop limit. Prior-case results are
explicitly marked synthetic metadata without historical transaction details. Every result
still passes through `ToolGateway` for run-scoped PII tokenization and untrusted-memo
delimiting. The backend's `known_identifiers()` lists every customer name and customer,
account and counterparty ID in the dataset, and the gateway redacts each of them wherever it
appears, including inside memos (NFR-09). Matching is by whole token, so evidence and alert
IDs that contain an account ID stay citable. Rule metadata includes its configured status; the current demonstration rules
are drafts, not approved production rules.

Inject `SQLitePendingDraftStore` to enable `submit_draft`. The draft accepts typed transaction
amount/date/direction claims and alert-rule claims, each citing one case-scoped transaction
or alert. The backend checks each typed value against its evidence, renders the summary from
validated claims, maps approved limitation codes to fixed text, closes the draft with a
fixed-text `conclusion` (recommendation, confidence, limitations), and stores one immutable
draft per run/case with status `Pending review`. The same checks are public as `render_draft`, so
the approval service re-checks every L1 edit exactly as it checks the agent's draft. A draft without exactly one recommendation
(`close`, `escalate`, `request_information`), a confidence level (`low`, `medium`, `high`)
and at least one non-repeated limitation code fails schema validation (AGT-05). Evaluation ground truth is never consulted. No
reviewer API or UI is connected; token issuance, production persistence/encryption, and
end-to-end run wiring remain incomplete.
