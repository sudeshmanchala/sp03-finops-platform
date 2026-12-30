"""Typed Pydantic schemas for SP-03 state, findings, policy decisions, and approvals."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class RunStatus(str, Enum):
    RECEIVED = "received"
    INVESTIGATING = "investigating"
    PROPOSED = "proposed"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    ESCALATED = "escalated"


class PolicyDecision(str, Enum):
    ALLOW_WITH_APPROVAL = "allow_with_approval"
    ADVISORY_ONLY = "advisory_only"
    DENY = "deny"
    ABSTAIN = "abstain"


class PolicyCitation(BaseModel):
    doc_id: str
    version: str
    excerpt: str


class NormalizedFinding(BaseModel):
    resource_id: str
    resource_type: Literal["compute", "disk"]
    service: str
    state: str
    owner: Optional[str] = None
    env: Optional[str] = None
    protected: bool = False
    cpu_avg_pct: Optional[float] = None
    mem_avg_pct: Optional[float] = None
    monthly_cost: float
    projected_monthly_savings: float = 0.0
    realized_monthly_savings: float = 0.0
    currency: str = "USD"
    assumptions: str = ""
    finding_status: str = "analyzed"  # idle_compute | unattached_disk | insufficient_evidence | healthy
    policy_decision: PolicyDecision = PolicyDecision.ADVISORY_ONLY
    policy_reason: str = ""
    citations: list[PolicyCitation] = Field(default_factory=list)
    recommended_action: Optional[str] = None


class ApprovalRequest(BaseModel):
    action: Literal["stop_instance"]
    target_resource_id: str
    idempotency_key: str
    # Deprecated/ignored for authorization: server always derives approver from authenticated identity.
    approver: Optional[str] = None


class ApprovalRecord(BaseModel):
    run_id: str
    approver: str
    action: str
    target_resource_id: str
    scope_diff: str
    idempotency_key: str
    approved_at_utc: str
    expires_at_utc: str
    executed: bool = False


class ToolMetric(BaseModel):
    step: str
    latency_ms: float
    success: bool
    error: Optional[str] = None
    tokens_used: int = 0


class AuditEvent(BaseModel):
    timestamp_utc: str
    run_id: str
    actor: str
    event_type: str
    target: Optional[str] = None
    decision: str
    details: dict[str, Any] = Field(default_factory=dict)


class AwsSessionOverride(BaseModel):
    """Optional per-request read-only AWS sandbox credentials (memory only, never persisted)."""

    region: str = "us-east-1"
    access_key_id: str = ""
    secret_access_key: str = ""


class RunRequest(BaseModel):
    data_source: Literal["fixture", "aws"] = "fixture"
    window_days: Literal[1, 7, 15, 30] = 30
    aws: Optional[AwsSessionOverride] = None


class RunReport(BaseModel):
    run_id: str
    status: RunStatus
    data_source: str = "fixture"
    window_days: int = 30
    min_required_days: int = 27
    snapshot_date: str
    currency: str
    total_30d_cost: float
    expected_30d_cost: float
    reconciliation_variance_pct: float
    reconciled_within_tolerance: bool
    unmatched_resources: list[str] = Field(default_factory=list)
    total_projected_monthly_savings: float = 0.0
    total_realized_monthly_savings: float = 0.0
    executive_summary: str = ""
    billing_records_sample: list[dict[str, Any]] = Field(default_factory=list)
    inventory_snapshot: list[dict[str, Any]] = Field(default_factory=list)
    utilization_summary: list[dict[str, Any]] = Field(default_factory=list)
    proposed_action: Optional[dict[str, Any]] = None
    findings: list[NormalizedFinding] = Field(default_factory=list)
    verification_result: Optional[dict[str, Any]] = None
    metrics: list[ToolMetric] = Field(default_factory=list)
    model_used: str = "deterministic-fallback"
    created_at_utc: str
    updated_at_utc: str
