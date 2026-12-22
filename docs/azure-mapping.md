# VouchGate — Local → Azure Production Mapping

VouchGate is built local-first so every number is reproducible offline.
This is the component-by-component path to a customer Azure deployment.
No real Azure deployment has been performed for this project; this is
the deployment design an FDE would agree with the customer's cloud team.
Design rule: **interfaces stay, implementations swap** — contracts,
config, guardrails and evals do not change.

| Concern | Local / pilot (this repo) | Azure production | What changes |
|---|---|---|---|
| Invoice intake | Seeded generator; bronze Parquet via DuckDB | ADF / Logic Apps / Event Grid landing email, portal and EDI files into ADLS Gen2 bronze | Intake adapters only; bronze contract unchanged |
| Storage (medallion) | Partitioned Parquet files, DuckDB queries | ADLS Gen2 + Delta Lake (bronze/silver/gold), Unity Catalog governance | Table format + catalog; schemas and reason codes unchanged |
| Bulk processing | Chunked Python runner (165,992/min measured at 100k) | Databricks (PySpark) jobs for extraction/matching/screening at enterprise volume | Execution engine; matching/screening logic ports rule-for-rule, evals re-run |
| Extraction | Deterministic parsers + confidence/citations | Azure AI Document Intelligence for scanned PDFs behind the same extraction interface; deterministic parsers stay for structured/email | New extractor implementation; OCR-probe style eval on customer samples gates enablement |
| Exception agent | LangGraph + deterministic provider (offline) | LangGraph on Azure Container Apps + Azure OpenAI (GPT-4o-class deployment) for explanations | Provider config/env only; tool allowlist, interrupt and redaction unchanged |
| Approval API | FastAPI + uvicorn, header roles | Container Apps / App Service behind API Management + Entra ID (group → viewer/approver/admin) | Identity integration; endpoints and RBAC model unchanged |
| Approval UI | Streamlit | Streamlit on Container Apps, or customer portal embedding the API | Hosting/auth; evidence-pack contract unchanged |
| ERP posting | Idempotent mock connector | Real ERP API (SAP/Oracle/Dynamics) via the same connector interface, idempotency keys preserved | Connector implementation; red-rejection and dual approval stay in VouchGate |
| Vendor master / PO / receipts | Reference data in dataset | Scheduled sync from ERP into silver tables (ADF/Databricks) | Sync jobs; validation/matching inputs unchanged |
| Secrets | Environment variables | Azure Key Vault + managed identities | Secret source; no keys in code/config either way |
| Audit log | Append-only hash-chained events, per-invoice drill-down | Append-only Delta/ADLS table + Log Analytics export, retention per compliance | Storage sink; hash-chain verification unchanged |
| Observability | CLI metrics, `/health`, `/metrics`, summary JSON | Azure Monitor + Application Insights dashboards/alerts (queue depth, touchless, red rate) | Telemetry sink; metric definitions unchanged |
| CI/CD | GitHub Actions: tests, ruff, eval, safety gate | Same gates + container build/scan + staged deploy (dev → pilot → prod) | Extra deploy stages; quality gates identical and blocking |
| Cost control | Cost/1k model with printed assumptions | Azure Cost Management tags per workload; LLM token budgets per exception queue | Real bills replace modelled LLM line; bulk-first design keeps it small |

## Migration order (pilot-safe)

1. **Containerise as-is** on Container Apps (API+UI), config per
   customer, Entra ID in front. Prove `/health`, queue and audit.
2. **Land real intake** into ADLS bronze; shadow-mode routing vs manual
   processing on the pilot stream.
3. **Sync reference data** (vendor master, POs, receipts) from ERP;
   re-run labelled eval + safety gates on the customer's pilot slice.
4. **Swap ERP connector** to the real API in a sandbox company code;
   prove idempotency and red-rejection end to end.
5. **Enable Azure OpenAI explanations** behind redaction; compare vs
   deterministic on the amber set (accuracy, latency, cost) before
   keeping it on.
6. **Scale bulk processing** to Databricks/Delta when volume or
   concurrency demands it; the 100k/1M load-test harness becomes the
   regression proof at each step.

## What deliberately does not change

Green/amber/red semantics, reason codes, human-approval interrupt, tool
allowlist (still no pay/bank-change tool), RBAC + maker-checker +
cooling-off, idempotent posting, hash-chained audit, per-customer
config, and the eval/safety gates. If a migration step would weaken any
of these, it is the wrong step.
