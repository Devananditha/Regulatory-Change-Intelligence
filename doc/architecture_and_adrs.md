# 01 — System Architecture, Trust Boundaries, and ADRs

## 1. High-Level Reference Architecture
RegDiff-MCP separates untrusted PDF ingestion, deterministic structural diffing, stateful LangGraph orchestration, and physically isolated read/write MCP servers:

```text
[Client / Compliance Officer]
        |
        v
[LAYER 1: FastAPI Gateway + RBAC + HMAC Token Signer]
        |
        v
[LAYER 2: Deterministic Clause-Tree Parser & Diff Engine (Zero LLM)]
        | (Substantive Clause Deltas Only; ~85% Boilerplate Stripped)
        v
[LAYER 3: LangGraph StateGraph + AsyncPostgresSaver]
  ImpactRouter -> ControlMapper -> RedlineDrafter -> AdversarialCritic
                       ^                                     |
                       +--- (Loopback if FAIL, K <= 3) ------+
                                                             | (PASS / ESCALATE)
                                                             v
                                                  [HITL Gate: interrupt()]
                                                             | (Command(resume) + HMAC Token)
                                                             v
                                                  [GovernanceExecutor]
        |                                                    |
        v (Diagnostic Nodes Only)                            v (Post-HITL Only)
[TRUST BOUNDARY A: mcp-compliance-ro]          [TRUST BOUNDARY B: mcp-governance-rw]
 - search_internal_controls (Hybrid RAG)        - open_redline_pr (Token + Nonce)
 - query_rule_configs (RO Postgres)             - create_compliance_ticket
 - get_entity_profile (RO Postgres)             - append_audit_entry (SHA-256 Chain)
 - verify_numeric_deltas (Python Decimal)
```

## 2. Threat Model & Defense-in-Depth
| Threat Vector | Concrete Scenario | Enforced Control |
|---|---|---|
| **Indirect Prompt Injection** | External PDF footnote tells agent to disable KYC or auto-approve. | Diagnostic nodes have zero write tools; `mcp-governance-rw` requires FastAPI-minted HMAC token. |
| **Citation Hallucination** | LLM invents `SOP-PAY-099` or misquotes clause text. | Deterministic verbatim span check against `evidence_registry`. |
| **Approval Token Replay** | Captured HMAC token reused for another PR. | 300 s TTL + `proof_hash` binding + PostgreSQL `used_token_nonces` table. |
| **SQL Injection via MCP** | Malicious string passed to `query_rule_configs`. | Parameterized `psycopg` queries + `regdiff_ro` SELECT-only role. |
| **Worker Crash Mid-HITL** | FastAPI container killed while proposals await review. | `AsyncPostgresSaver` restores exact checkpoint on restart. |

## 3. Architecture Decision Records (ADRs)
- **ADR-01 (Deterministic Pre-Diff):** Parse Old/New PDFs into hierarchical clause ASTs in pure Python to strip ~85% unchanged boilerplate before spending LLM tokens.
- **ADR-02 (Strict Read/Write MCP Split):** Run two physically separate official Python MCP SDK servers (`mcp-compliance-ro` vs. `mcp-governance-rw`) with separate DB credentials.
- **ADR-03 (Cyclic LangGraph Orchestration):** Use Router + Specialist + Adversarial Critic with conditional loopback capped at `K <= 3`.
- **ADR-04 (Hybrid RAG + Reranking):** Combine BM25 + Qdrant dense search via Reciprocal Rank Fusion (RRF), then rerank top-20 with `BAAI/bge-reranker-base` to return top-5 passages.
- **ADR-05 (Two-Pass Adversarial Critic):** Run deterministic span/math checks first, followed by an adversarial LLM pass hunting for missed exemptions/carve-outs.
- **ADR-06 (Durable PostgreSQL HITL):** Use `AsyncPostgresSaver` + native `interrupt()` so reviews survive container restarts.
- **ADR-07 (HMAC-SHA256 Approval Tokens):** Mint short-lived (300 s), payload-bound, single-use tokens only upon authenticated officer approval.
- **ADR-08 (Hash-Chained Audit Ledger):** Chain every governance event with SHA-256 in PostgreSQL and expose `GET /api/v1/audit/verify`.