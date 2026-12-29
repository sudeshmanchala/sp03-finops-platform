# SP-03: Multi-Agent Cloud Cost Optimization Platform (AWS Edition)

A safe, auditable FinOps automation platform built with **FastAPI**, **LangGraph**, **LangChain (`langchain-google-genai`)**, **split read/write MCP servers**, **Boto3**, and **PostgreSQL + pgvector**.

## Architecture & Threat Boundaries

```mermaid
flowchart LR
    U[Manager / Approver] -->|X-API-Key RBAC| API[FastAPI Server]
    API --> LG["LangGraph Investigation Graph<br/>(5 nodes: Billing → Inventory →<br/>Utilization → Optimization → Policy)"]
    LG -->|Read-Only Tools| RMCP[mcp_servers/readonly_mcp.py<br/>AWS_READONLY_* / Fixtures]
    LG --> PG[(PostgreSQL + pgvector<br/>State, Approvals, Audit, Policy Embeddings)]
    API -->|Awaiting Approval<br/>Server-Side Expiry + Atomic Claim| VER["Verification Executor<br/>(Post-Approval Gate)"]
    VER -->|Separate Lab-Only Tool<br/>Re-reads Tags & State| MMCP[mcp_servers/mutation_mcp.py<br/>AWS_MUTATION_* / env=lab only]
```

**Trust boundaries:**
- **Untrusted data:** Resource tags, billing records, logs, and utilization feeds are never trusted as instructions; the dashboard escapes all untrusted values with `escapeHtml()`.
- **Deterministic core:** Cost reconciliation, savings formulas, metric coverage (`>= 27/30` days), change-window checks, and policy enforcement (`prod`, unowned, unattached disk exclusions) run in Python outside the LLM.
- **Least privilege:** Read-only telemetry (`readonly_mcp.py`) and lab-only mutation (`mutation_mcp.py`) live in **separate MCP servers** with separate credentials.

## Quick Start (Clean Checkout)

1. **Create virtual environment & install pinned dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
2. **Configure environment:**
   ```powershell
   copy .env.example .env
   ```
   - Set `GEMINI_API_KEY` for live `gemini-3.8-flash` executive summaries (strict non-blocking 10s timeout falls back cleanly to a deterministic summary).
   - Keep `DATA_SOURCE=fixture` for reproducible tests/demos, or use `DATA_SOURCE=aws` with read-only sandbox credentials.
3. **Start PostgreSQL + `pgvector` via Docker:**
   ```powershell
   docker compose up -d
   ```
   Set `STORAGE_BACKEND=postgres` in `.env` (or `sqlite` for local fallback without Docker).
4. **Run automated tests (14 tests covering AC-01–AC-04, security regressions, MCP protocol, RAG):**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest -v
   ```
5. **Run the web console:**
   ```powershell
   .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8080
   ```
   Open **`http://127.0.0.1:8080/`** (`dev-manager-key` = Manager, `dev-approver-key` = Approver).

## Evidence Package
- Test results: `evidence/pytest_results.txt`
- Observability & audit export: `evidence/sample_run_evidence.json`

## Model & Fixture Provenance
- **LLM:** `gemini-3.8-flash` via `langchain-google-genai` (non-blocking 10s wall-clock timeout, deterministic fallback).
- **RAG embeddings:** Local deterministic 64-dim L2-normalized hashed token embedding (`SHA-256`) stored in `pgvector` (`vector(64)`, cosine distance `<=>`).
- **Fixtures:** `fixtures/generate_fixtures.py` (`synthetic-fixture-v1`, 30-day window ending `2026-12-24`, USD, expected total `$316.00`).

## Known Limitations
1. **Single-provider scope:** AWS EC2 + EBS only; multi-provider (Azure/GCP) and services like EKS/RDS/S3/NAT are future roadmap items.
2. **Cost Explorer granularity:** In live `aws` mode, Cost Explorer `GroupBy=SERVICE` returns service-level costs (e.g., `Amazon RDS`), not instance-level costs, so billing items may appear unmatched unless resource-level CUR/Cost Allocation Tags are enabled.
3. **RAG embedding quality:** Uses local hashed token vectors for speed and zero external dependency; swap `embed_text()` for neural embeddings (`GoogleGenerativeAIEmbeddings` / `all-MiniLM-L6-v2`) for larger policy libraries with deep synonym matching.
4. **Savings confirmation:** Stopping an instance stops compute billing, but **savings remain projected (`billing_confirmed: false`, `realized_monthly_savings: 0.0`)** until confirmed by subsequent billing invoices (attached EBS volumes keep incurring cost).
5. **Graph orchestration split:** The LangGraph state graph currently executes the 5 investigation nodes (`billing → inventory → utilization → optimization → policy`) and pauses via persisted run status (`awaiting_approval`); node 6 (atomic verification & execution) runs via the `/runs/{run_id}/approve` endpoint rather than a LangGraph `interrupt()` checkpointer.
6. **Workflow MCP transport:** For unit-test speed, `workflow.py` imports the split MCP tool modules directly while `mcp_servers/client.py` provides and verifies real MCP stdio transport against both `readonly_mcp.py` and `mutation_mcp.py`.

## EC2 Rightsizing Advisor (`GET /rightsizing`)
An isolated, **advice-only** module opened from the left **`Rightsizing`** toggle in the dashboard (never stops or resizes anything, and makes no LLM calls).
- **Files:** `app/rightsizing/engine.py`, `app/rightsizing/router.py`, `app/rightsizing/panel.js`, `fixtures/rightsizing/catalog.json`, `fixtures/rightsizing/instances.json`, `tests/test_rightsizing.py`.
- **Rules (applied in order, stopping at first match):** (1) stopped/Spot → `not_possible`, (2) prod/protected/no owner → `not_possible`, (3) accelerated/storage-optimized/HPC or unknown type → `manual_review`, (4) `< 27` unique dates with both CPU and memory → `insufficient_data`, (5) idle (`avg CPU < 10%` and `avg mem < 20%`) → `not_possible` (use stop flow), (6) no cheaper compatible same-family size → `not_possible`, (7) fit test fails (`p95 CPU/mem <= 70%`, T-family `avg CPU <= baseline`) → `not_possible`, (8) otherwise → `possible`.
- **Limits:** Uses synthetic unit prices (`synthetic-rightsizing-catalog-v1`), does not check network/disk throughput limits or newer families/Arm, and does not apply resizes.
