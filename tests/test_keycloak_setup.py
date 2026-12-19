import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_ROLES = {
    "l1_investigator",
    "l2_senior_investigator",
    "mlro",
    "governance_officer",
    "platform_admin",
    "auditor",
}


def test_local_keycloak_realm_defines_exact_srs_roles_and_pkce_client():
    realm = json.loads((ROOT / "config/keycloak/aml-local-realm.json").read_text())

    roles = realm["roles"]["realm"]
    assert len(roles) == 6
    assert {role["name"] for role in roles} == EXPECTED_ROLES
    assert not realm.get("users")

    client = next(client for client in realm["clients"] if client["clientId"] == "aml-dashboard")
    assert client["publicClient"]
    assert client["standardFlowEnabled"]
    assert not client["implicitFlowEnabled"]
    assert not client["directAccessGrantsEnabled"]
    assert client["attributes"]["pkce.code.challenge.method"] == "S256"
    assert "secret" not in client


def test_compose_imports_the_local_realm_read_only():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    keycloak = compose["services"]["keycloak"]

    assert keycloak["command"] == ["start-dev", "--import-realm"]
    assert (
        "./config/keycloak/aml-local-realm.json:/opt/keycloak/data/import/aml-local-realm.json:ro"
        in keycloak["volumes"]
    )
