# POL-CHG-01: FinOps Change Window & Approval Policy
- **Document ID:** POL-CHG-01
- **Version:** 1.1
- **Effective Date:** 2026-01-01

## Rules
1. Only `env=lab` compute instances with a verified `owner` and complete 30-day CPU + Memory telemetry (minimum **27 of 30 days** coverage) are eligible for a reversible stop or resize proposal.
2. Changes may only be executed inside the approved **UTC change window** configured by `CHANGE_WINDOW_START_UTC_HOUR` and `CHANGE_WINDOW_END_UTC_HOUR` (default lab window: `00:00–24:00 UTC`). Outside the window, findings are downgraded to `advisory_only`.
3. At most **one reversible sandbox action** may be executed per optimization run, and only after explicit authenticated human approval.
4. Proposal expiry (`expires_at_utc`) is assigned by the **server** when the proposal is created (default `+30 minutes`). Caller-supplied TTLs are rejected/ignored.
5. Every approval binds `run_id`, `action`, `target_resource`, `scope_diff`, `expires_at_utc`, authenticated `approver`, and `idempotency_key`. Replayed keys on the same run are no-ops; reusing a key on a different run/target is denied.
6. Authoritative tags and instance state are re-read immediately prior to execution via the separate mutation MCP server.
7. Projected savings are forecasts based on unit rates and hours. **Stopping an instance does not automatically confirm billed realized savings** (attached EBS disks continue incurring cost until billing confirms).
