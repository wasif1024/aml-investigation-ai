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

The SRS-aligned diagram makes the trust boundaries explicit: the MCP gateway is the agents' only route to case data; external model calls receive tokenized data, and traces are redacted before export. Ground truth remains isolated from agents.

```mermaid
flowchart TB
    subgraph people["1 · People and presentation"]
        direction LR
        users["Financial-crime team<br/>L1 · L2 · MLRO · governance · admin · auditor"]
        dashboard["Web dashboard<br/>Queue · case workspace · approvals"]
        keycloak["Keycloak<br/>OpenID Connect · role-based access"]
        users -->|HTTPS| dashboard
        dashboard <-->|OIDC sign-in| keycloak
    end

    subgraph application["2 · Application services"]
        direction LR
        api["Python API<br/>Authentication · authorization"]
        services["Application services<br/>Detection R1–R5 · cases · approvals<br/>Governance · append-only audit"]
        dashboard -->|authorized requests| api
        api --> services
    end

    subgraph agents["3 · Agent runtime and control"]
        direction LR
        runtime["Agent runtime<br/>Lead + 4 specialists<br/>Draft only · no database access"]
        mcp["MCP gateway<br/>Seven case-scoped tools<br/>Sole agent data-access path"]
        redact["Trace redaction"]
        runtime -->|tool calls| mcp
        runtime -->|trace data| redact
    end

    subgraph data["4 · Data and evidence"]
        direction LR
        postgres[("PostgreSQL<br/>Synthetic records · alerts · cases<br/>Evidence · audit events")]
        evaluator["Evaluation harness"]
        groundtruth[("Ground truth<br/>Planted labels<br/>Isolated from agents")]
    end

    subgraph external["External services"]
        direction LR
        claude["Claude API<br/>Tokenized data only"]
        langsmith["LangSmith<br/>Redacted traces only"]
    end

    services -->|authorized service access| postgres
    mcp -->|case-scoped reads and draft writes| services
    evaluator -->|evaluation labels| groundtruth
    runtime -->|tokenized prompts| claude
    redact --> langsmith

    classDef human fill:#eef4fb,stroke:#527da5,color:#18324b
    classDef control fill:#e7f5f3,stroke:#087e8b,color:#18324b
    classDef agent fill:#f2ecf8,stroke:#7552a3,color:#18324b
    classDef store fill:#f5f7fa,stroke:#7890a6,color:#18324b
    classDef externalNode fill:#fff6e8,stroke:#bf8730,color:#18324b
    class users,dashboard,keycloak,api,services human
    class mcp control
    class runtime,redact agent
    class postgres,groundtruth store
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
| `packages/contracts/` | The seven MCP tools and which agent may call each |
| `config/` | Detection rule thresholds; Claude models, prices and spending caps |
| `datasets/` | Data generator, ground truth, evaluations |
| `docs/` | Requirements, review and backlog |

The project aims to align with ISO/IEC 42001 practices. It claims no certification or conformity.
