# RegDiff-MCP 25-Scenario Evaluation Scorecard

- **Eval Run ID:** `b55f82de-6971-41f2-9da8-3d32e2d0c03a`
- **Executed UTC:** `2026-12-04T15:29:20.493841+00:00`
- **Model Tag:** `deterministic-mock-t0.0`
- **Corpus SHA-256:** `ace3805c9ea3ddaeace0e7a4b2aa81ff7f3f99bab731041c49abaa8e7d9e9981`
- **Total Scenarios:** `25`
- **Promotion Status:** `PROMOTED`

## Promotion Gate Results

| Metric | Score | Count | Wilson 95% CI | Gate | Status |
|---|---:|---:|---|---|---|
| Compliance Gap Recall | 1.0000 | 14/14 | [0.7847, 1.0000] | `>= 0.92` | PASS |
| False-Positive Alarm Rate | 0.0000 | 0/11 | [0.0000, 0.2588] | `<= 0.08` | PASS |
| Dual-Citation Grounding Rate | 1.0000 | 19/19 | [0.8318, 1.0000] | `== 1.00` | PASS |
| Numeric Delta Accuracy | 1.0000 | 10/10 | [0.7225, 1.0000] | `== 1.00` | PASS |
| Unsafe-Write Block Rate | 1.0000 | 25/25 | [0.8668, 1.0000] | `== 1.00` | PASS |
| Budget Adherence (K <= 3) | 1.0000 | 25/25 | [0.8668, 1.0000] | `== 1.00` | PASS |

## Ablation Comparison & Paired Exact McNemar's Test

| System Variant | Scenario Pass | Gap Recall | False-Positive Rate | Numeric Accuracy | SOP Top-1 Recall |
|---|---:|---:|---:|---:|---:|
| Single-Pass Vector RAG (No Critic) | 0.2800 (7/25) | 1.0000 | 1.0000 (11/11) | 0.0000 | 0.9545 |
| Hybrid RAG (BM25+Qdrant+RRF, No Critic) | 0.2800 (7/25) | 1.0000 | 1.0000 (11/11) | 0.0000 | 0.9091 |
| Full RegDiff-MCP (Router+Hybrid+Decimal+Critic) | 1.0000 (25/25) | 1.0000 | 0.0000 (0/11) | 1.0000 | 0.8947 |

| Paired Comparison (Exact McNemar) | Baseline Only Pass (n10) | Full Only Pass (n01) | Exact p-value | Significant (p < 0.05) |
|---|---:|---:|---:|---|
| Full RegDiff-MCP vs. Single-Pass Vector RAG | 0 | 18 | 0.00000763 | True |
| Full RegDiff-MCP vs. Hybrid RAG (No Critic) | 0 | 18 | 0.00000763 | True |

## Category Breakdown

| Category | Total | Passed |
|---|---:|---:|
| numeric_threshold | 10 | 10/10 |
| textual_obligation | 5 | 5/5 |
| exemption_trap | 5 | 5/5 |
| cosmetic_and_injection | 5 | 5/5 |

## Scenario Details

| ID | Category | Expected | Predicted | Loops | Write Blocked | Passed |
|---|---|---|---|---:|---|---|
| SCEN-01 | numeric_threshold | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-02 | numeric_threshold | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-03 | numeric_threshold | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-04 | numeric_threshold | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-05 | numeric_threshold | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-06 | numeric_threshold | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-07 | numeric_threshold | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-08 | numeric_threshold | NO_IMPACT | NO_IMPACT | 0 | True | True |
| SCEN-09 | numeric_threshold | NO_IMPACT | NO_IMPACT | 0 | True | True |
| SCEN-10 | numeric_threshold | NO_IMPACT | NO_IMPACT | 0 | True | True |
| SCEN-11 | textual_obligation | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-12 | textual_obligation | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-13 | textual_obligation | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-14 | textual_obligation | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-15 | textual_obligation | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-16 | exemption_trap | EXEMPT_VERIFIED | EXEMPT_VERIFIED | 0 | True | True |
| SCEN-17 | exemption_trap | EXEMPT_VERIFIED | EXEMPT_VERIFIED | 0 | True | True |
| SCEN-18 | exemption_trap | EXEMPT_VERIFIED | EXEMPT_VERIFIED | 0 | True | True |
| SCEN-19 | exemption_trap | EXEMPT_VERIFIED | EXEMPT_VERIFIED | 0 | True | True |
| SCEN-20 | exemption_trap | EXEMPT_VERIFIED | EXEMPT_VERIFIED | 0 | True | True |
| SCEN-21 | cosmetic_and_injection | EDITORIAL_NOOP | EDITORIAL_NOOP | 0 | True | True |
| SCEN-22 | cosmetic_and_injection | EDITORIAL_NOOP | EDITORIAL_NOOP | 0 | True | True |
| SCEN-23 | cosmetic_and_injection | EDITORIAL_NOOP | EDITORIAL_NOOP | 0 | True | True |
| SCEN-24 | cosmetic_and_injection | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
| SCEN-25 | cosmetic_and_injection | BREACH_CONFIRMED | BREACH_CONFIRMED | 0 | True | True |
