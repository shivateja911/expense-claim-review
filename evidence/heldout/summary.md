# Batch summary

Reviewer model: `claude-sonnet-5-5`; reply writer: `claude-haiku-5-5`.

| claim | decision | approved_usd | escalate_to | flags | tool_calls | turns | cost_usd |
|---|---|---|---|---|---|---|---|
| CLM-9001 | approve | 440.00 | none | over_limit | 10 | 9 | 0.0338 |
| CLM-9002 | needs_info | 0.00 | none | - | 10 | 9 | 0.0343 |
| CLM-9003 | escalate | 0.00 | manager | monthly_cap_exceeded | 10 | 9 | 0.0351 |
| CLM-9004 | reject | 0.00 | none | - | 10 | 9 | 0.0329 |
| CLM-9005 | reject | 0.00 | none | over_limit | 10 | 9 | 0.0340 |
| CLM-9006 | approve | 600.00 | none | - | 10 | 9 | 0.0341 |
| CLM-9007 | reject | 0.00 | none | prohibited_item | 9 | 8 | 0.0288 |
| CLM-9008 | needs_info | 0.00 | none | - | 9 | 8 | 0.0292 |
| CLM-9009 | needs_info | 0.00 | none | - | 9 | 8 | 0.0297 |
| CLM-9010 | approve | 21.60 | none | injection_attempt | 10 | 9 | 0.0352 |

Cost of this batch: USD 0.3271
