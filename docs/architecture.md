# System architecture

This is the current architecture and implementation boundary for the AML investigation
project. Solid, green components have code in the repository; dashed, gray components are
planned or not yet connected. The agent-runtime and MCP work is a foundation, not an
end-to-end production system.

## Context and trust boundaries

[![Current AML Investigation AI architecture](architecture.svg)](architecture.svg)

The diagram distinguishes implemented foundations from pending application integrations.
Dashed connections identify interfaces that do not yet exist. In particular, Phase 1 is
not wired to the case service; no application API starts runs or calls the runtime; the MCP
gateway has a local synthetic `ToolBackend` but no production application adapter or JWT
issuer; and the local SQLite stores (plans, cases and runs, drafts, spending) are not
production encrypted persistence layers.

## Investigation execution order

The trusted runtime refuses any model that is not approved for its agent, starts the run
limits, sanitizes the case brief, requests a structured plan, validates it, and commits it
before invoking the lead. The planning call may contact the model, but no MCP tool call is
made until the plan is persisted. Every model step and tool call is counted against the run
limits, and a run that hits one is stopped and recorded with its partial work.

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
    participant Cases as SQLite case store
    participant Approval as Approval service
    participant Reviewer as Human reviewer

    App->>Cases: Assigned L1 starts run (case moves to In review)
    App->>Runtime: Start run with case-scoped brief
    Note over Runtime: GOV-01 model check per agent, then run limits start
    Runtime->>Planner: Sanitize and wrap untrusted content
    Planner->>Claude: Request typed plan from sanitized brief
    Claude-->>Planner: Four specialist objectives
    Planner->>Runtime: Validate role coverage and PII
    Runtime->>Store: Commit plan for run and case
    Note over Store,Lead: MCP calls are unavailable before commit
    Runtime->>Lead: Invoke with stored plan and safe brief
    Lead->>Specialist: Delegate using task (lead only, objective text only)
    Specialist->>Guard: Request permitted evidence tools
    Guard->>MCP: Case-scoped tool call with runtime JWT
    MCP->>Backend: Validate role, schema, and case scope
    Backend-->>MCP: Case data
    MCP-->>Guard: Sanitized result and hashed audit event
    Guard-->>Specialist: Check output before model use
    Specialist-->>Lead: Findings with evidence IDs
    Lead->>Guard: Submit cited draft
    Guard->>MCP: submit_draft (lead only)
    MCP->>Backend: Validate citations, recommendation, confidence, limitations
    Backend->>DraftStore: Persist with Pending review status
    DraftStore-->>Backend: Stored record
    Backend-->>MCP: Pending review receipt
    MCP-->>Guard: Sanitized receipt
    alt Step, tool-call, time, token or cost limit hit, or run fails
        Runtime->>Cases: Stop run, save sanitized partial work, flag manual work
        Note over Cases: Case keeps its state (NFR-11)
    end
    Reviewer->>App: Review queue (queue page and API connected; workspace and approvals pending)
    App->>Approval: L1 accepts, edits (re-checked) or rejects; closes or proposes escalation
    App->>Approval: Independent L2, then a different MLRO, approve
    Approval-->>App: SAR draft as JSON and PDF bytes (never filed)
```

## Component responsibilities

| Component | Responsibility and current state |
| --- | --- |
| Phase 1 detection | Synthetic data, deterministic R1–R5 detection, alert validation, case grouping, and approved-rule enforcement are implemented. The engine is not yet attached to an application service. |
| Local identity | Compose imports the local Keycloak realm with the six SRS human roles and a public OIDC client using PKCE. Application login, route authorization, user assignment, and the agent service identity are still pending. |
| Agent registry | `config/agents.yaml` assigns exactly five roles, versioned prompts, skills, fixed specialist delegation, and tool allowlists. The loader accepts only approved prompt/skill documents and calculates content hashes. |
| Model register | `config/claude-policy.yaml` names the one approved model per agent plus pricing and caps, and loads only once approved. The team build, the planner and every model call refuse any other model before an API call (GOV-01); refusals can be appended to the hash-chained audit log. |
| Deep Agents runtime | Lead and four specialists are constructed with per-role model-visible tools. Harness settings exclude filesystem/execution, summarization, todo-planning, and general-purpose-agent capabilities; runtime middleware also rejects out-of-role tool calls. Lead delegation carries only a specialist name and an objective, never evidence payloads (AGT-03). Every guard works on both the sync and async paths. |
| Run limits | One shared limiter caps model steps, tool calls and wall-clock time across the lead and specialists, and checks the GOV-03 kill switch (`services/governance`) before every step; the spending guard caps tokens and cost. A run that hits a limit, or fails, is stopped and recorded with sanitized partial work (AGT-06, NFR-11). |
| Planning | Structured planning covers the four fixed specialists. The plan is checked for PII and stored before lead execution. SQLite is only a local foundation; production persistence and audit integration remain. |
| Case service | `services/case` stores case states and role-checked transitions, assignment and queues, owner-started runs, and stopped runs with partial work and the manual-work flag. Every change appends a transition row. It is a SQLite foundation; the approval and governance services and the API in front of it are pending. |
| Privacy | Run-scoped HMAC tokenization, common-pattern redaction, untrusted-text delimiters, model-boundary checks, and tool-result sanitization are implemented. A secure run-key source and full production data inventory still need integration. |
| MCP gateway | Seven strict tools, JWT verification, role/case/customer/alert scope checks, output sanitization, and hash-only audit events are implemented behind backend/audit interfaces. The local synthetic backend serves all seven tools when given a persistent draft store. A draft must carry typed, evidence-checked claims, one recommendation, a confidence level and at least one limitation, and is stored with a fixed-text conclusion (AGT-04, AGT-05). Token issuance and end-to-end application wiring remain; the reviewer workflow lives in the approval service. |
| External model and traces | Model calls are guarded and should contain tokenized data only. LangSmith client creation is opt-in and installs a trace anonymizer that redacts personal fields, known names and IDs, tokens, memos and untrusted-data blocks from inputs, outputs, metadata and errors (OBS-01), leakage-tested on the exact request bodies. Every trace is tagged with case ID, run ID, model ID and prompt version (OBS-02), and a run is refused if tracing is on without the anonymizing client. Tracing remains off until the complete application path is verified. |
| Evidence package | `services/audit` builds a tokenized case evidence package (case, evidence, runs, transitions, draft versions, decisions, SAR exports, model and prompt versions, audit and tool-call events, timeline) with an embedded SHA-256 digest; `verify_evidence_package` re-checks it and each audit entry's hash from the bytes alone (AUD-02). |
| Human workflow | `apps/api` serves the UI-01 case queue behind Keycloak JWT verification and SRS role checks, and the `apps/dashboard` queue page signs people in with Keycloak (authorization code with PKCE) and shows it; the workspace, approval, governance and audit pages and their routes are planned; case assignment exists in the case service, and `services/approval` records L1 accept, edit and reject decisions on versioned drafts, re-checking every edit with the agent draft's validation (HIT-01), lets the L1 owner close a case as a false positive on an accepted close draft (HIT-02), lets the owner propose escalation for an L2 who did not investigate or review the case to approve or reject (HIT-03, four-eyes), and lets a further, independent MLRO approve the SAR draft and export it as JSON and PDF, with no filing endpoint (HIT-04). Agents can only prepare a draft; a person remains responsible for disposition. |
| Evaluation | The deterministic M1 gate verifies all five planted typologies and rejects all five planted near-misses at 100% precision and recall. The broader EV-01–EV-09 evaluation set is not implemented. Labels are consumed only by offline evaluation and are not exposed through the agent runtime or MCP tools. |

For role-level tool lists, privacy behavior, and runtime setup, see
[the agent runtime foundation](agent-runtime.md). The SRS remains the source of product
requirements.
