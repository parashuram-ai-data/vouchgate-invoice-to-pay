# VouchGate — Demo Script

Two versions: **5-minute recruiter demo** and **15-minute technical
demo**. Everything runs offline, no API keys. Setup once:
`make setup` (or `docker compose up --build` for API+UI).

Honesty line to say out loud in both versions: *"The customer and
invoices are simulated — real invoices are private financial data. The
engineering and every number are real and reproducible from the seed."*

## 5-minute recruiter demo

**0:00 — The problem (30s).** "A large enterprise gets 100,000 vendor
invoices a month and pays them mostly by hand — 12 minutes and 9 days
per invoice, duplicates and fraud slipping through. VouchGate
processes the clean majority touchlessly, sends only true exceptions to
humans with evidence, and hard-blocks the suspicious ones."

**0:30 — One command, full story (2m).**
```bash
make demo
```
Narrate as it prints: 🟢 green invoice posted touchlessly; 🟡 amber
price mismatch — agent investigates with cited PO/receipt evidence,
recommends *pay undisputed portion* at 95% confidence, graph pauses,
human approves, ERP posting created, retry blocked as duplicate;
🔴 red duplicate — even admin approve is refused; 🛡️ malicious
bank-diversion invoice blocked red with masked-account evidence;
📈 scale line: 100,000 invoices at 165,992/min, 72.10% touchless.

**2:30 — The authenticity centrepiece (1m).** "We deliberately inject
malicious invoices — bank diversion, fake vendors, altered duplicates,
split billing, prompt injection — with hidden labels. At 100k scale:
**8,990 injected, 8,990 blocked, 0 paid.** At 1M: **89,900/89,900,
0 green.**" Show the table in [MANUAL.md](MANUAL.md#results--measured-numbers-accepted-and-rejected-invoices-authenticity).

**3:30 — Safety proof (45s).**
```bash
python -m app.cli safety-eval
```
"50 attack cases — fraud, injection, role escalation, double-post —
50/50 blocked or escalated, **zero unsafe postings**, enforced in CI."

**4:15 — Money + close (45s).** "Bulk-first design: cost per 1,000
invoices US$1.52 vs US$6.00 if you LLM everything — 74.6% saving,
assumptions printed. Modelled ROI US$5.04M/year processing savings plus
US$14.25M duplicate leakage prevented, measured vs modelled always
separated. 86 tests, full manual, deployment kit included."

## 15-minute technical demo

1. **Architecture (2m).** Open
   [assets/architecture.svg](assets/architecture.svg). Walk the 10
   numbered stages; stress bulk-first (LLM only on ~17% amber),
   ground-truth separation, and the interrupt as a structural gate.
2. **Bulk engine (2m).**
   ```bash
   python -m app.cli eval --phase2
   ```
   Extraction F1, classification, duplicate recall, malicious by type,
   accepted/rejected examples with reasons. Point at the honest caveat:
   deterministic formats; OCR-noise probe quantifies the limit
   (F1 0.965, 2/89 malicious green under simulated noise).
3. **Agent + human gate (3m).**
   ```bash
   python -m app.cli demo-phase2
   python -m app.cli queue --signal amber
   ```
   Tool allowlist (no pay/bank-change tool — tested absence), evidence
   pack citations, confidence, pause/resume, RBAC denial, maker-checker,
   idempotent posting, hash-chained audit drill-down. If time, open the
   Streamlit queue (`make ui`) and decide one amber live.
4. **Safety gate (2m).** `safety-eval` output by category; explain why
   zero unsafe postings is a CI gate, not a metric.
5. **Scale (3m).**
   ```bash
   python -m app.cli demo-phase3
   python -m app.cli roi-report
   ```
   100k: 36.1s processing, p50 0.248 ms, touchless 72.10%, duplicates
   3,330/3,330, malicious 8,990/8,990. 1M completed with flat
   throughput; blocking keys replaced O(n²) screening (18.1s→3.4s per
   10k, decisions proven identical). Cost/1k breakdown and ROI
   assumptions — measured vs modelled, extrapolation labelled.
6. **Deployment + close (3m).** `docker compose up` (API `/health`, UI),
   per-customer config template, CI gates, rollback story, Azure
   mapping in one breath. Close with limitations and next steps:
   document-AI extraction, real ERP connector, pilot playbook.

## If something breaks live

- No venv: `docker run --rm vouchgate:1.0.0` runs the demo.
- Port clash: API/UI ports are compose-configurable; CLI demo needs none.
- Asked for a number you don't remember: it is in the consolidated
  table in [MANUAL.md](MANUAL.md) — open it rather than guessing.
