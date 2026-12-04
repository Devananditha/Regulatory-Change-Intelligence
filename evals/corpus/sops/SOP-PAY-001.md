# SOP-PAY-001: Merchant Settlement & Nodal Sweep Policy

**SOP ID:** `SOP-PAY-001`  
**Domain:** `payments`  
**Owner Team:** Payments Ops  
**Version:** 3.2.0

## SOP-PAY-001 §1.1 Purpose & Scope
This standard governs merchant settlement cycles, nodal account payouts, and escrow sweep cutoffs for all domestic payment aggregation flows operated by FinBridge Payments Pvt Ltd.

## SOP-PAY-001 §2.1 Escrow Account Sweep Cutoffs
All merchant collections settled into acquiring bank pool accounts shall be swept into the designated escrow account under rule `escrow_sweep_cutoff_hours` within 24 hours (`<= 24 hours`) of capture confirmation.

## SOP-PAY-001 §3.1 Merchant Settlement Window
Under rule `merchant_settlement_window_t_plus`, standard merchant funds captured via UPI, cards, and netbanking shall be settled to merchant bank accounts on a `T+2` business days schedule (`<= T+2 business days`) after successful clearing, subject to active dispute reserves of INR 50,000.

## SOP-PAY-001 §3.2 Nodal Account Payout Window
Under rule `nodal_account_payout_window_hours`, approved nodal payout batches released from the escrow ledger shall be disbursed to downstream beneficiary accounts within 24 hours (`<= 24 hours`).
