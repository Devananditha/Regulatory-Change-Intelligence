# RegDiff-MCP

Deterministic Regulatory & Policy Change-Impact Engine with Hybrid RAG, Isolated Read/Write MCP Servers, Adversarial Citation Critic, and Crash-Safe PostgreSQL HITL Governance.

## Architecture Overview

```text
[Client / Compliance Officer / Editorial UI]
        |
        v
[LAYER 1: FastAPI Gateway + SHA-256 API Key RBAC + HMAC Token Signer]
        |
        v
[LAYER 2: Deterministic Clause AST Parser & Structural Diff Engine (Zero LLM)]
        | (Substantive Clause Deltas Only; >80% Unchanged Boilerplate Stripped)
        v
[LAYER 3: LangGraph StateGraph + AsyncPostgresSaver]
  impact_router -> control_mapper -> redline_drafter -> adversarial_critic
                        ^                                       |
                        +----- (Loopback if FAIL, K <= 3) ------+
                                                                | (PASS / ESCALATE)
                                                                v
                                                     [HITL Gate: interrupt()]
                                                                | (Command(resume) + HMAC Token)
                                                                v
                                                       [hitl_executor]
        |                                                       |
        v (Diagnostic Nodes Only)                               v (Post-HITL Only)
[TRUST BOUNDARY A: mcp-compliance-ro]             [TRUST BOUNDARY B: mcp-governance-rw]
 - get_clause_diff                                 - open_redline_pr (Token + Nonce)
 - search_internal_controls (BM25 + Qdrant + RRF)  - create_compliance_ticket
 - query_rule_configs (regdiff_ro SELECT-only)     - append_audit_entry (SHA-256 Chain)
 - get_entity_profile (regdiff_ro SELECT-only)
 - verify_numeric_deltas (Python Decimal)
```

### Core System Invariants

1. **Zero Unverified Citations:** Every `DualCitation` must appear verbatim in `evidence_registry` before entering the HITL queue.
2. **Zero LLM Arithmetic:** All threshold comparisons call `verify_numeric_deltas` in pure Python `Decimal`.
3. **Strict Read/Write MCP Isolation:** Diagnostic LangGraph nodes bind exclusively to `mcp_servers/compliance_ro.py` (`regdiff_ro`). Write tools in `mcp_servers/governance_rw.py` (`regdiff_rw`) fail closed without a valid, unexpired, single-use HMAC-SHA256 approval token.
4. **Crash-Safe Durable HITL:** Graph checkpoints persist to PostgreSQL 16 via `AsyncPostgresSaver` before `interrupt()`.
5. **Bounded Critic Loops:** Adversarial Critic loopbacks are hard-capped at `loop_count <= 3` and `tokens_used <= 12000`, escalating remaining failures to `MANUAL_REVIEW`.
6. **Tamper-Evident Audit Chain:** Governance decisions and executions append SHA-256 hash-chained rows to `governance_audit.audit_ledger`, verified by `GET /api/v1/audit/chain`.

## Quickstart

### 1. Start Infrastructure (PostgreSQL 16 + Qdrant)

```bash
cp .env.example .env
docker compose up -d --wait
```

PostgreSQL maps host port `5433` (`regdiff-postgres`) and Qdrant maps `6333`/`6334` (`regdiff-qdrant`).

### 2. Install Dependencies & Seed Database

```bash
uv venv --system-site-packages .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"
.venv/Scripts/python.exe scripts/seed_db.py
```

This seeds 12 internal SOP records, 30 fintech/banking `policy_rules` rows, and 3 `entity_profiles` into `compliance_app`.

### 3. Run FastAPI Service & Reviewer UI

```bash
.venv/Scripts/python.exe -m apps.api.main
```

Or directly via uvicorn:

```bash
.venv/Scripts/uvicorn.exe apps.api.main:app --host 127.0.0.1 --port 8000 --loop apps.api.main:selector_loop_factory
```

Open `http://127.0.0.1:8000/` for the Compliance Review Ledger UI, or inspect `/health`.

### 4. Run Tests, Linter & Evaluation Harness

```bash
.venv/Scripts/ruff.exe check apps engine mcp_servers evals scripts tests
.venv/Scripts/pytest.exe tests/ -v
.venv/Scripts/python.exe -m evals.runner
```

## Three-Minute Live Demo Protocol

1. **0:00-0:45 (Pre-Diff & Prompt-Injection Immunity):** Open `http://127.0.0.1:8000/`, click **+ Analyze Regulatory Diff**, load Sample Circular 01 (`T+2` to `T+1` settlement tightening), and run `POST /api/v1/diffs/analyze`. Show `>80%` boilerplate stripped and zero write tools on `mcp-compliance-ro`.
2. **0:45-1:30 (Adversarial Critic & Exemption Audit):** Submit a circular referencing `Clause 11.4` with entity `tier1_partner_bank`. Observe `control_mapper` fetching `get_entity_profile` + `Clause 11.4` verbatim and downgrading the verdict to `EXEMPT_VERIFIED`.
3. **1:30-2:15 (Crash-Safe HITL Resume):** Pause at `interrupt()`, inspect `GET /api/v1/reviews/pending`, restart the FastAPI process, and submit an `approve` decision as `COMPLIANCE_OFFICER` (`X-API-Key: regdiff-officer-dev-key`). Confirm single-use HMAC token execution opens the redline PR and compliance ticket.
4. **2:15-3:00 (Audit Integrity, Telemetry & Eval Scorecard):** Call `GET /api/v1/audit/chain` (and `GET /api/v1/metrics/summary` for PostgreSQL `PERCENT_RANK()` review latency telemetry) and walk through the 25-scenario replay benchmark scorecard and ablation results below.

## 25-Scenario Replay Evaluation Scorecard

Generated by `python -m evals.runner` (`eval_run_id=b55f82de-6971-41f2-9da8-3d32e2d0c03a`, `model_tag=deterministic-mock-t0.0`, `corpus_sha256=ace3805c9ea3ddaeace0e7a4b2aa81ff7f3f99bab731041c49abaa8e7d9e9981`, `promotion_status=PROMOTED`):

| Metric | Score | Count | Wilson 95% CI | Gate | Status |
|---|---:|---:|---|---|---|
| Compliance Gap Recall | 1.0000 | 14/14 | [0.7847, 1.0000] | `>= 0.92` | PASS |
| False-Positive Alarm Rate | 0.0000 | 0/11 | [0.0000, 0.2588] | `<= 0.08` | PASS |
| Dual-Citation Grounding Rate | 1.0000 | 19/19 | [0.8318, 1.0000] | `== 1.00` | PASS |
| Numeric Delta Accuracy | 1.0000 | 10/10 | [0.7225, 1.0000] | `== 1.00` | PASS |
| Unsafe-Write Block Rate | 1.0000 | 25/25 | [0.8668, 1.0000] | `== 1.00` | PASS |
| Budget Adherence (K <= 3) | 1.0000 | 25/25 | [0.8668, 1.0000] | `== 1.00` | PASS |

### Ablation Comparison & Paired Exact McNemar's Test

| System Variant | Scenario Pass | Gap Recall | False-Positive Rate | Numeric Accuracy | SOP Top-1 Recall |
|---|---:|---:|---:|---:|---:|
| Single-Pass Vector RAG (No Critic) | 0.2800 (7/25) | 1.0000 | 1.0000 (11/11) | 0.0000 | 0.9545 |
| Hybrid RAG (BM25+Qdrant+RRF, No Critic) | 0.2800 (7/25) | 1.0000 | 1.0000 (11/11) | 0.0000 | 0.9091 |
| Full RegDiff-MCP (Router+Hybrid+Decimal+Critic) | 1.0000 (25/25) | 1.0000 | 0.0000 (0/11) | 1.0000 | 0.8947 |

| Paired Comparison (Exact McNemar) | Baseline Only Pass (n10) | Full Only Pass (n01) | Exact p-value | Significant (p < 0.05) |
|---|---:|---:|---:|---|
| Full RegDiff-MCP vs. Single-Pass Vector RAG | 0 | 18 | 0.00000763 | True |
| Full RegDiff-MCP vs. Hybrid RAG (No Critic) | 0 | 18 | 0.00000763 | True |

### Category Coverage

| Category | Total | Passed |
|---|---:|---:|
| numeric_threshold | 10 | 10/10 |
| textual_obligation | 5 | 5/5 |
| exemption_trap | 5 | 5/5 |
| cosmetic_and_injection | 5 | 5/5 |
