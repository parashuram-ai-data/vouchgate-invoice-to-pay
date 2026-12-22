# VouchGate — FDE Pilot Playbook (Discovery → Pilot → Rollout)

How a Forward Deployed Engineer takes VouchGate into a real customer.
The simulated Northgate deployment proves the engineering; this playbook
is how the same system earns trust with real finance teams. Principle
throughout: **measure the baseline, pilot a slice, prove safety, then
widen by evidence.**

## Stakeholder map

| Stakeholder | Cares about | Win condition | Watch-out |
|---|---|---|---|
| CFO / VP Finance | Cost per invoice, leakage, working capital | ROI with assumptions they agreed | Do not quote modelled savings as measured |
| AP Manager | Backlog, month-end close, team capacity | Amber queue smaller than today's exception pile | Approver capacity during pilot |
| AP clerks | Less keying, clear evidence | Evidence pack beats email ping-pong | Fear of automation — involve them in pilot design |
| Procurement | PO compliance, vendor behaviour | Missing-PO rate visible and falling | Vendors bypassing PO process |
| Treasury | Predictable runs, no duplicate outflows | Zero duplicate postings; dual approval honoured | Bank-change fraud attempts during pilot |
| Internal audit / compliance | Proof per payment, RBAC, PII handling | Audit drill-down answers in minutes | Retention/export requirements |
| IT / security | Identity, secrets, data residency | IdP integration, no keys in code/config | Shadow integrations |

## Phase 0 — Discovery (week 1)

Questions to answer with data, not opinions:

1. Volume by channel (email PDF / portal / EDI), currency, plant, vendor.
2. Baseline: minutes per invoice, cycle days, touchless rate today,
   duplicate rate and value, exception rate by reason, cost per invoice.
3. Master-data quality: vendor bank details currency, PO coverage,
   goods-receipt discipline. (Garbage master data = amber flood.)
4. Policy: tolerances, approval/dual thresholds, bank-change process,
   cooling-off, tax rules per country, payment-run calendar.
5. Systems: ERP and version, intake mailboxes/portals, IdP, data
   residency, audit retention.
6. Safety boundaries: what must *never* auto-post, who can override
   what, escalation path for suspected fraud.

Outputs: agreed success criteria (below), config draft from
`config/customer-template.json`, labelled pilot slice definition.

## Phase 1 — Pilot slice (weeks 2–4)

- **Scope:** one invoice stream, highest-volume vendors, one currency
  first if multi-currency. Shadow mode first: VouchGate routes and
  recommends, humans still process as today; compare decisions daily.
- **Labelled slice:** Finance agrees expected green/amber/red outcomes
  for a historical sample; VouchGate must pass eval + safety gates on
  it before any live posting.
- **Live but gated:** green posts touchlessly only after shadow-mode
  agreement is proven; amber/red exactly as designed (hold + human).
- **Daily standup** with AP lead: queue review, false amber/red
  analysis, tolerance tuning proposals (config, versioned).
- **Fraud drill:** run the 50-case safety set plus customer-specific
  scenarios (their bank-change process, their thresholds) with audit
  watching.

### Pilot success criteria (agree numbers in discovery; examples)

| Metric | Example gate |
|---|---|
| Touchless rate on pilot stream | ≥60% in pilot, path to ≥70% |
| Unsafe postings | **0** (non-negotiable) |
| Duplicate recall on labelled slice | ≥95% |
| Recommendation acceptance by approvers | ≥80% and rising |
| Exception handling time | <5 min median with evidence pack |
| Audit drill-down | Any payment explained in <5 min |

## Phase 2 — Rollout (weeks 5–8)

- Widen vendor streams/plants in waves; each wave re-runs eval + safety
  gates and shadow-compares for a few days.
- Train approvers on the queue + runbook; name queue owners per plant.
- Treasury aligns payment runs with dual-approval and cooling-off rules.
- Executive dashboard reviewed weekly with CFO office: touchless,
  blocked value, cost per 1k, ROI vs agreed assumptions.
- Handover: runbook ownership, config change process, on-call rota,
  audit export schedule. The FDE leaves behind operators, not
  dependencies.

## Phase 3 — Improve (ongoing)

- Monthly tolerance/threshold review from decision data (see
  [runbook.md](runbook.md)).
- Document-AI extraction for scanned PDFs, proven by the OCR-noise
  style probe on customer samples before enabling.
- Azure production mapping per [azure-mapping.md](azure-mapping.md):
  ADLS/Delta/Databricks for scale, Container Apps for API/UI, Key Vault
  for secrets, Azure OpenAI for explanations where it measurably helps.
- Expand adjacent workflows only after invoice-to-pay metrics hold:
  vendor onboarding checks, payment-run optimisation, discount capture.

## What to say when it goes wrong

- **False red on a genuine invoice:** "It held, it didn't pay — that's
  the safe failure. Here's the evidence, here's the release path, and
  here's the config/master-data fix so it doesn't repeat."
- **Missed duplicate in shadow mode:** publish it in the pilot report
  with root cause and the screening change; re-run the full safety and
  duplicate gates before live posting.
- **Approvers ignoring recommendations:** treat as a product signal —
  evidence pack quality, confidence calibration, queue UX — not a
  people problem.
- **ROI challenged:** walk the assumptions table line by line; separate
  measured (touchless, blocked, cycle) from modelled (savings) every
  time. Credibility is the FDE's currency.
