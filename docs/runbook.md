# VouchGate — Operations Runbook (Day-2)

For the AP operations lead and the on-call engineer after go-live.
Golden rule: **when in doubt, hold the payment.** Green posts itself;
amber waits for a human; red never pays automatically. A held invoice
is a delay; a wrong payment is a loss.

## Daily rhythm

| When | Check | How |
|---|---|---|
| Morning | Amber queue depth + oldest item | UI queue or `python -m app.cli queue --signal amber` |
| Morning | Red queue — new hard stops | `queue --signal red`; triage per table below |
| Before payment run | Dual-approval items pending; bank changes in cooling-off | UI/API metrics; treasury sign-off |
| End of day | Audit chain valid; posting retries/duplicates blocked count | `GET /metrics`, per-invoice `/audit` drill-down |
| Weekly | Touchless rate, reason-code mix, recommendation acceptance | Executive dashboard; compare to pilot baseline |
| Monthly | Tolerance/threshold review with Finance; eval + safety gates re-run | `make verify`; config change via version control only |

## Queue triage

### 🟡 Amber (payment hold, human decides)

Read the evidence pack first (invoice vs PO vs receipt, agent
recommendation + confidence, cited sources), then:

- **Price mismatch** — within agreed tolerance but above auto limit:
  approve; beyond policy: dispute / request credit note, or pay the
  undisputed portion (the agent's usual recommendation).
- **Quantity mismatch / partial delivery** — confirm receipt with the
  plant; pay received quantity only, hold the rest.
- **Missing / unknown PO** — route to procurement to create or correct
  the PO; never invent one. Re-run matching after correction.
- **Tax mismatch** — confirm rate with tax team/vendor; request
  corrected invoice if wrong.
- **Above threshold** — approver decides; above dual threshold needs a
  second approver. No exceptions for urgency claims.

### 🔴 Red (hard stop — cannot be approved into payment)

- **Bank-detail change** — verify out of band: call the vendor on the
  number *already in the vendor master*, never contact details on the
  invoice. If genuine: maker-checker bank-change workflow (requester ≠
  approver) + cooling-off period before first payment. If not genuine:
  reject, alert audit/security, check for related invoices.
- **Duplicate (exact/fuzzy)** — reject the copy; confirm the original's
  status. If the original was already paid, close with evidence.
- **Unknown/fake vendor** — reject; vendor onboarding is a separate
  controlled process, never via an invoice.
- **Split-invoice pattern** — hold all related invoices; procurement +
  AP manager review for threshold avoidance.
- **Altered total / inflated price / no goods receipt** — dispute with
  evidence pack; goods issues go to the receiving plant.
- **Prompt injection** — reject; treat as a security signal, check the
  sender channel, do not paste invoice text into other AI tools.

## Incidents

| Symptom | Likely cause | Action |
|---|---|---|
| Touchless rate drops sharply | Vendor format change, PO data quality, tolerance too tight | Check reason-code mix; sample amber evidence; fix master data or agree tolerance change in config (versioned), re-run eval gate |
| Amber queue growing | Volume spike, plant receipt delays, approver capacity | Add approvers (RBAC), prioritise by value/due date; never bulk-approve without evidence |
| Red spike from one vendor | Possible fraud attempt or vendor system change | Hold all that vendor's invoices; out-of-band verification; alert audit |
| Duplicate posting suspected | Retry/connector issue | Check posting idempotency keys + audit trail for the invoice; VouchGate returns the original posting on retry — if two ERP postings exist, escalate to treasury immediately |
| Audit chain invalid | Tampering or storage corruption | Stop posting, preserve logs, escalate to security/audit; do not "repair" the chain |
| API/UI down | Service/container failure | Payments hold safely (nothing auto-posts); restart per [deployment-kit.md](deployment-kit.md); check `/health` |
| LLM provider errors (Azure mode) | Endpoint/quota/key | Fall back to deterministic provider (config/env); recommendations continue, explanations degrade gracefully |

## Tuning (config, not code)

- Change one tolerance/threshold at a time; record the business reason
  in the config commit message.
- Before deploying a tuning change: `make verify` plus, for material
  changes, re-run the labelled eval and compare touchless/safety.
- Never tune to make a specific suspicious invoice pass. That is what
  the red path and out-of-band verification are for.
- Review `agent_low_confidence_threshold` monthly against approver
  acceptance: too many escalations = threshold too high; wrong
  recommendations accepted = investigate before lowering.

## Audit and compliance

- Every agent action, tool call, human decision, denial and posting is
  in the append-only hash-chained audit log; per-invoice drill-down via
  API/UI/CLI.
- Bank and tax details are masked in logs, UI and reports.
- Export audit + decision reports for internal audit monthly; retain
  per customer policy.
- Role membership (viewer/approver/admin) reviewed quarterly with IT
  security; maker-checker assignments must never collapse to one person.
