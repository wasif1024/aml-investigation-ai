# System architecture

This is the current architecture and implementation boundary for the AML investigation
project. Solid, green components have code in the repository; dashed, gray components are
planned or not yet connected. The agent-runtime and MCP work is a foundation, not an
end-to-end production system.

## Context and trust boundaries

[![Current AML Investigation AI architecture](architecture.svg)](architecture.svg)

The diagram distinguishes implemented foundations from pending application integrations.
Dashed connections identify interfaces that do not yet exist. In particular, Phase 1 is
not wired to the case platform; the MCP gateway has a local synthetic `ToolBackend` but no
production application adapter or JWT issuer; and the local plan and draft stores are not
production encrypted persistence layers.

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
    participant Backend as Synthetic ToolBackend
    participant DraftStore as SQLite pending-draft store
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
    MCP->>Backend: Validate citations and sanitize draft
    Backend->>DraftStore: Persist with Pending review status
    DraftStore-->>Backend: Stored record
    Backend-->>MCP: Pending review receipt
    MCP-->>Guard: Sanitized receipt
    Reviewer->>App: Review queue (not connected)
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
| MCP gateway | Seven strict tools, JWT verification, role/case/customer/alert scope checks, output sanitization, and hash-only audit events are implemented behind backend/audit interfaces. The local synthetic backend serves all seven tools when given a persistent draft store; reviewer workflow, token issuance, and end-to-end application wiring remain. |
| External model and traces | Model calls are guarded and should contain tokenized data only. LangSmith client creation is opt-in and provides redaction callbacks; tracing remains off until the complete application path is verified. |
| Human workflow | Dashboard, authenticated API, assignment, approvals, and review screens are planned. Agents can only prepare a draft; a person remains responsible for disposition. |
| Evaluation | The deterministic M1 gate verifies all five planted typologies and rejects all five planted near-misses at 100% precision and recall. The broader EV-01–EV-09 evaluation set is not implemented. Labels are consumed only by offline evaluation and are not exposed through the agent runtime or MCP tools. |

For role-level tool lists, privacy behavior, and runtime setup, see
[the agent runtime foundation](agent-runtime.md). The SRS remains the source of product
requirements.
