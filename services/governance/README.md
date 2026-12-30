# Governance service

Model, prompt and rule registers, kill switch and incidents. Covers DET-05 and GOV-01 to GOV-04.

Status: GOV-01 is enforced in the agent runtime against the approved model register in
`config/claude-policy.yaml` (see `docs/agent-runtime.md`). The register UI, approval
workflow, prompt register service, kill switch and incidents are not started.
