# 06 — LangGraph State Machine and Adversarial Critic Loop

## 1. State Schema (`src/regdiff/engine/state.py`)
Define `ComplianceState(TypedDict)` with strictly JSON-serializable fields so `AsyncPostgresSaver` can checkpoint cleanly:
- `assessment_id: str`
- `clause_delta: dict[str, Any]`
- `domain: str`
- `is_substantive: bool`
- `evidence_registry: dict[str, Any]` (`reg_clauses`, `sop_chunks`, `rule_configs`, `entity_profile`, `math_verdicts`)
- `draft_proposal: dict[str, Any] | None`
- `critic_verdict: str` (`PASS | FAIL | ESCALATE`)
- `critic_feedback: str`
- `proof_hash: str`
- `loop_count: int` (initialized to `0`)
- `tokens_used: int` (accumulated across LLM calls)
- `hitl_decision: dict[str, Any] | None`
- `execution_result: dict[str, Any] | None`

## 2. Node Specifications (`src/regdiff/engine/nodes/`)
1. **`router.py` (`impact_router`):** Classifies `domain` (`payments`, `lending`, `kyc`, `privacy`) and determines `is_substantive`. Purely editorial/formatting edits set `is_substantive = False` and route directly to `END`.
2. **`mapper.py` (`control_mapper`):** Connects to `mcp-compliance-ro`. Always queries *both* `search_internal_controls` (Hybrid RAG) and `query_rule_configs` (live PostgreSQL rules). If `critic_feedback` requests an exemption check, calls `get_entity_profile` and fetches cross-referenced clauses from the regulatory AST.
3. **`drafter.py` (`redline_drafter`):** Synthesizes a strict Pydantic `ImpactProposal` containing dual citations, side-by-side SOP redlines, and proposed `ConfigPatch`.
4. **`critic.py` (`adversarial_critic`):**
   - **Pass 1 (Deterministic Gate):**
     - Verifies every `DualCitation` exists verbatim in `evidence_registry`.
     - If numeric thresholds exist, verifies `verify_numeric_deltas` was executed and matches `ConfigPatch.breach_direction`.
   - **Pass 2 (Adversarial Exemption Audit):**
     - Checks whether `exemption_checked` is True and whether any cross-referenced carve-out applies to `entity_profile`.
   - **Verdict & Loop Control:**
     - If all checks pass -> `critic_verdict = "PASS"`, compute `proof_hash = sha256(canonical_proposal_json)`.
     - If checks fail and `loop_count < 3` and `tokens_used < 12000` -> increment `loop_count`, set `critic_verdict = "FAIL"`, populate actionable `critic_feedback`, and route back to `control_mapper`.
     - If cap reached -> set `draft_proposal["verdict"] = "MANUAL_REVIEW"`, `critic_verdict = "ESCALATE"`, and route to `hitl_executor`.
5. **`executor.py` (`hitl_executor`):** Invokes LangGraph `interrupt()` and, upon approved resume, executes `mcp-governance-rw` tools using the HMAC approval token.