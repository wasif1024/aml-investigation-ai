# Detection engine (Python)

Deterministic rules R1 to R5 (SRS section 6.3), with money as integer cents. Covers DET-02 and DET-03.

Status: Phase 1 rules R1-R5 implemented in `packages/phase1`.
Draft thresholds remain in `config/detection-rules.yaml`; the engine refuses them unless
their `status` is explicitly `approved`.
