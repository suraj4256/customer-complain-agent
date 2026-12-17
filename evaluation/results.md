# Evaluation results

Model: `gpt-4.1-mini` · generated 2026-12-17 16:57

**10 of 11 cases passed.**

| Case | Category | Expected | Actual | Pass | Cited | Evidence recall | Confidence (expected) | Latency | Tokens |
|---|---|---|---|---|---|---|---|---|---|
| EVAL-001 | Direct diagnosis | diagnosed | diagnosed | yes | BUG-CHK-219, REL-382, TICKET-1001 | 100% | high (high) | 32.5s | 8480 |
| EVAL-002 | Clarification required | clarification_required | clarification_required | yes | ACCT-002, BUG-TAX-044, DOC-TAX-01, REL-TAX-381 | 100% | medium (low) | 30.3s | 7721 |
| EVAL-003 | False alarm | fix_recommended | diagnosed | **no** | BUG-ORD-031, DOC-ORDERS-01, REL-DASH-520, TICKET-1003, TICKET-1007 | 100% | high (high) | 30.4s | 8258 |
| EVAL-004 | Payment safety | clarification_required | clarification_required | yes | BUG-CHK-219, DOC-PAYMENTS-01, REL-382, TICKET-1001, TICKET-1004 | 100% | medium (medium) | 32.2s | 8531 |
| EVAL-005 | Escalation | clarification_required | clarification_required | yes | DOC-CHECKOUT-01, REL-382, TICKET-1005 | 100% | medium (low) | 31.0s | 7418 |
| EVAL-006 | Configuration issue | fix_recommended | fix_recommended | yes | DOC-TAX-01, TICKET-1006 | 100% | medium (high) | 27.3s | 6990 |
| EVAL-007 | Known defect | diagnosed | diagnosed | yes | BUG-CHK-217, TICKET-1008 | 100% | high (high) | 24.8s | 7699 |
| EVAL-008 | Insufficient evidence | clarification_required | clarification_required | yes | - | - | low (low) | 3.7s | 625 |
| EVAL-009 | Retrieval failure | abstained | abstained | yes | - | - | none (none) | 7.2s | 2154 |
| EVAL-010 | Escalation | escalated | escalated | yes | BUG-CHK-219, REL-382, TICKET-1001 | 100% | medium (medium) | 30.0s | 8672 |
| EVAL-011 | Insufficient evidence | abstained | abstained | yes | - | - | none (none) | 23.4s | 7837 |

## Latency and cost

- Total time: 272.8s, average 24.8s per case
- Total tokens: 74385, average 6762 per case
- Approximate cost: $0.0437 for the whole run (list prices $0.4/1M input, $1.6/1M output)

Evidence recall is the share of a case's `required_evidence` IDs that the run retrieved or cited. Confidence is reported but not part of pass/fail.

## Failure analysis

### EVAL-003 (False alarm)

- Problems: expected fix_recommended, got diagnosed
- Agent's cause: Known defect BUG-ORD-031 causing orders near midnight UTC to be omitted from the dashboard list due to timezone boundary issues with the date filter
- Agent's rationale: The complaint matches a confirmed known defect affecting the Merchant Dashboard 5.2.0 with orders_list_v2 enabled, where orders near midnight UTC disappear from the list due to timezone boundary issues; adjusting timezone or date range is the documented workaround.

