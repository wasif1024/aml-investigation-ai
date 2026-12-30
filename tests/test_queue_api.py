"""UI-01: the case queue filters by state, owner, typology and age with correct counts."""

import time
from collections import Counter
from datetime import datetime, timedelta

import jwt
import pytest
from aml_api import KeycloakTokenVerifier, create_app, load_demo_cases
from aml_case import CaseAction, CaseState, CaseTransitionError, SQLiteCaseStore
from aml_phase1 import DetectionEngine, generate_dataset, load_rules
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

ISSUER = "http://localhost:8080/realms/aml-local"
CLIENT = "aml-dashboard"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _token(sub="user-1", roles=("auditor",), *, key=_KEY, **overrides) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "sub": sub,
        "azp": CLIENT,
        "iat": now,
        "exp": now + 300,
        "realm_access": {"roles": list(roles)},
        **overrides,
    }
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, key, algorithm="RS256")


def _expected():
    """Counts computed straight from detection, independently of the case store."""
    rules = load_rules("config/detection-rules.yaml")
    typology_by_rule = {rule["id"]: rule["typology"] for rule in rules}
    engine = DetectionEngine(rules, require_approved=False)
    alerts = engine.detect(generate_dataset(2026))
    by_id = {alert.id: alert for alert in alerts}
    typologies = {
        case.id: {typology_by_rule[by_id[alert_id].rule_id] for alert_id in case.alert_ids}
        for case in engine.group_into_cases(alerts)
    }
    opened = {
        case.id: min(by_id[alert_id].detected_at for alert_id in case.alert_ids)
        for case in engine.group_into_cases(alerts)
    }
    return typologies, opened


@pytest.fixture
def api(tmp_path):
    store = SQLiteCaseStore(tmp_path / "cases.sqlite")
    load_demo_cases(store)
    typologies, opened = _expected()
    now = max(opened.values()) + timedelta(days=10)
    first, second, third = sorted(typologies)[:3]
    for case_id, owner in ((first, "l1-a"), (second, "l1-a"), (third, "l1-b")):
        store.transition(
            case_id=case_id,
            action=CaseAction.ASSIGN,
            role="l2_senior_investigator",
            actor_id="l2-1",
            assigned_to=owner,
        )
    verifier = KeycloakTokenVerifier(
        issuer=ISSUER, client_id=CLIENT, signing_key=lambda _: _KEY.public_key()
    )
    client = TestClient(create_app(cases=store, verifier=verifier, clock=lambda: now))
    return client, store, typologies, opened, now, (first, second, third)


def _get(client, params=None, token=None):
    headers = {"Authorization": f"Bearer {token or _token()}"}
    return client.get("/api/cases", params=params or {}, headers=headers)


def test_full_queue_counts_match_the_demo_data(api) -> None:
    client, _, typologies, _, _, _ = api

    body = _get(client).json()

    assert body["total"] == len(typologies) > 0
    assert {row["case_id"] for row in body["cases"]} == set(typologies)
    expected_typologies = Counter(t for items in typologies.values() for t in items)
    assert body["counts"]["typology"] == dict(sorted(expected_typologies.items()))
    assert body["counts"]["state"] == {"Assigned": 3, "New": len(typologies) - 3}
    assert body["counts"]["owner"] == {"l1-a": 2, "l1-b": 1, "unassigned": len(typologies) - 3}
    opened_order = [row["opened_at"] for row in body["cases"]]
    assert opened_order == sorted(opened_order)  # oldest first
    assert _get(client, {"sort": "newest"}).json()["cases"][0]["opened_at"] == opened_order[-1]


@pytest.mark.parametrize("typology", ["structuring", "funnel_account", "rapid_pass_through"])
def test_typology_filter_returns_exactly_the_matching_cases(api, typology) -> None:
    client, _, typologies, _, _, _ = api

    body = _get(client, {"typology": typology}).json()

    expected = {case_id for case_id, items in typologies.items() if typology in items}
    assert {row["case_id"] for row in body["cases"]} == expected
    assert body["total"] == len(expected) == body["counts"]["typology"].get(typology, 0)


def test_state_owner_and_unassigned_filters(api) -> None:
    client, _, typologies, _, _, assigned = api

    assigned_body = _get(client, {"state": "Assigned"}).json()
    assert {row["case_id"] for row in assigned_body["cases"]} == set(assigned)
    owner_body = _get(client, {"owner": "l1-a"}).json()
    assert {row["case_id"] for row in owner_body["cases"]} == set(assigned[:2])
    assert owner_body["counts"]["owner"] == {"l1-a": 2}
    unassigned = _get(client, {"unassigned": "true"}).json()
    assert unassigned["total"] == len(typologies) - 3
    combined = _get(client, {"owner": "l1-b", "state": "New"}).json()
    assert combined["total"] == 0 and combined["cases"] == []


def test_age_filters_use_days_since_the_first_alert(api) -> None:
    client, _, _, opened, now, _ = api
    ages = {case_id: (now - moment).days for case_id, moment in opened.items()}
    threshold = sorted(ages.values())[len(ages) // 2]

    older = _get(client, {"min_age_days": threshold}).json()
    newer = _get(client, {"max_age_days": threshold - 1}).json()

    assert {r["case_id"] for r in older["cases"]} == {c for c, a in ages.items() if a >= threshold}
    assert {r["case_id"] for r in newer["cases"]} == {c for c, a in ages.items() if a < threshold}
    assert older["total"] + newer["total"] == len(ages)
    assert all(row["age_days"] == ages[row["case_id"]] for row in older["cases"])


def test_l1_sees_only_their_own_cases(api) -> None:
    client, _, _, _, _, assigned = api
    token = _token("l1-a", ("l1_investigator",))

    body = _get(client, token=token).json()

    assert {row["case_id"] for row in body["cases"]} == set(assigned[:2])
    assert _get(client, {"owner": "l1-b"}, token).status_code == 403
    assert _get(client, {"unassigned": "true"}, token).status_code == 403


@pytest.mark.parametrize("roles", [("governance_officer",), ("platform_admin",), (), ("unknown",)])
def test_roles_without_case_content_access_are_refused(api, roles) -> None:
    client = api[0]

    assert _get(client, token=_token(roles=roles)).status_code == 403


@pytest.mark.parametrize("role", ["l2_senior_investigator", "mlro", "auditor"])
def test_l2_mlro_and_auditor_see_every_case(api, role) -> None:
    client, _, typologies, _, _, _ = api

    assert _get(client, token=_token(roles=(role,))).json()["total"] == len(typologies)


@pytest.mark.parametrize(
    "token",
    [
        _token(key=_OTHER_KEY),
        _token(exp=int(time.time()) - 60),
        _token(iss="http://evil.example/realms/aml-local"),
        _token(azp="another-client"),
        _token(sub=None),
        "not-a-jwt",
    ],
)
def test_invalid_tokens_are_rejected(api, token) -> None:
    assert _get(api[0], token=token).status_code == 401


def test_missing_or_non_bearer_authorization_is_rejected(api) -> None:
    client = api[0]

    assert client.get("/api/cases").status_code == 401
    assert (
        client.get("/api/cases", headers={"Authorization": f"Basic {_token()}"}).status_code == 401
    )


@pytest.mark.parametrize(
    "params",
    [{"state": "Bogus"}, {"min_age_days": -1}, {"owner": "x", "unassigned": "true"}],
)
def test_invalid_filters_are_rejected(api, params) -> None:
    assert _get(api[0], params).status_code == 422


def test_queue_responds_within_the_nfr_03_budget(api) -> None:
    client = api[0]

    started = time.perf_counter()
    response = _get(client)
    assert response.status_code == 200
    assert time.perf_counter() - started < 2.0


def test_case_store_tracks_typologies_and_open_time(tmp_path) -> None:
    store = SQLiteCaseStore(tmp_path / "cases.sqlite")
    store.create(
        case_id="c1",
        customer_id="cust",
        alert_ids=("a1",),
        typologies=("structuring",),
        opened_at="2026-01-01T00:00:00+00:00",
    )

    updated = store.add_alert(case_id="c1", alert_id="a2", typology="funnel_account")

    assert updated.typologies == ("funnel_account", "structuring")
    assert updated.state == CaseState.NEW
    result = store.queue(
        typology="funnel_account", now=datetime.fromisoformat("2026-01-11T00:00:00+00:00")
    )
    assert result.total == 1 and result.by_typology == {"funnel_account": 1, "structuring": 1}
    with pytest.raises(CaseTransitionError, match="owner or by unassigned"):
        store.queue(owner="x", unassigned=True)
