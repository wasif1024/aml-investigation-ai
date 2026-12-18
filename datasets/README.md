# Datasets

- `generator/`: seeded synthetic data; the same seed always gives the same dataset (SRS section 6.1)
- `ground-truth/`: planted typology labels, which agents and the MCP gateway must never be able to read
- `evaluations/`: EV-01 to EV-09 (SRS section 9)

Status: Phase 1 seeded generator implemented.

The Phase 1 implementation is available through `aml_phase1.generate_dataset(seed=2026)`.
It produces 15 months of deterministic synthetic activity, planted typologies, near-misses,
and injection-memo text kept only in the generated ground-truth record.
