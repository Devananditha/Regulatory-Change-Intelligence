# 00 — Project Rules, Scope Boundaries, and Non-Negotiable Invariants

## 1. Project Identity
- **Codename:** `RegDiff-MCP` (Regulatory & Policy Change-Impact Engine)
- **Purpose:** Deterministically diff Old vs. New regulatory PDFs, map substantive clause changes to internal SOPs (Hybrid RAG) and live PostgreSQL rule configs via read-only MCP tools, verify every claim through an Adversarial Critic, and pause at a crash-safe PostgreSQL HITL checkpoint before executing write-gated MCP remediation actions.
- **Core Stack:** Python 3.11+, FastAPI, LangGraph (`AsyncPostgresSaver`), Official Python MCP SDK (`mcp`), PostgreSQL 16, Qdrant, PyMuPDF/Docling, `BAAI/bge-reranker-base`, Pydantic v2, Docker, PyTest.

## 2. Six Non-Negotiable System Invariants
Every PR, module, and agent prompt MUST preserve these invariants:

1. **Invariant I-1 (Zero Unverified Citations):** No compliance gap proposal may enter the HITL queue unless both the regulatory clause ID and the internal SOP section ID are deterministically verified as verbatim substrings present in `evidence_registry`.
2. **Invariant I-2 (Zero LLM Arithmetic):** Language models are strictly forbidden from performing numeric, percentage, currency, or temporal threshold math. All threshold comparisons MUST call the deterministic Python `verify_numeric_deltas` MCP tool using `Decimal`.
3. **Invariant I-3 (Strict Read/Write MCP Isolation):** Diagnostic LangGraph nodes (`ControlMapper`, `RedlineDrafter`, `AdversarialCritic`) bind exclusively to `mcp-compliance-ro`. Write tools in `mcp-governance-rw` are physically isolated and reject any call lacking a valid, unexpired, single-use HMAC-SHA256 approval token.
4. **Invariant I-4 (Crash-Safe Durable HITL):** Graph state MUST be persisted in PostgreSQL via `AsyncPostgresSaver` before every `interrupt()`. Killing and restarting the FastAPI worker container MUST NOT lose pending approvals or re-run diagnostic LLM calls.
5. **Invariant I-5 (Bounded Loops & Token Ceilings):** The Adversarial Critic loopback is hard-capped at `loop_count <= 3` and `tokens_used <= 12000` per clause delta. Exceeding either cap routes the item to `MANUAL_REVIEW`.
6. **Invariant I-6 (Tamper-Evident Audit Chain):** Every HITL decision and executed MCP write action MUST be appended to `governance_audit.audit_ledger` using a SHA-256 hash chain (`entry_hash = SHA256(prev_hash | canonical_payload_json)`).

## 3. Coding & Engineering Standards
- **Packaging:** Use standard `src/regdiff/` layout managed via `pyproject.toml`.
- **Typing & Validation:** All API and internal agent contracts MUST use Pydantic v2 with `ConfigDict(extra="forbid")`.
- **SQL Safety:** Never interpolate variables into SQL strings. Use parameterized `psycopg` queries exclusively.
- **Determinism:** Lock `temperature = 0.0` during all offline replay evaluations.
- **Empirical Integrity:** Never fabricate benchmark scores. Unexecuted metric cells MUST read `[Pending Run]`.

## 4. Explicit Non-Goals
- No autonomous production writes without human approval.
- No OCR of handwritten legal scans.
- No live web scraping of external government portals.
- No multi-region Kubernetes federation.