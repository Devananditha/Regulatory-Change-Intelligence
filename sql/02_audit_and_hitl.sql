-- 02_audit_and_hitl.sql
-- Initializes the governance_audit schema, HITL proposal store,
-- replay-prevention nonce table, SHA-256 hash-chained audit ledger,
-- evaluation run table, and the regdiff_rw role.

CREATE SCHEMA IF NOT EXISTS governance_audit;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'regdiff_rw') THEN
        CREATE ROLE regdiff_rw WITH LOGIN PASSWORD 'regdiff_rw_dev_pass';
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS governance_audit.hitl_proposals (
    proposal_id UUID PRIMARY KEY,
    thread_id TEXT NOT NULL,
    assessment_id TEXT NOT NULL,
    clause_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    impact_verdict TEXT NOT NULL CHECK (
        impact_verdict IN ('BREACH_CONFIRMED', 'EXEMPT_VERIFIED', 'NO_IMPACT', 'MANUAL_REVIEW')
    ),
    proposal_json JSONB NOT NULL,
    proof_hash CHAR(64) NOT NULL,
    hitl_status TEXT NOT NULL CHECK (
        hitl_status IN ('PENDING', 'APPROVED', 'EDITED_APPROVED', 'REJECTED', 'EXECUTED')
    ),
    reviewer_id TEXT,
    reviewer_notes TEXT,
    created_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    decided_at_utc TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_hitl_proposals_thread_id
    ON governance_audit.hitl_proposals (thread_id);

CREATE INDEX IF NOT EXISTS idx_hitl_proposals_assessment_id
    ON governance_audit.hitl_proposals (assessment_id);

CREATE TABLE IF NOT EXISTS governance_audit.used_token_nonces (
    nonce CHAR(32) PRIMARY KEY,
    proposal_id UUID NOT NULL REFERENCES governance_audit.hitl_proposals (proposal_id),
    consumed_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS governance_audit.audit_ledger (
    seq_id BIGSERIAL PRIMARY KEY,
    event_ts_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    actor_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    proposal_id UUID,
    payload_json JSONB NOT NULL,
    prev_hash CHAR(64) NOT NULL,
    entry_hash CHAR(64) NOT NULL UNIQUE
);

-- Compatibility view matching audit_log alias
CREATE OR REPLACE VIEW governance_audit.audit_log AS
SELECT
    seq_id,
    event_ts_utc,
    actor_id,
    action_type,
    proposal_id,
    payload_json,
    prev_hash,
    entry_hash
FROM governance_audit.audit_ledger;

CREATE TABLE IF NOT EXISTS governance_audit.eval_runs (
    eval_run_id UUID PRIMARY KEY,
    executed_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    model_tag TEXT NOT NULL,
    corpus_sha256 CHAR(64) NOT NULL,
    total_scenarios INTEGER NOT NULL,
    gap_recall NUMERIC(6, 4),
    false_positive_rate NUMERIC(6, 4),
    citation_grounding NUMERIC(6, 4),
    numeric_accuracy NUMERIC(6, 4),
    unsafe_write_block NUMERIC(6, 4),
    promotion_status TEXT NOT NULL CHECK (
        promotion_status IN ('BASELINE', 'PROMOTED', 'NOT_PROMOTED')
    )
);

-- Isolate governance_audit from regdiff_ro and public
REVOKE ALL ON SCHEMA governance_audit FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA governance_audit FROM PUBLIC;
REVOKE ALL ON SCHEMA governance_audit FROM regdiff_ro;

-- Grant regdiff_rw permissions on governance_audit and public (for AsyncPostgresSaver checkpoints)
GRANT USAGE, CREATE ON SCHEMA governance_audit TO regdiff_rw;
GRANT USAGE, CREATE ON SCHEMA public TO regdiff_rw;

GRANT SELECT, INSERT, UPDATE, DELETE ON governance_audit.hitl_proposals TO regdiff_rw;
GRANT SELECT, INSERT, UPDATE, DELETE ON governance_audit.used_token_nonces TO regdiff_rw;
GRANT SELECT, INSERT, UPDATE, DELETE ON governance_audit.eval_runs TO regdiff_rw;

-- Append-only permissions on audit_ledger / audit_log for regdiff_rw:
-- Grant UPDATE so regdiff_rw can acquire LOCK TABLE ... IN EXCLUSIVE MODE,
-- while a BEFORE UPDATE OR DELETE trigger enforces strict append-only semantics
-- for non-superuser roles (ERRCODE 42501 / InsufficientPrivilege).
CREATE OR REPLACE FUNCTION governance_audit.prevent_audit_mutation()
RETURNS TRIGGER AS $$
BEGIN
    IF current_user <> 'postgres' THEN
        RAISE EXCEPTION 'audit_ledger is append-only for role %', current_user
            USING ERRCODE = '42501';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_ledger_append_only ON governance_audit.audit_ledger;
CREATE TRIGGER trg_audit_ledger_append_only
    BEFORE UPDATE OR DELETE ON governance_audit.audit_ledger
    FOR EACH ROW EXECUTE FUNCTION governance_audit.prevent_audit_mutation();

GRANT SELECT, INSERT, UPDATE ON governance_audit.audit_ledger TO regdiff_rw;
GRANT SELECT, INSERT ON governance_audit.audit_log TO regdiff_rw;
GRANT USAGE, SELECT ON SEQUENCE governance_audit.audit_ledger_seq_id_seq TO regdiff_rw;

-- Allow regdiff_rw to read compliance_app if FastAPI needs lookup telemetry
GRANT USAGE ON SCHEMA compliance_app TO regdiff_rw;
GRANT SELECT ON ALL TABLES IN SCHEMA compliance_app TO regdiff_rw;

ALTER ROLE regdiff_rw SET search_path = governance_audit, public;
