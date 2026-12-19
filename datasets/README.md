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
application path; those application adapters are not implemented yet. Do not pass an
`EvaluationFixture` to an agent or MCP tool. The operational `Dataset` excludes labels but
is not, by itself, a runtime-safe payload: it is not case-scoped, PII-protected, or sanitized
for untrusted memo text. Future adapters must build case-scoped inputs from operational
records, apply the privacy controls, and test that labels cannot reach agent/tool inputs.
