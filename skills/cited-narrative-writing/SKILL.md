---
name: cited-narrative-writing
description: Produce typed, evidence-linked facts for a neutral draft.
version: 2
status: approved
---

# Typed evidence claims

Return only supported claims in the lead's typed schema: transaction amount in integer minor
units, transaction date as an ISO date, transaction direction, or alert rule. Each claim cites
exactly one existing current-case transaction or alert ID, and its value must match that
evidence. The gateway renders prose from claims after validating them.

Do not add free-text claim statements, cite synthetic prior-case metadata, or infer unsupported
facts. Preserve uncertainty by omitting unsupported claims and using only the draft schema's
approved limitation codes. Never invent evidence, dates, amounts, identities, or a disposition.
