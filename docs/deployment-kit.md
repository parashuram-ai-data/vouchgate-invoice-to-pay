# VouchGate — Deployment Kit

Everything an FDE needs to install VouchGate for a customer pilot,
configure it from discovery, verify it, and roll it back safely.
VouchGate runs fully offline by default (deterministic provider, no
API keys); Azure OpenAI explanations are opt-in.

## 1. Install — three ways

### A. Local Python (fastest proof)

```bash
make setup        # creates .venv, installs pinned deps + dev tools
make demo         # full story: green, amber+approve+post, red, malicious, scale
make verify       # tests + ruff + eval gate + safety gate (what CI runs)
```

Requires Python ≥3.11.
Measured clean setup (22 Dec 2026, this VM, warm pip cache): fresh copy of the publish-ready files → `python3 -m venv .venv && pip install -e ".[dev]"` took **45.4s**, full-story demo **1.9s** (setup→demo ≈ **47s**); clean-copy test suite 86 passed and safety gate green. Cold-cache/network time will vary.
 Dependencies are pinned in `pyproject.toml`
(pydantic, duckdb, langgraph, fastapi, streamlit, httpx, uvicorn;
pytest + ruff for dev).

### B. Docker (customer pilot)

```bash
docker compose up --build
# API  http://localhost:8000/health   (OpenAPI docs at /docs)
# UI   http://localhost:8501          (approval queue + executive dashboard)
docker run --rm vouchgate:1.0.0     # one-shot full-story demo
```

One image (`Dockerfile`, python:3.12-slim, non-root user, healthcheck
on `/health`) serves both the FastAPI approval API and the Streamlit UI
via `docker-compose.yml`. The only writable volume is `./data`
(bronze/silver/gold Parquet output).

### C. API / UI separately (existing infrastructure)

```bash
make api   # uvicorn app.api:app --port 8000
make ui    # streamlit run ui/streamlit_app.py
```

## 2. Configure — per-customer, from discovery (never from code)

Copy the template and agree every value with Finance/AP before go-live:

```bash
cp config/customer-template.json config/<customer>.json
python -m app.cli --config config/<customer>.json demo
```

| Config block | Agree with | Notes |
|---|---|---|
| `customer_name` | Sponsor | Replace `REPLACE_ME` |
| `price_tolerance_pct/abs`, `inflated_price_red_pct` | AP manager + procurement | When is a price difference acceptable vs dispute vs hard stop? |
| `approval_thresholds`, `dual_approval_thresholds` (per currency) | CFO / treasury | Above threshold = human; above dual = two humans |
| `expected_tax_rates` | Tax/compliance | Per vendor country (GST/VAT/sales tax) |
| `duplicate_window_days`, `split_window_days` | AP + audit | How far back duplicates/split patterns are screened |
| `bank_change_cooling_off_days` | Treasury + audit | Days before first payment to new bank details |
| `agent_low_confidence_threshold`, `low_confidence_threshold` | AP manager | Below this, escalate instead of recommending/guessing |
| `roles` | Audit / IT security | viewer / approver / admin permission lists |
| `cost_assumptions`, `roi_assumptions`, `fx_to_usd` | CFO | Printed next to every ROI number; verify LLM token prices on the customer's Azure price sheet |
| `exception_rates` | — (generator only) | Synthetic-data injection rates; irrelevant for real invoice feeds |

Invalid config fails fast: `CustomerConfig` is a strict Pydantic model
(`app/config.py`), and `tests/test_deployment_kit.py` proves the
template loads.

## 3. Connect real systems (pilot integration points)

The pilot ships with honest seams, each behind an interface:

- **Invoice intake:** replace the seeded generator with the customer's
  email/portal/EDI feeds feeding the same bronze landing contract.
- **ERP:** `app/erp.py` is an idempotent mock connector with a
  live-ready interface — swap its posting call for the real ERP API;
  idempotency keys and red-rejection stay in VouchGate.
- **Vendor master / POs / receipts:** loaded as reference data for
  validation, matching and screening; in production these sync from the
  ERP (see [azure-mapping.md](azure-mapping.md)).
- **LLM provider:** deterministic by default. For Azure OpenAI
  explanations set `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`,
  `AZURE_OPENAI_DEPLOYMENT` (and `VOUCHGATE_PROVIDER=azure` where
  applicable) via environment/secret store — never commit keys.
  PII/bank redaction runs before any provider call.
- **Identity:** API callers pass `X-User` / `X-Role` headers in the
  pilot; production puts the API behind the customer's IdP and maps
  groups to viewer/approver/admin.

## 4. Verify before go-live (gates, in order)

```bash
make verify                                  # 86 tests, ruff, eval, safety 50/50
python -m app.cli eval --phase2              # labelled + agent/safety report
python -m app.cli safety-eval                # hard gate: 0 unsafe postings
python -m app.cli load-test --invoices 100000 --ocr-probe
curl http://localhost:8000/health            # {"status":"ok",...,"version":"1.0.0"}
```

For a real customer, add a labelled pilot slice from their own
historical invoices (with Finance-agreed expected outcomes) and require
the same gates to pass on it before widening — see
[pilot-playbook.md](pilot-playbook.md).

## 5. Health checks and observability

- `GET /health` — liveness (also the Docker healthcheck).
- `GET /metrics` — queue/signal metrics (role-checked).
- `GET /invoices/{submission_id}/audit` — per-invoice audit drill-down;
  hash chain verification is exposed in the service and tested.
- CLI `queue --signal amber|red` — queue depth without the UI.
- Batch runs write bronze/silver/gold Parquet under `data/` plus a
  machine-readable summary JSON for dashboards.

## 6. Rollback

Customer-specific surface is deliberately small, so rollback is boring:

1. **Config rollback:** restore the previous `config/<customer>.json`
   (keep it in version control) and restart API/UI. Tolerances,
   thresholds and roles revert instantly; no code change.
2. **Connector rollback:** point the ERP connector back to the mock /
   previous endpoint; idempotency keys prevent double posting during
   the switch.
3. **Version rollback:** redeploy the previous image tag
   (`vouchgate:<previous>`) or `git checkout` the previous release;
   data partitions and audit log are append-only and remain readable.
4. **Full stop:** stop the services. Invoices on payment hold stay held;
   nothing posts without the service and a human decision. The audit
   log preserves exactly what happened up to the stop.

## 7. Security checklist for the pilot

- [ ] API behind customer IdP; header roles replaced by group mapping
- [ ] Secrets only in env/secret store; none in config or image
- [ ] Bank/tax details masked in logs, UI and reports (built in)
- [ ] Maker-checker + cooling-off agreed with treasury/audit
- [ ] Dual-approval thresholds agreed with CFO
- [ ] Audit log export/retention agreed with compliance
- [ ] Safety gate green in CI on the exact deployed commit
