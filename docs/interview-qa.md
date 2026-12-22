# VouchGate — FDE Interview Q&A

28 questions with strong answers. Every answer ties to a measured number
or a file you can open. Say the honest-labelling line early: simulated
customer and synthetic invoices; real engineering and measurements.

### Q1. Walk me through VouchGate in 60 seconds.
Enterprise AP at 100k invoices/month. Bulk deterministic engine extracts,
validates, 3-way matches and fraud-screens everything; ~72% green post
touchlessly; amber exceptions go to a LangGraph agent that investigates
with cited evidence and recommends while a human decides; red suspicious
invoices are hard stops never paid automatically. Measured at 100k:
165,992/min, touchless 72.10%, malicious 8,990/8,990 blocked, 0 green.
([MANUAL.md](MANUAL.md), `make demo`)

### Q2. Why bulk-first instead of an LLM agent for everything?
Cost, speed, determinism. Clean invoices need rules, not judgment.
Modelled cost: US$1.52/1k bulk-first vs US$6.00/1k LLM-everywhere
(74.6% saving, assumptions in config). Latency p50 0.248 ms vs seconds
per LLM call. The LLM earns its place only on the ~17% amber where
explanation and drafting help a human. (`app/costing.py`)

### Q3. Where exactly does automation stop, and why there?
Green: in-tolerance match, known vendor, unchanged bank, below
threshold — no human. Amber/red/high-value/low-confidence/bank-change:
human decides. The boundary is where money risk and judgment live.
Structurally enforced by the LangGraph interrupt plus a tool allowlist
with no pay tool. (`app/agent.py`, `app/tools.py`)

### Q4. How do you stop the agent paying a fraudulent invoice?
It can't: no pay or bank-change tool exists (unit-tested absence), the
graph pauses before posting, red is rejected by construction even for
admins, posting is idempotent, RBAC + maker-checker + cooling-off guard
bank changes. Safety set: 50/50 blocked/escalated, 0 unsafe postings.
(`tests/test_tools_guardrails.py`, `tests/test_safety_set.py`)

### Q5. A suspicious invoice arrives — what happens, step by step?
Screening flags it red with reason + evidence (e.g. bank account
****2314 vs master ****8636), payment hold, hard stop. Verification is
out of band using master-data contact details, maker-checker workflow,
cooling-off before first payment. It is never approved into payment
from the queue. (Demo red + malicious steps; [runbook.md](runbook.md))

### Q6. How did you get data without a real customer?
Seeded generator: vendors/POs/receipts first, invoices derived from
them in three formats, exceptions and 8 malicious types injected at
known rates, ground-truth labels in a separate model the pipeline never
receives. That makes accuracy measurable and the project publishable.
(`app/generator.py`, `app/contracts.py`)

### Q7. Your scores are 100% — should I believe them?
Believe them for what they are: deterministic labelled formats, where
rule-based extraction/routing can be exact. I quantified the limit with
an OCR-noise probe: F1 0.965, classification 79.7%, 2/89 malicious
green under simulated noise. That's the honest boundary and the
document-AI improvement path. ([MANUAL.md](MANUAL.md) limitations)

### Q8. How do evals work here?
Three tiers plus safety: 300 labelled (precision), 50-case safety set
(hard gate, zero unsafe postings), 100k/1M load tests (scale,
authenticity, cost), OCR-noise probe (harder data). All seeded and
reproducible; eval + safety run in CI and fail the build on regression.
(`app/evals.py`, `app/scale.py`, `.github/workflows/ci.yml`)

### Q9. How does duplicate detection scale to 1M?
Blocking keys + incremental screening state across chunks, replacing
the Phase 1 O(n²) scan (18.1s→3.4s per 10k, decisions proven identical).
Recall 3,330/3,330 at 100k and 33,300/33,300 at 1M, including
altered-number fuzzy duplicates. (`app/screening.py`)

### Q10. What was the scale bottleneck?
Memory, not throughput: peak RSS 374 MB at 100k, 915 MB at 1M, driven
by the duplicate index. Throughput stayed flat (~163–166k/min
processing). Next optimisation is windowed pruning of the index;
chunked streaming already bounds everything else. (`app/scale.py`)

### Q11. Explain your cost model.
Measured compute (processing seconds × stated US$0.10/hour) ≈
US$0.00001/1k; deterministic LLM US$0. Modelled Azure OpenAI on
exceptions: US$0.009/exception from stated token counts/prices in
config → US$1.52/1k bulk-first vs US$6.00/1k LLM-everywhere. Assumptions
printed, verify token prices at deployment. (`app/costing.py`,
`config/northgate.json`)

### Q12. Defend the ROI numbers.
Separate measured from modelled. Measured: touchless 72.10%, blocked
value, cycle collapse from ~9 days (assumption) to a 36.1s batch.
Modelled: (6.00−1.80)×1.2M = US$5.04M/year processing savings;
leakage 1.2M×0.5%×US$2,500×95% = US$14.25M/year. Annualised blocked
value is labelled extrapolation, not forecast. (`app/roi.py`)

### Q13. Why LangGraph?
The workflow is a state machine with a mandatory human pause:
triage → investigate → analyse → draft → recommend → interrupt →
apply decision. LangGraph gives explicit nodes, resumable state and a
real interrupt, vs a free-form agent loop you can't gate structurally.
(`app/agent.py`)

### Q14. What tools does the agent have — and not have?
Allowlisted typed lookups (vendor, PO, receipt, history) and email
drafting, MCP-style. It has no pay, post, approve or bank-change tool.
Least privilege by construction; absence is tested, not promised.
(`app/tools.py`)

### Q15. How do you handle prompt injection in invoices?
Invoice text is data, never instructions: screening flags control-bypass
language (1,330/1,330 blocked red at 100k), extraction is deterministic,
provider inputs are redacted, and the agent's tool surface can't move
money even if its text output were manipulated. (Safety set 6/6.)

### Q16. RBAC and segregation of duties?
Viewer/approver/admin permission lists in per-customer config; dual
approval above thresholds; bank-change requester cannot approve
(maker-checker) plus cooling-off. Denials are audit-logged; role
escalation blocked 6/6 in the safety set. (`app/rbac.py`)

### Q17. How does audit work?
Append-only hash-chained events for agent actions, tool calls, human
decisions, denials and postings; per-invoice drill-down; tamper
detection tested; coverage measured 100% (495 events in the Phase 2
eval run, chain valid). (`app/audit.py`)

### Q18. What if posting is retried or the ERP call times out?
Idempotency: the retry returns the original posting with
duplicate_blocked=true; no second payment. Proven in demo and 5/5
double-post safety cases. (`app/erp.py`)

### Q19. Why DuckDB/Parquet instead of Spark/Postgres?
At 100k–1M rows embedded DuckDB over partitioned Parquet is faster to
run, zero-server and reproducible (36.1s for 100k on a small VM), with a
clean Delta/Databricks mapping for enterprise scale. Postgres is the
wrong shape for bulk analytical scans. ([azure-mapping.md](azure-mapping.md))

### Q20. How would this deploy on Azure?
Container Apps for API/UI/agent, ADLS+Delta medallion, Databricks bulk
jobs, Document Intelligence for scans, Azure OpenAI for explanations,
Key Vault + managed identity, Entra ID groups → RBAC, Monitor for
observability. Interfaces and guardrails unchanged; migration order in
[azure-mapping.md](azure-mapping.md).

### Q21. What would you do in week 1 with a real customer?
Discovery with data: volume by channel, baseline minutes/cycle/
touchless/duplicate rate, master-data quality, policy thresholds,
safety boundaries, stakeholder map. Then a shadow-mode pilot slice with
agreed success criteria. ([pilot-playbook.md](pilot-playbook.md))

### Q22. How do you onboard a second customer?
Config, not code: copy `config/customer-template.json`, agree
tolerances/thresholds/roles/cost assumptions, swap intake + ERP
connector, pass eval/safety gates on their labelled pilot slice.
([deployment-kit.md](deployment-kit.md))

### Q23. Approvers start ignoring recommendations. What do you do?
Treat it as product signal: check evidence-pack quality, confidence
calibration, acceptance by reason code, queue UX. Recommendation
accuracy was 51/51 and 100/100 in the scale sample on labelled data;
real acceptance is a pilot metric with a gate, not an assumption.

### Q24. A genuine invoice gets red-flagged. Isn't that a failure?
It's the safe failure: held with evidence and a release path, not paid
wrongly. Root-cause it (master data, vendor change, tolerance), fix via
config/master data, and track false-red rate in the weekly review.
([runbook.md](runbook.md))

### Q25. How does the system improve over time?
Decision data → tolerance/master-data tuning (config, versioned);
eval/safety gates on every change; document-AI extractor behind the
same interface proven by harder-data probes; provider comparisons on
the same amber set; known scale optimisation (index pruning) before
it's needed. (Manual: "How the system improves over time")

### Q26. What's simulated vs real here?
Simulated: customer, invoices, baselines (12 min, 9 days, US$6.00),
decision drill timing, LLM cost line, ERP. Real: all code, guardrails,
agent graph, RBAC/audit/posting mechanics, and every measured number
reproducible from seeds via CLI. I label each claim accordingly.

### Q27. Biggest technical risk in production?
Input messiness: scanned PDFs and unseen layouts degrade extraction
(quantified: F1 0.965 under simulated noise, 2/89 malicious green).
Mitigation is document-AI extraction + confidence escalation + keeping
red hard stops independent of extraction quality where possible, gated
by customer-sample evals before enablement.

### Q28. Why are you the right FDE for this?
My background is Senior Azure Data Engineering already working in
Generative AI — Databricks/PySpark/ADF data platforms plus Azure
OpenAI/RAG/LLM systems. VouchGate is exactly that intersection:
huge-data bulk processing, an agent with guardrails and evals, human
approval where money moves, and customer-facing deployment artefacts
(manual, runbook, pilot playbook, ROI with assumptions).
