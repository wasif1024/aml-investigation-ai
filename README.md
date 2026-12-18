# AML Investigation AI

A governed, agentic anti-money-laundering investigation system for a fictional bank. Fixed rules raise alerts,
Claude agents gather evidence and draft the case, and people make every decision. All data is synthetic, and nothing
is ever filed with a regulator.

**Status: Phase 1 data/detection is implemented; Phase 2 agent-runtime foundation is in progress on a feature branch.**
The seeded 15-month dataset, R1-R5 detection engine, alert/case grouping, approved-rule enforcement, and
hash-chained audit log are implemented. The secure Deep Agents/MCP foundation is being built, but it is not
yet connected to the application backend and there is no user-facing dashboard.

- [Requirements (SRS)](docs/SRS.pdf)
- [SRS review](docs/srs-review.md): what to fix before building
- [Backlog](docs/backlog.md): every requirement, by phase
- [Agent runtime foundation](docs/agent-runtime.md): roles, prompts/skills, tool boundaries, planning and privacy
- [CI/CD architecture](docs/cicd.md): quality gates and release pipeline

## System architecture

The SRS-aligned diagram makes the trust boundaries explicit: the MCP gateway is the agents' only route to case data; external model calls receive tokenized data, and traces are redacted before export. Ground truth remains isolated from agents.

```mermaid
flowchart LR
    people["People<br/>L1 · L2 · MLRO · governance · admin · auditor"]
    dashboard["Dashboard<br/>Queue · case workspace · approvals"]
    identity["Keycloak<br/>OIDC · role-based access"]
    api["Python API<br/>Authentication · authorization"]
    services["Application services<br/>Detection R1–R5 · cases · approvals<br/>Governance · append-only audit"]
    database[("PostgreSQL<br/>Synthetic records · alerts · cases<br/>Evidence · audit events")]

    runtime["Agent runtime<br/>Lead + 4 specialists<br/>Draft only · no database access"]
    mcp["MCP gateway<br/>Seven case-scoped tools<br/>Agents' only data-access path"]
    claude["Claude API<br/>Tokenized data only"]
    redaction["Trace redaction"]
    langsmith["LangSmith<br/>Redacted traces only"]

    evaluator["Evaluation harness"]
    truth[("Ground truth<br/>Planted labels · isolated from agents")]

    people -->|HTTPS| dashboard
    dashboard -->|OIDC sign-in| identity
    dashboard -->|authorized requests| api
    api --> services
    services --> database

    runtime -->|tool calls| mcp
    mcp -->|case-scoped reads and draft writes| services
    runtime -->|tokenized prompts| claude
    runtime -->|trace data| redaction
    redaction --> langsmith

    evaluator -->|evaluation labels only| truth

    classDef human fill:#eef4fb,stroke:#527da5,color:#18324b
    classDef service fill:#f5f8fb,stroke:#7890a6,color:#18324b
    classDef agent fill:#f2ecf8,stroke:#7552a3,color:#18324b
    classDef gateway fill:#e7f5f3,stroke:#087e8b,color:#18324b
    classDef store fill:#f5f7fa,stroke:#7890a6,color:#18324b
    classDef externalNode fill:#fff6e8,stroke:#bf8730,color:#18324b
    class people,dashboard,identity human
    class api,services service
    class runtime,redaction agent
    class mcp gateway
    class database,evaluator,truth store
    class claude,langsmith externalNode
```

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
| `packages/contracts/` | MCP tool allowlists and run-scoped privacy contracts |
| `config/`, `skills/` | Detection thresholds; approved agent prompts and preloaded skills |
| `datasets/` | Data generator, ground truth, evaluations |
| `docs/` | Requirements, review and backlog |

The project aims to align with ISO/IEC 42001 practices. It claims no certification or conformity.
