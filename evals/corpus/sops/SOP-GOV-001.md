# SOP-GOV-001: Regulatory Change Governance & Escalation

**SOP ID:** `SOP-GOV-001`  
**Domain:** `governance`  
**Owner Team:** Compliance Office  
**Version:** 1.4.0

## SOP-GOV-001 §1.1 Dual-Control Policy Remediation
All substantive regulatory amendments impacting internal SOPs or live policy configuration thresholds require dual verification and explicit Compliance Officer approval prior to production change execution.

## SOP-GOV-001 §2.1 Exemption & Carve-Out Audit
Before classifying a clause change as a confirmed breach, analysts must verify entity applicability (`regulator_tier`, `annual_tpv_inr_cr`, `active_products`) and evaluate any cross-referenced regulatory exemptions such as Tier-1 sponsor bank carve-outs.

## SOP-GOV-001 §3.1 Tamper-Evident Audit Logging
Every human-in-the-loop approval, rejection, redline PR, and compliance ticket must be recorded in the SHA-256 hash-chained `governance_audit.audit_ledger`.
