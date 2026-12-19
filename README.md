# AML Investigation AI

A governed, agentic anti-money-laundering investigation system for a fictional bank. Fixed rules raise alerts,
Claude agents gather evidence and draft the case, and people make every decision. All data is synthetic, and nothing
is ever filed with a regulator.

**Status: Phase 1 data/detection and the Phase 2 agent-runtime foundation are implemented; application integration remains in progress.**
The seeded 15-month dataset, R1-R5 detection engine, alert/case grouping, approved-rule enforcement, and
hash-chained audit log are implemented. The deterministic M1 evaluation gate passes in CI with every planted
typology detected and near-miss rejected. The secure Deep Agents/MCP foundation is not yet connected to the
application backend, and there is no user-facing dashboard.

- [Requirements (SRS)](docs/SRS.pdf)
- [SRS review](docs/srs-review.md): what to fix before building
- [Backlog](docs/backlog.md): every requirement, by phase
- [Agent runtime foundation](docs/agent-runtime.md): roles, prompts/skills, tool boundaries, planning and privacy
- [Local secrets](docs/local-secrets.md): local-only secret handling and checks
- [CI/CD architecture](docs/cicd.md): quality gates and release pipeline

## System architecture

This diagram distinguishes implemented foundations from integrations still pending. The
agents' only data path is the case-scoped MCP gateway; model calls pass privacy checks, plans
are persisted before MCP use, and ground truth remains isolated from agents. See the
[system architecture document](docs/architecture.md) for execution order, trust boundaries,
and component status.

```mermaid
flowchart TB
    subgraph runtime["Agent runtime foundation"]
        planner["Sanitize brief + request structured plan"]
        plancheck["Validate PII + specialist coverage"]
        store[("SQLite plan store<br/>commit before tools")]
        registry["Approved prompts +<br/>preloaded skills"]
        lead["Deep Agents lead"]
        specialists["Four fixed specialists"]
        privacy["Role allowlists + PII middleware"]
        plancheck --> store --> lead
        registry --> lead
        registry --> specialists
        lead -->|"task · lead only"| specialists
        specialists --> lead
        lead --> privacy
        specialists --> privacy
    end

    subgraph boundaries["External boundaries"]
        model["Anthropic Claude<br/>tokenized data only"]
        mcp["JWT MCP gateway<br/>7 strict case-scoped tools"]
        issuer["Runtime JWT issuer<br/>pending"]
        backend["Application data adapter<br/>integration pending"]
    end

    privacy -->|"model calls"| model
    planner -->|"sanitized planning prompt"| model
    model -. "structured plan" .-> plancheck
    privacy -->|"tool calls"| mcp
    issuer -. "run token" .-> mcp
    mcp -. "backend adapter pending" .-> backend

    subgraph existing["Implemented foundations and isolated labels"]
        detection["Phase 1<br/>Synthetic data · R1–R5 · case grouping"]
        evaluation["M1 EV-01 gate implemented<br/>full EV-01–EV-09 suite planned"] -. "evaluation only" .-> truth[("Ground truth<br/>isolated from agents")]
    end
    detection -. "application integration pending" .-> services

    subgraph planned["Human workflow — planned"]
        staff["Case owners and reviewers"] --> app["Dashboard and authenticated API"]
        app --> services["Case, assignment, approval services"]
        services --> database[("PostgreSQL adapter pending")]
    end
    services -. "run orchestration pending" .-> planner
    backend -. "operational reads and draft writes pending" .-> services
    privacy -. "redacted tracing; off by default" .-> traces["LangSmith"]

    classDef implemented fill:#e8f4ea,stroke:#27824b,color:#173b24
    classDef planned fill:#f4f5f6,stroke:#7a8288,stroke-dasharray:5 5,color:#30363b
    classDef boundary fill:#e8f3f5,stroke:#167c8c,color:#173b46
    classDef externalNode fill:#fff5e5,stroke:#b6802c,color:#463418
    class planner,plancheck,store,registry,lead,specialists,privacy,detection,evaluation,truth implemented
    class backend,issuer,staff,app,services,database planned
    class mcp boundary
    class model,traces externalNode
```

## Getting started

Needs Docker Compose v2, curl, uv and make.

```bash
cp .env.example .env   # then set the local passwords
chmod 600 .env
make up                # starts services and imports the local Keycloak realm with six roles
make check             # formatting, linting, secret checks, tests, and M1 evaluation
```

See [local development setup](docs/local-development.md) for the realm, role names, and
local login details.

## Layout

| Folder | Contents |
| --- | --- |
| `apps/` | Dashboard, API, agent runtime |
| `services/` | Detection engine, case, approval, governance, audit, MCP gateway |
| `packages/contracts/` | MCP tool allowlists and run-scoped privacy contracts |
| `config/`, `skills/` | Detection thresholds; approved agent prompts and preloaded skills |
| `datasets/` | Data generator, ground truth, evaluations |
| `docs/` | Requirements, architecture, reviews and backlog |

The project aims to align with ISO/IEC 42001 practices. It claims no certification or conformity.
