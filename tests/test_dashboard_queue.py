"""UI-01 dashboard: the page's vocabulary matches the services, and NFR-03 load budget."""

import json
import time
from datetime import UTC, datetime
from pathlib import Path

import yaml
from aml_api import KeycloakTokenVerifier, create_app, load_demo_cases
from aml_case import CaseState, SQLiteCaseStore
from fastapi.testclient import TestClient
from test_queue_api import _KEY, CLIENT, ISSUER, _token

VOCABULARY = Path("apps/dashboard/src/lib/vocabulary.json")


def _vocabulary():
    return json.loads(VOCABULARY.read_text())


def test_dashboard_offers_every_case_state_in_order():
    assert _vocabulary()["caseStates"] == [str(state) for state in CaseState]


def test_dashboard_offers_every_detection_typology():
    rules = yaml.safe_load(Path("config/detection-rules.yaml").read_text())
    rules = rules["rules"] if isinstance(rules, dict) else rules
    assert sorted(_vocabulary()["typologies"]) == sorted({rule["typology"] for rule in rules})


def test_dashboard_input_limits_match_the_api(tmp_path):
    schema = create_app(
        cases=SQLiteCaseStore(tmp_path / "cases.sqlite"),
        verifier=KeycloakTokenVerifier(
            issuer=ISSUER, client_id=CLIENT, signing_key=lambda _: _KEY.public_key()
        ),
    ).openapi()
    parameters = {
        item["name"]: item["schema"]["anyOf"][0]
        for item in schema["paths"]["/api/cases"]["get"]["parameters"]
        if "anyOf" in item["schema"]
    }
    vocabulary = _vocabulary()
    assert parameters["min_age_days"]["maximum"] == vocabulary["maxAgeDays"]
    assert parameters["max_age_days"]["maximum"] == vocabulary["maxAgeDays"]
    assert parameters["owner"]["maxLength"] == vocabulary["maxOwnerLength"]


def test_queue_api_answers_within_the_page_load_budget(tmp_path):
    """NFR-03: under 2 seconds on the demo data; the API call gets well under half of it."""
    store = SQLiteCaseStore(tmp_path / "cases.sqlite")
    load_demo_cases(store)
    verifier = KeycloakTokenVerifier(
        issuer=ISSUER, client_id=CLIENT, signing_key=lambda _: _KEY.public_key()
    )
    client = TestClient(
        create_app(cases=store, verifier=verifier, clock=lambda: datetime(2026, 4, 1, tzinfo=UTC))
    )
    headers = {"authorization": f"Bearer {_token(roles=('auditor',))}"}
    for query in ("", "?typology=structuring", "?state=New&min_age_days=1&sort=newest"):
        started = time.perf_counter()
        response = client.get(f"/api/cases{query}", headers=headers)
        assert response.status_code == 200
        assert time.perf_counter() - started < 0.5


def test_dashboard_labels_only_srs_roles():
    from aml_api import SRS_ROLES

    assert set(_vocabulary()["roles"]) == SRS_ROLES


def test_run_command_loads_the_demo_once_and_serves_the_queue(tmp_path, monkeypatch):
    from aml_api import __main__ as run

    served = []
    monkeypatch.setattr(run.uvicorn, "run", lambda app, **options: served.append((app, options)))
    database = tmp_path / "local" / "cases.sqlite"
    arguments = ["--demo", "--database", str(database), "--as-of", "2026-04-01"]
    run.main(arguments)
    run.main(arguments)

    assert SQLiteCaseStore(database).queue().total == 5
    (app, options), _ = served
    assert options == {"host": "127.0.0.1", "port": 8000}
    assert "/api/cases" in {route.path for route in app.routes}
    # Without a valid token the served app refuses, as the real one would.
    assert TestClient(app).get("/api/cases").status_code == 401
