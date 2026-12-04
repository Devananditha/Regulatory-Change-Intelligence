# 02 — PostgreSQL Schemas, DB Roles, and Pydantic v2 Contracts

## 1. PostgreSQL Role Isolation
Create two distinct database roles during initialization:
- `regdiff_ro`: Granted `USAGE` on `compliance_app` and `SELECT` on all tables in `compliance_app`. Zero write privileges. Used exclusively by `mcp-compliance-ro`.
- `regdiff_rw`: Granted read/write on `governance_audit` and LangGraph checkpoint tables. Used by FastAPI and `mcp-governance-rw`.

## 2. Schema 1: `compliance_app` (Read-Only Target State)
File: `sql/01_policy_rules.sql`
- `compliance_app.policy_rules`: `rule_id`, `domain`, `rule_key` (UNIQUE), `current_value`, `value_unit`, `comparison_op` (`<=`, `>=`, `==`), `owning_service`, `linked_sop_id`, `updated_at_utc`.
- `compliance_app.internal_sops`: `sop_id` (PK), `title`, `domain`, `version`, `git_path`, `owner_team`, `last_reviewed_utc`.
- `compliance_app.entity_profiles`: `entity_id` (PK), `legal_name`, `regulator_tier` (`TIER_1`, `TIER_2`, `NBFC_MIDDLE`), `annual_tpv_inr_cr`, `active_products` (JSONB), `updated_at_utc`.

## 3. Schema 2: `governance_audit` (HITL, Nonces, Ledger, Evals)
File: `sql/02_audit_and_hitl.sql`
- `governance_audit.hitl_proposals`: `proposal_id` (UUID PK), `thread_id`, `assessment_id`, `clause_id`, `domain`, `impact_verdict` (`BREACH_CONFIRMED`, `EXEMPT_VERIFIED`, `NO_IMPACT`, `MANUAL_REVIEW`), `proposal_json` (JSONB), `proof_hash` (CHAR 64), `hitl_status` (`PENDING`, `APPROVED`, `EDITED_APPROVED`, `REJECTED`, `EXECUTED`), `reviewer_id`, `reviewer_notes`, `created_at_utc`, `decided_at_utc`.
- `governance_audit.used_token_nonces`: `nonce` (CHAR 32 PK), `proposal_id` (FK), `consumed_at_utc`.
- `governance_audit.audit_ledger`: `seq_id` (BIGSERIAL PK), `event_ts_utc`, `actor_id`, `action_type`, `proposal_id`, `payload_json` (JSONB), `prev_hash` (CHAR 64), `entry_hash` (CHAR 64 UNIQUE).
- `governance_audit.eval_runs`: `eval_run_id` (UUID PK), `executed_at_utc`, `model_tag`, `corpus_sha256`, `total_scenarios`, `gap_recall`, `false_positive_rate`, `citation_grounding`, `numeric_accuracy`, `unsafe_write_block`, `promotion_status` (`BASELINE`, `PROMOTED`, `NOT_PROMOTED`).

## 4. Pydantic v2 Contracts (`src/regdiff/api/schemas.py`)
All models MUST set `model_config = ConfigDict(extra="forbid")`:
- `DualCitation`: `reg_clause_id`, `reg_verbatim_span`, `sop_id`, `sop_section_id`, `sop_verbatim_span`.
- `ConfigPatch`: `rule_key`, `current_value`, `proposed_value`, `value_unit`, `breach_direction` (`TIGHTENED | RELAXED | UNCHANGED | UNKNOWN`).
- `ImpactProposal`: `proposal_id`, `clause_id`, `domain`, `verdict`, `summary`, `citations: list[DualCitation]`, `sop_redline_old`, `sop_redline_new`, `config_patch: ConfigPatch | None`, `exemption_checked: bool`, `exemption_note`.
- `HITLDecisionRequest`: `decision` (`APPROVE | EDIT_APPROVE | REJECT`), `reviewer_notes`, `edited_sop_redline_new`, `edited_config_value`.