"""NFR-09: only tokenized names and masked identifiers leave the gateway, memos included."""

import asyncio
import json
import re
from dataclasses import replace
from datetime import timedelta

import pytest
from aml_contracts.privacy import PiiProtector, PrivacyViolation
from aml_mcp_gateway.gateway import AgentIdentity, ToolGateway
from aml_mcp_gateway.synthetic_backend import SyntheticDatasetToolBackend
from aml_phase1 import DetectionEngine, generate_dataset, load_rules

from tests.test_secure_agent_foundation import _AuditSink, _protector

READ_TOOLS = {
    "get_case": "lead",
    "get_transactions": "transaction_analyst",
    "explain_rule_hit": "transaction_analyst",
    "get_customer_profile": "customer_profile_analyst",
    "get_counterparty_graph": "network_analyst",
    "search_prior_cases": "network_analyst",
}


def _gateway(memo: str | None = None):
    dataset = generate_dataset(2026)
    rules = load_rules("config/detection-rules.yaml")
    engine = DetectionEngine(rules, require_approved=False)
    alerts = engine.detect(dataset)
    cases = engine.group_into_cases(alerts)
    case = cases[0]
    case_transaction_id = next(a for a in alerts if a.id in case.alert_ids).evidence_ids[0]
    if memo is not None:
        dataset = replace(
            dataset,
            transactions=tuple(
                replace(t, memo=memo) if t.id == case_transaction_id else t
                for t in dataset.transactions
            ),
        )
    protector = _protector()
    backend = SyntheticDatasetToolBackend(dataset, cases, alerts, rules, lambda _: protector)
    gateway = ToolGateway(backend, _AuditSink(), lambda _: protector)
    return dataset, alerts, case, case_transaction_id, protector, backend, gateway


def _call(gateway, case, agent, tool, arguments):
    return asyncio.run(gateway.invoke(AgentIdentity(agent, "run-nfr09", case.id), tool, arguments))


def _arguments(tool, dataset, alerts, case, protector):
    customer_token = protector.token(case.customer_id, "CUSTOMER")
    if tool == "get_case":
        return {"case_id": case.id}
    if tool == "get_transactions":
        start = min(
            t.timestamp.date() for t in dataset.transactions if t.customer_id == case.customer_id
        )
        return {
            "customer_id": customer_token,
            "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=180)).isoformat(),
        }
    if tool == "explain_rule_hit":
        return {"alert_id": case.alert_ids[0]}
    if tool == "get_counterparty_graph":
        return {"customer_id": customer_token, "depth": 2}
    return {"customer_id": customer_token}


def _raw_identifier_hits(payload, known: dict[str, str]) -> set[str]:
    text = json.dumps(payload)
    return {
        raw
        for raw in known
        if re.search(rf"(?<![\w-]){re.escape(raw)}(?![\w-])", text, re.IGNORECASE)
    }


def test_memo_names_and_ids_are_tokenized_like_their_fields() -> None:
    other_customer = "Synthetic Customer 002"
    memo = f"Send to {other_customer.upper()} via A003, ref C001 and P021; ALERT-R1-A001 stays."
    dataset, _, case, transaction_id, protector, _, gateway = _gateway(memo)
    start = next(t for t in dataset.transactions if t.id == transaction_id).timestamp.date()

    result = _call(
        gateway,
        case,
        "transaction_analyst",
        "get_transactions",
        {
            "customer_id": protector.token(case.customer_id, "CUSTOMER"),
            "start_date": start.isoformat(),
            "end_date": start.isoformat(),
        },
    )

    [transaction] = [t for t in result["transactions"] if t["transaction_id"] == transaction_id]
    safe_memo = transaction["memo"]
    for raw in (other_customer, "A003", "C001", "P021"):
        assert not re.search(rf"\b{re.escape(raw)}\b", safe_memo, re.IGNORECASE)
    assert protector.token(other_customer, "PERSON") in safe_memo
    assert protector.token("A003", "ACCOUNT") in safe_memo
    assert protector.token("C001", "CUSTOMER") in safe_memo
    assert protector.token("P021", "COUNTERPARTY") in safe_memo
    # A memo token matches the field token for the same value.
    assert transaction["customer_id"] == protector.token("C001", "CUSTOMER")
    # Identifiers that merely contain a known ID are left intact, so citations still resolve.
    assert "ALERT-R1-A001" in safe_memo
    assert transaction["transaction_id"] == transaction_id
    assert safe_memo.startswith("<untrusted-data>\n")


@pytest.mark.parametrize("tool", sorted(READ_TOOLS))
def test_no_raw_name_or_id_leaves_any_read_tool(tool) -> None:
    memo = "Customer Synthetic Customer 001 asked to move funds from A001 to P021."
    dataset, alerts, case, _, protector, backend, gateway = _gateway(memo)

    result = _call(
        gateway, case, READ_TOOLS[tool], tool, _arguments(tool, dataset, alerts, case, protector)
    )

    assert _raw_identifier_hits(result, dict(backend.known_identifiers())) == set()
    protector.with_known_values(backend.known_identifiers()).assert_clean(result)


def test_backend_knows_every_name_and_id_in_the_dataset() -> None:
    dataset, _, _, _, _, backend, _ = _gateway()
    known = backend.known_identifiers()

    assert {c.name for c in dataset.customers} <= {r for r, k in known.items() if k == "PERSON"}
    assert {a.id for a in dataset.accounts} <= {r for r, k in known.items() if k == "ACCOUNT"}
    assert {t.counterparty_id for t in dataset.transactions} <= set(known)
    with pytest.raises(TypeError):
        known["new"] = "PERSON"  # read-only


def test_known_values_match_whole_tokens_case_insensitively_longest_first() -> None:
    protector = PiiProtector(
        b"test-run-key-that-is-at-least-32-bytes",
        {"A001": "ACCOUNT", "Ann Lee": "PERSON", "Ann Lee Jones": "PERSON"},
    )

    assert protector.sanitize_text("ALERT-R1-A001 and TA001 and A0012") == (
        "ALERT-R1-A001 and TA001 and A0012"
    )
    assert protector.sanitize_text("from a001.") == f"from {protector.token('A001', 'ACCOUNT')}."
    assert protector.sanitize_text("ANN LEE JONES paid") == (
        f"{protector.token('Ann Lee Jones', 'PERSON')} paid"
    )
    # Re-sanitizing is stable: existing tokens are never matched again.
    once = protector.sanitize_text("Ann Lee via A001")
    assert protector.sanitize_text(once) == once


def test_with_known_values_keeps_the_run_key_and_detects_raw_names() -> None:
    base = _protector()
    extended = base.with_known_values({"Synthetic Customer 001": "PERSON"})

    assert extended.token("x", "PERSON") == base.token("x", "PERSON")
    base.assert_clean({"memo": base.sanitize_untrusted_text("Synthetic Customer 001")})
    with pytest.raises(PrivacyViolation):
        extended.assert_clean({"memo": base.sanitize_untrusted_text("Synthetic Customer 001")})
    with pytest.raises(PrivacyViolation):
        extended.assert_clean("Escalate Synthetic Customer 001")
