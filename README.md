# AML Investigation AI

A governed, agentic anti-money-laundering investigation system for a fictional bank. Fixed rules raise alerts,
Claude agents gather evidence and draft the case, and people make every decision. All data is synthetic, and nothing
is ever filed with a regulator.

**Status: Phase 1 detection and evaluation plus local security/identity foundations are implemented; application integration remains in progress.**
The M1 gate passes in CI, local `.env` hygiene is checked, and `make up` starts PostgreSQL
and imports the local Keycloak realm with the six SRS roles. The Deep Agents/MCP runtime is
a tested foundation, not an end-to-end application: the dashboard, application API, case
services, and data adapters are not yet integrated.

- [Requirements (SRS)](docs/SRS.pdf)
- [SRS review](docs/srs-review.md): what to fix before building
- [Backlog](docs/backlog.md): every requirement, by phase
- [Agent runtime foundation](docs/agent-runtime.md): roles, prompts/skills, tool boundaries, planning and privacy
- [Governance scope](docs/governance/aims-scope.md): system, roles, data, boundaries, and exclusions
- [Local development](docs/local-development.md): Compose startup and Keycloak role IDs
- [Local secrets](docs/local-secrets.md): local-only secret handling and checks
- [CI/CD architecture](docs/cicd.md): quality gates and release pipeline

## System architecture

This diagram uses grouped zones and directional flows while distinguishing implemented
foundations from pending integrations. Green is implemented, dashed gray is planned or not
connected, and amber marks external APIs. See the
[system architecture document](docs/architecture.md) for execution order and trust details.

[![Current AML Investigation AI architecture](docs/architecture.svg)](docs/architecture.svg)

## Getting started

Needs Docker Compose v2, curl, uv and make.

```bash
cp .env.example .env   # then set the local passwords
chmod 600 .env
make up                # starts local infrastructure and imports the six-role Keycloak realm
make check             # formatting, linting, secret checks, tests, and M1 evaluation
make rehearse            # deterministic model-free structured-planning rehearsal
```

See [local development setup](docs/local-development.md) for the realm and role setup; no
test users are seeded. The application UI/API and case services are not part of this stack yet.

## Layout

| Folder | Contents |
| --- | --- |
| `apps/` | Dashboard, API, agent runtime |
| `services/` | Detection engine, case, approval, governance, audit, MCP gateway |
| `packages/phase1/` | Synthetic generator, deterministic detection, and M1 evaluation |
| `packages/contracts/` | MCP tool allowlists and run-scoped privacy contracts |
| `config/`, `skills/` | Detection thresholds; approved agent prompts and preloaded skills |
| `datasets/` | Synthetic-data documentation and the ground-truth boundary |
| `docs/` | Requirements, architecture, governance scope, reviews and backlog |

The project aims to align with ISO/IEC 42001 practices. It claims no certification or conformity.
