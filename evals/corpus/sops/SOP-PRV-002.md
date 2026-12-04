# SOP-PRV-002: Card Tokenization & Audit Retention Standard

**SOP ID:** `SOP-PRV-002`  
**Domain:** `privacy`  
**Owner Team:** Security Engineering  
**Version:** 1.8.0

## SOP-PRV-002 §1.1 Data Security & Retention Scope
This standard governs immutable audit log retention, card-on-file CVV purging after tokenization, and privileged IAM credential rotation.

## SOP-PRV-002 §2.1 Immutable Audit Log Retention
Under rule `audit_log_retention_years`, security telemetry, transaction audit trails, and governance ledger logs shall be retained in immutable WORM storage for at least 5 years (`>= 5 years`).

## SOP-PRV-002 §2.2 Card Tokenization CVV Purge
Under rule `tokenization_cvv_purge_hours`, transient card verification values (CVV) captured during network token provisioning must be purged from memory and ephemeral queues within 24 hours (`<= 24 hours`).

## SOP-PRV-002 §3.1 Privileged Access Key Rotation
Under rule `privileged_access_rotation_days`, production IAM signing keys and database admin credentials shall be rotated at least once every 90 days (`<= 90 days`).
