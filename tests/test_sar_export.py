"""HIT-04: after both approvals the MLRO exports the SAR draft as PDF and JSON; nothing is filed."""

import ast
import json
import re
import sqlite3
from pathlib import Path

import pytest
from aml_approval import NOT_FILED, ReviewError, SQLiteDraftReviewStore, render_text_pdf
from aml_case import CaseAction, CaseState, CaseTransitionError

from tests.test_draft_review import OWNER
from tests.test_four_eyes_approval import INDEPENDENT_L2, _l2, _proposed

MLRO = "mlro-1"
APPROVAL_SOURCE = Path("services/approval/src/aml_approval")


def _mlro(setup, action, *, actor=MLRO, role="mlro", reason="SAR draft is supported."):
    method = getattr(setup.reviews, f"{action}_sar")
    return method(case_id=setup.case.id, actor_id=actor, role=role, reason=reason)


def _export(setup, *, actor=MLRO, role="mlro"):
    return setup.reviews.export_sar_draft(case_id=setup.case.id, actor_id=actor, role=role)


def _approved(tmp_path):
    setup = _proposed(tmp_path)
    _l2(setup, "approve", reason="Independent L2 agrees.")
    _mlro(setup, "approve", reason="MLRO approves the SAR draft.")
    return setup


def _pdf_objects_are_consistent(pdf: bytes) -> int:
    assert pdf.startswith(b"%PDF-1.4\n") and pdf.endswith(b"%%EOF\n")
    startxref = int(re.search(rb"startxref\n(\d+)\n%%EOF", pdf).group(1))
    assert pdf[startxref:].startswith(b"xref\n")
    entries = re.findall(rb"(\d{10}) 00000 n ", pdf[startxref:])
    for number, offset in enumerate(entries, start=1):
        assert pdf[int(offset) :].startswith(f"{number} 0 obj\n".encode())
    for match in re.finditer(rb"/Length (\d+) >>\nstream\n", pdf):
        end = match.end() + int(match.group(1))
        assert pdf[end:].startswith(b"\nendstream")
    return int(re.search(rb"/Count (\d+)", pdf).group(1))


def test_mlro_exports_the_approved_draft_as_json_and_pdf_after_both_approvals(tmp_path) -> None:
    setup = _approved(tmp_path)
    assert setup.case_store.get(setup.case.id).state == CaseState.CLOSED_ESCALATED

    export = _export(setup)

    payload = json.loads(export.json_bytes)
    assert payload["status"] == NOT_FILED
    assert payload["synthetic_data"] is True
    assert payload["draft_version"] == export.draft_version == 1
    assert payload["draft"] == dict(setup.reviews.versions(setup.case.id)[0].draft)
    assert payload["proposal"]["actor_id"] == OWNER
    assert payload["approvals"]["l2"]["actor_id"] == INDEPENDENT_L2
    assert payload["approvals"]["mlro"] == {
        "actor_id": MLRO,
        "role": "mlro",
        "reason": "MLRO approves the SAR draft.",
        "at": payload["approvals"]["mlro"]["at"],
    }
    assert _pdf_objects_are_consistent(export.pdf_bytes) >= 1
    text = export.pdf_bytes.decode("latin-1")
    assert text.count(NOT_FILED) == 2
    for claim in payload["draft"]["claims"]:
        assert f"[evidence: {', '.join(claim['evidence_ids'])}]" in text
    assert "Approved by MLRO: mlro-1" in text
    exported = [e for e in setup.audit.entries if e.event_type == "sar.exported"]
    assert setup.audit.verify()
    [event] = exported
    assert event.payload["filed"] is False
    assert len(event.payload["pdf_sha256"]) == 64


def test_export_is_refused_before_both_approvals(tmp_path) -> None:
    setup = _proposed(tmp_path)

    with pytest.raises(ReviewError, match="both L2 and MLRO approval"):
        _export(setup)  # L2 review
    _l2(setup, "approve")
    with pytest.raises(ReviewError, match="both L2 and MLRO approval"):
        _export(setup)  # MLRO review


def test_only_the_mlro_may_export(tmp_path) -> None:
    setup = _approved(tmp_path)

    for role in ("l1_investigator", "l2_senior_investigator", "auditor"):
        with pytest.raises(ReviewError, match="Only the MLRO"):
            _export(setup, actor=OWNER, role=role)


def test_mlro_must_be_a_different_person_from_the_l2_and_the_investigators(tmp_path) -> None:
    setup = _proposed(tmp_path)
    _l2(setup, "approve")

    with pytest.raises(CaseTransitionError, match="different person from the approving L2"):
        _mlro(setup, "approve", actor=INDEPENDENT_L2)
    with pytest.raises(CaseTransitionError, match="Four-eyes"):
        _mlro(setup, "approve", actor=OWNER)
    with pytest.raises(CaseTransitionError, match="cannot perform"):
        _mlro(setup, "approve", role="l2_senior_investigator")
    with pytest.raises(CaseTransitionError, match="reason is required"):
        _mlro(setup, "approve", reason=" ")
    assert setup.case_store.get(setup.case.id).state == CaseState.MLRO_REVIEW


def test_mlro_decides_only_after_the_l2(tmp_path) -> None:
    setup = _proposed(tmp_path)

    with pytest.raises(CaseTransitionError, match="requires MLRO review"):
        _mlro(setup, "approve")


def test_mlro_rejection_returns_the_case_to_review_and_blocks_export(tmp_path) -> None:
    setup = _proposed(tmp_path)
    _l2(setup, "approve")

    rejected = _mlro(setup, "reject", reason="Narrative needs counterparty detail.")

    assert rejected.state == CaseState.PENDING_REVIEW
    assert setup.case_store.transitions(setup.case.id)[-1]["action"] == "reject_mlro"
    with pytest.raises(ReviewError, match="both L2 and MLRO approval"):
        _export(setup)


@pytest.mark.parametrize("action", [CaseAction.APPROVE_MLRO, CaseAction.REJECT_MLRO])
def test_generic_transition_cannot_bypass_the_mlro_rules(tmp_path, action) -> None:
    setup = _proposed(tmp_path)
    _l2(setup, "approve")

    with pytest.raises(CaseTransitionError, match="Use "):
        setup.case_store.transition(
            case_id=setup.case.id, action=action, role="mlro", actor_id=MLRO
        )


def test_exports_are_recorded_append_only(tmp_path) -> None:
    setup = _approved(tmp_path)
    _export(setup)
    _export(setup)

    with sqlite3.connect(tmp_path / "reviews.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM sar_exports").fetchone() == (2,)
        for statement in ("UPDATE sar_exports SET exported_by = 'x'", "DELETE FROM sar_exports"):
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                connection.execute(statement)


def test_no_outbound_filing_endpoint_exists() -> None:
    network_modules = {
        "socket",
        "ssl",
        "http",
        "urllib",
        "requests",
        "httpx",
        "aiohttp",
        "smtplib",
        "ftplib",
        "paramiko",
    }
    for source in APPROVAL_SOURCE.glob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names = {(node.module or "").split(".")[0]}
            else:
                continue
            assert not names & network_modules, f"{source.name} imports {names & network_modules}"
    public = {name for name in dir(SQLiteDraftReviewStore) if not name.startswith("_")}
    assert not {name for name in public if re.search(r"file|filing|transmit|send", name)}


def test_pdf_writer_escapes_text_and_paginates() -> None:
    pdf = render_text_pdf(["Total (USD) \\ 100", "Café ✓", *[f"line {n}" for n in range(120)]])

    assert _pdf_objects_are_consistent(pdf) == 3
    text = pdf.decode("latin-1")
    assert "(Total \\(USD\\) \\\\ 100) Tj" in text
    assert "(Café ?) Tj" in text
    assert "(line 119) Tj" in text
