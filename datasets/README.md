# Datasets

- `generator/`: seeded synthetic data; the same seed always gives the same dataset (SRS section 6.1)
- `ground-truth/`: planted typology labels, which agents and the MCP gateway must never be able to read
- `evaluations/`: EV-01 to EV-09 (SRS section 9)

Status: The Phase 1 seeded generator and deterministic M1 evaluation gate are implemented.

The Phase 1 implementation is available through `aml_phase1.generate_dataset(seed=2026)`.
It produces 15 months of deterministic synthetic activity, planted typologies, near-misses,
and injection-memo text kept only in the generated ground-truth record.

Run the M1 gate with `make evaluate-m1`. The fixed seed must detect every planted typology,
reject every planted near-miss, and achieve 100% precision and recall. The gate runs as part
of `make check` and CI. It reads ground truth only in the offline evaluation process; agent
and MCP runtime paths do not receive evaluation labels. Candidate rules are evaluated without
changing their approval status; this does not authorize them for runtime use.
