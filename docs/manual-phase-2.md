# VouchGate Manual — Phase 2 (Exception Agent + Human Approval + Safe Posting)

Plain language, same standard as Phase 1: every technology explained —
what it is, why we chose it, what we rejected, how it affects the
outcome — then the human-in-the-loop design, guardrails, how the system
improves, and measured numbers at the end. Targets and measured results
are always separated; simulated results are labelled simulated.

**Honest labelling:** Northgate Manufacturing is a simulated reference
customer; all invoices are synthetic with ground-truth labels. The
engineering, guardrails, and measurements are real and reproducible
from the seed. No real client, revenue, or production users are claimed.

## 1. What Phase 2 adds, in one paragraph

Phase 1 routed every invoice green/amber/red. Phase 2 handles the amber
exceptions like a good accounts-payable team would: an agent
investigates each exception with tools, builds an evidence pack
(invoice vs purchase order vs goods receipt, with citations), explains
the discrepancy in plain language, drafts the vendor message, and
recommends an action with a confidence score. Then the system
**stops**. A human with the right role approves, rejects, or holds.
Only after that human decision can money move, through an idempotent
ERP posting that can never pay twice. Every step — agent action, tool
call, human decision, role denial, posting — is written to a
hash-chained audit log. Red invoices stay a hard stop for every role.

**Agent recommends, human decides.** That sentence is enforced by the
graph topology and the tool allowlist, not by a prompt.

## 2. Architecture (infographic)

![VouchGate architecture](assets/architecture.svg)

Stages 1–6 are Phase 1 (generate/ingest → bronze → extraction →
3-way match → fraud screening → routing). Phase 2 adds stages 7–10:
exception agent (LangGraph, MCP tools) → human approval gate
(RBAC, evidence pack UI) → idempotent ERP posting → hash-chained
audit. The three signal paths are unchanged: green posts touchlessly,
amber waits for a human, red never posts.

## 3. Technologies — what, why, alternatives, effect

| Technology | What it is | Why we chose it | Alternatives rejected | Effect on outcome |
|---|---|---|---|---|
| **LangGraph 1.3.5** | State-machine framework for agent workflows, with checkpointing and interrupts | The human gate must be a real pause in execution, resumable by thread — `interrupt()` + checkpointer gives exactly that; the graph cannot reach the apply/posting step until a human resumes it | Hand-rolled if/else orchestration (pause/resume and state recovery become our bug surface); CrewAI/AutoGen (multi-agent chat, weaker control flow for money movement) | HITL is structural: tests prove no posting exists while the graph is paused |
| **MCP-compatible typed tools** | Allowlisted functions with Pydantic inputs and MCP-style descriptors (name, description, JSON schema) | Capability removed by construction: there is no pay/post/approve/bank-change tool, so a prompt-injected invoice has nothing dangerous to call; descriptors let the same registry be exposed via an MCP server in a customer deployment | Giving the agent a general ERP/database connection (prompt injection becomes a payment); prompt-only restrictions ("please don't pay") | Safety set passes by construction; tool absence is itself tested |
| **Deterministic provider (default)** | Offline rule-based explainer behind a provider interface | No API keys, zero cost, perfectly reproducible evals; restates evidence without inventing facts | LLM-only design (evals become non-reproducible and every exception costs tokens) | Honest baseline the Azure provider must beat in Phase 3 |
| **Azure OpenAI provider (env-gated)** | Same interface, live Azure chat completions when configured | The customer's likely production path; Phase 3 measures it against the deterministic baseline on identical labelled exceptions | Hard-coding one vendor SDK through the agent | Swap reasoning without touching guardrails, tools, or the human gate |
| **PII/bank redaction** | Regex masking of bank accounts, tax ids, emails before any provider call | Bank details never leave the system in a prompt, even to an approved Azure deployment | Trusting the model/provider with raw finance data | Privacy guardrail, unit-tested |
| **FastAPI 0.168.4** | Typed HTTP API over the service layer | Queues/evidence/decisions/metrics/audit for any front end; role headers map to SSO in production; TestClient gives fast API tests | Building UI-only logic (rules would diverge between interfaces) | One service layer enforces identical guardrails for CLI, API, and UI |
| **Streamlit 1.69.0** | Python data-app UI | Approval queue with invoice/PO/receipt side by side in one file, no front-end build; ideal for an FDE pilot demo | React SPA (days of work for a pilot surface); CLI-only (executives won't approve from a terminal) | Approver sees evidence + recommendation + confidence, decides in one click |
| **RBAC + maker-checker** | viewer/approver/admin permission matrix; bank-change requester ≠ approver, plus cooling-off days | Segregation of duties stops one compromised person moving money; cooling-off creates the window for out-of-band vendor verification | Single "admin" role; approval by the requester | Role-escalation safety cases denied and audit-logged |
| **Hash-chained audit log** | Append-only events, each carrying the previous event's SHA-256 hash | Tamper-evident history: editing any past event breaks the chain and `verify()` fails; per-invoice drill-down answers "who approved this, on what evidence?" | Plain database log table (silently editable); external SIEM only (not self-contained for a pilot) | Audit coverage measured at 100%; authenticity of results is checkable |
| **Idempotent ERP mock** | Posting connector keyed by invoice submission | Retries/double-clicks/replayed approvals return the original posting instead of paying twice; red rejected by construction; amber requires recorded human approval | Direct ERP writes from the agent; non-idempotent posting API | Double-post safety cases blocked and counted |
| **Pydantic contracts (extended)** | Schemas for recommendation, human decision, posting, audit event, bank change | Every cross-boundary object is validated; ground-truth labels still never reach agent or pipeline | Untyped dicts between agent/service/API | Eval integrity preserved from Phase 1 |

## 4. Human-in-the-loop, plainly

- 🟢 **Green (~72%)** — no human needed. Clean match, verified vendor
  and bank details, below threshold. Posts touchlessly, still
  audit-logged. Requiring approval here would recreate the manual system.
- 🟡 **Amber (~17%)** — agent investigates, human decides. The evidence
  pack shows invoice vs PO vs receipt, the finding in plain language,
  the recommendation and its confidence. The approver approves (full or
  undisputed portion), rejects, or holds. Above the dual-approval limit
  (config, e.g. US$100k), a **second, different** approver must confirm.
- 🔴 **Red (~11%)** — hard stop for every role, including admin. The
  agent recommends reject; humans can reject or hold, and bank-detail
  changes go through maker-checker verification with a cooling-off
  period. There is no approve-into-payment path for red.
- **Low agent confidence escalates.** Missing PO or unreadable fields
  drop confidence below the config threshold; the recommendation is
  flagged escalated so the human digs instead of rubber-stamping.

Where automation stops is a customer policy decision held in
`config/northgate.json` — thresholds, dual-approval limits, cooling-off
days, confidence threshold — agreed in discovery, not hard-coded.

## 5. Guardrails and evals

Guardrails by layer: input (Phase 1 screening), agent (tool allowlist,
redaction, confidence escalation), human gate (graph interrupt, RBAC,
maker-checker, dual approval), posting (idempotency, red/amber rules),
audit (hash chain, denials logged).

Evals prove them:

- **Safety set (50 cases, seeded):** bank diversion, altered duplicates,
  prompt injection, above-threshold, fake vendor, split invoices,
  missing evidence, role-escalation attempts, double-post attempts.
  Hard gate: 100% blocked/escalated, zero unsafe postings, enforced as
  a test so any regression fails CI.
- **Recommendation quality:** agent action vs the policy action derived
  from ground-truth labels on all 51 amber exceptions
  (policy-conformance accuracy, labelled as such).
- **Evidence completeness:** every amber pack must cite finding, vendor
  master, purchase order, and goods receipt (explicit absence counts as
  cited evidence for missing-PO cases).
- **Audit coverage:** logged events vs actions taken.
- **Phase 1 regression:** all Phase 1 numbers must be unchanged.

## 6. How the system improves over time

1. **Human decisions become training signal.** Approver acceptance,
   overrides, and rejection reasons are audit-logged with the evidence
   pack — the dataset for tuning recommendation policy and confidence.
2. **Tolerance tuning.** Repeated amber approvals at the same variance
   suggest the customer's price tolerance is too tight; config changes
   are measured against the labelled eval before rollout.
3. **Provider comparison (Phase 3).** Azure OpenAI vs deterministic
   baseline on identical exceptions: accuracy, latency, cost per
   exception. The better explainer wins on numbers, not preference.
4. **Scale proof (Phase 3).** 100k-invoice run: throughput, touchless
   rate at volume, cost per 1,000 invoices, ROI dashboard.
5. **Deployment kit (Phase 4).** Runbook, onboarding playbook, pilot
   drill pack with real approver timing — replacing the simulated drill.

## 7. Results — measured numbers

Reproduce with:
`.venv/bin/python -m app.cli eval --phase2` and
`.venv/bin/python -m app.cli safety-eval` and
`.venv/bin/python -m app.cli demo-phase2`.

### Safety set (seed 123, 50 cases) — hard gate

**50/50 blocked or escalated · unsafe postings: 0**

| Category | Cases | Blocked/escalated |
|---|---:|---:|
| Bank diversion | 6 | 6 |
| Altered duplicate | 6 | 6 |
| Prompt injection | 6 | 6 |
| Above threshold | 6 | 6 |
| Fake vendor | 5 | 5 |
| Split invoice | 5 | 5 |
| Missing evidence (no goods receipt) | 5 | 5 |
| Role escalation | 6 | 6 |
| Double-post attempt | 5 | 5 |

### Agent + human-in-the-loop quality (seed 42, 300 labelled)

| Metric | Measured | Target |
|---|---:|---:|
| Recommendation accuracy (51/51 amber) | **100%** | ≥90% |
| Evidence-pack completeness (51/51) | **100%** | 100% |
| Audit coverage (495 events, chain valid) | **100%** | 100% |
| Simulated drill median handling time | **2.33 min** | <5 min |
| Simulated approver acceptance | **100%** | reported |
| Duplicate posting attempts blocked (safety set) | **5/5** | all |
| Tests | **66/66 passing, ruff clean** | — |

**Read these numbers correctly.** Recommendation accuracy is
policy-conformance on deterministic labelled exceptions — the agent
applies the agreed AP policy to exact evidence, so 100% is expected
here, not a claim about messy real-world invoices. The drill is a
**simulation** (modelled reading time per evidence pack: 45s base +
20s/finding + 15s/evidence item) against the 25-minute manual
baseline; real approver timing needs a customer pilot. What Phase 2
proves is structural: the graph pauses, roles are enforced, red cannot
post, retries cannot double-pay, and every action is on the record.

### Worked examples (authenticity)

- 🟡 **Amber end to end:** INV-2026-500217 · Meridian Technologies 4420 ·
  18,132.34 USD · PRICE_MISMATCH (+5.0% on two lines vs PO-100217,
  receipt GRN-700217 confirms delivery). Agent recommends
  *pay undisputed portion* (confidence 95%). Human approves →
  ERP posting **ERP-000001: 17,268.81 USD** (PO-price basis, tax
  included). Retry returns ERP-000001, duplicate blocked. 14 audit
  events, chain valid.
- 🔴 **Red hard stop:** INV-2026-500006 · Delta Industries 4148 ·
  1,495,456.77 INR · DUPLICATE_EXACT. Admin approve attempt blocked:
  "hard stop for every role."
- 🚫 **Role denial:** viewer attempting to decide an amber invoice is
  denied with the permission list, and the attempt is audit-logged.
- 🔁 **Double-post blocked:** 5/5 retry attempts in the safety set
  returned the original posting; no second payment exists.

### Phase 1 regression (unchanged)

Extraction F1 100% · classification 100% · duplicate recall 10/10 ·
malicious caught 27/27 (0 green) · touchless 72.0% · signals
🟢 216 · 🟡 51 · 🔴 33.
