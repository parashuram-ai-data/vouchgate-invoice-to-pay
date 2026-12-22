# VouchGate Manual — Phase 3: Scale, Cost and ROI

Plain-language manual section for Phase 3. Phase 1 proved the engine,
Phase 2 proved the agent + human gate + safe posting. Phase 3 proves
the two things a CFO and an FDE interviewer ask next: **does it work at
huge-data scale, and what does it cost / save?** Every number below is
measured on this machine from a seeded run, or clearly labelled
modelled/simulated with assumptions printed. The customer (Northgate
Manufacturing) and invoices are simulated/synthetic; the engineering
and measurements are real.

Reproduce everything:

```bash
.venv/bin/python -m app.cli load-test --invoices 100000 --ocr-probe
.venv/bin/python -m app.cli load-test --invoices 1000000
.venv/bin/python -m app.cli roi-report
.venv/bin/python -m app.cli demo-phase3
.venv/bin/python -m app.cli azure-compare   # priced model unless env set
```

## How the scale run works

Invoices are generated and processed in **chunks of 10,000**. Each chunk
is a seeded dataset with the same exception and malicious-injection
rates as the 300-invoice labelled set, one shared 5,000-vendor master,
and ID offsets so submission/PO/invoice numbers never collide across
chunks. Screening state (duplicate detection) **persists across
chunks**, so a duplicate submitted in chunk 9 of an invoice from chunk
2 is still caught. Ground-truth labels are joined per chunk only after
decisions are made, then discarded — the pipeline never sees them, at
any scale. Bronze/silver/gold Parquet is written per chunk
(partitioned), mirroring ADLS Gen2 + Delta partitioning in Azure.

## Technologies used in Phase 3 — what, why, alternatives, effect

| Technology | What it is | Why chosen | Alternatives rejected | Effect on outcome |
|---|---|---|---|---|
| Chunked streaming (`app/scale.py`) | Generate/process/aggregate 10k invoices at a time, discard chunk data | 1M invoices with POs, receipts, raw text and labels do not fit comfortably in ~6 GB RAM as Python objects | Load everything in memory (simpler, OOMs at 1M); Spark/Databricks locally (heavy, not reproducible offline) | Peak RSS 374 MB at 100k; same code path runs 300 → 100k → 1M |
| Blocking keys (`app/screening.py`) | Duplicate candidates bucketed by (vendor tax id, total in cents) | Phase 1 scanned every prior invoice: O(n²), ~18s per 10k — hours at 1M | Full pairwise comparison; fuzzy matching library (extra dependency, same blocking need) | Identical decisions (test-proven), pipeline 18.1s → 3.4s per 10k; 165,992 invoices/min at 100k |
| DuckDB + Parquet partitions | Columnar files per chunk/layer (bronze/silver/gold) | Same medallion layout as Azure ADLS/Delta, queryable locally, no server | CSV only (no types/compression); SQLite (row store, wrong shape for analytics) | 30 Parquet files / 26.8 MB for 100k; CSV-staged COPY writes ~50× faster than row inserts |
| Incremental aggregation | Counters, value totals, `array('f')` latencies, capped examples | Headline numbers must not require retaining 1M decisions | Keep all decisions in lists (memory blow-up) | Every invoice timed for p50/p95; authenticity examples retained |
| Costing model (`app/costing.py`) | Measured compute time × stated rate + modelled LLM tokens | Separates what we measured from what an Azure bill would be | Claiming deterministic $0 as the production cost (dishonest); guessing a blended number | Cost/1k with every assumption in `config/northgate.json` |
| ROI model (`app/roi.py`) | Discovery assumptions + measured run inputs, printed side by side | A CFO checks assumptions, not adjectives | Single savings headline with hidden inputs | Savings formula visible; extrapolation labelled as extrapolation |
| OCR-noise probe | Seeded corruption of invoice text/fields, re-measured | Quantifies extractor limits instead of hiding behind 100% clean-format scores | Claiming scanned-PDF readiness unmeasured | Honest F1 under noise (below); improvement path is document-AI behind the same interface |
| Streamlit dashboard section | Executive view over the saved summary JSON via a tested data layer | Numbers unit-tested without rendering; UI is presentation only | Dashboard logic inside UI code (untestable) | `dashboard_data()` tested; UI reads `evals/scale_summary_100k.json` |

## Human-in-the-loop at scale

Scale does not change the rule: **agent recommends, human decides**
wherever money or risk exists. At 100,000 invoices that meant 72,105
green touchless, **16,905 amber exceptions routed to humans** with
evidence packs (agent sample of 100 investigated at median 7.4 ms
each, recommendation accuracy 100/100 on the sample), and 10,990 red
hard stops no role can approve. The human queue grows with exception
rate, not with total volume — that is the operational point of
bulk-first design. Simulated drill handling time (Phase 2, labelled
simulated) is 2.33 min/exception vs the 25-min manual baseline.

## Signals at scale (measured, 100k)

🟢 **Green 72,105 (72.10%)** — touchless-ready, value US$1,236.2M
equivalent (synthetic invoice values, config FX). 🟡 **Amber 16,905**
— payment hold, human queue, US$314.0M equiv. 🔴 **Red 10,990** — hard
stop, US$212.3M equiv. Classification accuracy vs ground truth
99.90%; the only mismatches are 95 price mismatches whose variance is
inside the customer's absolute currency tolerance, so they are green
*by policy* even though the generator labelled them exceptions — a
label/policy boundary, reported rather than hidden.

## Authenticity at scale

Malicious invoices were injected at the same rates as the labelled set
and filtered out at the end using ground truth: **8,990 injected,
8,990 blocked red, 0 amber, 0 green, zero misses**, value blocked
US$177.8M equivalent. By type: bank diversion 1,330/1,330, altered
duplicate 1,330/1,330, prompt injection 1,330/1,330, fake vendor
1,000/1,000, split invoice 1,000/1,000, altered total 1,000/1,000,
goods never received 1,000/1,000, inflated price 1,000/1,000.
Duplicates (exact + altered): **3,330/3,330 caught, recall 100%**,
value blocked US$57.4M equivalent. Accepted, rejected-per-reason and
malicious-per-type examples with evidence are in
`docs/results-100k.md`; counts by reason tie examples to headlines.

## Cost per 1,000 invoices

- **Measured compute:** 36.1s processing for 100k × stated
  US$0.10/hour = US$0.001 total, **US$0.00001/1k**. Deterministic LLM
  cost in the measured run: **US$0**.
- **Modelled Azure OpenAI on exceptions only:** 16,905 amber ×
  US$0.009/exception (1,800 input + 450 output tokens at stated
  US$2.50/US$10.00 per 1M tokens) = US$152.14, **US$1.52/1k**.
  Bulk-first total ≈ **US$1.52/1k**.
- **Modelled LLM-on-every-invoice:** US$0.006/invoice =
  **US$6.00/1k**. Bulk-first saves **74.6%** of LLM cost — and the gap
  widens as touchless rate improves.
- Azure OpenAI live comparison: no credentials were present in the
  environment (env names checked, values never read), so this is a
  priced model plus the exact `azure-compare` command, labelled as
  such. Recommendation accuracy is unchanged by provider choice by
  construction (deterministic policy; provider writes explanations).

## ROI — assumptions printed, measured vs modelled separated

Discovery assumptions: 100,000 invoices/month; manual cost
US$6.00/invoice fully loaded; blended automated cost US$1.80/invoice;
manual 12 min/invoice, 9-day cycle, 25 min/exception.

- **Modelled processing savings:** (6.00 − 1.80) × 1.2M/year =
  **US$5.04M/year**.
- **Modelled duplicate leakage prevented:** 1.2M × 0.5% × US$2,500 ×
  95% = **US$14.25M/year** (discovery assumptions, reported separately
  from processing savings).
- **Measured in the 100k run:** touchless 72.10%, 16,905 exceptions to
  humans, duplicate + malicious value blocked US$235.2M equivalent.
  Annualising that blocked value (×12) gives US$2.82B — an
  **extrapolation, not a forecast**: synthetic injection rates (~12%
  duplicate+malicious combined) and synthetic invoice values (~US$17.6k
  average equivalent) are far above the discovery leakage assumptions
  (0.5% at US$2,500). Use the discovery model for planning; use the
  measured run as proof the mechanism catches what is injected.
- **Cost decomposition:** measured compute + modelled LLM is
  US$0.0015/invoice of the US$1.80 blended assumption; the residual
  US$1.7985 is human exception handling and platform cost. Compute and
  LLM are not the cost driver — human exception time is, which is why
  evidence packs and touchless rate matter more than model price.
- **Exception hours (simulated drill):** 16,905 amber/month ×
  (25 − 2.33) min ≈ **6,387 hours/month** saved vs manual exception
  handling. Simulated, labelled; real timing needs a customer pilot.
- **Cycle time:** 9 days manual (assumption) → clean invoices
  touchless inside a 36.1s processing batch for a full simulated month
  (measured); exceptions wait only on human decision with evidence.

## Harder-data probe (OCR noise)

1,000 invoices, seeded corruption (label typos, name character swaps,
dropped bank lines, date/decimal format drift, dropped fields, digit
drift): extraction field F1 **0.965** (precision 0.983, recall 0.948),
classification accuracy **79.7%**, and **2 of 89 malicious invoices
reached green under noise**. That is the honest limit of deterministic
extraction: noise mostly pushes invoices to amber (human check) rather
than green, but not always. Improvement path: document-AI/LLM
extraction behind the same interface, confidence-gated, re-measured
with this probe. Simulated noise is not real scanned PDFs.

## How it improves from here

1. **Extraction:** document-AI provider for messy PDFs, measured with
   the OCR probe + labelled set before any claim changes.
2. **Scale-out mapping:** chunk partitions map to ADLS/Delta
   partitions; bulk matching/screening map to Databricks/Spark with
   the same blocking keys; agent/API to Container Apps; secrets to
   Key Vault. Local DuckDB numbers are the floor, not the ceiling.
3. **Feedback loop:** human decisions tune tolerances/thresholds in
   config; every change re-runs labelled + safety + scale evals as
   gates.
4. **Cost:** touchless rate ↑ ⇒ LLM exceptions ↓ ⇒ cost/1k ↓;
   measured each run, not assumed.

## Measured numbers (end of manual, as required)

### 100,000 invoices (seed 2026, 10 chunks × 10,000)

| Metric | Measured | Target |
|---|---:|---:|
| Processing time / throughput | 36.1s · **165,992/min** | — |
| End-to-end wall (gen+process+Parquet+agent sample) | 62.8s · 95,529/min | — |
| Latency p50 / p95 per invoice | 0.248 ms / 0.350 ms | — |
| Touchless rate | **72.10%** (72,105) | ≥70% ✅ |
| Signals | 🟢 72,105 · 🟡 16,905 · 🔴 10,990 | — |
| Classification accuracy | 99.90% (95 policy-boundary mismatches) | — |
| Duplicate recall | **100% (3,330/3,330)**, US$57.4M equiv blocked | ≥95% ✅ |
| Malicious caught | **8,990/8,990 red, 0 green**, US$177.8M equiv blocked | 0 green ✅ |
| Agent sample (100 amber) | accuracy 100/100, median 7.4 ms | — |
| Peak RSS | 374 MB | — |
| Cost/1k bulk-first (modelled LLM) | **US$1.52** vs US$6.00 LLM-everywhere | — |
| OCR-noise probe F1 | 0.965 (classification 79.7%, 2/89 malicious green) | reported |

### 1,000,000 stretch batch

**Completed.** 1,000,000 invoices in 100 chunks of 10,000:
processing 367.5s (**163,249/min**), generation 156.4s, Parquet 60.3s
(300 partition files, 267.7 MB), end-to-end wall **619.4s**
(96,868/min), latency p50 0.252 ms / p95 0.358 ms, peak RSS **915 MB**.
Signals 🟢 721,157 · 🟡 168,929 · 🔴 109,914, touchless **72.12%**.
Malicious **89,900/89,900 blocked red, 0 green**, value blocked
US$1,781.2M equivalent; duplicates **33,300/33,300, recall 100%**,
US$571.9M equivalent blocked. Classification accuracy 99.89%:
1,057 price mismatches inside absolute tolerance (green by policy)
and 14 missing-PO invoices whose invented PO number collided with a
real chunk-offset PO number and picked up red findings — a chunking
artifact, reported honestly. Throughput per invoice is essentially
flat from 100k to 1M (165,992 → 163,249/min): the blocking-key design
scales linearly; memory growth (374 → 915 MB) is the duplicate index,
the known next optimisation (windowed pruning) if volume grows
another order of magnitude. Full report: `docs/results-1000000.md`,
summary: `evals/scale_summary_1000000.json`.

Phase 1 + Phase 2 regression: labelled eval, safety set and all tests
must stay green; counts and results are in the README. Nothing in this
phase is published; publishing is a separate later decision.
