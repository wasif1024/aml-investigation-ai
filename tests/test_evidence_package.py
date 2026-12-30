"""AUD-02 / NFR-13: a tokenized case evidence package that verifies without the databases."""

import hashlib
import json
import re

import pytest
from aml_agent_runtime import load_agent_registry
from aml_audit import EvidencePackageError, build_evidence_package, verify_evidence_package
from aml_audit.evidence_package import _canonical

from tests.test_draft_review import RUN_ID, _Setup
from tests.test_sar_export import MLRO, _approved, _export
from tests.test_secure_agent_foundation import _protector

AGENT_MODELS = {"lead": "claude-haiku-5-5", "transaction_analyst": "claude-haiku-5-5"}


def _package(setup, *, role="auditor", actor="auditor-1"):
    registry = load_agent_registry()
    return build_evidence_package(
        case_id=setup.case.id,
        cases=setup.case_store,
        reviews=setup.reviews,
        evidence=setup.backend.evidence_payload(setup.case.id),
        prompt_pins=registry.pins,
        agent_models=AGENT_MODELS,
        audit_log=setup.audit,
        tool_events=setup.tool_audit.events,
        protector=_protector().with_known_values(setup.backend.known_identifiers()),
        exported_by=actor,
        role=role,
    )


def _exported(tmp_path):
    setup = _approved(tmp_path)
    _export(setup)
    return setup


def test_package_holds_the_whole_case_history(tmp_path) -> None:
    setup = _exported(tmp_path)

    package = json.loads(_package(setup).json_bytes)

    assert package["synthetic_data"] is True
    assert package["case"]["state"] == "Closed escalated"
    assert {a["alert_id"] for a in package["evidence"]["alerts"]} == set(setup.case.alert_ids)
    assert package["evidence"]["transactions"]
    assert [r["run_id"] for r in package["runs"]] == [RUN_ID]
    actions = [t["action"] for t in package["case_transitions"]]
    assert actions[-3:] == ["propose_escalation", "approve_l2", "approve_mlro"]
    assert package["draft_versions"][0]["source"] == "agent"
    assert [d["action"] for d in package["review_decisions"]] == ["accept"]
    assert package["sar_exports"][0]["exported_by"] == MLRO
    assert package["governance"]["approved_agent_models"] == AGENT_MODELS
    assert package["governance"]["prompt_and_skill_pins"] == dict(load_agent_registry().pins)
    assert [call["tool_name"] for call in package["tool_calls"]] == ["submit_draft"]
    events = [entry["event_type"] for entry in package["audit_events"]["entries"]]
    assert events == [
        "draft.decision",
        "escalation.proposed",
        "escalation.approved_l2",
        "sar.approved_mlro",
        "sar.exported",
    ]
    assert package["audit_events"]["source_chain_verified"] is True
    times = [item["at"] for item in package["timeline"]]
    assert times == sorted(times)
    assert {"run.started", "case.approve_mlro", "sar.exported"} <= {
        item["event"] for item in package["timeline"]
    }


def test_package_verifies_and_reproduces_the_history_without_any_database(tmp_path) -> None:
    setup = _exported(tmp_path)
    package_bytes = _package(setup).json_bytes
    for database in tmp_path.glob("*.sqlite"):
        database.unlink()  # the package must stand alone

    report = verify_evidence_package(package_bytes)

    assert report.ok and report.audit_entries_checked == 5 and report.audit_entries_withheld == 0
    package = json.loads(package_bytes)
    approvals = {t["action"]: t["actor_id"] for t in package["case_transitions"]}
    assert approvals["approve_l2"] != approvals["approve_mlro"]
    assert package["case_transitions"][-1]["to_state"] == "Closed escalated"


def test_no_raw_name_or_identifier_is_exported(tmp_path) -> None:
    setup = _exported(tmp_path)
    text = _package(setup).json_bytes.decode()

    for raw in setup.backend.known_identifiers():
        assert not re.search(rf"(?<![\w-]){re.escape(raw)}(?![\w-])", text, re.IGNORECASE), raw


def test_a_reason_naming_a_customer_is_tokenized_and_its_audit_payload_withheld(tmp_path) -> None:
    setup = _Setup(tmp_path)
    name = setup.dataset.customers[0].name
    setup.decide("accept", reason=f"Spoke to {name}; activity explained.")

    package_bytes = _package(setup).json_bytes
    package = json.loads(package_bytes)

    assert name not in package_bytes.decode()
    [decision] = package["review_decisions"]
    assert "[PERSON_" in decision["reason"]
    [entry] = package["audit_events"]["entries"]
    assert entry["payload"] is None and entry["hash"]
    report = verify_evidence_package(package_bytes)
    assert report.ok and report.audit_entries_withheld == 1


def test_tampering_is_detected(tmp_path) -> None:
    setup = _exported(tmp_path)
    package = json.loads(_package(setup).json_bytes)

    changed = dict(package, exported_by="someone-else")
    assert verify_evidence_package(json.dumps(changed).encode()).digest_ok is False

    # Forge an audit payload and recompute the package digest: the entry hash still fails.
    package["audit_events"]["entries"][0]["payload"]["reason"] = "Forged."
    package.pop("package_sha256")
    package["package_sha256"] = hashlib.sha256(_canonical(package)).hexdigest()
    report = verify_evidence_package(json.dumps(package).encode())
    assert report.digest_ok is True and report.audit_entries_ok is False and not report.ok


@pytest.mark.parametrize("role", ["l1_investigator", "l2_senior_investigator", "platform_admin"])
def test_only_an_auditor_or_the_mlro_may_export(tmp_path, role) -> None:
    setup = _exported(tmp_path)

    with pytest.raises(EvidencePackageError, match="auditor or the MLRO"):
        _package(setup, role=role)
    assert json.loads(_package(setup, role="mlro", actor=MLRO).json_bytes)["role"] == "mlro"


def test_unknown_case_and_non_packages_are_refused(tmp_path) -> None:
    setup = _Setup(tmp_path)

    with pytest.raises(EvidencePackageError, match="Unknown case"):
        build_evidence_package(
            case_id="missing",
            cases=setup.case_store,
            reviews=setup.reviews,
            evidence={},
            prompt_pins={},
            agent_models={},
            audit_log=setup.audit,
            tool_events=[],
            protector=_protector(),
            exported_by="auditor-1",
            role="auditor",
        )
    with pytest.raises(EvidencePackageError, match="Not an evidence package"):
        verify_evidence_package(b'{"hello": "world"}')
