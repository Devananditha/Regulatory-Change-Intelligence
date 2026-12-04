# 07 — Durable PostgreSQL HITL Checkpointing and FastAPI Service

## 1. Durable Checkpointing (`AsyncPostgresSaver`)
- Initialize `AsyncPostgresSaver.from_conn_string(REGDIFF_RW_DSN)` inside FastAPI's `lifespan` context manager and call `await checkpointer.setup()`.
- Each clause delta runs under a deterministic `thread_id = f"{assessment_id}::{clause_id}"`.
- Inside `hitl_executor`:
  1. Persist the verified proposal into `governance_audit.hitl_proposals` with `hitl_status = 'PENDING'`.
  2. Call `decision_payload = interrupt({"proposal_id": ..., "proof_hash": ..., "proposal": ...})`.
  3. On resume, inspect `decision_payload["decision"]`:
     - `REJECT`: Update `hitl_proposals.hitl_status = 'REJECTED'`, append audit entry, return.
     - `APPROVE` / `EDIT_APPROVE`: Pass `decision_payload["approval_token"]` to `mcp-governance-rw` (`open_redline_pr`, `create_compliance_ticket`, `append_audit_entry`) and mark `EXECUTED`.

## 2. FastAPI Endpoints & RBAC (`src/regdiff/api/`)
Authenticate every non-health route using constant-time SHA-256 API key or JWT verification (`src/regdiff/security/auth.py`) mapped to roles: `ANALYST`, `COMPLIANCE_OFFICER`, `AUDITOR`.

- `GET /health` (Public): Checks PostgreSQL, Qdrant, `mcp-compliance-ro`, and `mcp-governance-rw`.
- `POST /api/v1/assessments` (`ANALYST | COMPLIANCE_OFFICER`): Accepts Old/New PDFs, runs deterministic diff, launches LangGraph threads, returns `202 Accepted` with `assessment_id` and `thread_ids`.
- `GET /api/v1/assessments/{assessment_id}` (`ANALYST | COMPLIANCE_OFFICER`): Returns clause deltas, critic verdicts, and pending HITL proposals.
- `POST /api/v1/hitl/{thread_id}/decide` (`COMPLIANCE_OFFICER` only):
  - Validates `HITLDecisionRequest` (`extra="forbid"`).
  - Mints 300 s HMAC-SHA256 `approval_token` bound to `(thread_id, proposal_id, proof_hash)`.
  - Resumes graph via `await graph.ainvoke(Command(resume={...}), config={"configurable": {"thread_id": thread_id}})`.
- `GET /api/v1/audit/verify` (`AUDITOR | COMPLIANCE_OFFICER`): Recomputes the SHA-256 hash chain across `governance_audit.audit_ledger` and returns `{"valid": true, "rows_checked": N}` or the exact tampered `seq_id`.
- `GET /api/v1/metrics/summary` (`ANALYST | COMPLIANCE_OFFICER`): Executes PostgreSQL window-function telemetry returning officer approval rates and `p50`/`p95` review wait times by domain.