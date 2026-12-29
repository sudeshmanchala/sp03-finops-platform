# SP-03: Multi-Agent Cloud Cost Optimization Platform (AWS Edition)

A safe, auditable FinOps automation workflow built with **FastAPI**, **LangGraph**, **LangChain (`langchain-google-genai`)**, **MCP**, **Boto3**, and **PostgreSQL + pgvector**.

## Architecture & Trust Boundaries

```text
[Manager / Approver] --(X-API-Key RBAC)--> [FastAPI API]
                                                │
                                                ▼
                                     [LangGraph 6-Node Workflow]
                                                │
        ┌───────────────────────────────────────┴───────────────────────────────────────┐
        ▼ (Untrusted Telemetry / Read-Only Role)                                        ▼ (Trusted Deterministic Core)
[MCP Read-Only Server]                                                          [Deterministic Savings & Policy Gate]
 - AWS Cost Explorer / billing.json                                              - Cost reconciliation (<1%)
 - AWS EC2 Describe / inventory.json                                             - RAG Policy Citations (POL-TAG/RET/CHG)
 - AWS CloudWatch / utilization.json                                             - Hard deny on prod / unowned / disks
                                                                                 - Abstain on missing memory metrics
                                                                                        │
                                                                                        ▼ (Approval + Idempotency Revalidated)
                                                                                [MCP Scoped Mutation Tool]
                                                                                 - env=lab ONLY (stop_sandbox_instance)
                                                                                 - Post-action verification + UTC audit
```

## Quick Start (Clean Checkout)

1. **Create & activate virtual environment, install pinned dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
2. **Configure environment:**
   ```powershell
   copy .env.example .env
   ```
   - Set `GEMINI_API_KEY` if you want live Gemini summaries (falls back to deterministic summaries if unset).
   - Keep `DATA_SOURCE=fixture` for reproducible local/CI runs, or set `DATA_SOURCE=aws` with read-only + scoped lab mutation IAM credentials.
3. **(Optional) Start PostgreSQL + pgvector via Docker:**
   ```powershell
   docker compose up -d
   ```
4. **Run automated tests (AC-01 to AC-04, idempotency, RBAC, prompt injection):**
   ```powershell
   pytest -v
   ```
5. **Run the API server:**
   ```powershell
   uvicorn app.main:app --reload
   ```

## API Contract
- `GET /health` — Health & active data source.
- `POST /runs` (`X-API-Key: dev-manager-key`) — Runs Billing, Inventory, Utilization, Optimization, and Policy nodes; returns `run_id` and ranked findings.
- `GET /runs/{run_id}` (`X-API-Key: dev-manager-key`) — Retrieves run report, citations, and metrics.
- `POST /runs/{run_id}/approve` (`X-API-Key: dev-approver-key`) — Approves stopping the eligible `lab` EC2 instance, executes, and verifies post-action state.
- `GET /runs/{run_id}/audit` (`X-API-Key: dev-manager-key`) — Returns immutable UTC audit trail.

## Model & Fixture Provenance
- **LLM:** `gemini-3.8-flash` via `langchain-google-genai` (with deterministic fallback when offline/no key).
- **Fixtures:** Generated deterministically by `fixtures/generate_fixtures.py` (`synthetic-fixture-v1`, 30-day window ending `2026-12-24`, USD, expected total `$316.00`).

## Known Limitations
1. Single-provider scope (AWS EC2 + EBS only; multi-provider and Azure not implemented in this sprint).
2. Live AWS Cost Explorer data lags 24–48 hours and requires Cost Explorer enabled; CloudWatch Memory requires the CloudWatch Agent (`CWAgent`) on target instances.
3. Local development defaults to SQLite state persistence (`STORAGE_BACKEND=sqlite`) when Docker/Postgres is not running; `docker-compose.yml` provides `pgvector/pgvector:pg16` for full Postgres deployment.
4. No automatic storage deletion or Reserved Instance / Savings Plan purchasing.
