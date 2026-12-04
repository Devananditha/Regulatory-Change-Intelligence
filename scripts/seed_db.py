"""Deterministic seed script for compliance_app tables (30 rules, 12 SOPs, 3 entities)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

DEFAULT_ADMIN_DSN = "postgresql://postgres:regdiff_admin_dev_pass@localhost:5433/regdiff"

SEED_SOPS: list[tuple[str, str, str, str, str, str]] = [
    (
        "SOP-PAY-001",
        "Merchant Settlement & Nodal Sweep Policy",
        "payments",
        "3.2.0",
        "sops/payments/SOP-PAY-001.md",
        "Payments Ops",
    ),
    (
        "SOP-PAY-002",
        "UPI & IMPS Auto-Reversal SLA Standard",
        "payments",
        "2.4.1",
        "sops/payments/SOP-PAY-002.md",
        "Payments Engineering",
    ),
    (
        "SOP-PAY-003",
        "Chargeback, BBPS & Cross-Border Clearing",
        "payments",
        "1.9.0",
        "sops/payments/SOP-PAY-003.md",
        "Settlement Risk",
    ),
    (
        "SOP-KYC-001",
        "Digital Onboarding, VKYC & Periodic Refresh",
        "kyc",
        "4.1.0",
        "sops/kyc/SOP-KYC-001.md",
        "KYC Compliance",
    ),
    (
        "SOP-KYC-002",
        "FIU-IND STR/CTR & Sanctions Screening",
        "kyc",
        "3.0.2",
        "sops/kyc/SOP-KYC-002.md",
        "AML Monitoring",
    ),
    (
        "SOP-LND-001",
        "Digital Lending Cooling-Off & KFS Disclosure",
        "lending",
        "2.1.0",
        "sops/lending/SOP-LND-001.md",
        "Lending Product",
    ),
    (
        "SOP-LND-002",
        "NPA Recognition, Penal Charges & Grievance SLA",
        "lending",
        "2.0.0",
        "sops/lending/SOP-LND-002.md",
        "Credit Risk",
    ),
    (
        "SOP-PRV-001",
        "DPDP & CERT-In Incident Notification Standard",
        "privacy",
        "1.5.0",
        "sops/privacy/SOP-PRV-001.md",
        "InfoSec & Privacy",
    ),
    (
        "SOP-PRV-002",
        "Card Tokenization & Audit Retention Standard",
        "privacy",
        "1.8.0",
        "sops/privacy/SOP-PRV-002.md",
        "Security Engineering",
    ),
    (
        "SOP-CAP-001",
        "Basel III Capital Adequacy & Tier-1 Buffer",
        "capital",
        "3.3.0",
        "sops/capital/SOP-CAP-001.md",
        "Treasury & Finance",
    ),
    (
        "SOP-CAP-002",
        "Liquidity Coverage & Net Owned Fund Policy",
        "capital",
        "2.2.0",
        "sops/capital/SOP-CAP-002.md",
        "Treasury & Finance",
    ),
    (
        "SOP-GOV-001",
        "Regulatory Change Governance & Escalation",
        "governance",
        "1.4.0",
        "sops/governance/SOP-GOV-001.md",
        "Compliance Office",
    ),
]

# 30 deterministic fintech/banking policy rules across all compliance domains.
SEED_POLICY_RULES: list[tuple[str, str, str, str, str, str, str, str]] = [
    # Payments & Settlement (8)
    (
        "RULE-PAY-001",
        "payments",
        "merchant_settlement_window_t_plus",
        "T+2",
        "business_days",
        "<=",
        "settlement-orchestrator",
        "SOP-PAY-001",
    ),
    (
        "RULE-PAY-002",
        "payments",
        "upi_auto_reversal_sla_hours",
        "24",
        "hours",
        "<=",
        "upi-switch-service",
        "SOP-PAY-002",
    ),
    (
        "RULE-PAY-003",
        "payments",
        "escrow_sweep_cutoff_hours",
        "24",
        "hours",
        "<=",
        "escrow-ledger-service",
        "SOP-PAY-001",
    ),
    (
        "RULE-PAY-004",
        "payments",
        "chargeback_representment_days",
        "15",
        "days",
        "<=",
        "dispute-management-api",
        "SOP-PAY-003",
    ),
    (
        "RULE-PAY-005",
        "payments",
        "imps_timeout_reconciliation_hours",
        "48",
        "hours",
        "<=",
        "imps-recon-worker",
        "SOP-PAY-002",
    ),
    (
        "RULE-PAY-006",
        "payments",
        "nodal_account_payout_window_hours",
        "24",
        "hours",
        "<=",
        "nodal-payout-engine",
        "SOP-PAY-001",
    ),
    (
        "RULE-PAY-007",
        "payments",
        "cross_border_lrs_settlement_days",
        "2",
        "business_days",
        "<=",
        "fx-remittance-service",
        "SOP-PAY-003",
    ),
    (
        "RULE-PAY-008",
        "payments",
        "bbps_clearing_cycle_hours",
        "24",
        "hours",
        "<=",
        "billpay-clearing-svc",
        "SOP-PAY-003",
    ),
    # KYC & AML Timelines (7)
    (
        "RULE-KYC-001",
        "kyc",
        "vkyc_periodic_refresh_months",
        "24",
        "months",
        "<=",
        "kyc-lifecycle-service",
        "SOP-KYC-001",
    ),
    (
        "RULE-KYC-002",
        "kyc",
        "str_fiu_reporting_hours",
        "168",
        "hours",
        "<=",
        "aml-case-manager",
        "SOP-KYC-002",
    ),
    (
        "RULE-KYC-003",
        "kyc",
        "ctr_monthly_filing_day",
        "15",
        "days",
        "<=",
        "aml-reporting-batch",
        "SOP-KYC-002",
    ),
    (
        "RULE-KYC-004",
        "kyc",
        "dormant_account_rekyc_days",
        "30",
        "days",
        "<=",
        "kyc-lifecycle-service",
        "SOP-KYC-001",
    ),
    (
        "RULE-KYC-005",
        "kyc",
        "pep_edd_approval_hours",
        "48",
        "hours",
        "<=",
        "edd-workflow-service",
        "SOP-KYC-001",
    ),
    (
        "RULE-KYC-006",
        "kyc",
        "ckyc_upload_sla_days",
        "10",
        "days",
        "<=",
        "ckyc-sync-worker",
        "SOP-KYC-001",
    ),
    (
        "RULE-KYC-007",
        "kyc",
        "onboarding_sanctions_screen_minutes",
        "15",
        "minutes",
        "<=",
        "sanctions-screening-api",
        "SOP-KYC-002",
    ),
    # Lending & Cooling-Off Periods (6)
    (
        "RULE-LND-001",
        "lending",
        "digital_loan_cooling_off_days",
        "3",
        "days",
        ">=",
        "loan-origination-svc",
        "SOP-LND-001",
    ),
    (
        "RULE-LND-002",
        "lending",
        "kfs_pre_disbursal_validity_hours",
        "24",
        "hours",
        ">=",
        "loan-origination-svc",
        "SOP-LND-001",
    ),
    (
        "RULE-LND-003",
        "lending",
        "kfs_apr_disclosure_tolerance_bps",
        "0",
        "bps",
        "==",
        "apr-calculator-svc",
        "SOP-LND-001",
    ),
    (
        "RULE-LND-004",
        "lending",
        "npa_recognition_dpd_days",
        "90",
        "days",
        "<=",
        "loan-asset-classifier",
        "SOP-LND-002",
    ),
    (
        "RULE-LND-005",
        "lending",
        "penal_charge_grace_window_days",
        "7",
        "days",
        ">=",
        "collections-billing-svc",
        "SOP-LND-002",
    ),
    (
        "RULE-LND-006",
        "lending",
        "grievance_redressal_sla_days",
        "30",
        "days",
        "<=",
        "grievance-portal-api",
        "SOP-LND-002",
    ),
    # Breach Notification, Privacy & Security (5)
    (
        "RULE-PRV-001",
        "privacy",
        "cert_in_breach_notification_hours",
        "72",
        "hours",
        "<=",
        "secops-incident-router",
        "SOP-PRV-001",
    ),
    (
        "RULE-PRV-002",
        "privacy",
        "dpdp_data_breach_board_hours",
        "72",
        "hours",
        "<=",
        "privacy-incident-svc",
        "SOP-PRV-001",
    ),
    (
        "RULE-PRV-003",
        "privacy",
        "audit_log_retention_years",
        "5",
        "years",
        ">=",
        "immutable-log-archiver",
        "SOP-PRV-002",
    ),
    (
        "RULE-PRV-004",
        "privacy",
        "tokenization_cvv_purge_hours",
        "24",
        "hours",
        "<=",
        "card-vault-service",
        "SOP-PRV-002",
    ),
    (
        "RULE-PRV-005",
        "privacy",
        "privileged_access_rotation_days",
        "90",
        "days",
        "<=",
        "iam-key-rotator",
        "SOP-PRV-002",
    ),
    # Capital & Liquidity Ratios (4)
    (
        "RULE-CAP-001",
        "capital",
        "crar_minimum_ratio_pct",
        "15.0",
        "%",
        ">=",
        "treasury-capital-monitor",
        "SOP-CAP-001",
    ),
    (
        "RULE-CAP-002",
        "capital",
        "tier1_capital_minimum_pct",
        "10.0",
        "%",
        ">=",
        "treasury-capital-monitor",
        "SOP-CAP-001",
    ),
    (
        "RULE-CAP-003",
        "capital",
        "lcr_minimum_ratio_pct",
        "100.0",
        "%",
        ">=",
        "alm-liquidity-engine",
        "SOP-CAP-002",
    ),
    (
        "RULE-CAP-004",
        "capital",
        "net_owned_fund_min_inr_cr",
        "15.0",
        "INR_CR",
        ">=",
        "treasury-capital-monitor",
        "SOP-CAP-002",
    ),
]

SEED_ENTITY_PROFILES: list[tuple[str, str, str, str, list[str]]] = [
    (
        "default_fintech",
        "FinBridge Payments Pvt Ltd",
        "TIER_2",
        "1850.00",
        ["UPI_PA", "MERCHANT_SETTLEMENT", "DIGITAL_LENDING_LSP"],
    ),
    (
        "tier1_partner_bank",
        "Apex Horizon Commercial Bank Ltd",
        "TIER_1",
        "42500.00",
        ["CORE_BANKING", "UPI_PSP", "CROSS_BORDER_LRS", "CO_LENDING"],
    ),
    (
        "nbfc_lending_arm",
        "FinBridge Credit NBFC Ltd",
        "NBFC_MIDDLE",
        "3200.00",
        ["PERSONAL_LOANS", "BNPL", "MSME_WORKING_CAPITAL"],
    ),
]


def seed_database(admin_dsn: str | None = None) -> dict[str, int]:
    """Idempotently seed internal_sops, policy_rules (30 rows), and entity_profiles."""
    load_dotenv()
    dsn = admin_dsn or os.getenv("POSTGRES_ADMIN_DSN", DEFAULT_ADMIN_DSN)

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            for sop in SEED_SOPS:
                cur.execute(
                    """
                    INSERT INTO compliance_app.internal_sops
                        (sop_id, title, domain, version, git_path, owner_team)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (sop_id) DO UPDATE SET
                        title = EXCLUDED.title,
                        domain = EXCLUDED.domain,
                        version = EXCLUDED.version,
                        git_path = EXCLUDED.git_path,
                        owner_team = EXCLUDED.owner_team,
                        last_reviewed_utc = NOW()
                    """,
                    sop,
                )

            for rule in SEED_POLICY_RULES:
                cur.execute(
                    """
                    INSERT INTO compliance_app.policy_rules
                        (rule_id, domain, rule_key, current_value, value_unit,
                         comparison_op, owning_service, linked_sop_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (rule_key) DO UPDATE SET
                        rule_id = EXCLUDED.rule_id,
                        domain = EXCLUDED.domain,
                        current_value = EXCLUDED.current_value,
                        value_unit = EXCLUDED.value_unit,
                        comparison_op = EXCLUDED.comparison_op,
                        owning_service = EXCLUDED.owning_service,
                        linked_sop_id = EXCLUDED.linked_sop_id,
                        updated_at_utc = NOW()
                    """,
                    rule,
                )

            for entity_id, legal_name, tier, tpv, products in SEED_ENTITY_PROFILES:
                cur.execute(
                    """
                    INSERT INTO compliance_app.entity_profiles
                        (entity_id, legal_name, regulator_tier, annual_tpv_inr_cr, active_products)
                    VALUES (%s, %s, %s, %s, %s::jsonb)
                    ON CONFLICT (entity_id) DO UPDATE SET
                        legal_name = EXCLUDED.legal_name,
                        regulator_tier = EXCLUDED.regulator_tier,
                        annual_tpv_inr_cr = EXCLUDED.annual_tpv_inr_cr,
                        active_products = EXCLUDED.active_products,
                        updated_at_utc = NOW()
                    """,
                    (entity_id, legal_name, tier, tpv, json.dumps(products)),
                )

            cur.execute("SELECT COUNT(*) FROM compliance_app.internal_sops")
            sop_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM compliance_app.policy_rules")
            rule_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM compliance_app.entity_profiles")
            entity_count = cur.fetchone()[0]
        conn.commit()

    return {
        "internal_sops": sop_count,
        "policy_rules": rule_count,
        "entity_profiles": entity_count,
    }


def main() -> None:
    root_env = Path(__file__).resolve().parent.parent / ".env"
    if root_env.exists():
        load_dotenv(root_env)
    counts = seed_database()
    print(
        f"Seeded compliance_app successfully: "
        f"internal_sops={counts['internal_sops']}, "
        f"policy_rules={counts['policy_rules']}, "
        f"entity_profiles={counts['entity_profiles']}"
    )


if __name__ == "__main__":
    main()
