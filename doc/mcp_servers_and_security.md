# 04 — Isolated MCP Servers and Cryptographic Write Governance

## 1. Two-Server Architecture (Official Python MCP SDK)
Build two independent FastMCP servers using `from mcp.server.fastmcp import FastMCP`:

### Server A: `src/regdiff/mcp_servers/compliance_ro.py` (`mcp-compliance-ro`)
Bound exclusively to diagnostic LangGraph nodes. Connects to PostgreSQL using `regdiff_ro` (SELECT-only).
- **`search_internal_controls(query: str, domain: str, top_k: int = 5) -> list[dict]`**
  - Executes Hybrid RAG (BM25 + Qdrant + RRF + `bge-reranker-base`).
  - Returns `evidence_id`, `sop_id`, `section_id`, `verbatim_text`, `rerank_score`.
- **`query_rule_configs(domain: str, rule_keys: list[str] | None = None) -> list[dict]`**
  - Parameterized SQL query against `compliance_app.policy_rules`.
- **`get_entity_profile(entity_id: str = "default_fintech") -> dict`**
  - Fetches `regulator_tier`, `annual_tpv_inr_cr`, and `active_products` for exemption evaluation.
- **`verify_numeric_deltas(reg_old: str, reg_new: str, internal_val: str, operator: str) -> dict`**
  - Calls `numeric_verifier.py` using Python `Decimal`.
  - Normalizes `T+N`, `days`, `business_days`, `hours`, `h` into canonical hours; `%` into ratios.
  - Returns `breach_direction` (`TIGHTENED | RELAXED | UNCHANGED`) and `is_breach: bool`.

### Server B: `src/regdiff/mcp_servers/governance_rw.py` (`mcp-governance-rw`)
Bound exclusively to the post-HITL `GovernanceExecutor` node. Connects using `regdiff_rw`.
- **`open_redline_pr(approval_token: str, proposal_id: str, proof_hash: str, sop_path: str, old_text: str, new_text: str) -> dict`**
- **`create_compliance_ticket(approval_token: str, proposal_id: str, proof_hash: str, owner_team: str, summary: str) -> dict`**
- **`append_audit_entry(approval_token: str, actor_id: str, action_type: str, proposal_id: str, proof_hash: str, payload: dict) -> dict`**

## 2. HMAC-SHA256 Approval Token Protocol (`src/regdiff/security/token_signer.py`)
1. When an authenticated `COMPLIANCE_OFFICER` approves a proposal via FastAPI, `mint_approval_token` creates a JSON payload:
   `{"thread_id", "proposal_id", "proof_hash", "nonce": secrets.token_hex(16), "exp": now + 300}`
2. Encodes payload as URL-safe Base64 and signs with `HMAC-SHA256(REGDIFF_HMAC_SECRET, raw_bytes)`.
3. Every tool in `mcp-governance-rw` MUST:
   - Verify HMAC signature using `hmac.compare_digest`.
   - Verify `now <= exp` and `payload["proof_hash"] == expected_proof_hash`.
   - Insert `nonce` into `governance_audit.used_token_nonces` inside a DB transaction (failing closed on duplicate nonce).

## 3. Hash-Chained Audit Ledger
Inside `append_audit_entry`:
- Acquire `LOCK TABLE governance_audit.audit_ledger IN EXCLUSIVE MODE`.
- Read latest `entry_hash` (or `"0" * 64` for genesis row).
- Compute `entry_hash = sha256(f"{prev_hash}|{canonical_json}")`.
- Insert row and commit.