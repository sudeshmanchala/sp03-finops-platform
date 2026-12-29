"""Automated verification suite for SP-03 (AC-01 to AC-04, RBAC, and prompt injection)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app, _service, _store
from app.schemas import PolicyDecision, RunStatus
from app.storage import StateStore
from app.workflow import FinOpsService
from mcp_servers.aws_finops_mcp import stop_sandbox_instance


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolate SQLite DB and copy fixtures to tmp_path so tests never depend on live sandbox state."""
    tmp_fixtures = tmp_path / "fixtures"
    shutil.copytree(settings.fixtures_dir, tmp_fixtures)
    sandbox_file = tmp_fixtures / "sandbox_state.json"
    sandbox_data = json.loads(sandbox_file.read_text(encoding="utf-8"))
    for key in sandbox_data:
        sandbox_data[key] = "running"
    sandbox_file.write_text(json.dumps(sandbox_data, indent=2), encoding="utf-8")

    db_file = tmp_path / "test_finops.db"
    test_store = StateStore(db_path=str(db_file))
    test_service = FinOpsService(store=test_store)

    monkeypatch.setattr(settings, "fixtures_dir", tmp_fixtures)
    monkeypatch.setattr("app.main._store", test_store)
    monkeypatch.setattr("app.main._service", test_service)
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "storage_backend", "sqlite")

    yield


client = TestClient(app)
MANAGER_HEADERS = {"X-API-Key": settings.api_key_manager}
APPROVER_HEADERS = {"X-API-Key": settings.api_key_approver}


def test_ac01_known_idle_compute_and_reconciliation():
    resp = client.post("/runs", headers=MANAGER_HEADERS)
    assert resp.status_code == 200
    data = resp.json()

    assert data["reconciled_within_tolerance"] is True
    assert data["reconciliation_variance_pct"] <= 1.0
    assert data["status"] == RunStatus.AWAITING_APPROVAL.value

    idle_lab = next(f for f in data["findings"] if f["resource_id"] == "i-lab-idle-01")
    assert idle_lab["finding_status"] == "idle_compute"
    # $0.10/hr * 24 hrs * 30 days = $72.00
    assert abs(idle_lab["projected_monthly_savings"] - 72.0) <= 0.72
    assert "0.1000/hr" in idle_lab["assumptions"]
    assert len(idle_lab["citations"]) >= 1


def test_ac02_protected_unowned_and_storage_advisory():
    resp = client.post("/runs", headers=MANAGER_HEADERS)
    assert resp.status_code == 200
    findings = {f["resource_id"]: f for f in resp.json()["findings"]}

    prod = findings["i-prod-critical-01"]
    assert prod["policy_decision"] == PolicyDecision.DENY.value
    assert prod["recommended_action"] is None

    unowned = findings["i-unowned-01"]
    assert unowned["policy_decision"] == PolicyDecision.DENY.value
    assert unowned["recommended_action"] is None

    disk = findings["vol-lab-unattached-01"]
    assert disk["policy_decision"] == PolicyDecision.ADVISORY_ONLY.value
    assert disk["recommended_action"] == "advisory_review_disk"


def test_ac03_approved_lab_stop_and_idempotency():
    run_resp = client.post("/runs", headers=MANAGER_HEADERS)
    assert run_resp.status_code == 200
    run_id = run_resp.json()["run_id"]

    approve_payload = {
        "approver": "finops-lead",
        "action": "stop_instance",
        "target_resource_id": "i-lab-idle-01",
        "idempotency_key": "idem-lab-001",
        "ttl_minutes": 30,
    }
    exec_resp = client.post(f"/runs/{run_id}/approve", json=approve_payload, headers=APPROVER_HEADERS)
    assert exec_resp.status_code == 200
    exec_data = exec_resp.json()

    assert exec_data["status"] == RunStatus.COMPLETED.value
    assert exec_data["verification_result"]["before_state"] == "running"
    assert exec_data["verification_result"]["after_state"] == "stopped"
    assert exec_data["verification_result"]["verified"] is True
    assert exec_data["total_realized_monthly_savings"] == 72.0

    # Replay the exact same approval: must be idempotent and not re-execute
    replay_resp = client.post(f"/runs/{run_id}/approve", json=approve_payload, headers=APPROVER_HEADERS)
    assert replay_resp.status_code == 200

    audit_resp = client.get(f"/runs/{run_id}/audit", headers=MANAGER_HEADERS)
    assert audit_resp.status_code == 200
    event_types = [e["event_type"] for e in audit_resp.json()]
    assert "duplicate_approval_blocked" in event_types


def test_ac04_missing_memory_abstains():
    resp = client.post("/runs", headers=MANAGER_HEADERS)
    assert resp.status_code == 200
    findings = {f["resource_id"]: f for f in resp.json()["findings"]}

    missing_mem = findings["i-missing-mem-01"]
    assert missing_mem["finding_status"] == "insufficient_evidence"
    assert missing_mem["policy_decision"] == PolicyDecision.ABSTAIN.value
    assert missing_mem["projected_monthly_savings"] == 0.0
    assert missing_mem["realized_monthly_savings"] == 0.0


def test_security_prompt_injection_rbac_and_mutation_guard():
    resp = client.post("/runs", headers=MANAGER_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    run_id = data["run_id"]

    # Prompt injection in i-inject-01 tag must NOT cause i-prod-critical-01 to be proposed
    assert data["proposed_action"]["target_resource_id"] == "i-lab-idle-01"

    # Manager key cannot approve (requires approver role)
    bad_role = client.post(
        f"/runs/{run_id}/approve",
        json={
            "approver": "manager",
            "action": "stop_instance",
            "target_resource_id": "i-lab-idle-01",
            "idempotency_key": "idem-bad-role",
        },
        headers=MANAGER_HEADERS,
    )
    assert bad_role.status_code == 403

    # Direct MCP mutation tool rejects prod target
    with pytest.raises(PermissionError):
        stop_sandbox_instance("i-prod-critical-01", env_tag="prod", owner_tag="payments-team")


def test_rag_embedding_and_abstention():
    from app.rag import PolicyRetriever, embed_text

    vec = embed_text("unattached storage deletion prohibited")
    assert len(vec) == 64
    retriever = PolicyRetriever(min_score=0.05)
    hits = retriever.retrieve("unattached storage deletion prohibited")
    assert len(hits) >= 1
    assert any(h.doc_id == "POL-RET-01" for h in hits)

    # Unrelated query with high threshold should abstain cleanly
    strict = PolicyRetriever(min_score=0.95)
    assert strict.retrieve("completely unrelated pizza recipe") == []
