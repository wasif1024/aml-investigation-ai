# MCP gateway

The seven agent tools: allowlist, schema checks and audit on every call (SRS sections 5.2 and 5.3).

`SyntheticDatasetToolBackend` is a local read-only adapter for `get_case`,
`get_transactions`, and `explain_rule_hit`. It builds immutable case projections from the
label-free Phase 1 dataset; every result still passes through `ToolGateway` for run-scoped
PII tokenization and untrusted-memo delimiting. Rule metadata includes its configured status;
the current demonstration rules are drafts, not approved production rules.

The other four tools, token issuance, and end-to-end run wiring are not implemented. The
adapter deliberately fails unsupported calls rather than returning placeholder data.
