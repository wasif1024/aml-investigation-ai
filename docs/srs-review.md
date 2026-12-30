# SRS review

Reviewed 2026-12-18. **Verdict: feasible.** The findings below are about the first version of the SRS. The
[current SRS](SRS.pdf), updated the same day, resolves items 1 to 7, 12, 13 and 15. It
also uses Python instead of Rust for detection, and runs every agent on Haiku 5.5 to fit a $10 budget.

**Still open:** 14, which remains a design choice for the build. Finding 8 is addressed by
AGT-04: claims use typed, case-evidence-backed values and the gateway renders the narrative
from them. Items 9 to 11 are partly covered: a changed outcome is rerun, false alerts are
reported without a target, and the database refuses changes to the audit log, but the latest
hash is not yet stored elsewhere.

The scope is coherent, the requirement counts add up (33 functional: 28 P0, 5 P1), and each requirement has a testable
criterion. The control design is sound: fixed rules detect, agents only draft, people decide.

## Main findings

### 1. Rule R4 cannot fire reliably on the specified data
R4 needs 12 months without activity, then movement within 14 days. The dataset covers only 12 months (section 6), and
no entity stores an earlier last-activity date. EV-01 requires every planted typology to be flagged, so it would fail.

**Fix:** generate 15 months of data, or shorten the dormancy period to 6 months.

### 2. Deep Agents adds tools the SRS forbids
Sections 3.1 and 5.3 limit agents to the seven MCP tools. Tested on deepagents 0.7.53: an agent created with
`tools=[]` is still offered `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep` and `task`. The
library also adds a general-purpose subagent by default.

**Fix:** remove the file tools and that subagent with a harness profile, and add a test that compares the tools offered
to the model with the allowlist. The lead still needs `task` to delegate, so the SRS should name it as the one
exception. WindOps AI already restricts Deep Agents this way (its ADR 0021).

### 3. Only one tool is limited to the current case
`get_case` is limited to the current run's case. The SRS sets no such limit on the tools that take a customer ID or
alert ID, so a confused or injected agent could read any customer.

**Fix:** the gateway takes the case from the run, and refuses any customer or alert outside it.

### 4. The case states are incomplete
- AGT-06 marks a stopped run "for manual work", but no such state exists, and NFR-11 says the case keeps its previous
  state.
- Nothing says what follows an L2 rejection, an MLRO rejection, or *Info requested*.
- Nothing says when *Closed – escalated* is reached: after the L2 or after the MLRO.
- Nothing says what happens to a new alert while that customer's case is already in review.

**Fix:** add a transition table with state, action, role and next state. Make "manual work" a flag, not a state.

### 5. One tool call can use most of the token cap
`get_transactions` returns up to 2,000 rows. At an estimated 60 to 80 tokens a row, that is 120,000 to 160,000 tokens
of the 200,000 allowed per run (NFR-04), and every later turn of that agent sends it again.

**Decision:** cache-read and cache-creation tokens count at the full input rate; Anthropic's normalized input-token
usage includes both. Transaction pagination remains a separate optimization. The runtime reserves the actual prompt
token count and refuses a call if it would cross the 200,000-token run limit.

## Clarify during the build

| # | Gap | Suggestion |
| --- | --- | --- |
| 6 | Memos are free text that the agents read, but NFR-09 allows only tokenized names to reach Claude. A memo can contain a name. | Done (NFR-09): the gateway redacts every known name and ID from memos, as whole tokens |
| 7 | An L1 may edit the draft (HIT-01), but nothing re-checks it. An edit can add an uncited claim to the SAR draft. | Done (HIT-01): every edit is a new version and goes through the agent draft's `render_draft` checks |
| 8 | EV-04 compares amounts and dates with the evidence. That is unreliable on free prose. | Addressed by AGT-04: accept typed case-evidence claims and render prose from validated values |
| 9 | EV-06 compares two runs, but model output varies between runs, so some differences are chance. Even 0 of 30 only shows a true rate below about 10%. | Repeat each pair, and report the range with the score |
| 10 | EV-01 checks only that planted cases are flagged. A rule that flags everyone would pass. | Addressed for M1: the deterministic CI gate requires 100% precision and recall on the controlled synthetic set and rejects planted near-misses. |
| 11 | A hash chain does not detect someone who rewrites the whole chain. | Use an insert-only database role, and store the latest hash outside the database |
| 12 | The core evaluation set starts in week 5 (section 9), week 4 (10.1) or weeks 5-6 (roadmap). | Use week 5 |
| 13 | `search_prior_cases` returns closed cases only, and a new system has none. | Seed some closed cases |
| 14 | Sonnet 5.5 and Opus 5.5 refuse forced tool calls, a common way to get structured output. | Use Claude's native structured output |
| 15 | The newest `mcp` package is 2.x, but `langchain-mcp-adapters` 0.3.2 requires a version below 2. | Pin `mcp` below 2 |

## Overlap with earlier projects

This is the main portfolio risk. FinRecon AI and WindOps AI already show fixed rules, cited agent findings, human
approval and a hash-chained audit log. WindOps also has Keycloak, an MCP server with per-agent allowlists, and trace
redaction.

What is new here:
- the AML domain: typologies, counterparty networks and the SAR draft;
- a governance officer who approves models, prompts and rules, and can switch the agents off;
- evaluation against planted ground truth, including injection attempts.

**Recommendation:** adapt the WindOps audit, redaction, cost-cap and Deep Agents code, and spend the time on that list.

## Feasibility

- **Tools:** Docker, uv, Node and PostgreSQL are installed on the development machine. The model ID is
  valid.
- **Schedule:** 8 weeks looks realistic for one developer with that reuse. Weeks 5-6 are the tightest: approvals, audit,
  redaction, export and evaluation all land together. The backlog moves the audit log to phase 1 for this reason.
- **Cost:** at most $6.00 for the full evaluation (60 runs) and $1.50 for the core set (15 runs), at the $0.10 cap per
  run. For comparison, FinRecon costs about $0.90 a case and WindOps' one real run cost $4.09, both led by Opus 5.5.
- **Quality on Haiku 5.5 is not proven.** It may miss the EV-02 or EV-05 targets. The core set shows this early, before
  most of the budget is spent. The smaller sets also give less certain scores.
- **Speed:** 95% of runs within 3 minutes (NFR-02) is the target most at risk, with five agents.
  Measure it in week 3, and run the three analysts in parallel.

## Suggested answers to the open questions (section 10.2)

- **Currency:** keep USD.
- **High-risk jurisdictions:** use fictional codes, so no real country is labelled and the list never goes out of date.
- **Hosting:** local only, plus a recorded demo.
- **Data retention:** check the account's setting in the Claude Console, and record it before the first real run.
