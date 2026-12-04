-- 01_policy_rules.sql
-- Initializes the compliance_app schema, policy/SOP/entity tables,
-- and the strictly read-only regdiff_ro database role.

CREATE SCHEMA IF NOT EXISTS compliance_app;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'regdiff_ro') THEN
        CREATE ROLE regdiff_ro WITH LOGIN PASSWORD 'regdiff_ro_dev_pass';
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS compliance_app.internal_sops (
    sop_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    domain TEXT NOT NULL,
    version TEXT NOT NULL,
    git_path TEXT NOT NULL,
    owner_team TEXT NOT NULL,
    last_reviewed_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS compliance_app.policy_rules (
    rule_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    rule_key TEXT NOT NULL UNIQUE,
    current_value TEXT NOT NULL,
    value_unit TEXT NOT NULL,
    comparison_op TEXT NOT NULL CHECK (comparison_op IN ('<=', '>=', '==')),
    owning_service TEXT NOT NULL,
    linked_sop_id TEXT NOT NULL,
    updated_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_policy_rules_domain
    ON compliance_app.policy_rules (domain);

CREATE TABLE IF NOT EXISTS compliance_app.entity_profiles (
    entity_id TEXT PRIMARY KEY,
    legal_name TEXT NOT NULL,
    regulator_tier TEXT NOT NULL CHECK (regulator_tier IN ('TIER_1', 'TIER_2', 'NBFC_MIDDLE')),
    annual_tpv_inr_cr NUMERIC(14, 2) NOT NULL,
    active_products JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Strict least-privilege isolation for regdiff_ro
REVOKE ALL ON SCHEMA compliance_app FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA compliance_app FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM regdiff_ro;

GRANT USAGE ON SCHEMA compliance_app TO regdiff_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA compliance_app TO regdiff_ro;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA compliance_app FROM regdiff_ro;

ALTER DEFAULT PRIVILEGES IN SCHEMA compliance_app
    GRANT SELECT ON TABLES TO regdiff_ro;

ALTER ROLE regdiff_ro SET search_path = compliance_app, public;
