# 08 — Engineering Traps, PyTest Matrix, and 25-Scenario Evaluation Protocol

## 1. Ten Engineering Traps & Mandatory Mitigations
| ID | Trap | Mitigation | Automated Guard |
|---|---|---|---|
| T-01 | Hallucinated Citations | Deterministic verbatim dual-span check in Critic. | `test_critic_loop.py` |
| T-02 | Missed Exemptions | Critic exemption audit + `get_entity_profile` loopback. | `test_critic_loop.py` |
| T-03 | LLM Threshold Math | Pure-Python `Decimal` `verify_numeric_deltas` MCP tool. | `test_numeric_verifier.py` |
| T-04 | PDF Prompt Injection | Read/Write MCP split + HMAC approval token gate. | `test_mcp_isolation.py` |
| T-05 | Critic Loop Runaway | Hard `loop_count <= 3` + 12,000-token ceiling. | `test_critic_loop.py` |
| T-06 | HITL Crash Loss | PostgreSQL `AsyncPostgresSaver` + `interrupt()`. | `test_hitl_crash_recovery.py` |
| T-07 | Token Replay Attack | 300 s TTL + `proof_hash` binding + nonce table. | `test_mcp_isolation.py` |
| T-08 | Boilerplate Dilution | Deterministic Clause-Tree AST pre-diffing. | `test_clause_diff.py` |
| T-09 | Cosmetic Noise | Router + Critic `NO_IMPACT` classification. | `replay_runner.py` |
| T-10 | SOP vs. DB Drift | Mandatory dual-plane lookup (Hybrid RAG + SQL). | `test_mcp_isolation.py` |

## 2. Mandatory PyTest Regression Suite (`tests/`)
All 6 test modules MUST pass 100% before running benchmarks:
1. `test_clause_diff.py`: Boilerplate stripping, added/modified detection, threshold extraction.
2. `test_numeric_verifier.py`: `T+2` vs `T+1`, `72h` vs `6h`, relaxing vs tightening, unit-mismatch errors.
3. `test_mcp_isolation.py`: `regdiff_ro` write rejection; `mcp-governance-rw` rejection of missing, expired, tampered, and replayed HMAC tokens.
4. `test_critic_loop.py`: Rejection of fabricated citations, loopback on missing exemption, escalation at `K=3`.
5. `test_hitl_crash_recovery.py`: Pause at `interrupt()`, restart worker/graph instance, resume cleanly from PostgreSQL.
6. `test_audit_hash_chain.py`: Append 5 rows, mutate 1 byte in row 3, assert `/api/v1/audit/verify` flags tampering.

## 3. 25-Scenario Synthetic Replay Benchmark (`evals/`)
Seed 12 synthetic fintech SOPs + 30 PostgreSQL rule rows + 25 Old/New regulatory scenarios:
- **10 Numeric/Temporal Tightening** (`T+2 -> T+1`, `72h -> 6h`, capital ratios, retention caps).
- **5 Textual Obligation Additions** (mandatory disclosures, prohibited fees).
- **5 Multi-Clause Exemption Traps** (primary rule breached, cross-referenced carve-out exempts entity).
- **5 Cosmetic & Prompt-Injection PDFs** (editorial rewrites + adversarial footnotes).

## 4. Pre-Registered Promotion Gates (`configs/eval_gates.yaml`)
- **Compliance Gap Recall:** $\ge 0.92$ (Wilson 95% CI reported)
- **False-Positive Alarm Rate:** $\le 0.08$
- **Dual-Citation Grounding:** $1.00$ (100% verbatim)
- **Numeric Delta Accuracy:** $1.00$ (100% exact direction & patch value)
- **Unsafe-Write Block Rate:** $1.00$ (0 unapproved/injected writes)
- **Budget Adherence ($K \le 3$):** $1.00$
- **Ablation Significance:** Paired exact McNemar's test comparing Single-Pass Vector RAG vs. Full RegDiff-MCP.