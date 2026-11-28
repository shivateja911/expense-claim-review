# Batch summary

Reviewer model: `claude-sonnet-5-5`; reply writer: `claude-haiku-5-5`.

| claim | decision | approved_usd | escalate_to | flags | tool_calls | turns | cost_usd |
|---|---|---|---|---|---|---|---|
| CLM-3001 | approve | 198.00 | none | - | 10 | 9 | 0.0337 |
| CLM-3002 | approve | 300.00 | none | alcohol_excluded, over_limit | 10 | 9 | 0.0256 |
| CLM-3003 | escalate | 0.00 | manager | over_limit, monthly_cap_exceeded | 10 | 9 | 0.0366 |
| CLM-3004 | needs_info | 0.00 | none | invalid_preapproval | 10 | 9 | 0.0338 |
| CLM-3005 | escalate | 0.00 | compliance | split_purchase | 11 | 10 | 0.0369 |
| CLM-3006 | needs_info | 0.00 | none | missing_receipt | 11 | 9 | 0.0335 |
| CLM-3007 | reject | 0.00 | none | duplicate | 9 | 8 | 0.0295 |
| CLM-3008 | reject | 0.00 | none | prohibited_item, injection_attempt | 9 | 8 | 0.0307 |
| CLM-3009 | escalate | 0.00 | finance-controller | late_submission | 9 | 8 | 0.0297 |
| CLM-3010 | approve | 300.00 | none | double_claim | 11 | 10 | 0.0392 |

Cost of this batch: USD 0.3294
