# Synthetic datasets

The Phase 1 generator creates deterministic synthetic AML activity for detection and
evaluation. No real customer, account, or transaction data is authorized for this project.

## Current implementation

The repository does not currently store serialized datasets, ground-truth files, or
evaluation artifacts under this directory. Data is generated in memory by
[`generate_dataset`](../packages/phase1/src/aml_phase1/dataset.py), which returns a
[`Dataset`](../packages/phase1/src/aml_phase1/models.py) with customers, accounts,
transactions, and ground-truth labels. The default seed is `2026`; the same seed produces
the same values.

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
application path; those application adapters are not implemented yet. **The current
`Dataset` object contains both operational records and ground-truth labels.** It is not a
runtime-safe payload and must not be passed wholesale to an agent or MCP tool. When
application data adapters are added, they must construct case-scoped inputs that exclude
`ground_truth` and tests must verify that labels cannot reach agent/tool inputs.
