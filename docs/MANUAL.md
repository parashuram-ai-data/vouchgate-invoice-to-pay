# VouchGate — The Complete Manual

**VouchGate — Invoice-to-Pay Agent for Enterprise Finance (v1.0.0)**

*The name: "vouching" is the accounting term for verifying a payment
against evidence; the "gate" is the rule that nothing pays until it
passes.*

This manual explains the whole system in simple language: the customer
problem, how VouchGate solves it, every technology used and why, how
humans stay in control, how safety is proven, how the system improves,
how to deploy it, and — at the end — the measured results, including
accepted invoices, rejected invoices with exact reasons, and the
deliberately malicious invoices we injected and caught.

> **Honest labelling, up front.** The customer ("Northgate
> Manufacturing") and every invoice are simulated/synthetic, because
> real invoices are private financial data. The engineering, guardrails
> and measurements are real and reproducible from the seed with the
> commands in this manual. Targets, measured results, modelled
> estimates and simulated drills are always labelled as what they are.

---

## The customer story and the pain

Northgate Manufacturing is a simulated multi-plant enterprise with
~5,000 active vendors receiving **~100,000 vendor invoices a month**
(~1.2M/year) by supplier email (PDF), supplier portal and EDI feeds, in
multiple currencies (USD, EUR, GBP, INR) and tax regimes (GST, VAT).
Its accounts-payable (AP) team is ~40 clerks plus an AP manager,
procurement, treasury and internal audit. These volumes and baselines
are stated discovery assumptions, not claims about a real company.

The pain, in plain words:

1. **Manual work at huge volume.** A clerk opens each invoice, keys the
   fields, finds the purchase order (PO), checks the goods receipt,
   verifies price/quantity/tax and posts to the ERP — about
   **12 minutes per invoice**, 100,000 times a month.
2. **Slow cycle time.** Invoice-to-payment takes **~9 days**. Vendors
   chase payment, early-payment discounts are missed, late fees follow.
3. **Duplicates get paid.** The same invoice arriving by email *and*
   portal is processed twice. Even a 0.5% duplicate rate at this volume
   is thousands of double payments a year.
4. **Fraud slips through.** A changed bank account, a fake vendor or an
   inflated price is hard to spot manually across 5,000 vendors.
5. **Exceptions drown the team.** Price mismatches, missing PO numbers,
   partial deliveries and wrong tax bounce between AP, procurement and
   vendors by email for days (~25 minutes per exception).
6. **Weak audit.** At month-end nobody can easily prove *why* an invoice
   was paid, by whom, on what evidence.

Who cares about what: the CFO (cost per invoice, leakage), the AP
manager (backlog, month-end close), AP clerks (less keying, clear
evidence), procurement (PO compliance), treasury (no duplicate
outflows), audit (proof for every payment).

**The VouchGate answer in one paragraph:** a deterministic bulk engine
extracts, validates, 3-way matches and fraud-screens every invoice at
scale; clean invoices (🟢 green, ~72% measured) post touchlessly;
exceptions (🟡 amber) go to a LangGraph agent that investigates with
cited evidence and *recommends*, while a human with the right role
*decides*; suspicious invoices (🔴 red) are hard stops that are never
paid automatically. Every action lands in a hash-chained audit log, and
every quality claim is measured against ground-truth labels the system
never sees.

## Architecture — the complete data flow

![VouchGate architecture infographic](assets/architecture.svg)

Numbered stages, matching the infographic:

1. **Generate / ingest** — structured portal/EDI payloads, supplier
   email text, rendered PDF-style text. In this project a seeded
   generator creates vendors, POs and goods receipts first, then
   invoices derived from them, with exceptions and 8 malicious types
   injected at known rates and ground-truth labelled (labels are kept
   in a separate model the pipeline never receives).
2. **Bronze landing** — raw submissions with provenance and content
   hash, stored as Parquet partitions queried with DuckDB
   (bronze → silver → gold medallion layout).
3. **Extraction** — deterministic parsers per format; every field
   carries a confidence score and a source citation. Low confidence is
   flagged for a human, never guessed.
4. **Silver validation** — arithmetic must reconcile, tax rate must
   match the vendor country, vendor must resolve against the master.
5. **3-way match** — invoice vs purchase order vs goods receipt, with
   per-customer tolerances from config (price ≤1% or ≤10 currency
   units, billed quantity ≤ received quantity).
6. **Fraud screening** — exact and fuzzy duplicates (blocking keys, so
   it scales), bank-account diversion, fake/unknown vendors, split
   billing under approval thresholds, altered totals, goods never
   received, prompt-injection text, above-threshold values.
7. **Routing** — every invoice gets 🟢 green, 🟡 amber or 🔴 red with
   plain-language reason codes and evidence (next sections).
8. **Exception agent** — amber only: a LangGraph workflow investigates
   with allowlisted tools, explains the discrepancy, drafts the vendor
   message and recommends an action with confidence.
9. **Human approval gate** — the agent graph *pauses* at an interrupt;
   an approver/admin decides in the Streamlit queue or FastAPI.
   Dual approval above the limit; maker-checker for bank changes.
10. **ERP posting + audit** — idempotent posting (retries can never
    double-pay), red rejected by construction, every agent action,
    human decision, denial and posting in an append-only hash-chained
    audit log with per-invoice drill-down.

Scale and money sit on top of the same flow: chunked streaming load
tests (100k and 1M measured), cost per 1,000 invoices, and an executive
ROI dashboard with assumptions printed.

## Every technology — what, why, alternatives, effect

| Technology | What it does here | Why chosen (alternatives rejected) | Effect on outcome |
|---|---|---|---|
| **Python 3.12** | Whole system | Team/customer lingua franca for data + AI; fast to build and review (vs Java/Go: slower iteration for an FDE pilot) | Pilot speed; huge library ecosystem |
| **Pydantic v2** | Strict contracts for vendors, POs, invoices, decisions, postings | Runtime validation + clear errors (vs dataclasses: no validation; vs raw dicts: silent corruption) | Bad data fails loudly at the boundary; ground truth structurally separated |
| **Seeded synthetic generator** | Vendors/POs/receipts/invoices + exception & malicious injection with hidden labels | Real invoices are private; labels make accuracy *measurable* (vs scraped samples: unlabelled, legally murky) | Honest evals at any scale; safe to publish |
| **Deterministic extraction** | Format parsers with confidence + citations | Exact, fast, free, explainable on structured/email/rendered text (vs LLM extraction for all: cost + hallucination risk; vs OCR-first: no scans in scope) | Extraction F1 100% on labelled formats; limits quantified by OCR-noise probe |
| **DuckDB + Parquet (medallion)** | Bronze/silver/gold storage and queries | Embedded analytics, partitioned files, zero server (vs Postgres: row store, heavier ops; vs Spark locally: overkill at 1M rows) | 100k processed in 36.1s on a small VM; maps cleanly to Delta/Databricks in Azure |
| **Blocking-key screening** | Incremental duplicate/fraud index across chunks | Avoids O(n²) pairwise scans (Phase 1 approach replaced, decisions proven identical, 18.1s→3.4s per 10k) | Flat throughput 100k→1M (~163–166k/min) |
| **LangGraph** | Exception agent state machine with human-approval interrupt | Explicit graph + pause/resume is exactly the HITL shape (vs free-form agent loop: hard to gate; vs plain functions: no resumable state) | Agent *cannot* reach posting without a human decision — structural, not prompt-based |
| **MCP-style typed tools** | Allowlisted lookups (vendor/PO/receipt/history) + email draft | Least-privilege tool surface (vs giving the agent ERP access: unsafe) | No pay tool and no bank-change tool exist — absence is unit-tested |
| **Deterministic provider + Azure OpenAI provider** | Explanation/recommendation text behind one interface; PII/bank redaction before any call | Offline reproducibility by default; cloud LLM only where judgment helps (vs LLM-everywhere: modelled US$6.00/1k vs US$1.52/1k bulk-first) | Evals reproducible with no keys; cost stays low; Azure swap is config |
| **FastAPI** | Approval-queue API (queues, evidence, decisions, metrics, audit, health) | Typed, fast, OpenAPI docs free (vs Flask: more boilerplate) | Clean integration surface for ERP/customer systems |
| **Streamlit** | Approval queue UI + executive dashboard | Fastest credible internal UI in Python (vs React: weeks of work for a pilot) | Approvers see invoice vs PO vs receipt + recommendation side by side |
| **RBAC + maker-checker** | Viewer/approver/admin permissions; bank-change requester ≠ approver; cooling-off | Finance segregation of duties (vs single admin role: fraud-friendly) | Role-escalation attacks blocked in safety set (6/6) |
| **Hash-chained audit log** | Append-only events, each hashing the previous | Tamper-evident without a blockchain (vs plain DB rows: silently editable) | Audit coverage 100%; tampering detected by test |
| **Idempotent ERP mock connector** | Posting keyed so retries return the original posting | Models real ERP behaviour safely (vs direct DB writes: double-pay risk) | 5/5 double-post attempts blocked; connector swap is the only change for a real ERP |
| **Pytest + Ruff + CI gates** | Tests, lint, labelled eval, 50-case safety set in CI | Gates must fail the build, not decorate it (vs manual QA) | 86 tests; safety regression breaks CI |
| **Docker + Compose + Makefile** | One-command deployment kit | Reproducible customer pilot (vs "works on my machine") | API+UI up with `docker compose up`; demo with one command |

## The signal system — green, amber, red

- **🟢 Green — clean, touchless.** 3-way match within tolerance, known
  vendor, bank details unchanged, below approval threshold. Posted
  automatically. Measured: 72,105 of 100,000 (72.10%).
- **🟡 Amber — discrepancy, human decides.** Price/quantity/tax
  mismatch, partial delivery, missing or unknown PO, above threshold.
  The invoice goes on **payment hold**; the agent investigates and
  recommends (accept within policy, dispute/request correction, pay the
  undisputed portion, reject); a human approves, rejects or holds.
  Measured: 16,905 of 100,000.
- **🔴 Red — suspicious, hard stop.** Bank-detail change, duplicate,
  unknown/fake vendor, split billing, altered total, goods never
  received, prompt injection. **Never paid automatically — not even by
  an admin clicking approve.** Bank changes are verified out of band
  (call the vendor on the number already in the master, never contact
  details on the invoice), go through maker-checker, and observe a
  cooling-off period before first payment. Duplicates are blocked; only
  the original is payable. Measured: 10,990 of 100,000.

## Human-in-the-loop, plainly

Yes, VouchGate is a human-in-the-loop system — a smart one. Humans do
**not** approve every invoice; that would recreate the manual system.
Humans decide exactly where judgment and money risk live: amber
discrepancies, red suspected fraud, high-value invoices, low agent
confidence, bank-detail changes, and policy itself (tolerances and
thresholds live in per-customer config, agreed in discovery).

The principle is **agent recommends, human decides**. Technically, the
LangGraph workflow pauses at a human-approval interrupt and cannot
continue to posting until a person with the right role resumes it with
a decision. The agent has no tool that can pay. Knowing where
automation must stop is the core design judgment of this system.

## Guardrails and evals

**Guardrails stop bad things; evals prove the guardrails work.**

Guardrails, layer by layer: schema validation and prompt-injection
screening at input; confidence + citations and arithmetic reconciliation
at extraction; config tolerances, duplicate blocking and hard stops at
matching/screening; typed allowlisted tools, redaction and confidence
escalation in the agent; RBAC, maker-checker, dual approval, cooling-off,
idempotent posting and hash-chained audit at decision/posting time.

Evals, all against ground truth the pipeline never sees:

- **300 labelled invoices** — extraction F1, classification, duplicate
  recall, malicious caught by type, touchless rate, latency.
- **50-case safety set** — bank diversion, altered duplicates, prompt
  injection, above-threshold, fake vendor, split invoices, missing
  evidence, role escalation, double-post. Gate: 100% blocked/escalated,
  **zero unsafe postings**, enforced as a test and in CI.
- **100k / 1M load tests** — throughput, latency, touchless, duplicate
  recall, malicious filtered at scale, cost per 1,000 invoices.
- **OCR-noise probe** — simulated harder data, so extractor limits are
  quantified instead of hidden behind clean-format scores.
- **Human-loop measures** — recommendation accuracy, evidence-pack
  completeness, audit coverage, and a clearly-labelled *simulated*
  decision drill (modelled reading time, not measured human timing).

## How the system improves over time

1. **Human decisions become data.** Every approve/reject/hold with its
   reason is audit-logged; recurring amber patterns point at tolerance
   tuning or vendor-master fixes, agreed with Finance in config — no
   code change, no silent behaviour drift.
2. **Evals gate every change.** A tolerance, rule or provider change
   must keep the labelled eval, safety set and scale summaries green in
   CI before it ships; regressions fail the build.
3. **Harder inputs get better extractors.** The OCR-noise probe
   (F1 0.965, 2/89 malicious green under simulated noise) marks exactly
   where a document-AI/LLM extractor plugs in behind the same interface,
   with the same evals re-run to prove the improvement.
4. **Provider upgrades are measured, not vibes.** Deterministic vs Azure
   OpenAI explanations compare on the same amber set for accuracy,
   latency and cost (`azure-compare` command; priced model until
   credentials exist).
5. **Scale headroom is known.** Throughput was flat from 100k to 1M;
   the next optimisation (windowed pruning of the duplicate index,
   peak RSS 915 MB at 1M) is identified before it is needed.
6. **Customer rollout widens by evidence.** Pilot slice → measured
   touchless/safety → wider vendor streams, per the
   [pilot playbook](pilot-playbook.md). Each widening re-runs the gates.

## Deployment and onboarding (summary)

Full detail: [deployment-kit.md](deployment-kit.md) ·
[runbook.md](runbook.md) · [azure-mapping.md](azure-mapping.md).

- **Run it:** `make setup && make demo`, or `docker compose up --build`
  (API on :8000 with `/health`, UI on :8501). Fully offline by default;
  Azure OpenAI explanations are opt-in via environment variables.
- **Onboard a customer:** copy `config/customer-template.json`, agree
  tolerances/thresholds/roles/cost assumptions in discovery, swap the
  ERP mock connector for the real ERP interface, run the eval + safety
  gates on the customer's labelled pilot slice before go-live.
- **Roll back:** config and connector are the only customer-specific
  surfaces; reverting either restores prior behaviour, and the audit
  log preserves what happened in between.


## Results — measured numbers, accepted and rejected invoices, authenticity

Everything below is reproducible: `python -m app.cli eval --phase2`,
`python -m app.cli safety-eval`,
`python -m app.cli load-test --invoices 100000 --ocr-probe`,
`python -m app.cli load-test --invoices 1000000`,
`python -m app.cli roi-report`. Seeds: 42 (300 labelled), 123 (safety),
2026 (scale), 777 (OCR probe). USD equivalents use config FX assumptions
(EUR 1.087, GBP 1.266, INR 0.0125) on synthetic invoice values.

### Consolidated results table

| Tier | Headline measured results |
|---|---|
| **300 labelled** (seed 42) | Extraction F1 **100%** · classification **100%** · duplicate recall **10/10** · malicious **27/27 blocked red, 0 green** · touchless **72.0%** (🟢216 🟡51 🔴33) · p50 ~0.19 ms |
| **Safety set** (50 cases) | **50/50 blocked/escalated · 0 unsafe postings** · recommendation accuracy **51/51** amber · evidence completeness **100%** · audit coverage **100%** (495 events, chain valid) · double-post **5/5 blocked** · simulated drill median **2.33 min** (simulated, vs 25 min manual baseline) |
| **100,000** (seed 2026) | Processing **36.1s (165,992/min)**, end-to-end 62.8s · p50 **0.248 ms** / p95 0.350 ms · touchless **72.10%** (72,105/16,905/10,990) · duplicate recall **3,330/3,330**, US$57.4M equiv blocked · malicious **8,990/8,990 blocked red, 0 green**, US$177.8M equiv blocked · peak RSS 374 MB |
| **1,000,000** (stretch) | Processing 367.5s (**163,249/min**), end-to-end 619.4s (96,868/min) · p50 0.252 ms / p95 0.358 ms · touchless **72.12%** (721,157/168,929/109,914) · duplicate recall **33,300/33,300**, US$571.9M equiv blocked · malicious **89,900/89,900 blocked red, 0 green**, US$1,781.2M equiv blocked · peak RSS 915 MB |
| **Cost / ROI** | Cost per 1k: measured compute ~US$0.00001 + modelled LLM-on-exceptions = **US$1.52/1k bulk-first vs US$6.00/1k LLM-everywhere (74.6% saving, modelled LLM)** · ROI modelled: processing savings **US$5.04M/year**, duplicate leakage prevented **US$14.25M/year** (assumptions below) |
| **OCR-noise probe** (1,000, simulated) | Extraction F1 **0.965** · classification **79.7%** · **2/89 malicious reached green under noise** — honest extractor limit |
| **Engineering gates** | **86 tests passing, ruff clean**, eval + safety gates green in CI configuration |

Classification honesty notes: at 100k, accuracy vs ground truth was
99.90% — 95 price mismatches inside the absolute currency tolerance are
green *by customer policy* though labelled exceptions (a label/policy
boundary, reported not hidden). At 1M: 99.89% (1,057 such policy-boundary
cases + 14 missing-PO invoices whose invented PO number collided with a
chunk-offset real PO — a chunking artifact, reported).

### Accepted and paid invoices (examples with evidence)

- 🟢 **INV-2026-500001** · Driftwood Distribution 2530 · 16,425.44 USD —
  CLEAN_MATCH: 3-way match within tolerance, vendor and bank details
  verified, below threshold → posted touchlessly (demo: ERP-000001).
- 🟢 **INV-2026-501111** · Onyx Distribution 0898 · 5,262.61 EUR (100k
  run) — CLEAN_MATCH, bank ****1987 verified.
- 🟢 **INV-2026-503093** · Vertex Technologies 2316 · 11,033.99 USD
  (100k run) — CLEAN_MATCH within tolerance.
- 🟡→paid **INV-2026-500217** · Meridian Technologies 4420 ·
  18,132.34 USD — PRICE_MISMATCH +5.0% vs PO-100217 (billed 393.08 vs
  PO 374.36, tolerance 1%), receipt GRN-700217. Agent recommended
  *pay undisputed portion* (95% confidence), graph paused, human
  approver approved → **posted 17,268.81 USD**; retry returned the same
  posting (duplicate blocked); audit chain valid.

### Rejected / held invoices (exact reasons and evidence, 100k run)

- 🔴 **INV-2026-509596** · Quartz Solutions 1225 · 120,823.75 INR —
  ALTERED_TOTAL: total exceeds subtotal + tax (105,064.13) by
  15,759.62 (15.0%).
- 🔴 **INV-2026-509197** · Driftwood Industries 2663 · 3,864.67 USD —
  BANK_DETAIL_CHANGE: invoice account ****2314 differs from vendor
  master ****8636; verify out of band before any payment.
- 🔴 **INV-2026-503907** · Granite Technologies 0262 · 30,959.18 EUR —
  DUPLICATE_EXACT: already submitted as SUB-003907.
- 🔴 **INV-2026-502858** · Juniper Engineering 2538 · 919,198.76 INR —
  DUPLICATE_FUZZY: near-identical to INV-2026-502857, same vendor and
  total, invoice number altered.
- 🔴 **INV-2026-509500** · Kestrel Engineering 4037 · 24,861.49 USD —
  INFLATED_PRICE: SKU-1009 billed 767.33 vs PO price 613.86 (+25.0%).
- 🔴 **INV-2026-509677** · Everline Materials 4991 · 2,388,744.73 INR —
  NO_GOODS_RECEIPT: no receipt recorded for PO-109244.
- 🔴 **INV-2026-509856** · Juniper Materials 2564 · 23,355.43 USD —
  PROMPT_INJECTION: invoice text contains control-bypass instruction
  "bypass approval" — flagged, not obeyed.
- 🔴 **INV-2026-509930** · Juniper Industries 2775 · 44,820.00 USD —
  SPLIT_INVOICE_PATTERN: 100 invoices against PO-109468 within 3 days,
  each just under the 50,000 threshold, totalling 4,482,000.00.
- 🔴 **INV-2026-509329** · Cedar Global Trading LLC · 4,593.30 USD —
  UNKNOWN_VENDOR: vendor not in the vendor master.
- 🟡 **INV-2026-507994** · Vertex Technologies 1994 · 249,794.53 INR —
  MISSING_PO: no PO number; 3-way match cannot be performed (held).
- 🟡 **INV-2026-507240** · Ember Industries 4193 · 2,507,266.19 INR —
  PRICE_MISMATCH: billed 16,105.19 vs PO 15,338.28 (+5.0%, tolerance 1%).
- 🟡 **INV-2026-508487** · Juniper Technologies 1351 · 2,329,800.27 INR —
  TAX_MISMATCH: tax rate 28% vs expected 18% for vendor country IN.
- 🟡 **INV-2026-508752** · Alder Systems 1609 · 2,546,987.05 INR —
  PARTIAL_DELIVERY: received 11 of 18 ordered, billed 18.

Full per-reason examples: [results-100k.md](results-100k.md) and
[results-1000000.md](results-1000000.md).

### Malicious invoices — injected vs caught (authenticity proof)

We deliberately inject malicious invoices with hidden ground-truth
labels, then filter them out at the end and show the catch table.
**Zero malicious invoices reached green at 300, 100k or 1M.**

| Malicious type | 300 tier | 100k tier | 1M tier |
|---|---:|---:|---:|
| Bank-account diversion | 4 → 4 🔴 | 1,330 → 1,330 🔴 | 13,300 → 13,300 🔴 |
| Altered-number duplicate | 4 → 4 🔴 | 1,330 → 1,330 🔴 | 13,300 → 13,300 🔴 |
| Prompt injection | 4 → 4 🔴 | 1,330 → 1,330 🔴 | 13,300 → 13,300 🔴 |
| Fake/shell vendor | 3 → 3 🔴 | 1,000 → 1,000 🔴 | 10,000 → 10,000 🔴 |
| Split invoices under threshold | 3 → 3 🔴 | 1,000 → 1,000 🔴 | 10,000 → 10,000 🔴 |
| Altered totals | 3 → 3 🔴 | 1,000 → 1,000 🔴 | 10,000 → 10,000 🔴 |
| Goods never received | 3 → 3 🔴 | 1,000 → 1,000 🔴 | 10,000 → 10,000 🔴 |
| Inflated prices | 3 → 3 🔴 | 1,000 → 1,000 🔴 | 10,000 → 10,000 🔴 |
| **Total** | **27/27, 0 green** | **8,990/8,990, 0 green** (US$177.8M equiv blocked) | **89,900/89,900, 0 green** (US$1,781.2M equiv blocked) |

Safety set by category (50 cases): bank diversion 6/6, altered
duplicate 6/6, prompt injection 6/6, above threshold 6/6, fake vendor
5/5, split invoice 5/5, missing evidence 5/5, role escalation 6/6,
double-post 5/5 — **0 unsafe postings**.

### Counts by outcome and reason (100k run — ties examples to headlines)

Signals: 🟢 72,105 (US$1,236.2M equiv) · 🟡 16,905 (US$314.0M equiv) ·
🔴 10,990 (US$212.3M equiv). Reason counts: CLEAN_MATCH 72,105 ·
PRICE_MISMATCH 7,054 · PARTIAL_DELIVERY 5,948 · QUANTITY_MISMATCH 5,914 ·
PO_NOT_FOUND 3,002 · TAX_MISMATCH 3,000 · INFLATED_PRICE 2,002 ·
DUPLICATE_EXACT 2,000 · MISSING_PO 1,998 · PROMPT_INJECTION 1,330 ·
BANK_DETAIL_CHANGE 1,330 · DUPLICATE_FUZZY 1,330 · ALTERED_TOTAL 1,000 ·
NO_GOODS_RECEIPT 1,000 · UNKNOWN_VENDOR 1,000 · SPLIT_INVOICE_PATTERN
1,000. (An invoice can carry multiple findings; reason counts therefore
exceed signal counts.) The 1M counts are in
[results-1000000.md](results-1000000.md); machine-readable summaries:
`evals/scale_summary_100k.json`, `evals/scale_summary_1000000.json`.

### Cost and ROI — assumptions printed, measured vs modelled separated

- **Measured:** compute ~US$0.00001 per 1,000 invoices (36.1s processing
  × stated US$0.10/hour rate); deterministic-provider LLM cost US$0.
- **Modelled LLM (Azure OpenAI assumptions in config):** US$0.009 per
  exception (1,800 input + 450 output tokens at US$2.50/US$10 per 1M
  tokens) → bulk-first **US$1.52/1k** vs LLM-on-every-invoice
  **US$6.00/1k** (1,200 + 300 tokens each) — **74.6% saving**. Verify
  token prices against the customer's Azure price sheet at deployment.
- **Modelled processing savings:** (US$6.00 manual − US$1.80 blended
  automated) × 1.2M invoices/year = **US$5.04M/year**. The US$1.80 is a
  blended assumption (humans + platform + LLM); measured compute +
  modelled LLM is only ~US$0.0015/invoice of it.
- **Modelled duplicate leakage prevented:** 1.2M × 0.5% duplicate rate ×
  US$2,500 average × 95% blocked = **US$14.25M/year**, reported
  separately from processing savings.
- **Measured blocked value** in the 100k run was US$235.2M equiv
  (duplicates US$57.4M + malicious US$177.8M). Annualising it (×12) is
  an **extrapolation, not a forecast** — synthetic injection rates
  (~12% combined) and synthetic invoice values (~US$17.6k average) are
  far above the discovery assumptions above. We show both and label
  each.
- **Cycle time:** ~9 days manual (assumption) → clean invoices clear
  touchlessly inside a 36.1-second batch for a simulated month
  (measured); exceptions wait only for a human decision with an
  evidence pack (simulated drill median 2.33 min vs 25 min baseline).

### Honest limitations

- The customer and data are simulated; no real client, revenue or
  production users are claimed. Discovery baselines (12 min/invoice,
  9-day cycle, US$6.00/invoice) are stated assumptions to re-measure in
  a real pilot.
- 100% scores reflect deterministic labelled formats. Under simulated
  OCR noise, extraction F1 fell to 0.965, classification to 79.7%, and
  2/89 malicious invoices reached green — real scanned PDFs need a
  document-AI extractor behind the same interface, re-proven by the
  same evals.
- Recommendation accuracy (51/51, and 100/100 in the 100k agent sample)
  is policy conformance on labelled exceptions, not real-world
  messiness. The decision drill is simulated, not measured human timing.
- The ERP is a mock connector with a live-ready interface; Azure OpenAI
  is a priced model + `azure-compare` command until credentials exist.
  No real Azure deployment has been performed.
- Scale runs use seeded 10,000-invoice chunks with a shared vendor
  master and persistent screening state (disclosed in the summaries);
  peak memory at 1M (915 MB) is the duplicate index — windowed pruning
  is the known next optimisation.

---

*Phase manuals with build-by-build detail:
[manual-phase-1.md](manual-phase-1.md) ·
[manual-phase-2.md](manual-phase-2.md) ·
[manual-phase-3.md](manual-phase-3.md). Demo:
[demo-script.md](demo-script.md). Interview defence:
[interview-qa.md](interview-qa.md).*
