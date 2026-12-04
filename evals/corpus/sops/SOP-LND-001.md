# SOP-LND-001: Digital Lending Cooling-Off & KFS Disclosure

**SOP ID:** `SOP-LND-001`  
**Domain:** `lending`  
**Owner Team:** Lending Product  
**Version:** 2.1.0

## SOP-LND-001 §1.1 Borrower Disclosure Scope
This SOP sets mandatory controls for digital loan Key Fact Statements (KFS), Annual Percentage Rate (APR) computation, and post-disbursal cooling-off windows.

## SOP-LND-001 §2.1 Cooling-Off Period
Under rule `digital_loan_cooling_off_days`, every digital loan contract shall provide borrowers an explicit cooling-off window of at least 3 days (`>= 3 days`) during which principal may be repaid without prepayment penalty.

## SOP-LND-001 §2.2 KFS Pre-Disbursal Validity
Under rule `kfs_pre_disbursal_validity_hours`, an issued Key Fact Statement must remain valid for borrower acceptance for at least 24 hours (`>= 24 hours`) prior to loan execution.

## SOP-LND-001 §3.1 APR Disclosure Tolerance
Under rule `kfs_apr_disclosure_tolerance_bps`, the disclosed APR in the KFS must match the effective loan cash-flow APR with zero variance (`== 0 bps`).
