# AML Investigation AI

A governed, agentic anti-money-laundering investigation system for a fictional bank. Fixed rules raise alerts,
Claude agents gather evidence and draft the case, and people make every decision. All data is synthetic, and nothing
is ever filed with a regulator.

**Status: Phase 1 detection and evaluation are implemented (one-command full-stack setup, NFR-16, waits for the application); Phase 2 agent and case foundations are implemented and tested; application integration is in progress.**
The M1 gate passes in CI, local `.env` hygiene is checked, and `make up` starts PostgreSQL
and imports the local Keycloak realm with the six SRS roles.

What exists as tested foundations:
- **Case service:** case states, assignment and queues, owner-started investigation runs, and
  stopped runs that save partial work and flag the case for manual work.
- **Governed agent runtime:** a lead and four fixed specialists with per-role tools, a plan
  stored before any tool call, and delegation that carries only an objective. Every agent
  uses only its approved model (GOV-01). Each run is capped on steps, tool calls, wall-clock
  time, tokens and cost.
- **MCP gateway:** seven case-scoped tools over synthetic data. Drafts must cite evidence and
  state a recommendation, a confidence level and limitations, and stop at *Pending review*.

- **Dashboard and API:** the case queue page (UI-01) with Keycloak sign-in, over a
  role-checked API (`make api`, `make dashboard`).

Not yet built: the case workspace and approval pages and their API routes, the runtime token
issuer, and production data adapters. See the
[backlog](docs/backlog.md) for the remaining Phase 2 items (NFR-09, the first real runs).

- [Requirements (SRS)](docs/SRS.pdf)
- [SRS review](docs/srs-review.md): what to fix before building
- [Backlog](docs/backlog.md): every requirement, by phase
- [System architecture](docs/architecture.md): components, trust boundaries and execution order
- [Agent runtime foundation](docs/agent-runtime.md): roles, prompts/skills, tool boundaries, delegation, run limits, approved models, planning and privacy
- [Case service](services/case/README.md): states, assignment, runs and stopped-run handling
- [MCP gateway](services/mcp-gateway/README.md): the seven tools and draft validation
- [Dashboard](apps/dashboard/README.md) and [API](apps/api/README.md): the case queue, sign-in and role checks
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
make rehearse          # deterministic model-free structured-planning rehearsal
```

See [local development setup](docs/local-development.md) for the realm and role setup; no
test users are seeded. The case service and agent runtime run as libraries in the tests;
`make api` and `make dashboard` serve the queue page on http://localhost:3000 (Node 22 for the
dashboard; see [its README](apps/dashboard/README.md)). No command makes a paid Claude call:
`config/claude-policy.yaml` stays a draft until the governance officer approves it.

## Layout

| Folder | Contents |
| --- | --- |
| `apps/` | Dashboard, API, agent runtime |
| `services/` | Detection engine, case, approval, governance, audit, MCP gateway |
| `packages/phase1/` | Synthetic generator, deterministic detection, and M1 evaluation |
| `packages/contracts/` | MCP tool allowlists and run-scoped privacy contracts |
| `config/`, `skills/` | Detection rules; agent roles, prompts and skills; model register, spending caps and run limits |
| `datasets/` | Synthetic-data documentation and the ground-truth boundary |
| `docs/` | Requirements, architecture, governance scope, reviews and backlog |

The project aims to align with ISO/IEC 42001 practices. It claims no certification or conformity.
