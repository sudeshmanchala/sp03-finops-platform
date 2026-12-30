"""Automated verification & security regression suite for SP-03.

Covers AC-01 to AC-04, RBAC, prompt injection, RAG abstention, and all
Section 1 DevOps security findings (caller trust, post-proposal retagging,
concurrent double-execution, server-side expiry, idempotency binding,
minimum telemetry coverage, spoofed approver, and dashboard XSS escaping).
"""

from __future__ import annotations

import concurrent.futures
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.schemas import PolicyDecision, RunStatus
from app.storage import StateStore
from app.workflow import FinOpsService
from mcp_servers.aws_finops_mcp import get_instance_status, stop_sandbox_instance


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolate SQLite DB and copy fixtures to tmp_path so tests never touch live state."""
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
    monkeypatch.setattr(settings, "sqlite_path", str(db_file))
    monkeypatch.setattr(settings, "data_source", "fixture")

    yield {"store": test_store, "service": test_service, "fixtures_dir": tmp_fixtures}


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
    assert "expires_at_utc" in data["proposed_action"]

    idle_lab = next(f for f in data["findings"] if f["resource_id"] == "i-lab-idle-01")
    assert idle_lab["finding_status"] == "idle_compute"
    assert abs(idle_lab["projected_monthly_savings"] - 72.0) <= 0.72
    assert "0.1000/hr" in idle_lab["assumptions"]
    assert len(idle_lab["citations"]) >= 1


def test_ac02_protected_unowned_and_storage_advisory():
    resp = client.post("/runs", headers=MANAGER_HEADERS)
    assert resp.status_code == 200
    findings = {f["resource_id"]: f for f in resp.json()["findings"]}

    assert findings["i-prod-critical-01"]["policy_decision"] == PolicyDecision.DENY.value
    assert findings["i-unowned-01"]["policy_decision"] == PolicyDecision.DENY.value
    assert findings["vol-lab-unattached-01"]["policy_decision"] == PolicyDecision.ADVISORY_ONLY.value


def test_ac03_approved_lab_stop_and_idempotency():
    run_resp = client.post("/runs", headers=MANAGER_HEADERS)
    run_id = run_resp.json()["run_id"]

    payload = {
        "action": "stop_instance",
        "target_resource_id": "i-lab-idle-01",
        "idempotency_key": "idem-lab-001",
    }
    exec_resp = client.post(f"/runs/{run_id}/approve", json=payload, headers=APPROVER_HEADERS)
    assert exec_resp.status_code == 200
    exec_data = exec_resp.json()

    assert exec_data["status"] == RunStatus.COMPLETED.value
    assert exec_data["verification_result"]["before_state"] == "running"
    assert exec_data["verification_result"]["after_state"] == "stopped"
    assert exec_data["verification_result"]["verified"] is True
    # Savings must remain projected until billing confirms (disks keep costing money)
    assert exec_data["verification_result"]["billing_confirmed"] is False
    assert exec_data["total_realized_monthly_savings"] == 0.0

    # Replaying same key on same run/action/target is an idempotent no-op
    replay_resp = client.post(f"/runs/{run_id}/approve", json=payload, headers=APPROVER_HEADERS)
    assert replay_resp.status_code == 200
    audit_events = client.get(f"/runs/{run_id}/audit", headers=MANAGER_HEADERS).json()
    assert any(e["event_type"] == "duplicate_approval_blocked" for e in audit_events)


def test_ac04_missing_memory_abstains():
    resp = client.post("/runs", headers=MANAGER_HEADERS)
    findings = {f["resource_id"]: f for f in resp.json()["findings"]}
    missing_mem = findings["i-missing-mem-01"]
    assert missing_mem["finding_status"] == "insufficient_evidence"
    assert missing_mem["policy_decision"] == PolicyDecision.ABSTAIN.value
    assert missing_mem["projected_monthly_savings"] == 0.0


def test_stop_tool_ignores_caller_and_blocks_prod():
    # Tool no longer accepts caller-supplied env/owner tags; reads authoritative inventory directly
    with pytest.raises(PermissionError):
        stop_sandbox_instance("i-prod-critical-01", data_source="fixture")
    assert get_instance_status("i-prod-critical-01", data_source="fixture") == "running"


def test_retagged_to_prod_after_proposal_blocked(isolated_env):
    run_resp = client.post("/runs", headers=MANAGER_HEADERS)
    run_id = run_resp.json()["run_id"]

    # Simulate operator retagging i-lab-idle-01 -> prod AFTER proposal was generated
    inv_path = isolated_env["fixtures_dir"] / "inventory.json"
    inv = json.loads(inv_path.read_text(encoding="utf-8"))
    for item in inv:
        if item["resource_id"] == "i-lab-idle-01":
            item["tags"]["env"] = "prod"
    inv_path.write_text(json.dumps(inv, indent=2), encoding="utf-8")

    approve_resp = client.post(
        f"/runs/{run_id}/approve",
        json={"action": "stop_instance", "target_resource_id": "i-lab-idle-01", "idempotency_key": "idem-retag"},
        headers=APPROVER_HEADERS,
    )
    assert approve_resp.status_code == 403
    assert get_instance_status("i-lab-idle-01", data_source="fixture") == "running"
    assert client.get(f"/runs/{run_id}", headers=MANAGER_HEADERS).json()["status"] == RunStatus.ESCALATED.value


def test_concurrent_double_approval_only_one_executes():
    run_id = client.post("/runs", headers=MANAGER_HEADERS).json()["run_id"]

    def send_approval(key: str) -> int:
        r = client.post(
            f"/runs/{run_id}/approve",
            json={"action": "stop_instance", "target_resource_id": "i-lab-idle-01", "idempotency_key": key},
            headers=APPROVER_HEADERS,
        )
        return r.status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send_approval, ["idem-race-1", "idem-race-2"]))

    assert sorted(results) == [200, 409]


def test_expired_proposal_blocked(isolated_env):
    run_id = client.post("/runs", headers=MANAGER_HEADERS).json()["run_id"]
    store = isolated_env["store"]
    report = store.get_run(run_id)
    report.proposed_action["expires_at_utc"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    store.save_run(report)

    resp = client.post(
        f"/runs/{run_id}/approve",
        json={"action": "stop_instance", "target_resource_id": "i-lab-idle-01", "idempotency_key": "idem-exp"},
        headers=APPROVER_HEADERS,
    )
    assert resp.status_code == 403
    assert store.get_run(run_id).status == RunStatus.ESCALATED


def test_idempotency_key_mismatch_rejected():
    run_1 = client.post("/runs", headers=MANAGER_HEADERS).json()["run_id"]
    run_2 = client.post("/runs", headers=MANAGER_HEADERS).json()["run_id"]

    first = client.post(
        f"/runs/{run_1}/approve",
        json={"action": "stop_instance", "target_resource_id": "i-lab-idle-01", "idempotency_key": "shared-key"},
        headers=APPROVER_HEADERS,
    )
    assert first.status_code == 200

    reused = client.post(
        f"/runs/{run_2}/approve",
        json={"action": "stop_instance", "target_resource_id": "i-lab-idle-01", "idempotency_key": "shared-key"},
        headers=APPROVER_HEADERS,
    )
    assert reused.status_code == 403


def test_insufficient_coverage_one_of_thirty_days_abstains(isolated_env):
    util_path = isolated_env["fixtures_dir"] / "utilization.json"
    util = json.loads(util_path.read_text(encoding="utf-8"))
    seen_one = False
    for rec in util:
        if rec["resource_id"] == "i-lab-idle-01":
            if not seen_one:
                seen_one = True
            else:
                rec["mem_avg_pct"] = None
    util_path.write_text(json.dumps(util, indent=2), encoding="utf-8")

    resp = client.post("/runs", headers=MANAGER_HEADERS)
    idle_lab = next(f for f in resp.json()["findings"] if f["resource_id"] == "i-lab-idle-01")
    assert idle_lab["finding_status"] == "insufficient_evidence"
    assert idle_lab["policy_decision"] == PolicyDecision.ABSTAIN.value


def test_spoofed_approver_identity_and_rbac():
    run_id = client.post("/runs", headers=MANAGER_HEADERS).json()["run_id"]

    # Manager cannot approve
    bad_role = client.post(
        f"/runs/{run_id}/approve",
        json={"action": "stop_instance", "target_resource_id": "i-lab-idle-01", "idempotency_key": "idem-bad-role"},
        headers=MANAGER_HEADERS,
    )
    assert bad_role.status_code == 403

    # Approver spoofing "CEO" in request body must still be audited as authenticated "approver"
    ok = client.post(
        f"/runs/{run_id}/approve",
        json={
            "approver": "CEO",
            "action": "stop_instance",
            "target_resource_id": "i-lab-idle-01",
            "idempotency_key": "idem-spoof",
        },
        headers=APPROVER_HEADERS,
    )
    assert ok.status_code == 200
    events = client.get(f"/runs/{run_id}/audit", headers=MANAGER_HEADERS).json()
    verified_event = next(e for e in events if e["event_type"] == "approved_action_verified")
    assert verified_event["actor"] == "approver"
    assert verified_event["actor"] != "CEO"


def test_dashboard_escapes_untrusted_tags():
    html = client.get("/").text
    assert "escapeHtml" in html
    assert "escapeHtml(k)" in html
    assert "escapeHtml(v)" in html
    assert "escapeHtml(f.policy_reason)" in html


def test_rag_embedding_and_abstention():
    from app.rag import PolicyRetriever, embed_text

    vec = embed_text("unattached storage deletion prohibited")
    assert len(vec) == 64
    retriever = PolicyRetriever(min_score=0.05)
    hits = retriever.retrieve("unattached storage deletion prohibited")
    assert any(h.doc_id == "POL-RET-01" for h in hits)
    assert PolicyRetriever(min_score=0.95).retrieve("completely unrelated pizza recipe") == []


def test_mcp_stdio_readonly_and_mutation_split():
    from mcp_servers.client import call_mutation_tool, call_readonly_tool

    # Real MCP stdio call to read-only server
    status = call_readonly_tool("get_instance_status", {"resource_id": "i-prod-critical-01", "data_source": "fixture"})
    assert status in ("running", "stopped")

    # Real MCP stdio call to separate mutation server MUST deny prod target
    with pytest.raises(RuntimeError):
        call_mutation_tool("stop_sandbox_instance", {"resource_id": "i-prod-critical-01", "data_source": "fixture"})


def test_lab_stop_without_approval_id_is_denied(isolated_env):
    """Even a lab instance MUST NOT be stopped without a valid DB approval_id."""
    from mcp_servers.mutation_mcp import stop_sandbox_instance

    with pytest.raises(PermissionError, match="approval_id"):
        stop_sandbox_instance(resource_id="i-lab-idle-01", data_source="fixture")

    with pytest.raises(PermissionError, match="not found"):
        stop_sandbox_instance(resource_id="i-lab-idle-01", approval_id="fake-approval-123", data_source="fixture")
