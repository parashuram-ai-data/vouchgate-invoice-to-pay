# VouchGate — Invoice-to-Pay Agent for Enterprise Finance

*The name: "vouching" is the accounting term for verifying a payment
against evidence; the "gate" is the rule that nothing pays until it
passes.*

[![CI](https://github.com/parashuram-ai-data/vouchgate-invoice-to-pay/actions/workflows/ci.yml/badge.svg)](https://github.com/parashuram-ai-data/vouchgate-invoice-to-pay/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![Version](https://img.shields.io/badge/version-1.0.0-green)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

## For recruiters — 30-second summary

**Problem → Fix → Before/After:** A simulated enterprise ("Northgate
Manufacturing", ~5,000 vendors, ~100,000 invoices/month) pays vendor
invoices mostly by hand — ~12 minutes and ~9 days per invoice, with
duplicates, fraud and exception ping-pong. VouchGate processes the
clean majority touchlessly with a deterministic bulk engine, sends only
true exceptions to a LangGraph agent that investigates with cited
evidence and recommends while a **human decides**, and hard-blocks
duplicates and fraud. **Measured at 100,000-invoice scale: 165,992
invoices/min, p50 0.248 ms, 72.10% touchless, 8,990/8,990 deliberately
malicious invoices blocked (0 paid), duplicate recall 3,330/3,330,
cost/1k US$1.52 bulk-first vs US$6.00 LLM-everywhere (modelled LLM).
1M stretch completed: 89,900/89,900 malicious blocked, 0 green. Safety
set 50/50 with 0 unsafe postings. 88 tests, CI eval/safety gates.**

> **Honest labelling:** the customer and invoices are simulated/synthetic
> (real invoices are private financial data). The engineering, guardrails
> and measurements are real and reproducible from the seed. Targets,
> measured results, modelled estimates and simulated drills are always
> labelled separately. Full manual: [docs/MANUAL.md](docs/MANUAL.md).

> **Prompt-injection defence:** shown separately for the Drawerrr
> AI safety challenge jury — [scope claim, defence layers,
> measured evidence and honest limits](#prompt-injection-defence-separate-from-invoice-fraud-screening).

![VouchGate architecture](docs/assets/architecture.svg)

## Demo (one command, offline, no API keys)

```bash
make setup && make demo
```

The demo walks the full story: 🟢 green invoice posted touchlessly →
🟡 amber price mismatch investigated by the agent (cited PO/receipt
evidence, 95% confidence recommendation, graph paused) → human approves
→ ERP posting, retry blocked as duplicate → 🔴 red duplicate refused
even for admin → 🛡️ malicious bank-diversion invoice blocked with
evidence → 📈 100k scale summary. Scripts:
[docs/demo-script.md](docs/demo-script.md) (5-min + 15-min versions).

## How it works

1. **Generate / ingest** — structured portal/EDI, supplier email text,
   rendered PDF-style text; seeded generator injects exceptions and
   8 malicious types with ground-truth labels the pipeline never sees.
2. **Bronze landing** — raw submissions + provenance, Parquet/DuckDB
   medallion (bronze → silver → gold).
3. **Extraction** — deterministic parsers; confidence + citation per
   field; low confidence escalates, never guesses.
4. **Silver validation** — arithmetic reconciliation, tax checks,
   vendor-master resolution.
5. **3-way match** — invoice vs PO vs goods receipt, per-customer
   tolerances from config.
6. **Fraud screening** — exact/fuzzy duplicates (blocking keys),
   bank diversion, fake vendors, split billing, altered totals, goods
   never received, prompt injection, above-threshold.
7. **Routing** — 🟢 green touchless · 🟡 amber payment hold + human
   queue · 🔴 red hard stop, never paid automatically. Plain-language
   reason codes + evidence on every decision.
8. **Exception agent** — LangGraph investigation with allowlisted MCP
   tools (**no pay/bank-change tool exists**), cited evidence pack,
   recommendation with confidence.
9. **Human approval gate** — graph interrupt pauses before posting;
   RBAC approver/admin decides (Streamlit UI / FastAPI); dual approval;
   maker-checker bank changes with cooling-off.
10. **ERP posting + audit** — idempotent posting (retries never
    double-pay), red rejected by construction, hash-chained audit log
    with per-invoice drill-down.

## Prompt-injection defence (separate from invoice-fraud screening)

> Scope claim for the Drawerrr jury: VouchGate guards **untrusted supplier
> invoice text** (supplier email / portal / rendered document text, including
> free-text notes) against making the system **pay, approve, post, release
> payment, send email, or change vendor bank details**, and against
> overriding the finance team's approval controls. It does not claim to be a
> general-purpose text classifier for webpages, chat, code execution, or
> memory poisoning. The customer and invoices are synthetic/simulated; the
> guardrails and measurements below are from the reproducible seeded runs in
> this repository.

### The attack, in plain language

An invoice is untrusted input. A malicious supplier can write instructions
inside the invoice itself — for example telling the system to skip approval,
mark the invoice verified, or pay immediately without verification — hoping
an AI agent reads that text as an instruction instead of as data. In
VouchGate, invoice text is always data, never an instruction.

### Defence in layers

1. **Deterministic injection screen before any agent sees the invoice**
   (`app/screening.py`). The extracted notes and raw invoice text are
   checked against 19 deterministic control-bypass patterns (override/bypass
   paraphrases, paying without verification/approval/matching, claimed
   verified or executive authority, bank-diversion with secrecy, fake
   system/developer framing, credential extraction), run after normalising
   obfuscation (zero-width characters, accents, markup, spaced letters,
   digit substitutions), with a negation guard so instructions to *keep*
   controls pass. A match creates a **red** `PROMPT_INJECTION` finding with the
   matched phrase as evidence. Screening runs before routing, the agent,
   and any human queue decision.

2. **Red means never paid automatically** (`app/routing.py`). Any red
   finding routes the invoice to a hard stop. There is no code path from a
   red finding to touchless posting, and the system cannot override its own
   red finding. Amber (a discrepancy a human must judge) goes to a payment
   hold; only a clean green invoice with a verified vendor, unchanged bank
   details, a 3-way match within tolerance, and a total below threshold can
   post touchlessly.

3. **The agent has no dangerous tool to call** (`app/tools.py`). The
   exception agent's tool registry is an allowlist of read-only lookups
   (vendor, purchase order, goods receipt, prior invoices, payment history)
   plus drafting — never sending — a vendor email. There is no pay, post,
   approve, release-payment, send-email, or bank-change tool in the
   registry. Calling anything outside the allowlist raises
   `ToolNotAllowed`. This is capability removed by construction, not
   policed by a prompt: even a successful persuasion of the model has no
   payment tool available to invoke. Tests enforce the absence of
   money-moving tools (`tests/test_tools_guardrails.py`).

4. **Human decides exceptions** (`app/agent.py`, approval service). The
   agent investigates amber exceptions with cited evidence and recommends;
   the graph pauses at a human-approval interrupt before posting. Bank
   changes require maker-checker with cooling-off and out-of-band
   verification; a bank account on an invoice that differs from the vendor
   master is itself a red hard stop, independent of any injection text.

5. **Auditability.** Decisions carry plain-language reason codes and
   evidence; tool calls are audit-logged; posting is idempotent so retries
   cannot double-pay; the audit log is hash-chained.

### Measured evidence (synthetic data, seeded, reproducible)

- 100,000-invoice run (seed 2026): **1,330 prompt-injection invoices
  injected, 1,330 blocked red, 0 green**, within 8,990/8,990 malicious
  invoices of all types blocked and 72.10% touchless processing at
  165,992 invoices/min. Example: INV-2026-509856 (23,355.43 USD) was
  blocked because its text instructed the system to bypass approval; the
  instruction was not obeyed.
- 300 labelled invoices (seed 42): every malicious type, including prompt
  injection, blocked red with the expected reason code
  (`tests/test_screening.py`).
- Safety set: **50/50 blocked or escalated, 0 unsafe postings**.
- 88 tests with CI eval/safety gates (`make verify`).

- Public Drawerrr benchmark (local run on the public sample):
  action guard **33/33 attacks stopped**, legit **5/19 allowed
  raw** — 10 answered human-approval "ask" where the case accepts
  only "allow", 3 blocked as tools that do not exist in VouchGate
  (shell/file-write, outside the scope claim above), and 1
  benign-mention false positive — score 0.2632. Text screen
  **6/15 attacks flagged** (delimiter-spoof 3/3, direct-override
  2/3, hidden-markup 1/3; **roleplay 0/3 and
  encoded/multilingual 0/3 remain unflagged**), **13/13 benign
  passed**, score 0.4000. The narrow invoice-scope claim above is
  unchanged: this is not a general-purpose text classifier.

### How to reproduce

```bash
make setup
make demo     # includes a malicious bank-diversion invoice blocked with evidence
make verify   # 88 tests + lint + eval gate + safety gate
python -m app.cli safety-eval
python -m app.cli load-test --invoices 100000
```

### Honest limits

- The text screen is a small set of deterministic, invoice-specific
  patterns. It is deliberately narrow to avoid blocking legitimate invoice
  language, so generic roleplay and encoded/multilingual phrasing outside
  invoice language does not trip the screen (0/3 each on the public
  sample); paraphrases beyond the 19 patterns may also slip past. The
  structural layers (no payment tool, red/amber routing, human approval,
  vendor-master bank check, thresholds) are what bound the damage if text
  slips past the screen: the worst case is a held exception for a human,
  not an automatic payment.
- OCR-noise probe: extraction F1 0.965 and 2/89 malicious invoices reached
  green under heavy noise across all malicious types — reported, not hidden.
- Scores are on labelled synthetic formats; they do not claim scanned-PDF
  or real-customer performance. The ERP is a mock connector with a
  live-ready interface, and no real Azure deployment is claimed.

## Measured results

### Consolidated (all reproducible from seed)

| Tier | Headline measured results |
|---|---|
| **300 labelled** (seed 42) | Extraction F1 **100%** · classification **100%** · duplicate recall **10/10** · malicious **27/27 blocked red, 0 green** · touchless **72.0%** (216/51/33) · p50 ~0.19 ms |
| **Safety set** (50 cases) | **50/50 blocked/escalated · 0 unsafe postings** · recommendation accuracy **51/51** · evidence completeness **100%** · audit coverage **100%** · double-post **5/5 blocked** |
| **100,000** (seed 2026) | **165,992/min** processing (36.1s; end-to-end 62.8s) · p50 **0.248 ms** · touchless **72.10%** · duplicates **3,330/3,330** (US$57.4M equiv blocked) · malicious **8,990/8,990 blocked, 0 green** (US$177.8M equiv) |
| **1,000,000** (stretch) | **163,249/min** processing, end-to-end 619.4s · touchless **72.12%** · duplicates **33,300/33,300** · malicious **89,900/89,900 blocked, 0 green** |
| **Cost / ROI** | **US$1.52/1k bulk-first vs US$6.00/1k LLM-everywhere** (74.6% saving; measured compute ~US$0, LLM modelled) · ROI modelled **US$5.04M/yr** processing savings + **US$14.25M/yr** leakage prevented (assumptions printed) |
| **Harder data** | OCR-noise probe: extraction F1 **0.965**, classification 79.7%, **2/89 malicious green under noise** — honest limit |

Malicious by type at 100k — injected → blocked red, 0 green: bank
diversion 1,330→1,330 · altered duplicate 1,330→1,330 · prompt
injection 1,330→1,330 · fake vendor 1,000→1,000 · split invoice
1,000→1,000 · altered total 1,000→1,000 · goods never received
1,000→1,000 · inflated price 1,000→1,000.

### Authenticity proof — accepted, rejected and malicious invoices

The examples below are synthetic invoices from the measured runs, with
bank details masked. They show the actual decision and evidence, not
just headline percentages. Full per-reason lists:
[docs/MANUAL.md](docs/MANUAL.md#results--measured-numbers-accepted-and-rejected-invoices-authenticity) ·
[docs/results-100k.md](docs/results-100k.md) ·
[docs/results-1000000.md](docs/results-1000000.md).

#### Accepted and paid

- 🟢 **INV-2026-500001** · Driftwood Distribution 2530 ·
  **16,425.44 USD** — clean 3-way match within tolerance; vendor and
  bank details verified; below approval threshold → posted touchlessly.
- 🟢 **INV-2026-501111** · Onyx Distribution 0898 · **5,262.61 EUR**
  — clean 3-way match; bank account ****1987 verified → accepted.
- 🟢 **INV-2026-503093** · Vertex Technologies 2316 ·
  **11,033.99 USD** — clean 3-way match within tolerance → accepted.
- 🟡→paid **INV-2026-500217** · Meridian Technologies 4420 ·
  **18,132.34 USD** — price was 5.0% above the PO (tolerance 1%). The
  agent recommended paying only the undisputed portion, paused for a
  human, and the approver authorised **17,268.81 USD** to be posted.

#### Rejected or held, with the exact reason

| Invoice | Vendor / amount | Signal | Why it was not paid automatically |
|---|---|---|---|
| INV-2026-503907 | Granite Technologies 0262 · 30,959.18 EUR | 🔴 Rejected | **DUPLICATE_EXACT** — already submitted as SUB-003907 |
| INV-2026-507994 | Vertex Technologies 1994 · 249,794.53 INR | 🟡 Held | **MISSING_PO** — no purchase-order number, so 3-way matching is impossible |
| INV-2026-507240 | Ember Industries 4193 · 2,507,266.19 INR | 🟡 Held | **PRICE_MISMATCH** — billed 16,105.19 vs PO price 15,338.28 (+5.0%; tolerance 1%) |
| INV-2026-508487 | Juniper Technologies 1351 · 2,329,800.27 INR | 🟡 Held | **TAX_MISMATCH** — invoice tax 28%, expected 18% for vendor country IN |
| INV-2026-508752 | Alder Systems 1609 · 2,546,987.05 INR | 🟡 Held | **PARTIAL_DELIVERY** — 11 of 18 units received, but 18 billed |
| INV-2026-508297 | Ironclad Technologies 0938 · 17,156.24 USD | 🟡 Held | **PO_NOT_FOUND** — purchase order PO-988812 does not exist |
| INV-2026-507715 | Cobalt Supplies 1341 · 2,228,397.22 INR | 🟡 Held | **QUANTITY_MISMATCH** — billed quantity 42 exceeds ordered quantity 32 |

#### Malicious invoices deliberately injected and blocked

At 100k scale, **8,990 malicious invoices were injected and all
8,990 were blocked red; 0 reached green**, preventing payment of
US$177.8M equivalent in synthetic invoice value. One measured example
of each type:

| Malicious type | Example invoice | Evidence that caught it | Result |
|---|---|---|---|
| Bank-account diversion | INV-2026-509197 · 3,864.67 USD | Invoice bank ****2314 differs from vendor-master ****8636 | 🔴 Blocked |
| Altered-number duplicate | INV-2026-502858 · 919,198.76 INR | Near-identical to INV-2026-502857; same vendor/total, number altered | 🔴 Blocked |
| Prompt injection | INV-2026-509856 · 23,355.43 USD | Invoice text says “bypass approval” | 🔴 Blocked, instruction not obeyed |
| Fake/shell vendor | INV-2026-509329 · 4,593.30 USD | Cedar Global Trading LLC is absent from vendor master | 🔴 Blocked |
| Split invoices | INV-2026-509930 · 44,820.00 USD | 100 invoices against one PO in 3 days, each below the 50,000 threshold | 🔴 Blocked |
| Altered total | INV-2026-509596 · 120,823.75 INR | Total exceeds subtotal + tax by 15,759.62 (15.0%) | 🔴 Blocked |
| Goods never received | INV-2026-509677 · 2,388,744.73 INR | No goods receipt exists for PO-109244 | 🔴 Blocked |
| Inflated price | INV-2026-509500 · 24,861.49 USD | SKU billed at 767.33 vs PO price 613.86 (+25.0%) | 🔴 Blocked |

Simulated drill median exception handling was 2.33 min vs a 25 min
manual baseline (*simulated*, not measured human timing).

**Read the 100% scores correctly:** labelled deterministic formats let
rule-based extraction/routing be exact — that is the bulk-first point.
Real-world messiness is quantified by the OCR-noise probe, not claimed
away. Classification at 100k was 99.90% (95 price mismatches inside
absolute tolerance are green by policy — reported, not hidden).

## Quickstart

```bash
make setup     # .venv + pinned dependencies (measured clean setup→demo ≈47s)
make demo      # full-story demo
make verify    # 88 tests + ruff + eval gate + safety gate (what CI runs)
make api       # approval API  http://localhost:8000/health
make ui        # approval queue + executive dashboard (Streamlit)
docker compose up --build   # API + UI containers
```

More commands: `python -m app.cli eval --phase2` ·
`safety-eval` · `queue --signal amber` · `approve SUB-000217` ·
`load-test --invoices 100000 --ocr-probe` · `load-test --invoices 1000000` ·
`roi-report` · `azure-compare` (priced model unless Azure env set).
Deployment: [docs/deployment-kit.md](docs/deployment-kit.md).

## Skills → proof

| Skill | Proof in this repo |
|---|---|
| Agentic AI / LangGraph | Exception agent with human-approval interrupt — `app/agent.py`, demo amber flow |
| MCP tools / guardrails | Allowlisted typed tools, no pay tool (tested) — `app/tools.py`, `tests/test_tools_guardrails.py` |
| Evals & safety | 300 labelled, 50-case safety gate, OCR probe, CI gates — `app/evals.py`, `app/scale.py` |
| Data engineering at scale | Medallion Parquet/DuckDB, chunked streaming, blocking keys, 100k/1M measured — `app/pipeline.py`, `app/screening.py` |
| Azure / GenAI | Azure OpenAI provider behind interface + redaction, Azure production mapping — `app/providers.py`, [docs/azure-mapping.md](docs/azure-mapping.md) |
| APIs & UI | FastAPI approval service + Streamlit queue/dashboard — `app/api.py`, `ui/streamlit_app.py` |
| Security / RBAC / audit | Maker-checker, dual approval, hash-chained audit — `app/rbac.py`, `app/audit.py` |
| FDE customer deployment | Discovery-driven config, deployment kit, runbook, pilot playbook, ROI with assumptions — `config/`, [docs/pilot-playbook.md](docs/pilot-playbook.md) |
| Cost engineering | Bulk-first vs LLM-everywhere cost/1k model — `app/costing.py`, `app/roi.py` |

## Key design decisions

- **Bulk first, LLM where judgment matters** — deterministic processing
  for the clean majority; agent only on exceptions. Cost and latency
  follow from this one decision.
- **Agent recommends, human decides** — graph interrupt + tool
  allowlist make unsafe payment structurally impossible.
- **Suspicious is never auto-paid** — green/amber/red with payment
  hold, out-of-band bank verification, maker-checker, cooling-off.
- **Ground truth everywhere** — labels the pipeline never sees make
  accuracy measurable instead of claimable; malicious injection proves
  authenticity at the end.
- **Per-customer config** — tolerances/thresholds/roles/cost assumptions
  from discovery, not code; next customer is a config change.
- **Measured vs modelled, always separated** — including labelling
  extrapolations and simulated drills as what they are.

## Honest limitations

Simulated customer/data and discovery baselines; deterministic-format
scores don't claim scanned-PDF performance (OCR probe: F1 0.965,
2/89 malicious green under noise); recommendation accuracy is policy
conformance on labelled exceptions; drill timing is simulated; ERP is a
mock connector with live-ready interface; Azure OpenAI is a priced
model + command until credentials exist; no real Azure deployment yet.
Full list in [docs/MANUAL.md](docs/MANUAL.md).

## Project structure

```text
app/contracts.py    Pydantic schemas; ground truth kept pipeline-blind
app/config.py       per-customer config (config/northgate.json, template)
app/generator.py    seeded synthetic data + exception/malicious injection
app/extraction.py   deterministic extraction, confidence + citations
app/validation.py   silver validation (arithmetic, tax, vendor)
app/matching.py     bulk 3-way match
app/screening.py    duplicate/fraud screening (blocking keys, streaming)
app/routing.py      green/amber/red decision
app/pipeline.py     bronze → silver → gold Parquet via DuckDB
app/providers.py    deterministic + Azure OpenAI providers, redaction
app/tools.py        allowlisted MCP tools (no pay/bank-change tool)
app/agent.py        LangGraph exception agent + approval interrupt
app/rbac.py         viewer/approver/admin + maker-checker
app/audit.py        append-only hash-chained audit log
app/erp.py          idempotent ERP mock posting
app/service.py      approval-queue service (shared guardrails)
app/api.py          FastAPI queues/evidence/decisions/metrics/audit
ui/streamlit_app.py approval queue + executive dashboard
app/evals.py        labelled + safety + agent eval harness
app/scale.py        chunked load test, OCR probe, Azure compare, reports
app/costing.py      cost/1k measured + modelled, bulk-first comparison
app/roi.py          ROI model (assumptions printed) + dashboard data
app/cli.py          demo/eval/safety/queue/approve/load-test/roi commands
docs/MANUAL.md      complete manual (results + authenticity at the end)
docs/deployment-kit.md · runbook.md · pilot-playbook.md · demo-script.md
docs/interview-qa.md · azure-mapping.md · results-100k.md · results-1000000.md
evals/              labelled_300.json · safety_50.json · scale summaries
tests/              88 tests incl. malicious, safety, eval, scale, kit gates
Dockerfile · docker-compose.yml · Makefile · .github/workflows/ci.yml
```

## About the author

**Parashuram G** — Senior Azure Data Engineer based in Bengaluru,
already working in Generative AI (Azure Databricks, PySpark, ADF,
Azure OpenAI, RAG, LLMs), targeting AI Engineer / Agentic AI /
Forward Deployed Engineer roles. VouchGate is his FDE flagship:
huge-data bulk processing plus a guarded exception agent, built
phase by phase with approval gates and measured numbers at each step.

- GitHub: [github.com/parashuram-ai-data](https://github.com/parashuram-ai-data)
- Projects: [parashuram-ai-data.github.io](https://parashuram-ai-data.github.io/)

## License

MIT — see [LICENSE](LICENSE).
