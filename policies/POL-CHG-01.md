# POL-CHG-01: FinOps Change Window & Approval Policy
- **Document ID:** POL-CHG-01
- **Version:** 1.0
- **Effective Date:** 2026-01-01

## Rules
1. Only `env=lab` compute instances with a verified `owner` and complete 30-day CPU + Memory telemetry are eligible for a reversible stop or resize proposal.
2. At most **one reversible sandbox action** may be executed per optimization run, and only after explicit human owner approval.
3. Every approval must bind `run_id`, `action`, `target_resource`, `scope_diff`, `expiry_utc`, `approver`, and an `idempotency_key`. Replayed approvals must not trigger duplicate execution.
4. Projected savings are forecasts based on unit rates and hours; realized savings may only be claimed after post-action state verification.
