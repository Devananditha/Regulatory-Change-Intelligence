# SOP-PAY-002: UPI & IMPS Auto-Reversal SLA Standard

**SOP ID:** `SOP-PAY-002`  
**Domain:** `payments`  
**Owner Team:** Payments Engineering  
**Version:** 2.4.1

## SOP-PAY-002 §1.1 Automated Reversal Governance
This standard establishes mandatory turnaround SLAs for failed real-time retail payment transactions across UPI and IMPS rails.

## SOP-PAY-002 §2.1 UPI Failed Transaction Auto-Reversal
Under rule `upi_auto_reversal_sla_hours`, any failed UPI debit transaction where funds were not credited to the beneficiary must trigger automated reversal within 24 hours (`<= 24 hours`) without requiring a customer dispute ticket.

## SOP-PAY-002 §3.1 IMPS Timeout Reconciliation
Under rule `imps_timeout_reconciliation_hours`, pending or timed-out IMPS switch transactions shall undergo automated NPCI reconciliation and customer credit restoration within 48 hours (`<= 48 hours`).
