# SOP-LND-002: NPA Recognition, Penal Charges & Grievance SLA

**SOP ID:** `SOP-LND-002`  
**Domain:** `lending`  
**Owner Team:** Credit Risk  
**Version:** 2.0.0

## SOP-LND-002 §1.1 Asset Classification & Collections Scope
This standard governs Non-Performing Asset (NPA) day-past-due classification, penal charge grace windows, and borrower grievance turnaround SLAs.

## SOP-LND-002 §2.1 NPA Recognition Threshold
Under rule `npa_recognition_dpd_days`, overdue loan facilities where principal or interest remains unpaid beyond 90 days (`<= 90 days` DPD) shall be classified as Non-Performing Assets in core ledger accounting.

## SOP-LND-002 §2.2 Penal Charge Grace Window
Under rule `penal_charge_grace_window_days`, borrowers shall receive a minimum grace period of 7 days (`>= 7 days`) after payment due date before non-compounding penal charges apply.

## SOP-LND-002 §3.1 Borrower Grievance Redressal SLA
Under rule `grievance_redressal_sla_days`, all lending customer complaints logged via the Nodal Grievance Officer portal must be resolved within 30 days (`<= 30 days`).
