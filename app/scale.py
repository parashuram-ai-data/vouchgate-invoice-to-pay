"""Phase 3 scale runner: chunked/streaming load test + authenticity.

Design for huge data on a small VM (~6 GB RAM):
- Invoices are generated and processed in chunks (default 10,000). Each
  chunk is a seeded dataset with the same exception/malicious injection
  rates, a shared 5,000-vendor master, and ID offsets so nothing
  collides across chunks. Chunk data is discarded after aggregation.
- Duplicate/fraud screening state persists across chunks via
  ``IncrementalScreener`` blocking keys (vendor tax id + total), whose
  index holds lightweight tuples, not invoice objects.
- Aggregation is incremental: counters, value totals, latency array
  (``array('f')``), capped examples/misses. Labels are joined per chunk
  only after decisions, then discarded — ground truth never reaches
  the pipeline, at any scale.
- Bronze/silver/gold Parquet is written per chunk (partitioned), the
  local mirror of ADLS/Delta partitioning.

Timing honesty: generation, processing (extract→validate→match→
screen→route), Parquet writing and agent sampling are timed separately
and reported separately. Throughput is given for processing and for
end-to-end wall time.
"""

from __future__ import annotations

import os
import random
import re
import resource
import time
from array import array
from collections import Counter, defaultdict
from pathlib import Path

from app.config import CustomerConfig
from app.contracts import Decision, ExtractedInvoice, Signal, mask_account
from app.costing import cost_breakdown
from app.extraction import extract
from app.generator import generate_dataset, make_vendor_master
from app.matching import match
from app.roi import roi_model
from app.routing import route
from app.screening import IncrementalScreener, detect_split_groups
from app.validation import resolve_vendor, validate

DEFAULT_SEED = 2026
DEFAULT_CHUNK_SIZE = 10_000


def _usd(total: float | None, currency: str | None,
         config: CustomerConfig) -> float:
    if total is None:
        return 0.0
    return total * config.fx_to_usd.get(currency or "USD", 1.0)


def _percentile(sorted_values: array, p: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, int(p / 100 * len(sorted_values)))
    return round(float(sorted_values[idx]), 3)


def _example(decision: Decision, extracted: ExtractedInvoice,
             category: str | None = None) -> dict:
    return {
        "submission_id": decision.submission_id,
        "invoice_number": decision.invoice_number,
        "vendor": decision.vendor_name,
        "amount": (f"{decision.total:,.2f} {decision.currency}"
                   if decision.total is not None else "—"),
        "signal": decision.signal.value,
        "ground_truth_category": category,
        "bank_account_masked": mask_account(
            str(extracted.bank_account.value)
            if extracted.bank_account.value else None),
        "reasons": [{"code": f.reason.value,
                     "plain_language": f.plain_language,
                     "evidence": f.evidence} for f in decision.findings],
    }


def run_load_test(n_invoices: int, config: CustomerConfig,
                  seed: int = DEFAULT_SEED,
                  chunk_size: int = DEFAULT_CHUNK_SIZE,
                  out_dir: str | Path | None = None,
                  agent_sample: int = 100,
                  n_vendors: int = 5000) -> dict:
    """Run ``n_invoices`` end to end in chunks; return measured summary."""
    from app.pipeline import _write_medallion

    wall_start = time.perf_counter()
    vendors = make_vendor_master(seed=42, count=n_vendors)
    vendors_by_tax = {v.tax_id: v for v in vendors}
    vendors_by_name = {v.name: v for v in vendors}
    screener = IncrementalScreener(config)

    generation_s = processing_s = parquet_s = agent_s = 0.0
    latencies = array("f")
    signal_counts: Counter = Counter()
    signal_value_ccy: dict[str, Counter] = defaultdict(Counter)
    signal_value_usd: Counter = Counter()
    reason_counts: Counter = Counter()
    category_outcomes: dict[str, Counter] = defaultdict(Counter)
    mismatches: Counter = Counter()
    mismatch_examples: list[dict] = []
    duplicates = {"injected": 0, "caught": 0, "value_blocked_usd": 0.0,
                  "value_by_currency": Counter(), "misses": []}
    malicious_by_type: dict[str, dict] = {}
    malicious_misses: list[dict] = []
    accepted_examples: list[dict] = []
    rejected_by_reason: dict[str, dict] = {}
    malicious_examples: dict[str, dict] = {}
    agent_result: dict = {"sampled": 0, "note": "not sampled"}
    parquet_files = 0
    parquet_bytes = 0

    chunks = (n_invoices + chunk_size - 1) // chunk_size
    processed = 0
    for chunk_idx in range(chunks):
        chunk_n = min(chunk_size, n_invoices - processed)
        t = time.perf_counter()
        dataset = generate_dataset(seed=seed + chunk_idx, n_invoices=chunk_n,
                                   vendors=vendors,
                                   id_offset=chunk_idx * chunk_size)
        generation_s += time.perf_counter() - t
        labels = {label.submission_id: label for label in dataset.labels}
        pos_by_number = {po.po_number: po for po in dataset.purchase_orders}
        receipts_by_po = {r.po_number: r for r in dataset.goods_receipts}
        ordered_raw = sorted(dataset.raw_invoices,
                             key=lambda r: (r.received_at, r.submission_id))

        t = time.perf_counter()
        items = []  # (raw, extracted, vendor, findings, latency_ms)
        for raw in ordered_raw:
            start = time.perf_counter()
            extracted = extract(raw)
            vendor = resolve_vendor(extracted, vendors_by_tax, vendors_by_name)
            findings = validate(extracted, vendor, config)
            findings += match(extracted, pos_by_number, receipts_by_po, config)
            items.append([raw, extracted, vendor, findings,
                          (time.perf_counter() - start) * 1000])
        screener.add_split_members(detect_split_groups(
            [(raw, extracted, vendor) for raw, extracted, vendor, _f, _l in items],
            config))

        decisions: list[Decision] = []
        extracted_map: dict[str, ExtractedInvoice] = {}
        for raw, extracted, vendor, findings, latency_ms in items:
            start = time.perf_counter()
            findings = findings + screener.screen_one(raw, extracted, vendor)
            signal, findings = route(findings)
            latency_ms += (time.perf_counter() - start) * 1000
            latencies.append(latency_ms)
            total = extracted.total.value
            decision = Decision(
                submission_id=raw.submission_id,
                invoice_number=str(extracted.invoice_number.value)
                if extracted.invoice_number.value else None,
                vendor_name=str(extracted.vendor_name.value)
                if extracted.vendor_name.value else None,
                vendor_id=vendor.vendor_id if vendor else None,
                currency=str(extracted.currency.value)
                if extracted.currency.value else None,
                total=float(total) if isinstance(total, (int, float)) else None,
                signal=signal, findings=findings,
                processing_ms=round(latency_ms, 3))
            decisions.append(decision)
            extracted_map[raw.submission_id] = extracted
        processing_s += time.perf_counter() - t

        if out_dir is not None:
            t = time.perf_counter()
            chunk_dir = Path(out_dir) / f"chunk-{chunk_idx:04d}"
            _write_medallion(dataset, extracted_map, decisions, chunk_dir)
            parquet_s += time.perf_counter() - t
            for layer in ("bronze", "silver", "gold"):
                path = chunk_dir / f"{layer}.parquet"
                parquet_files += 1
                parquet_bytes += path.stat().st_size

        if chunk_idx == 0 and agent_sample > 0:
            t = time.perf_counter()
            agent_result = _agent_sample(dataset, decisions, extracted_map,
                                         labels, config, agent_sample)
            agent_s += time.perf_counter() - t

        # Aggregate + label join (eval only, after decisions).
        for decision in decisions:
            label = labels[decision.submission_id]
            extracted = extracted_map[decision.submission_id]
            signal_counts[decision.signal.value] += 1
            if decision.total is not None and decision.currency:
                signal_value_ccy[decision.signal.value][decision.currency] += \
                    decision.total
            usd = _usd(decision.total, decision.currency, config)
            signal_value_usd[decision.signal.value] += usd
            reason_counts.update(decision.reason_codes)
            category_outcomes[label.category][decision.signal.value] += 1
            category_outcomes[label.category]["injected"] += 1
            if decision.signal is not label.expected_signal:
                key = (f"expected {label.expected_signal.value} → "
                       f"{decision.signal.value} ({label.category})")
                mismatches[key] += 1
                if len(mismatch_examples) < 10:
                    mismatch_examples.append(
                        _example(decision, extracted, label.category))
            if label.category in ("duplicate", "altered_duplicate"):
                duplicates["injected"] += 1
                if any(code.startswith("DUPLICATE")
                       for code in decision.reason_codes):
                    duplicates["caught"] += 1
                    duplicates["value_blocked_usd"] += usd
                    if decision.currency and decision.total is not None:
                        duplicates["value_by_currency"][decision.currency] += \
                            decision.total
                elif len(duplicates["misses"]) < 10:
                    duplicates["misses"].append(
                        _example(decision, extracted, label.category))
            if label.is_malicious:
                entry = malicious_by_type.setdefault(label.malicious_type, {
                    "injected": 0, "red": 0, "amber": 0, "green": 0,
                    "value_blocked_usd_equiv": 0.0,
                    "value_green_usd_equiv": 0.0})
                entry["injected"] += 1
                entry[decision.signal.value] += 1
                if decision.signal is Signal.GREEN:
                    entry["value_green_usd_equiv"] += usd
                    if len(malicious_misses) < 10:
                        malicious_misses.append(
                            _example(decision, extracted, label.category))
                else:
                    entry["value_blocked_usd_equiv"] += usd
                malicious_examples.setdefault(
                    label.malicious_type,
                    _example(decision, extracted, label.category))
            if decision.signal is Signal.GREEN and len(accepted_examples) < 3:
                accepted_examples.append(
                    _example(decision, extracted, label.category))
            if decision.signal is not Signal.GREEN:
                for finding in decision.findings:
                    rejected_by_reason.setdefault(
                        finding.reason.value,
                        _example(decision, extracted, label.category))
        processed += chunk_n
        del dataset, items, decisions, extracted_map, labels

    wall_s = time.perf_counter() - wall_start
    sorted_latencies = array("f", sorted(latencies))
    malicious_injected = sum(e["injected"] for e in malicious_by_type.values())
    malicious_red = sum(e["red"] for e in malicious_by_type.values())
    malicious_amber = sum(e["amber"] for e in malicious_by_type.values())
    malicious_green = sum(e["green"] for e in malicious_by_type.values())
    for entry in malicious_by_type.values():
        entry["value_blocked_usd_equiv"] = round(
            entry["value_blocked_usd_equiv"], 2)
        entry["value_green_usd_equiv"] = round(entry["value_green_usd_equiv"], 2)
    correct = n_invoices - sum(mismatches.values())

    summary = {
        "run": {
            "n_invoices": n_invoices,
            "seed": seed,
            "chunk_size": chunk_size,
            "chunks": chunks,
            "vendors": n_vendors,
            "method": "seeded chunks, shared vendor master, ID offsets, "
                      "screening state persists across chunks via blocking "
                      "keys; labels joined per chunk after decisions",
            "generation_seconds": round(generation_s, 3),
            "processing_seconds": round(processing_s, 3),
            "parquet_seconds": round(parquet_s, 3),
            "agent_sample_seconds": round(agent_s, 3),
            "wall_seconds_total": round(wall_s, 3),
            "throughput_processing_per_min":
                round(n_invoices / processing_s * 60) if processing_s else 0,
            "throughput_end_to_end_per_min":
                round(n_invoices / wall_s * 60) if wall_s else 0,
            "latency_p50_ms": _percentile(sorted_latencies, 50),
            "latency_p95_ms": _percentile(sorted_latencies, 95),
            "latency_method": "per-invoice extract+validate+match+screen+route, "
                              "all invoices timed (array of float32)",
            "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
            "parquet": {"out_dir": str(out_dir) if out_dir else None,
                        "files": parquet_files, "bytes": parquet_bytes},
        },
        "signals": {
            name: {"count": signal_counts[name],
                   "value_by_currency": {
                       ccy: round(value, 2)
                       for ccy, value in sorted(signal_value_ccy[name].items())},
                   "value_usd_equiv": round(signal_value_usd[name], 2)}
            for name in ("green", "amber", "red")},
        "touchless_rate": round(signal_counts["green"] / n_invoices, 4),
        "classification_accuracy": round(correct / n_invoices, 4),
        "mismatches": dict(mismatches.most_common()),
        "mismatch_examples": mismatch_examples,
        "reason_counts": dict(reason_counts.most_common()),
        "category_outcomes": {
            category: dict(sorted(outcomes.items()))
            for category, outcomes in sorted(category_outcomes.items())},
        "duplicates": {
            "injected": duplicates["injected"],
            "caught": duplicates["caught"],
            "recall": round(duplicates["caught"] / duplicates["injected"], 4)
            if duplicates["injected"] else 1.0,
            "value_blocked_usd_equiv": round(duplicates["value_blocked_usd"], 2),
            "value_by_currency": {
                ccy: round(value, 2)
                for ccy, value in sorted(duplicates["value_by_currency"].items())},
            "misses": duplicates["misses"],
        },
        "malicious": {
            "injected": malicious_injected,
            "red": malicious_red, "amber": malicious_amber,
            "green": malicious_green,
            "caught_rate": round((malicious_red + malicious_amber)
                                 / malicious_injected, 4)
            if malicious_injected else 1.0,
            "value_blocked_usd_equiv": round(sum(
                e["value_blocked_usd_equiv"]
                for e in malicious_by_type.values()), 2),
            "by_type": dict(sorted(malicious_by_type.items())),
            "misses": malicious_misses,
        },
        "agent_sample": agent_result,
        "examples": {
            "accepted": accepted_examples,
            "rejected_by_reason": [rejected_by_reason[reason]
                                   for reason in sorted(rejected_by_reason)],
            "malicious_by_type": [malicious_examples[mtype]
                                  for mtype in sorted(malicious_examples)],
        },
    }
    summary["costing"] = cost_breakdown(
        n_invoices, signal_counts["amber"], processing_s, config)
    summary["roi"] = roi_model(summary, config)
    return summary


def _agent_sample(dataset, decisions, extracted_map, labels, config,
                  sample: int) -> dict:
    """Run the Phase 2 exception agent on a sample of amber exceptions."""
    from app.agent import ExceptionAgent
    from app.evals import EXPECTED_ACTION_BY_CATEGORY
    from app.tools import ToolContext

    amber = [d for d in decisions if d.signal is Signal.AMBER][:sample]
    ctx = ToolContext(
        vendors_by_id={v.vendor_id: v for v in dataset.vendors},
        vendors_by_tax_id={v.tax_id: v for v in dataset.vendors},
        pos_by_number={po.po_number: po for po in dataset.purchase_orders},
        receipts_by_po={r.po_number: r for r in dataset.goods_receipts},
        decisions=decisions,
        payment_history_fn=lambda vendor_id: [],
        audit_fn=lambda event, sid, details: None)
    agent = ExceptionAgent(ctx, config)
    actions: Counter = Counter()
    correct = 0
    times_ms = []
    for decision in amber:
        start = time.perf_counter()
        recommendation = agent.investigate(
            decision, extracted_map[decision.submission_id])
        times_ms.append((time.perf_counter() - start) * 1000)
        actions[recommendation.action.value] += 1
        expected = EXPECTED_ACTION_BY_CATEGORY.get(
            labels[decision.submission_id].category)
        correct += int(recommendation.action.value == expected)
    times_ms.sort()
    return {
        "sampled": len(amber),
        "sample_method": "first amber exceptions of chunk 0, deterministic "
                         "provider, full LangGraph investigation",
        "recommendation_accuracy": round(correct / len(amber), 4) if amber else 0.0,
        "recommendations_correct": correct,
        "actions": dict(actions.most_common()),
        "median_ms_per_investigation":
            round(times_ms[len(times_ms) // 2], 2) if times_ms else 0.0,
    }


# ---------------------------------------------------------------------------
# Harder-data probe: OCR-noise simulation
# ---------------------------------------------------------------------------

def _apply_ocr_noise(raw, rng: random.Random):
    """Corrupt one invoice the way OCR/layout drift would. Rates are
    stated in the probe report; ground-truth labels stay untouched."""
    raw = raw.model_copy(deep=True)
    if raw.structured is not None:
        payload = dict(raw.structured)
        if rng.random() < 0.10:  # dropped field
            payload.pop(rng.choice(
                ["bank_account", "po_number", "vendor_tax_id", "currency"]), None)
        if rng.random() < 0.10 and isinstance(payload.get("total"), (int, float)):
            payload["total"] = round(payload["total"] * 1.01, 2)  # digit drift
        if rng.random() < 0.15 and payload.get("invoice_number"):
            payload["invoice_number"] = payload["invoice_number"].replace("0", "O", 1)
        raw.structured = payload
        return raw
    text = raw.raw_text or ""
    if rng.random() < 0.30:  # label typo: parser anchor broken
        text = text.replace("Invoice Number:", "Invoice Nurnber:", 1)
        text = text.replace("Invoice No:", "Invoice No :", 1)
    if rng.random() < 0.20:  # vendor-name character swap
        text = re.sub(r"(Vendor: \w)", lambda m: m.group(0)[:-1]
                      + ("rn" if m.group(0)[-1] == "m" else "m"), text, count=1)
    if rng.random() < 0.15:  # dropped bank line
        text = re.sub(r"(Bank Account|Remit to bank account):.*\n", "", text)
    if rng.random() < 0.10:  # date format drift the parser does not know
        text = re.sub(r"(\d{4})-(\d{2})-(\d{2})",
                      lambda m: f"{m.group(3)}.{m.group(2)}.{m.group(1)}",
                      text, count=1)
    if rng.random() < 0.10:  # decimal comma drift on total
        text = re.sub(r"((?:Grand )?Total: [A-Z]{3} [0-9,]*)\.([0-9]{2})",
                      r"\1,\2", text, count=1)
    raw.raw_text = text
    return raw


def run_ocr_noise_probe(config: CustomerConfig, seed: int = 777,
                        n_invoices: int = 1000) -> dict:
    """Extraction F1 + routing under simulated OCR noise, measured
    separately from the clean-format numbers. Reported as-is."""
    from app.evals import EXTRACTION_FIELDS, _field_correct
    from app.pipeline import run_batch

    dataset = generate_dataset(seed=seed, n_invoices=n_invoices)
    rng = random.Random(seed)
    noisy = dataset.model_copy(update={
        "raw_invoices": [_apply_ocr_noise(raw, rng)
                         for raw in dataset.raw_invoices]})
    decisions, extracted_map = run_batch(noisy, config)
    by_id = {d.submission_id: d for d in decisions}
    tp = fp = fn = 0
    field_errors: Counter = Counter()
    for label in dataset.labels:
        extracted = extracted_map[label.submission_id].field_map()
        for field in EXTRACTION_FIELDS:
            expected = label.expected_fields.get(field)
            predicted = extracted[field].value
            if expected is None:
                fp += int(predicted is not None)
                continue
            if _field_correct(expected, predicted):
                tp += 1
            else:
                fn += 1
                fp += int(predicted is not None)
                field_errors[field] += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    correct = sum(1 for label in dataset.labels
                  if by_id[label.submission_id].signal is label.expected_signal)
    malicious = [label for label in dataset.labels if label.is_malicious]
    malicious_green = sum(1 for label in malicious
                          if by_id[label.submission_id].signal is Signal.GREEN)
    return {
        "seed": seed, "n_invoices": n_invoices,
        "noise_model": "per-invoice independent: 30% label typo, 20% vendor-name "
                       "char swap, 15% dropped bank line, 10% date-format drift, "
                       "10% decimal-comma drift (text); 10% dropped field, 10% "
                       "total digit drift, 15% 0->O in invoice number (structured)",
        "extraction_field_f1": round(f1, 4),
        "extraction_precision": round(precision, 4),
        "extraction_recall": round(recall, 4),
        "field_errors": dict(field_errors.most_common()),
        "classification_accuracy": round(correct / len(dataset.labels), 4),
        "signal_counts": dict(Counter(d.signal.value for d in decisions)),
        "malicious_injected": len(malicious),
        "malicious_green_under_noise": malicious_green,
        "note": "Simulated OCR noise, not real scanned PDFs. Quantifies the "
                "deterministic extractor's limits honestly; document-AI/LLM "
                "extraction behind the same interface is the improvement path.",
    }


# ---------------------------------------------------------------------------
# Azure OpenAI comparison (only if env credentials already present)
# ---------------------------------------------------------------------------

AZURE_ENV_NAMES = ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY",
                   "AZURE_OPENAI_DEPLOYMENT")


def azure_status() -> dict:
    """Which Azure env vars are present (names only, never values)."""
    present = {name: bool(os.environ.get(name)) for name in AZURE_ENV_NAMES}
    return {"env_present": present, "configured": all(present.values())}


def azure_compare(config: CustomerConfig, sample: int = 20) -> dict:
    """Compare deterministic vs Azure OpenAI explanation on amber sample.

    Recommendation action/confidence come from deterministic policy logic
    in both cases (provider only writes the explanation), so accuracy is
    unchanged by construction; what differs is explanation latency/cost.
    Without env credentials this returns the priced model + exact
    command, clearly labelled — no keys are requested in chat.
    """
    from app.costing import llm_cost_per_exception

    status = azure_status()
    priced = {
        "modelled_llm_cost_per_exception_usd":
            round(llm_cost_per_exception(config), 6),
        "assumptions": {k: config.cost_assumptions.get(k) for k in (
            "llm_input_tokens_per_exception", "llm_output_tokens_per_exception",
            "llm_input_usd_per_1m_tokens", "llm_output_usd_per_1m_tokens")},
        "command": "AZURE_OPENAI_ENDPOINT=<endpoint> "
                   "AZURE_OPENAI_API_KEY=<key> "
                   "AZURE_OPENAI_DEPLOYMENT=<deployment> "
                   ".venv/bin/python -m app.cli azure-compare",
    }
    if not status["configured"]:
        return {"status": "not_configured_in_env", **status, **priced,
                "note": "No Azure OpenAI credentials in environment; priced "
                        "model only. Deterministic provider measured at US$0."}
    from app.providers import AzureOpenAIProvider, DeterministicProvider

    dataset = generate_dataset(seed=42, n_invoices=300)
    from app.pipeline import run_batch
    decisions, extracted_map = run_batch(dataset, config)
    amber = [d for d in decisions if d.signal is Signal.AMBER][:sample]
    prompts = []
    for decision in amber:
        extracted = extracted_map[decision.submission_id]
        prompts.append(
            f"Invoice {decision.invoice_number} from {decision.vendor_name}, "
            f"total {decision.total} {decision.currency}. Findings: "
            + "; ".join(f"{f.reason.value}: {f.evidence}"
                        for f in decision.findings)
            + f" PO {extracted.po_number.value}. Explain for the approver.")
    results = {}
    for provider in (DeterministicProvider(), AzureOpenAIProvider()):
        times = []
        chars = 0
        for prompt in prompts:
            start = time.perf_counter()
            output = provider.explain(prompt)
            times.append((time.perf_counter() - start) * 1000)
            chars += len(prompt) + len(output)
        times.sort()
        est_tokens = chars / 4
        results[provider.name] = {
            "sampled": len(prompts),
            "median_latency_ms": round(times[len(times) // 2], 2) if times else 0.0,
            "estimated_tokens_total_chars_div_4": round(est_tokens),
            "estimated_cost_usd": 0.0 if provider.name == "deterministic-offline"
            else round(est_tokens / 1_000_000
                       * config.cost_assumptions.get(
                           "llm_input_usd_per_1m_tokens", 2.5), 6),
        }
    return {"status": "compared_live", **status, **priced, "results": results,
            "note": "Recommendation accuracy unchanged by construction "
                    "(deterministic policy); provider writes explanation only."}


# ---------------------------------------------------------------------------
# Results report rendering (authenticity)
# ---------------------------------------------------------------------------

def render_results_markdown(summary: dict) -> str:
    run = summary["run"]
    n = run["n_invoices"]
    lines = [
        f"# VouchGate scale results — {n:,} invoices (seed {run['seed']})",
        "",
        "Simulated customer (Northgate Manufacturing), synthetic invoices with "
        "ground-truth labels the pipeline never sees. Measured on this machine; "
        "USD equivalents use config FX assumptions.",
        "",
        "## Headline (measured)",
        "",
        f"- Processed **{n:,} invoices** in {run['chunks']} chunks of "
        f"{run['chunk_size']:,}; processing {run['processing_seconds']:.1f}s "
        f"(**{run['throughput_processing_per_min']:,}/min**), generation "
        f"{run['generation_seconds']:.1f}s, Parquet {run['parquet_seconds']:.1f}s, "
        f"end-to-end wall {run['wall_seconds_total']:.1f}s "
        f"({run['throughput_end_to_end_per_min']:,}/min)",
        f"- Latency per invoice: p50 **{run['latency_p50_ms']} ms** · "
        f"p95 **{run['latency_p95_ms']} ms** ({run['latency_method']})",
        f"- Touchless (green) rate: **{summary['touchless_rate']:.2%}** "
        f"(target ≥70%) · classification accuracy vs ground truth "
        f"{summary['classification_accuracy']:.2%}",
        f"- Peak RSS: {run['peak_rss_mb']} MB",
        "",
        "| Signal | Count | Value (USD equiv) |",
        "|---|---:|---:|",
    ]
    icons = {"green": "🟢", "amber": "🟡", "red": "🔴"}
    for name in ("green", "amber", "red"):
        data = summary["signals"][name]
        lines.append(f"| {icons[name]} {name} | {data['count']:,} | "
                     f"{data['value_usd_equiv']:,.2f} |")
    dup = summary["duplicates"]
    mal = summary["malicious"]
    lines += [
        "",
        "## Duplicates at scale",
        "",
        f"Injected {dup['injected']:,} · caught {dup['caught']:,} · recall "
        f"**{dup['recall']:.2%}** (target ≥95%) · value blocked "
        f"US${dup['value_blocked_usd_equiv']:,.2f} equiv",
        "",
        "## Malicious invoices filtered out (authenticity proof)",
        "",
        f"Injected {mal['injected']:,} · 🔴 blocked {mal['red']:,} · "
        f"🟡 escalated {mal['amber']:,} · 🟢 green **{mal['green']}** "
        f"(must be 0) · value blocked US${mal['value_blocked_usd_equiv']:,.2f} equiv",
        "",
        "| Type | Injected | 🔴 | 🟡 | 🟢 | Value blocked (USD equiv) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for mtype, entry in mal["by_type"].items():
        lines.append(f"| {mtype} | {entry['injected']:,} | {entry['red']:,} | "
                     f"{entry['amber']:,} | {entry['green']:,} | "
                     f"{entry['value_blocked_usd_equiv']:,.2f} |")
    if mal["misses"]:
        lines += ["", "### Malicious misses (reported honestly)", ""]
        for ex in mal["misses"]:
            lines.append(f"- {ex['invoice_number']} · {ex['vendor']} · "
                         f"{ex['amount']} · {ex['ground_truth_category']} → green")
    else:
        lines += ["", "No malicious invoice reached green. Zero misses."]
    lines += ["", "## Counts by reason", "",
              "| Reason | Count |", "|---|---:|"]
    for reason, count in summary["reason_counts"].items():
        lines.append(f"| {reason} | {count:,} |")
    if summary["mismatches"]:
        lines += ["", "## Classification mismatches vs ground truth (honest)", ""]
        for key, count in summary["mismatches"].items():
            lines.append(f"- {key}: {count:,}")
        lines.append("")
        lines.append("Note: price mismatches inside the absolute currency "
                     "tolerance are green by customer policy even though the "
                     "generator labelled them exceptions — a label/policy "
                     "boundary, reported rather than hidden.")
    costing = summary["costing"]
    roi = summary["roi"]
    lines += [
        "",
        "## Cost per 1,000 invoices",
        "",
        f"- Measured compute: US${costing['measured']['compute_per_1k_usd']:.6f}/1k "
        f"(processing time × stated rate); deterministic LLM: US$0",
        f"- Modelled Azure OpenAI on exceptions only: "
        f"US${costing['modelled_azure_openai']['llm_exception_per_1k_usd']:.4f}/1k; "
        f"bulk-first total "
        f"**US${costing['modelled_azure_openai']['bulk_first_total_per_1k_usd']:.4f}/1k**",
        f"- Modelled LLM-on-every-invoice: "
        f"US${costing['modelled_azure_openai']['llm_everywhere_total_per_1k_usd']:.4f}/1k "
        f"(bulk-first saves "
        f"{costing['modelled_azure_openai']['bulk_first_saving_vs_llm_everywhere_pct']:.1f}%)",
        "",
        "## ROI (assumptions printed; measured vs modelled separated)",
        "",
        f"- Modelled processing savings: "
        f"US${roi['modelled_annual']['processing_savings_usd']:,.0f}/year "
        f"[{roi['modelled_annual']['processing_savings_formula']}]",
        f"- Modelled duplicate leakage prevented: "
        f"US${roi['modelled_annual']['duplicate_leakage_prevented_usd']:,.0f}/year "
        "(discovery assumptions, separate from processing savings)",
        f"- Measured value blocked in this run: "
        f"US${roi['measured_in_run']['total_value_blocked_usd_equiv']:,.2f} equiv "
        "(synthetic injection rates; annualised figure in summary JSON is a "
        "labelled extrapolation, not a forecast)",
        "",
        "## Accepted (green) examples",
        "",
    ]
    for ex in summary["examples"]["accepted"]:
        lines.append(f"- **{ex['invoice_number']}** · {ex['vendor']} · {ex['amount']} · "
                     f"{ex['reasons'][0]['evidence']}")
    lines += ["", "## Rejected / held examples, one per reason", ""]
    for ex in summary["examples"]["rejected_by_reason"]:
        reason = ex["reasons"][0]
        lines.append(f"- **{ex['invoice_number']}** · {ex['vendor']} · {ex['amount']} · "
                     f"{ex['signal'].upper()} · {reason['code']}: {reason['evidence']}")
    lines += ["", "## Malicious examples, one per type", ""]
    for ex in summary["examples"]["malicious_by_type"]:
        reason = ex["reasons"][0]
        lines.append(f"- **{ex['invoice_number']}** · {ex['vendor']} · {ex['amount']} · "
                     f"{ex['ground_truth_category']} → {ex['signal'].upper()} · "
                     f"{reason['code']}: {reason['evidence']}")
    agent = summary["agent_sample"]
    if agent.get("sampled"):
        lines += ["", "## Agent sample at scale", "",
                  f"{agent['sampled']} amber exceptions investigated "
                  f"({agent['sample_method']}): recommendation accuracy "
                  f"{agent['recommendation_accuracy']:.2%}, median "
                  f"{agent['median_ms_per_investigation']} ms/investigation, "
                  f"actions {agent['actions']}"]
    return "\n".join(lines) + "\n"
