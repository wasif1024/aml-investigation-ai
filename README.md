# AML Investigation AI

A governed, agentic anti-money-laundering investigation system for a fictional bank. Fixed rules raise alerts,
Claude agents gather evidence and draft the case, and people make every decision. All data is synthetic, and nothing
is ever filed with a regulator.

**Status: Phase 1 foundation started.** The structure, local infrastructure, tool allowlist and checks exist.
The seeded 15-month dataset, R1-R5 detection engine, alert/case grouping, approved-rule enforcement, and
hash-chained audit log are implemented. Agents and screens are not built yet.

- [Requirements (SRS)](docs/SRS.pdf)
- [SRS review](docs/srs-review.md): what to fix before building
- [Backlog](docs/backlog.md): every requirement, by phase
- [CI/CD architecture](docs/cicd.md): quality gates and release pipeline

## System architecture

The diagram follows the SRS trust boundaries: the MCP gateway is the agents' only route to case data; external model calls receive tokenized data, and tracing is redacted before export. Ground truth remains isolated from agents.

![AML Investigation AI system architecture](docs/architecture.svg)

## Getting started

Needs Docker, uv and make.

```bash
cp .env.example .env   # then set the two passwords
make up                # PostgreSQL on localhost:5434, Keycloak on localhost:8180
make check             # formatting, linting and tests
```

## Layout

| Folder | Contents |
| --- | --- |
| `apps/` | Dashboard, API, agent runtime |
| `services/` | Detection engine, case, approval, governance, audit, MCP gateway |
| `packages/contracts/` | The seven MCP tools and which agent may call each |
| `config/` | Detection rule thresholds; Claude models, prices and spending caps |
| `datasets/` | Data generator, ground truth, evaluations |
| `docs/` | Requirements, review and backlog |

The project aims to align with ISO/IEC 42001 practices. It claims no certification or conformity.
