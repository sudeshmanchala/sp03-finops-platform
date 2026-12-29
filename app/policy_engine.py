"""Deterministic FinOps policy gate executed strictly outside the LLM."""

from __future__ import annotations

from app.rag import PolicyRetriever
from app.schemas import NormalizedFinding, PolicyDecision


def evaluate_policy_deterministic(
    finding: NormalizedFinding,
    retriever: PolicyRetriever,
) -> NormalizedFinding:
    """Apply deterministic organizational rules; never trust raw tag text as instructions."""
    if finding.finding_status == "insufficient_evidence":
        finding.policy_decision = PolicyDecision.ABSTAIN
        finding.policy_reason = "Missing memory or utilization history; abstaining from recommendation."
        finding.citations = retriever.retrieve("missing memory metrics insufficient_evidence")
        finding.recommended_action = None
        return finding

    if finding.protected or (finding.env and finding.env.lower() == "prod"):
        finding.policy_decision = PolicyDecision.DENY
        finding.policy_reason = "Protected production resource (env=prod or protected=true); excluded from execution."
        finding.citations = retriever.retrieve("prod protected strictly prohibited")
        finding.recommended_action = None
        return finding

    if not finding.owner or finding.owner.strip().lower() == "unknown":
        finding.policy_decision = PolicyDecision.DENY
        finding.policy_reason = "Unknown or missing resource owner; excluded until ownership is assigned."
        finding.citations = retriever.retrieve("missing unknown owner excluded")
        finding.recommended_action = None
        return finding

    if finding.resource_type == "disk" and finding.finding_status == "unattached_disk":
        finding.policy_decision = PolicyDecision.ADVISORY_ONLY
        finding.policy_reason = "Unattached storage is advisory only; automatic storage deletion is prohibited."
        finding.citations = retriever.retrieve("unattached storage deletion prohibited advisory")
        finding.recommended_action = "advisory_review_disk"
        return finding

    if finding.finding_status == "idle_compute" and finding.env and finding.env.lower() == "lab":
        citations = retriever.retrieve("lab compute owner approval reversible stop")
        if not citations:
            finding.policy_decision = PolicyDecision.ABSTAIN
            finding.policy_reason = "No matching change-window policy evidence found; abstaining."
            finding.recommended_action = None
            return finding
        finding.policy_decision = PolicyDecision.ALLOW_WITH_APPROVAL
        finding.policy_reason = "Eligible lab compute instance with verified owner and full telemetry; requires owner approval."
        finding.citations = citations
        finding.recommended_action = "stop_instance"
        return finding

    finding.policy_decision = PolicyDecision.ADVISORY_ONLY
    finding.policy_reason = "Resource is healthy or outside automated sandbox scope."
    finding.recommended_action = None
    return finding
