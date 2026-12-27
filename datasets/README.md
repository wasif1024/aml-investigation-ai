# Synthetic datasets

The Phase 1 generator creates deterministic synthetic AML activity for detection and
evaluation. No real customer, account, or transaction data is authorized for this project.

## Current implementation

The repository does not currently store serialized datasets, ground-truth files, or
evaluation artifacts under this directory. [`generate_dataset`](../packages/phase1/src/aml_phase1/dataset.py)
returns an operational [`Dataset`](../packages/phase1/src/aml_phase1/models.py) containing
customers, accounts, and transactions but no ground-truth labels. The default seed is
`2026`; the same seed produces the same values.

The offline-only `generate_evaluation_fixture` function returns an `EvaluationFixture` that
contains both the operational dataset and ground-truth labels for M1 scoring.

[`project_case_evidence`](../packages/phase1/src/aml_phase1/detection.py) can derive a
`CaseEvidence` view containing only a case's linked alerts, accounts, and evidence
transactions. It rejects missing or cross-case references. Generated case IDs are opaque
sequence IDs; alert IDs reference transaction IDs rather than embedding account IDs.

The generator covers 15 months of fictional activity, including planted R1-R5 typologies,
near-misses, and an intentionally hostile transaction memo for prompt-injection testing.
That memo is part of the generated transaction data; it is not itself a ground-truth label.
Treat it as untrusted input.

## Run the evaluation

From the repository root:

```bash
make evaluate-m1
# Or choose a seed:
uv run python -m aml_phase1.evaluation --seed 2026
```

The evaluator prints a JSON report to stdout and returns a failing exit code if the gate
fails. The fixed M1 seed expects all five planted cases to be detected, all five near-misses
to be rejected, and 100% precision and recall. `make check` runs this gate as part of CI.
Evaluation can run draft rules without approving or changing them.

## Ground-truth boundary

Ground truth is used by the offline M1 evaluator, not by an integrated agent or MCP
application path. The local synthetic backend serves case-scoped reads and the pending-draft
submission, but is not an end-to-end application. Do not pass an `EvaluationFixture` to an
agent or MCP tool. `CaseEvidence` is
case-scoped and excludes labels. Its `to_backend_payload()` method maps identifiers and memo
text to field names recognized by the privacy sanitizer and omits the case ID, which stays in
verified tool context. The result remains raw and must not be sent directly to a model. The
local `SyntheticDatasetToolBackend` uses this projection for the six read-only MCP tools.
Profile metrics and counterparty edges are derived only from transactions linked to this
case's alerts; the graph can return direct counterparties only. Prior-case results are
clearly marked synthetic metadata and have no historical transaction details. Results must
still pass through `ToolGateway`, which applies the run-scoped `PiiProtector`, before
agent/tool use. `submit_draft` requires an injected persistent store and saves a
case-citation-checked, sanitized draft as `Pending review`; human review and end-to-end
application wiring are not implemented. Tests must continue to verify that ground-truth
labels cannot reach agent/tool inputs.

Draft claims are typed transaction amount/date/direction facts or alert-rule facts. The
backend checks each value against one cited item in the authenticated case and renders the
summary from validated evidence. Limitations use approved codes rendered as fixed text. These
checks use only case-scoped alerts, transactions, and configured rule metadata; evaluation
ground truth remains offline-only.

## Rehearsal boundary

`make rehearse` uses `ScriptedChatModel` to produce a fixed, synthetic investigation plan.
It does not call Claude, require an API key, create spending reservations, or consume
evaluation labels. Scripted rehearsals demonstrate runtime behavior only; they are not case
evidence, model quality measurements, or ground-truth detections.
