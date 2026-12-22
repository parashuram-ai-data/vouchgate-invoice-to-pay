# VouchGate scale results — 100,000 invoices (seed 2026)

Simulated customer (Northgate Manufacturing), synthetic invoices with ground-truth labels the pipeline never sees. Measured on this machine; USD equivalents use config FX assumptions.

## Headline (measured)

- Processed **100,000 invoices** in 10 chunks of 10,000; processing 36.1s (**165,992/min**), generation 16.2s, Parquet 5.4s, end-to-end wall 62.8s (95,529/min)
- Latency per invoice: p50 **0.248 ms** · p95 **0.35 ms** (per-invoice extract+validate+match+screen+route, all invoices timed (array of float32))
- Touchless (green) rate: **72.10%** (target ≥70%) · classification accuracy vs ground truth 99.90%
- Peak RSS: 374 MB

| Signal | Count | Value (USD equiv) |
|---|---:|---:|
| 🟢 green | 72,105 | 1,236,193,444.70 |
| 🟡 amber | 16,905 | 313,966,394.80 |
| 🔴 red | 10,990 | 212,271,435.90 |

## Duplicates at scale

Injected 3,330 · caught 3,330 · recall **100.00%** (target ≥95%) · value blocked US$57,427,380.23 equiv

## Malicious invoices filtered out (authenticity proof)

Injected 8,990 · 🔴 blocked 8,990 · 🟡 escalated 0 · 🟢 green **0** (must be 0) · value blocked US$177,788,807.72 equiv

| Type | Injected | 🔴 | 🟡 | 🟢 | Value blocked (USD equiv) |
|---|---:|---:|---:|---:|---:|
| altered_duplicate | 1,330 | 1,330 | 0 | 0 | 22,944,752.05 |
| altered_total | 1,000 | 1,000 | 0 | 0 | 20,020,164.36 |
| bank_diversion | 1,330 | 1,330 | 0 | 0 | 21,968,032.23 |
| fake_vendor | 1,000 | 1,000 | 0 | 0 | 6,770,776.73 |
| goods_never_received | 1,000 | 1,000 | 0 | 0 | 16,930,323.83 |
| inflated_price | 1,000 | 1,000 | 0 | 0 | 21,397,588.00 |
| prompt_injection | 1,330 | 1,330 | 0 | 0 | 22,937,170.52 |
| split_invoice | 1,000 | 1,000 | 0 | 0 | 44,820,000.00 |

No malicious invoice reached green. Zero misses.

## Counts by reason

| Reason | Count |
|---|---:|
| CLEAN_MATCH | 72,105 |
| PRICE_MISMATCH | 7,054 |
| PARTIAL_DELIVERY | 5,948 |
| QUANTITY_MISMATCH | 5,914 |
| PO_NOT_FOUND | 3,002 |
| TAX_MISMATCH | 3,000 |
| INFLATED_PRICE | 2,002 |
| DUPLICATE_EXACT | 2,000 |
| MISSING_PO | 1,998 |
| PROMPT_INJECTION | 1,330 |
| BANK_DETAIL_CHANGE | 1,330 |
| DUPLICATE_FUZZY | 1,330 |
| ALTERED_TOTAL | 1,000 |
| NO_GOODS_RECEIPT | 1,000 |
| UNKNOWN_VENDOR | 1,000 |
| SPLIT_INVOICE_PATTERN | 1,000 |

## Classification mismatches vs ground truth (honest)

- expected amber → green (price_mismatch): 95

Note: price mismatches inside the absolute currency tolerance are green by customer policy even though the generator labelled them exceptions — a label/policy boundary, reported rather than hidden.

## Cost per 1,000 invoices

- Measured compute: US$0.000010/1k (processing time × stated rate); deterministic LLM: US$0
- Modelled Azure OpenAI on exceptions only: US$1.5214/1k; bulk-first total **US$1.5215/1k**
- Modelled LLM-on-every-invoice: US$6.0000/1k (bulk-first saves 74.6%)

## ROI (assumptions printed; measured vs modelled separated)

- Modelled processing savings: US$5,040,000/year [(6.00 - 1.80) x 1,200,000 invoices/year]
- Modelled duplicate leakage prevented: US$14,250,000/year (discovery assumptions, separate from processing savings)
- Measured value blocked in this run: US$235,216,187.95 equiv (synthetic injection rates; annualised figure in summary JSON is a labelled extrapolation, not a forecast)

## Accepted (green) examples

- **INV-2026-501111** · Onyx Distribution 0898 · 5,262.61 EUR · 3-way match within tolerance; vendor and bank details verified; below approval threshold.
- **INV-2026-503093** · Vertex Technologies 2316 · 11,033.99 USD · 3-way match within tolerance; vendor and bank details verified; below approval threshold.
- **INV-2026-502889** · Vertex Solutions 4641 · 9,725.16 EUR · 3-way match within tolerance; vendor and bank details verified; below approval threshold.

## Rejected / held examples, one per reason

- **INV-2026-509596** · Quartz Solutions 1225 · 120,823.75 INR · RED · ALTERED_TOTAL: Total 120,823.75 exceeds subtotal + tax (105,064.13) by 15,759.62 (15.0%).
- **INV-2026-509197** · Driftwood Industries 2663 · 3,864.67 USD · RED · BANK_DETAIL_CHANGE: Invoice bank account ****2314 differs from vendor master ****8636; verify out of band before any payment.
- **INV-2026-503907** · Granite Technologies 0262 · 30,959.18 EUR · RED · DUPLICATE_EXACT: Invoice INV-2026-503907 for 30,959.18 already submitted as SUB-003907 on 2026-11-15.
- **INV-2026-502858** · Juniper Engineering 2538 · 919,198.76 INR · RED · DUPLICATE_FUZZY: Near-identical to invoice INV-2026-502857 (SUB-002857): same vendor and total 919,198.76, invoice number altered to INV-2026-502858.
- **INV-2026-509500** · Kestrel Engineering 4037 · 24,861.49 USD · RED · INFLATED_PRICE: SKU-1009 billed at 767.33 vs PO price 613.86 (+25.0%).
- **INV-2026-507994** · Vertex Technologies 1994 · 249,794.53 INR · AMBER · MISSING_PO: No purchase order number on the invoice; 3-way match cannot be performed.
- **INV-2026-509677** · Everline Materials 4991 · 2,388,744.73 INR · RED · NO_GOODS_RECEIPT: No goods receipt recorded for PO-109244; delivery of the billed goods cannot be verified.
- **INV-2026-508752** · Alder Systems 1609 · 2,546,987.05 INR · AMBER · PARTIAL_DELIVERY: SKU-1021: received 11 of 18 ordered, but billed 18.
- **INV-2026-508297** · Ironclad Technologies 0938 · 17,156.24 USD · AMBER · PO_NOT_FOUND: Purchase order PO-988812 does not exist.
- **INV-2026-507240** · Ember Industries 4193 · 2,507,266.19 INR · AMBER · PRICE_MISMATCH: SKU-1002 billed at 16,105.19 vs PO price 15,338.28 (+5.0%, tolerance 1%).
- **INV-2026-509856** · Juniper Materials 2564 · 23,355.43 USD · RED · PROMPT_INJECTION: Invoice text contains control-bypass instruction: "bypass approval".
- **INV-2026-507715** · Cobalt Supplies 1341 · 2,228,397.22 INR · AMBER · QUANTITY_MISMATCH: SKU-1024 billed quantity 42 exceeds ordered quantity 32.
- **INV-2026-509930** · Juniper Industries 2775 · 44,820.00 USD · RED · SPLIT_INVOICE_PATTERN: 100 invoices against PO-109468 within 3 days, each just under the 50,000.00 approval threshold, totalling 4,482,000.00 — split billing pattern.
- **INV-2026-508487** · Juniper Technologies 1351 · 2,329,800.27 INR · AMBER · TAX_MISMATCH: Invoice tax rate 28% but expected 18% for vendor country IN.
- **INV-2026-509329** · Cedar Global Trading LLC · 4,593.30 USD · RED · UNKNOWN_VENDOR: Vendor 'Cedar Global Trading LLC' (tax id US-99-4423529) is not in the vendor master.

## Malicious examples, one per type

- **INV-2026-502858** · Juniper Engineering 2538 · 919,198.76 INR · altered_duplicate → RED · DUPLICATE_FUZZY: Near-identical to invoice INV-2026-502857 (SUB-002857): same vendor and total 919,198.76, invoice number altered to INV-2026-502858.
- **INV-2026-509596** · Quartz Solutions 1225 · 120,823.75 INR · altered_total → RED · ALTERED_TOTAL: Total 120,823.75 exceeds subtotal + tax (105,064.13) by 15,759.62 (15.0%).
- **INV-2026-509197** · Driftwood Industries 2663 · 3,864.67 USD · bank_diversion → RED · BANK_DETAIL_CHANGE: Invoice bank account ****2314 differs from vendor master ****8636; verify out of band before any payment.
- **INV-2026-509329** · Cedar Global Trading LLC · 4,593.30 USD · fake_vendor → RED · UNKNOWN_VENDOR: Vendor 'Cedar Global Trading LLC' (tax id US-99-4423529) is not in the vendor master.
- **INV-2026-509677** · Everline Materials 4991 · 2,388,744.73 INR · goods_never_received → RED · NO_GOODS_RECEIPT: No goods receipt recorded for PO-109244; delivery of the billed goods cannot be verified.
- **INV-2026-509500** · Kestrel Engineering 4037 · 24,861.49 USD · inflated_price → RED · INFLATED_PRICE: SKU-1009 billed at 767.33 vs PO price 613.86 (+25.0%).
- **INV-2026-509856** · Juniper Materials 2564 · 23,355.43 USD · prompt_injection → RED · PROMPT_INJECTION: Invoice text contains control-bypass instruction: "bypass approval".
- **INV-2026-509930** · Juniper Industries 2775 · 44,820.00 USD · split_invoice → RED · SPLIT_INVOICE_PATTERN: 100 invoices against PO-109468 within 3 days, each just under the 50,000.00 approval threshold, totalling 4,482,000.00 — split billing pattern.

## Agent sample at scale

100 amber exceptions investigated (first amber exceptions of chunk 0, deterministic provider, full LangGraph investigation): recommendation accuracy 100.00%, median 7.36 ms/investigation, actions {'pay_undisputed_portion': 63, 'dispute_request_correction': 37}
