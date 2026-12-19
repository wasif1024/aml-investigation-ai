# AI management system scope and context

**Status:** Initial scope for governance review
**System:** AML Investigation AI
**Context:** Synthetic-data demonstration for fictional Meridian Bank
**Deployment:** Local development and testing only; no application cloud deployment is selected

## Purpose and intended use

The system demonstrates a governed workflow for reviewing anti-money-laundering alerts.
Deterministic rules identify synthetic activity; agents may gather permitted evidence and
prepare a cited investigation draft; authorized people review, edit, approve, reject, or
escalate it. The system does not make final case dispositions or file reports with a
regulator.

The current repository contains the Phase 1 detection and evaluation code, local Keycloak
and PostgreSQL infrastructure, and a Phase 2 agent-runtime/MCP foundation. The dashboard,
application API, case workflow services, and production adapters are not yet integrated.
This scope describes the intended system and distinguishes that target from what currently
runs.

## People and roles

The intended human users are the six roles defined in the SRS:

| Role | Scope of responsibility |
| --- | --- |
| L1 investigator | Works assigned cases, reviews drafts, and proposes escalations |
| L2 senior investigator | Independently reviews escalations and may reassign cases |
| MLRO (compliance officer) | Owns SAR decisions and reporting |
| Governance officer | Owns AI governance records and approval of models, prompts, and rules |
| Platform admin | Manages the environment, users, roles, and configuration; has no case-content access |
| Auditor | Independently reviews cases and governance/audit records; has no write access |

Agents use a separate service identity and tool-scoped permissions; they do not receive any
human role. The local Keycloak realm defines the six role IDs, but application login and
route-level authorization are not yet wired.

## Data in scope

- Generated synthetic customers, accounts, transactions, counterparties, alerts, and cases.
- Evidence references, investigation plans, agent drafts, decision metadata, and audit events
  when the application services are implemented.
- Versioned detection rules, model IDs, prompts, skills, tool permissions, and evaluation
  metadata.
- Synthetic ground-truth labels used only by offline evaluation. Labels must not be exposed
  to the agent runtime or MCP tools.

No real bank, customer, or transaction data is authorized for this project scope.

## System boundary and external services

The current local boundary consists of the repository's Python packages and services,
Docker Compose PostgreSQL and Keycloak, the local agent-runtime/MCP foundations, and the
synthetic evaluation process. The application data adapters and full user workflow remain
outside the implemented boundary.

If a live model run is explicitly enabled, the local runtime may call the Anthropic Claude
API. Names are tokenized and account numbers masked before model input; model responses are
checked before use. LangSmith is optional, disabled by default, and may receive only
redacted traces after the redaction path is verified.

The application has no configured cloud deployment target. Local `.env` values are
machine-specific, ignored by Git, and must not be copied into source, container images,
logs, or evaluation artifacts.

## Exclusions

- Live AML monitoring, production banking data, or connection to a bank's core systems.
- Automated case closure, transaction blocking, final SAR decisions, or regulatory filing.
- Legal or regulatory advice and claims that demo thresholds are legal thresholds.
- Use of protected attributes such as nationality or religion as detection triggers.
- A production-ready application, access-control implementation, or durable operational
  database integration.
- Cloud hosting, Azure-specific services, or a cloud secret manager.

## Governance status and limitations

This scope is an initial governance artifact, not evidence that all listed controls are
implemented or approved. Implemented foundations include deterministic rules, an M1
synthetic evaluation gate, approved prompt/skill loading, role-scoped tool controls,
privacy middleware, and local identity configuration. Human review, application
authorization, service-token issuance, model/rule approval workflows, the kill switch, and
production audit/persistence integrations remain pending.

The project uses ISO/IEC 42001 as a governance reference only. It claims no certification,
conformity, or independent audit.
