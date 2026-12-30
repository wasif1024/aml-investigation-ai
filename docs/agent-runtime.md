# Secure agent-runtime foundation

This document describes the Phase 2 foundation now present in the repository. It is not a
production deployment or an end-to-end investigation service yet.

## Roles and tools

| Agent | MCP tools | Delegation |
| --- | --- | --- |
| `lead` | `get_case`, `submit_draft` | May use Deep Agents `task` for the four fixed specialists |
| `transaction_analyst` | `get_transactions`, `explain_rule_hit` | None |
| `customer_profile_analyst` | `get_customer_profile` | None |
| `network_analyst` | `get_counterparty_graph`, `search_prior_cases` | None |
| `narrative_writer` | None | None |

`aml_contracts.tools` is the canonical tool allowlist. The runtime validates that the MCP
server exposes exactly its seven tools and that the approved role registry matches each
allowlist. The Anthropic harness profile removes filesystem, execution, todo-planning,
summarization, and general-purpose-agent capabilities from the model-facing runtime. A
second per-role middleware rejects any tool call outside that role's allowlist, including
calls to filesystem tools that Deep Agents internally installs in its graph.

The MCP server exposes strict Pydantic input schemas and verifies JWTs using configured
JWKS, issuer, audience, and the `aml:investigate` scope. Runtime identity and case scope are
read from verified token claims. `SyntheticDatasetToolBackend` implements the read-only
`get_case`, `get_transactions`, and `explain_rule_hit` tools against case-scoped projections
of the label-free synthetic dataset. It also implements `get_customer_profile`,
`get_counterparty_graph`, and `search_prior_cases`; profile and graph results are restricted
to linked alert evidence, and prior cases are marked synthetic metadata. The gateway still
sanitizes each result with the run-scoped `PiiProtector`. With an injected
`SQLitePendingDraftStore`, `submit_draft` validates citation membership and stores a
sanitized draft as `Pending review`. Claims must be typed transaction amount/date/direction
facts or alert-rule facts, cite one current-case item, and match its value. The backend renders
the summary from those validated claims, without evaluation labels. Once the lead receives
that status, runtime middleware ends the agent graph before another model or tool call;
submission cannot share a model tool-call batch with other tools. Approved limitation codes
are rendered as fixed text rather than model-authored prose. Every draft must state one
recommendation, a confidence level and at least one non-repeated limitation code, or it fails
schema validation; the stored draft ends with a fixed-text `conclusion` built from those three
values (AGT-05). The reviewer API/UI, token issuer,
and end-to-end run wiring are not connected; this local adapter is not a production data source.

## Approved models only (GOV-01)

The `agents:` map in `config/claude-policy.yaml` is the approved model register: it names
the one model each agent may use, and `SpendingPolicy.load` refuses the file until it is
approved. Every assigned model must also be priced. `SpendingPolicy.assert_agent_model`
refuses any other model, including an approved model assigned to a different agent, an
agent missing from the register, or a policy with no register at all.

The check runs three times, each before any API call:
- `build_deep_agent_team` checks every agent against the team's model before the graph is built.
- `StructuredPlanGenerator` checks the planner against the lead's model, since the lead writes the plan.
- `ModelSpendingMiddleware` checks every model call per agent, so a model swapped into a
  request is still refused.

Each refusal raises `ModelNotApproved` and, when a `GovernanceAuditSink` is passed (for
example `HashChainedAuditLog`), appends a `model.refused` event naming the control, agent,
refused model and approved model. A refusal during a run is recorded as a failed run, not a
limit. The scripted rehearsal model makes no API call and is exempt.

## Run limits (AGT-06, NFR-11)

Every run is bounded. `ModelSpendingGuard` enforces the token and cost caps on each model
call (NFR-04). `RunLimitMiddleware` sits first in the lead's and every specialist's
middleware, shares one `RunLimiter`, and counts each model step and tool call (including
`task`) before it runs. It also checks the wall-clock deadline, and it refuses any call
without a run ID. `run_planned_investigation` starts the limiter before planning, counts the
planner's model call as a step, and puts the whole run under an `asyncio` deadline, so a
hung call is cancelled too. A synchronous tool already running in a worker thread is not
interrupted; the run stops waiting for it.

The caps live in `config/claude-policy.yaml` (`run_steps`, `run_tool_calls`, `run_seconds`)
next to the spending caps, and `RunLimits.load` refuses the file until it is approved.

When any limit is hit, the runner records the stop through `RunStopRecorder`, which the
case store implements as `stop_investigation_run`. In one SQLite transaction the run becomes
`Stopped` with a fixed, data-free reason; the sanitized partial work is saved (stored plan,
usage counters, limits, and each completed tool result, already redacted by the privacy
middleware and sanitized again); the case keeps its state and gets the `manual_work` flag;
and a `stop_run` transition is logged with role `system`. The runner returns a `StoppedRun`.
Any other failure is recorded the same way with outcome `failed`, then re-raised.

The limiter also carries the GOV-03 kill switch and checks it with the clock before every
step and tool call, so a switched-off run stops at its next step with limit `kill_switch`.
`run_planned_investigation` refuses a limiter without a switch.

## MCP-only specialist delegation

The lead delegates only through Deep Agents `task` calls. `DelegationBoundaryMiddleware`
restricts each call to `subagent_type` plus a non-empty objective description. Evidence,
customer, account, transaction, alert, draft, and identifier payload fields cannot be
attached to the delegation call or embedded as payload-field names in the objective.
The target must be one of the lead's fixed four specialists, and PII is rejected before
the subagent graph starts.

Specialists do not receive case records directly from the lead. They receive their fixed
system prompt and delegated objective, then obtain case evidence exclusively through their
role-scoped MCP tools. Tool arguments and results remain under the existing role and privacy
middlewares.

Every guard middleware implements both the sync and async hooks with shared checks, so
`ainvoke` (the production entry point) enforces the same role, delegation, and privacy
boundaries as `invoke`.

## Approved prompts and skills

`config/agents.yaml` lists exactly the five permitted roles, their prompt paths, tool
allowlists, assigned skills, and the lead's fixed delegation set. Each Markdown prompt and
`skills/*/SKILL.md` file has YAML frontmatter with a positive version and `status: approved`.
The registry loader rejects unapproved files, unexpected roles/tools, duplicate skill
assignments, and paths outside the repository. It computes a SHA-256 content pin for every
loaded prompt and skill.

Skills are trusted runtime-loaded content injected into each role's system prompt. The
runtime does not pass skill paths to Deep Agents' filesystem-based skills middleware and
does not give agents file-reading or skill-loading tools.
In a source checkout, the loader discovers the repository root. Packaged deployments must
mount the approved `config/` and `skills/` directories and set `AML_AGENT_CONFIG_ROOT`.

## Planning and execution order

`StructuredPlanGenerator` requests a typed plan with one objective per fixed specialist.
The runtime checks the plan for unredacted PII and for exact specialist coverage. The
`SQLitePlanStore` commits the plan before `run_planned_investigation` invokes the lead agent.
The store rejects replacing a plan for the same run and case.
Set `AML_PLAN_DB_PATH` to a persistent file path when wiring the store into an application;
`:memory:` is deliberately rejected because it cannot provide persistence across operations.

SQLite is an interface implementation for local foundation work, not the production
encrypted database integration. Deployments must supply a durable, access-controlled
database path and retain plan records with the investigation audit trail.

## Model spending controls

Every `StructuredPlanGenerator` and `build_deep_agent_team` requires the same
`ModelSpendingGuard`. It counts prompt and tool-schema tokens before generation, then
atomically reserves the prompt plus the configured maximum output tokens in
`SQLiteSpendingLedger`. The lead and all delegated specialists receive the same run context
and ledger. Reservations enforce the per-run token and USD limits and the persistent
project-wide USD limit before provider generation. SQLite's write transaction serializes
concurrent reservations.

The guard requires the model's token-count API, an approved model with explicit prices, and a
non-empty run ID; missing context, token-count failures, unknown prices, or cap exhaustion
stop the call. A failed generation or missing usage metadata leaves its full reservation
charged. Successful calls settle against provider usage. Anthropic's normalized input count
includes cache-read and cache-creation tokens, and the policy charges those at the full input
rate. The token-count request itself sends the already-sanitized prompt to Anthropic's
count-token endpoint, so it remains an outbound provider request.

`SpendingPolicy.load("config/claude-policy.yaml")` refuses policies whose status is not
`approved`. The checked-in policy is still a draft; its model pricing must be verified before
governance approval and any live call. Use a persistent, project-shared ledger database path
for all runs; an in-memory ledger is intentionally rejected.

## Free rehearsal mode

`ScriptedChatModel` consumes a fixed sequence of `AIMessage` or structured-plan JSON responses.
It has no provider client, never reads an API key, and creates no spend reservations. Use it
with `StructuredPlanGenerator` and `build_deep_agent_team` for deterministic offline rehearsals.
The runtime bypasses model spending middleware for this model, but privacy, role-tool,
and draft-stop middleware remain active.

Run `make rehearse` to exercise a deterministic structured-investigation plan without external
services. The agent foundation tests also demonstrate a lead delegation tool call and specialist
response using the same scripted model. Rehearsal responses must remain synthetic and must not
be represented as evidence or ground-truth evaluation results.

## Privacy and tracing

`PiiProtector` uses a run-scoped HMAC key of at least 32 bytes to tokenize configured
identifiers and common email, phone, and tax-ID patterns. Sensitive structured fields are
tokenized; memo-like fields are escaped and enclosed in `<untrusted-data>` delimiters.
`PrivacyGuardMiddleware` fails closed if unredacted data is about to cross a model boundary,
checks model responses and tool arguments, and sanitizes tool results before the next model
call. The same run-scoped protector must be supplied wherever the gateway and runtime share
tokens.

NFR-09 (only tokenized names and masked identifiers reach Claude) also covers free text.
Every `ToolBackend` exposes `known_identifiers()`: each raw name and ID it holds, mapped to a
token category. `ToolGateway` adds them to the run's protector with
`PiiProtector.with_known_values`, so a name or ID inside a memo is replaced by the same
token as its structured field. The synthetic backend lists every customer name and
customer, account and counterparty ID in the dataset, not only the current case's, so a
memo naming another customer is redacted too. Known values are compiled into one
case-insensitive pattern, longest first, and match only whole tokens, so an ID is never cut
out of a larger identifier such as `ALERT-R1-A001`. When the application builds the
runtime's run protector, it must pass the same known identifiers, so the case brief and the
model-boundary checks in `PrivacyGuardMiddleware` see the same values.

LangSmith integration is opt-in. `langsmith_client_from_environment` returns no client
unless `LANGSMITH_TRACING=true`; when enabled it requires `LANGSMITH_API_KEY` and installs
`trace_anonymizer` as the client's `anonymizer`. The application must use this client for
traced operations; enabling tracing through some other LangSmith client bypasses it.

Trace redaction (OBS-01) treats every trace payload as untrusted, because traces hold more
than the model sees: a tool's own run records its raw output before the privacy middleware
sanitizes it, and a failed run records the exception text. `redact_trace`:
- tokenizes personal fields and known names and IDs, then replaces every token with
  `[REDACTED]`, so not even run-scoped tokens are exported;
- replaces memo, note and free-text fields, and every `<untrusted-data>` block, with
  `[REDACTED FREE TEXT]`;
- parses JSON held inside strings, as tool outputs are, and redacts it the same way.

It is installed as `anonymizer` rather than the `hide_inputs`/`hide_outputs`/`hide_metadata`
hooks, because only the anonymizer also covers run errors. The protector passed in must know
the case's names and IDs (`with_known_values`). The leakage tests build the real
`langsmith.Client` with this anonymizer, replace only its final HTTP send with a recorder, run
a real agent team, and scan every captured request body: no known name or ID, email, memo
text or token appears. The same capture against the previous hook-based client found the raw
customer name, IDs, email and memo text in tool outputs and errors.

Trace tags (OBS-02): `run_planned_investigation` takes the GOV-01 `agent_models` register and
wraps the whole run, planner call included, in `tagged_trace_context`. Every exported run
then carries the tags `case:<id>`, `run:<id>`, `model:<id>` and `prompt:<agent>:v<n>`, and
metadata with the case ID, run ID, approved model per agent, prompt versions and full
prompt and skill pins, so any trace can be matched to its case record and audit events.

`tagged_trace_context` layers onto the current LangSmith context. A bare
`tracing_context(tags=...)` replaces the caller's client with the default one, which has no
anonymizer; this happened during development and sent synthetic test traces, unredacted, to
the public LangSmith endpoint, where they were rejected as unauthorized. The helper keeps the
current client and refuses the run (`UnredactedTracingError`) if tracing is on without an
anonymizing client. An autouse test fixture fails any test whose traces would reach a real
LangSmith endpoint.

## Not yet delivered

- Production token issuance, reviewer API/UI, and end-to-end run wiring.
- Production persistence/encryption and audit integration for plans, spending, and traces.
- Human approval and run-resume behavior.
- End-to-end tests against the application services and a production tracing path.

Run the foundation regression tests with `uv run pytest -q tests/test_secure_agent_foundation.py`.
The repository-wide `make check` remains the required pre-PR quality gate.
