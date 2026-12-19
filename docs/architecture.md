# System architecture

This is the current architecture and implementation boundary for the AML investigation
project. Solid, green components have code in the repository; dashed, gray components are
planned or not yet connected. The agent-runtime and MCP work is a foundation, not an
end-to-end production system.

## Context and trust boundaries

```mermaid
flowchart TB
    subgraph people["Human workflow — planned"]
        staff["Case owners and reviewers"]
        portal["Dashboard and review screens<br/>not implemented"]
        api["Authenticated application API<br/>not implemented"]
        staff --> portal --> api
    end

    subgraph platform["Case platform — integration pending"]
        keycloak["Keycloak 26<br/>local realm · six SRS roles"]
        cases["Case, assignment, approval<br/>and governance services<br/>not implemented"]
        postgres[("PostgreSQL<br/>container available; app adapter pending")]
        portal -. "OIDC login" .-> keycloak
        keycloak -. "identity tokens" .-> api
        api -. "application requests" .-> cases
        cases -. "operational records" .-> postgres
    end

    subgraph phase1["Phase 1 — implemented"]
        synthetic["Synthetic data and ground-truth generator"]
        detect["Deterministic R1–R5 detection"]
        group["Alert validation and case grouping"]
        synthetic --> detect --> group
    end
    group -. "case-service integration pending" .-> cases

    subgraph runtime["Governed agent runtime — foundation"]
        orchestrator["Run entry point<br/>application wiring pending"]
        sanitize["Sanitize and delimit<br/>untrusted case content"]
        planner["Structured plan generator"]
        plancheck["Validate PII and exact<br/>specialist coverage"]
        planstore[("SQLitePlanStore<br/>local persistence foundation")]
        registry["Approved role, prompt,<br/>and preloaded skill registry"]
        lead["Deep Agents lead<br/>get_case · submit_draft · task"]
        specialists["Four fixed specialists<br/>transactions · profile · network · narrative"]
        guard["Per-role tool allowlist<br/>and PII middleware"]

        orchestrator --> sanitize --> planner
        planner --> plancheck --> planstore
        planstore -->|"commit before MCP use"| lead
        registry --> lead
        registry --> specialists
        lead -->|"task; lead only"| specialists
        specialists --> lead
        lead --> guard
        specialists --> guard
    end
    cases -. "case/run context" .-> orchestrator

    subgraph external["Protected external boundaries"]
        model["Anthropic Claude<br/>tokenized inputs only"]
        mcp["FastMCP gateway<br/>JWT verification · seven strict tools"]
        issuer["Runtime JWT issuer<br/>not implemented"]
        backend["ToolBackend adapter<br/>application connection pending"]
        audit["Hashed tool audit events<br/>production sink pending"]
        tracing["LangSmith<br/>optional · disabled by default"]
    end

    planner -->|"sanitized brief"| model
    model -->|"typed plan"| plancheck
    guard -->|"model calls"| model
    model -->|"response checked before use"| guard
    guard -->|"case-scoped tool calls"| mcp
    orchestrator -. "run claims/token pending" .-> issuer
    issuer -. "runtime token" .-> mcp
    mcp -. "backend protocol; adapter pending" .-> backend
    backend -. "operational reads and draft write" .-> cases
    backend -. "case data" .-> mcp
    mcp -. "hash-only event interface" .-> audit
    guard -. "redact before export, when enabled" .-> tracing

    subgraph evaluation["Evaluation — isolated from agents"]
        harness["M1 synthetic evaluation gate<br/>implemented"]
        truth[("Synthetic ground truth<br/>never exposed to agents")]
        harness -. "evaluation only" .-> truth
    end

    classDef implemented fill:#e8f4ea,stroke:#27824b,color:#173b24
    classDef planned fill:#f4f5f6,stroke:#7a8288,stroke-dasharray:5 5,color:#30363b
    classDef boundary fill:#e8f3f5,stroke:#167c8c,color:#173b46
    classDef externalNode fill:#fff5e5,stroke:#b6802c,color:#463418
    class synthetic,detect,group,orchestrator,sanitize,planner,plancheck,planstore,lead,specialists,guard implemented
    class keycloak,postgres implemented
    class staff,portal,api,cases,backend,audit planned
    class mcp boundary
    class model,tracing externalNode
    class harness,truth implemented
```

Dashed connections identify interfaces or integrations that do not yet exist. In
particular, the current Phase 1 engine is not wired to the case platform; the MCP gateway
has no application-backed `ToolBackend` or JWT issuer; and the local plan store is not the
production encrypted persistence layer.

## Investigation execution order

The trusted runtime sanitizes the case brief, requests a structured plan, validates it, and
commits it before invoking the lead. The planning call may contact the model, but no MCP tool
call is made until the plan is persisted.

```mermaid
sequenceDiagram
    autonumber
    participant App as Application (integration pending)
    participant Runtime as Trusted runtime
    participant Planner as Structured planner
    participant Claude as Anthropic Claude
    participant Store as SQLite plan store
    participant Lead as Deep Agents lead
    participant Specialist as Fixed specialist
    participant Guard as Tool/PII middleware
    participant MCP as JWT-protected MCP gateway
    participant Backend as ToolBackend (not connected)
    participant Reviewer as Human reviewer

    App->>Runtime: Start run with case-scoped brief
    Runtime->>Planner: Sanitize and wrap untrusted content
    Planner->>Claude: Request typed plan from sanitized brief
    Claude-->>Planner: Four specialist objectives
    Planner->>Runtime: Validate role coverage and PII
    Runtime->>Store: Commit plan for run and case
    Note over Store,Lead: MCP calls are unavailable before commit
    Runtime->>Lead: Invoke with stored plan and safe brief
    Lead->>Specialist: Delegate using task (lead only)
    Specialist->>Guard: Request permitted evidence tools
    Guard->>MCP: Case-scoped tool call with runtime JWT
    MCP->>Backend: Validate role, schema, and case scope
    Backend-->>MCP: Case data
    MCP-->>Guard: Sanitized result and hashed audit event
    Guard-->>Specialist: Check output before model use
    Specialist-->>Lead: Findings with evidence IDs
    Lead->>Guard: Submit cited draft
    Guard->>MCP: submit_draft (lead only)
    MCP->>Backend: Validate and route draft
    Backend-->>Reviewer: Pending human review (integration pending)
    Reviewer-->>App: Accept, edit, or reject (not implemented)
```

## Component responsibilities

| Component | Responsibility and current state |
| --- | --- |
| Phase 1 detection | Synthetic data, deterministic R1–R5 detection, alert validation, case grouping, and approved-rule enforcement are implemented. The engine is not yet attached to an application service. |
| Local identity | Compose imports the local Keycloak realm with the six SRS human roles and a public OIDC client using PKCE. Application login, route authorization, user assignment, and the agent service identity are still pending. |
| Agent registry | `config/agents.yaml` assigns exactly five roles, versioned prompts, skills, fixed specialist delegation, and tool allowlists. The loader accepts only approved prompt/skill documents and calculates content hashes. |
| Deep Agents runtime | Lead and four specialists are constructed with per-role model-visible tools. Harness settings exclude filesystem/execution, summarization, todo-planning, and general-purpose-agent capabilities; runtime middleware also rejects out-of-role tool calls. |
| Planning | Structured planning covers the four fixed specialists. The plan is checked for PII and stored before lead execution. SQLite is only a local foundation; production persistence and audit integration remain. |
| Privacy | Run-scoped HMAC tokenization, common-pattern redaction, untrusted-text delimiters, model-boundary checks, and tool-result sanitization are implemented. A secure run-key source and full production data inventory still need integration. |
| MCP gateway | Seven strict tools, JWT verification, role/case/customer/alert scope checks, output sanitization, and hash-only audit events are implemented behind backend/audit interfaces. Token issuance and application adapters remain. |
| External model and traces | Model calls are guarded and should contain tokenized data only. LangSmith client creation is opt-in and provides redaction callbacks; tracing remains off until the complete application path is verified. |
| Human workflow | Dashboard, authenticated API, assignment, approvals, and review screens are planned. Agents can only prepare a draft; a person remains responsible for disposition. |
| Evaluation | The deterministic M1 gate verifies all five planted typologies and rejects all five planted near-misses at 100% precision and recall. The broader EV-01–EV-09 evaluation set is not implemented. Labels are consumed only by offline evaluation and are not exposed through the agent runtime or MCP tools. |

For role-level tool lists, privacy behavior, and runtime setup, see
[the agent runtime foundation](agent-runtime.md). The SRS remains the source of product
requirements.
