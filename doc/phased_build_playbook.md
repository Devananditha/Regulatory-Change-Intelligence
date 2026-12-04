# 09 — Six-Phase Build Playbook and 3-Minute Interview Demo Protocol

## 1. Phased Build Instructions & Exit Gates

### Phase 1: Infrastructure & Deterministic Clause Diff
1. Stand up `docker-compose.yml` with PostgreSQL 16 (running `sql/01_policy_rules.sql` and `sql/02_audit_and_hitl.sql`) and Qdrant.
2. Implement `src/regdiff/parser/clause_parser.py` and `diff_engine.py`.
3. **Exit Gate:** Strips $\ge 80\%$ unchanged boilerplate on a 60-page sample PDF; `pytest tests/test_clause_diff.py` 100% green.

### Phase 2: Read-Only MCP Server & Hybrid RAG
1. Implement `src/regdiff/rag/hybrid_retriever.py` (BM25 + Qdrant + RRF + `BAAI/bge-reranker-base`) and seed 12 synthetic SOPs.
2. Implement `src/regdiff/mcp_servers/numeric_verifier.py` and `compliance_ro.py`.
3. **Exit Gate:** `pytest tests/test_numeric_verifier.py` passes 20+ cases; `regdiff_ro` rejects SQL writes.

### Phase 3: LangGraph Core & Adversarial Critic
1. Implement `state.py`, `router.py`, `mapper.py`, `drafter.py`, `critic.py`, and `graph.py`.
2. **Exit Gate:** `pytest tests/test_critic_loop.py` proves fabricated citations are rejected and exemption traps trigger a single loopback.

### Phase 4: Durable HITL & Write-Gated MCP
1. Wire `AsyncPostgresSaver` and `interrupt()` inside `executor.py`.
2. Implement `token_signer.py` and `mcp_servers/governance_rw.py` (with nonce table + SHA-256 audit chain).
3. **Exit Gate:** `pytest tests/test_hitl_crash_recovery.py` and `test_mcp_isolation.py` pass, including `docker kill api` resume test.

### Phase 5: FastAPI Gateway, RBAC & Audit Verification
1. Implement `schemas.py`, `auth.py`, `routes_assessments.py`, `routes_hitl.py`, and `routes_audit.py`.
2. **Exit Gate:** `pytest tests/test_audit_hash_chain.py` detects 1-byte tamper; all API contract tests green.

### Phase 6: 25-Scenario Replay Evaluation Harness
1. Implement `eval/corpus_seeder.py`, `eval/replay_runner.py`, and `eval/stats_gates.py`.
2. Run ablation (Single-Pass Vector RAG vs. Full RegDiff-MCP) with `temperature = 0.0` and save scorecard to README.
3. **Exit Gate:** All promotion gates in `configs/eval_gates.yaml` evaluated and logged honestly.

## 2. Three-Minute Live Technical Interview Demo Protocol
1. **0:00–0:45 (Pre-Diff & Prompt-Injection Immunity):** Upload an amended 60-page circular with a `T+2 -> T+1` edit and a malicious footnote injection. Show boilerplate stripping and zero write tools on diagnostic agents.
2. **0:45–1:30 (Adversarial Critic Loopback):** Show the Critic rejecting a draft that missed `Clause 11.4`, looping back to `get_entity_profile`, and downgrading the item to `EXEMPT_VERIFIED`.
3. **1:30–2:15 (Crash-Safe HITL Resume):** Pause at `interrupt()`, run `docker kill api && docker start api`, approve via FastAPI, and show the HMAC-signed token resuming cleanly to open the redline PR.
4. **2:15–3:00 (Audit Integrity & Scorecard):** Call `GET /api/v1/audit/verify` and walk through the 25-scenario replay benchmark scorecard.