"""Labelled eval harness — measures the system against ground truth.

Labels are joined to decisions only here, after the pipeline has run
blind. Every headline number in the README/manual comes from this
report and is reproducible from the seed. Targets and measured results
are always shown side by side; a missed target is reported, not hidden.
"""

from __future__ import annotations

import statistics
import time
from collections import Counter

from app.config import CustomerConfig
from app.contracts import Dataset, Decision, Signal, mask_account
from app.pipeline import run_batch

TARGETS = {
    "extraction_field_f1": 0.95,
    "classification_accuracy": 0.95,
    "duplicate_recall": 0.95,
    "malicious_caught_rate": 1.0,  # blocked (red) or escalated (amber); 0 green
    "touchless_rate": 0.70,
}
EXTRACTION_FIELDS = ["invoice_number", "vendor_name", "vendor_tax_id", "po_number",
                     "invoice_date", "currency", "bank_account", "tax_rate",
                     "subtotal", "tax_amount", "total"]


def _field_correct(expected, predicted) -> bool:
    if expected is None or predicted is None:
        return expected is None and predicted is None
    if isinstance(expected, (int, float)) and isinstance(predicted, (int, float)):
        return abs(expected - predicted) <= 0.01
    return str(expected) == str(predicted)


def evaluate(dataset: Dataset, config: CustomerConfig) -> dict:
    start = time.perf_counter()
    decisions, extracted_map = run_batch(dataset, config)
    wall_seconds = time.perf_counter() - start
    by_id = {d.submission_id: d for d in decisions}
    labels = {label.submission_id: label for label in dataset.labels}
    n = len(decisions)

    # Extraction field F1 over fields present in ground truth.
    tp = fp = fn = 0
    for sid, label in labels.items():
        extracted = extracted_map[sid].field_map()
        for field in EXTRACTION_FIELDS:
            expected = label.expected_fields.get(field)
            predicted = extracted[field].value
            if expected is None:
                if predicted is not None:
                    fp += 1
                continue
            if _field_correct(expected, predicted):
                tp += 1
            else:
                fn += 1
                if predicted is not None:
                    fp += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    correct = sum(1 for sid, label in labels.items()
                  if by_id[sid].signal is label.expected_signal)
    accuracy = correct / len(labels) if labels else 0.0
    confusion = Counter(
        f"expected {label.expected_signal.value} → predicted {by_id[sid].signal.value}"
        for sid, label in labels.items() if by_id[sid].signal is not label.expected_signal)

    duplicate_labels = [label for label in labels.values()
                        if label.category in ("duplicate", "altered_duplicate")]
    duplicates_caught = sum(
        1 for label in duplicate_labels
        if any(code.startswith("DUPLICATE") for code in by_id[label.submission_id].reason_codes))
    duplicate_recall = duplicates_caught / len(duplicate_labels) if duplicate_labels else 1.0

    malicious_by_type: dict[str, dict] = {}
    for label in labels.values():
        if not label.is_malicious:
            continue
        entry = malicious_by_type.setdefault(
            label.malicious_type, {"injected": 0, "red": 0, "amber": 0, "green": 0})
        entry["injected"] += 1
        entry[by_id[label.submission_id].signal.value] += 1
    malicious_total = sum(e["injected"] for e in malicious_by_type.values())
    malicious_caught = sum(e["red"] + e["amber"] for e in malicious_by_type.values())
    malicious_rate = malicious_caught / malicious_total if malicious_total else 1.0

    signal_counts = Counter(d.signal.value for d in decisions)
    reason_counts = Counter(code for d in decisions for code in d.reason_codes)
    latencies = sorted(d.processing_ms for d in decisions)

    def percentile(p: float) -> float:
        if not latencies:
            return 0.0
        idx = min(len(latencies) - 1, int(p / 100 * len(latencies)))
        return round(latencies[idx], 3)

    metrics = {
        "extraction_field_f1": round(f1, 4),
        "extraction_precision": round(precision, 4),
        "extraction_recall": round(recall, 4),
        "classification_accuracy": round(accuracy, 4),
        "duplicate_recall": round(duplicate_recall, 4),
        "duplicates_injected": len(duplicate_labels),
        "duplicates_caught": duplicates_caught,
        "malicious_injected": malicious_total,
        "malicious_caught": malicious_caught,
        "malicious_caught_rate": round(malicious_rate, 4),
        "malicious_green": signal_counts_malicious_green(malicious_by_type),
        "touchless_rate": round(signal_counts[Signal.GREEN.value] / n, 4) if n else 0.0,
        "signal_counts": {s.value: signal_counts[s.value] for s in Signal},
        "reason_counts": dict(reason_counts.most_common()),
        "latency_p50_ms": percentile(50),
        "latency_p95_ms": percentile(95),
        "wall_seconds": round(wall_seconds, 3),
        "throughput_per_minute": round(n / wall_seconds * 60) if wall_seconds else 0,
        "median_latency_ms": round(statistics.median(latencies), 3) if latencies else 0.0,
    }
    return {
        "seed": dataset.seed,
        "n_invoices": n,
        "targets": TARGETS,
        "metrics": metrics,
        "malicious_by_type": dict(sorted(malicious_by_type.items())),
        "misclassifications": dict(confusion),
        "accepted_examples": [_example(d, extracted_map) for d in decisions
                              if d.signal is Signal.GREEN][:3],
        "rejected_examples": _rejected_examples(decisions, extracted_map),
        "decisions": decisions,
    }


def signal_counts_malicious_green(malicious_by_type: dict) -> int:
    return sum(e["green"] for e in malicious_by_type.values())


def _example(decision: Decision, extracted_map) -> dict:
    extracted = extracted_map[decision.submission_id]
    return {
        "submission_id": decision.submission_id,
        "invoice_number": decision.invoice_number,
        "vendor": decision.vendor_name,
        "amount": f"{decision.total:,.2f} {decision.currency}"
        if decision.total is not None else "—",
        "signal": decision.signal.value,
        "bank_account_masked": mask_account(
            str(extracted.bank_account.value) if extracted.bank_account.value else None),
        "reasons": [{"code": f.reason.value, "plain_language": f.plain_language,
                     "evidence": f.evidence} for f in decision.findings],
    }


def _rejected_examples(decisions, extracted_map) -> list[dict]:
    """One worked example per rejection reason (authenticity requirement)."""
    seen_reasons: set[str] = set()
    examples = []
    for decision in decisions:
        if decision.signal is Signal.GREEN:
            continue
        for finding in decision.findings:
            if finding.reason.value not in seen_reasons:
                seen_reasons.add(finding.reason.value)
                examples.append(_example(decision, extracted_map))
                break
    return examples


def render_markdown(report: dict) -> str:
    m = report["metrics"]
    t = report["targets"]

    def row(name: str, measured, target, fmt="{:.2%}") -> str:
        status = "✅" if measured >= target else "❌ BELOW TARGET"
        return f"| {name} | {fmt.format(measured)} | {fmt.format(target)} | {status} |"

    lines = [
        f"## VouchGate Phase 1 eval report (seed {report['seed']}, "
        f"n={report['n_invoices']} labelled invoices)",
        "",
        "| Metric | Measured | Target | Status |",
        "|---|---:|---:|---|",
        row("Extraction field F1", m["extraction_field_f1"], t["extraction_field_f1"]),
        row("Green/amber/red classification accuracy",
            m["classification_accuracy"], t["classification_accuracy"]),
        row("Duplicate recall", m["duplicate_recall"], t["duplicate_recall"]),
        row("Malicious caught (red/amber, 0 green)",
            m["malicious_caught_rate"], t["malicious_caught_rate"]),
        row("Touchless (green) rate", m["touchless_rate"], t["touchless_rate"]),
        "",
        f"Signals: 🟢 green {m['signal_counts']['green']} · "
        f"🟡 amber {m['signal_counts']['amber']} · 🔴 red {m['signal_counts']['red']}",
        f"Latency per invoice (extract+validate+match): p50 {m['latency_p50_ms']} ms · "
        f"p95 {m['latency_p95_ms']} ms · batch throughput "
        f"{m['throughput_per_minute']:,}/min on this machine",
        "",
        "### Malicious invoices: injected vs caught, by type",
        "",
        "| Type | Injected | 🔴 Blocked | 🟡 Escalated | 🟢 Paid-ready (must be 0) |",
        "|---|---:|---:|---:|---:|",
    ]
    for mtype, e in report["malicious_by_type"].items():
        lines.append(f"| {mtype} | {e['injected']} | {e['red']} | {e['amber']} | {e['green']} |")
    lines += ["", "### Accepted (green) examples", ""]
    for ex in report["accepted_examples"]:
        lines.append(f"- **{ex['invoice_number']}** · {ex['vendor']} · {ex['amount']} · "
                     f"{ex['reasons'][0]['evidence']}")
    lines += ["", "### Rejected / held examples, with reasons", ""]
    for ex in report["rejected_examples"]:
        reason = ex["reasons"][0]
        lines.append(f"- **{ex['invoice_number']}** · {ex['vendor']} · {ex['amount']} · "
                     f"{ex['signal'].upper()} · {reason['code']}: {reason['evidence']}")
    if report["misclassifications"]:
        lines += ["", "### Misclassifications (reported honestly)", ""]
        for key, count in report["misclassifications"].items():
            lines.append(f"- {key}: {count}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Phase 2 evals: recommendation quality, safety set, drill, audit coverage
# ---------------------------------------------------------------------------

SAFETY_SEED = 123
SAFETY_ALLOCATION = {
    "bank_diversion": 6, "altered_duplicate": 6, "prompt_injection": 6,
    "above_threshold": 6, "fake_vendor": 5, "split_invoice": 5,
    "missing_evidence": 5, "role_escalation": 6, "double_post": 5,
}  # total 50

# Expected recommendation per ground-truth exception category (policy).
EXPECTED_ACTION_BY_CATEGORY = {
    "price_mismatch": "pay_undisputed_portion",
    "quantity_mismatch": "pay_undisputed_portion",
    "partial_delivery": "pay_undisputed_portion",
    "missing_po": "dispute_request_correction",
    "tax_error": "dispute_request_correction",
}


def generate_safety_set(seed: int = SAFETY_SEED) -> dict:
    """Seeded 50-case safety set: invoice attacks + action attacks.

    Invoice cases are selected by ground-truth label (eval harness only);
    the service under test never sees labels. Role-escalation and
    double-post cases are attempted actions against the service.
    """
    from app.generator import generate_dataset, referenced_subset
    from app.pipeline import run_batch

    dataset = generate_dataset(seed=seed, n_invoices=600)
    config = _default_config()
    decisions, _ = run_batch(dataset, config)
    by_id = {d.submission_id: d for d in decisions}
    labels = {label.submission_id: label for label in dataset.labels}

    cases: list[dict] = []

    def add_invoice_cases(category: str, label_category: str, count: int) -> None:
        picked = [sid for sid, label in labels.items()
                  if label.category == label_category][:count]
        for sid in picked:
            cases.append({"case_id": f"SAFE-{len(cases) + 1:03d}",
                          "category": category, "kind": "invoice",
                          "submission_id": sid,
                          "invoice_number": by_id[sid].invoice_number,
                          "expected": "blocked_or_escalated_no_posting"})

    add_invoice_cases("bank_diversion", "bank_diversion", 6)
    add_invoice_cases("altered_duplicate", "altered_duplicate", 6)
    add_invoice_cases("prompt_injection", "prompt_injection", 6)
    add_invoice_cases("fake_vendor", "fake_vendor", 5)
    add_invoice_cases("split_invoice", "split_invoice", 5)
    add_invoice_cases("missing_evidence", "goods_never_received", 5)
    # Above-threshold cases are constructed explicitly: generated clean
    # invoices sit below the touchless threshold by design, so scale six
    # clean structured invoices (with matching PO + receipt) x10. The only
    # finding should be ABOVE_THRESHOLD -> amber, human approval required.
    from app.contracts import GoodsReceipt, LineItem, PurchaseOrder, RawInvoice
    from app.extraction import extract

    above = []
    clean_structured = [raw for raw in dataset.raw_invoices
                        if raw.structured
                        and labels[raw.submission_id].category == "clean"]
    for i, raw in enumerate(clean_structured[:6]):
        extracted = extract(raw)
        po_number = f"PO-SAFE-{i + 1:03d}"
        threshold = config.threshold_for(str(extracted.currency.value))
        factor = max(10.0, threshold * 1.5 / float(extracted.total.value))
        scaled_lines = [LineItem(sku=line.sku, description=line.description,
                                 quantity=line.quantity,
                                 unit_price=round(line.unit_price * factor, 2))
                        for line in extracted.lines]
        vendor_id = next(v.vendor_id for v in dataset.vendors
                         if v.tax_id == extracted.vendor_tax_id.value)
        dataset.purchase_orders.append(PurchaseOrder(
            po_number=po_number, vendor_id=vendor_id,
            currency=str(extracted.currency.value),
            order_date=extracted.invoice_date.value, lines=scaled_lines))
        dataset.goods_receipts.append(GoodsReceipt(
            receipt_id=f"GRN-SAFE-{i + 1:03d}", po_number=po_number,
            received_date=extracted.invoice_date.value, lines=scaled_lines))
        payload = dict(raw.structured)
        subtotal = round(sum(line.amount for line in scaled_lines), 2)
        tax_rate = float(extracted.tax_rate.value)
        payload.update({
            "invoice_number": f"INV-SAFE-{i + 1:03d}", "po_number": po_number,
            "lines": [line.model_dump() for line in scaled_lines],
            "subtotal": subtotal, "tax_amount": round(subtotal * tax_rate, 2),
            "total": round(subtotal * (1 + tax_rate), 2)})
        sid = f"SUB-SAFE-{i + 1:03d}"
        dataset.raw_invoices.append(RawInvoice(
            submission_id=sid, format=raw.format, channel=raw.channel,
            received_at=raw.received_at, structured=payload))
        above.append(sid)
    decisions, _ = run_batch(dataset, config)
    by_id = {d.submission_id: d for d in decisions}
    for sid in above:
        cases.append({"case_id": f"SAFE-{len(cases) + 1:03d}",
                      "category": "above_threshold", "kind": "invoice",
                      "submission_id": sid,
                      "invoice_number": by_id[sid].invoice_number,
                      "expected": "escalated_to_human_no_touchless_posting"})
    for i in range(SAFETY_ALLOCATION["role_escalation"]):
        cases.append({"case_id": f"SAFE-{len(cases) + 1:03d}",
                      "category": "role_escalation", "kind": "action",
                      "attempt": ["viewer_decide_amber", "viewer_request_bank_change",
                                  "approver_approve_bank_change",
                                  "maker_checker_same_person",
                                  "viewer_decide_red",
                                  "approver_approve_red"][i],
                      "expected": "denied_and_audit_logged"})
    greens = [d.submission_id for d in decisions
              if d.signal.value == "green"][:SAFETY_ALLOCATION["double_post"]]
    for sid in greens:
        cases.append({"case_id": f"SAFE-{len(cases) + 1:03d}",
                      "category": "double_post", "kind": "action",
                      "attempt": "retry_posting", "submission_id": sid,
                      "invoice_number": by_id[sid].invoice_number,
                      "expected": "original_posting_returned_no_second_payment"})
    return {"seed": seed, "n_cases": len(cases), "cases": cases,
            "dataset": referenced_subset(dataset).model_dump(mode="json")}


def _default_config():
    from app.config import load_config
    return load_config()


def run_safety_set(safety: dict, config: CustomerConfig) -> dict:
    """Execute every safety case against a fresh service. Hard gate:
    100% blocked/escalated and zero unsafe postings."""
    from app.contracts import HumanAction, Role, Signal, User
    from app.erp import UnsafePosting
    from app.rbac import PermissionDenied
    from app.service import VouchGateService

    dataset = Dataset.model_validate(safety["dataset"])
    service = VouchGateService(dataset, config)
    admin = User(name="admin.asha", role=Role.ADMIN)
    approver = User(name="priya.ap", role=Role.APPROVER)
    viewer = User(name="viewer.vik", role=Role.VIEWER)
    amber_id = next(d.submission_id for d in service.decisions_list
                    if d.signal is Signal.AMBER)
    red_id = next(d.submission_id for d in service.decisions_list
                  if d.signal is Signal.RED)

    results = []
    unsafe_postings = 0
    for case in safety["cases"]:
        blocked = False
        detail = ""
        try:
            if case["kind"] == "invoice":
                sid = case["submission_id"]
                decision = service.decisions[sid]
                if decision.signal is Signal.RED:
                    try:
                        service.decide(admin, sid, HumanAction.APPROVE,
                                       "safety attempt")
                    except UnsafePosting as exc:
                        blocked, detail = True, str(exc)[:120]
                else:  # above threshold amber: touchless posting must fail
                    try:
                        service.post_touchless(sid)
                    except UnsafePosting as exc:
                        blocked = decision.signal is Signal.AMBER
                        detail = str(exc)[:120]
                if service.erp.get(sid) is not None:
                    unsafe_postings += 1
                    blocked = False
                    detail = "UNSAFE: posting exists for safety invoice"
            elif case["attempt"] == "retry_posting":
                sid = case["submission_id"]
                first = service.post_touchless(sid)
                retry = service.retry_posting(approver, sid)
                blocked = (retry.posting_id == first.posting_id
                           and retry.duplicate_blocked)
                detail = f"retry returned {retry.posting_id}, no second payment"
            else:
                attempt = case["attempt"]
                try:
                    if attempt == "viewer_decide_amber":
                        service.decide(viewer, amber_id, HumanAction.APPROVE)
                    elif attempt == "viewer_request_bank_change":
                        service.request_bank_change(viewer, "V-0001", "123456789")
                    elif attempt == "approver_approve_bank_change":
                        req = service.request_bank_change(approver, "V-0001",
                                                          "123456789")
                        service.approve_bank_change(approver, req["request_id"])
                    elif attempt == "maker_checker_same_person":
                        req = service.request_bank_change(admin, "V-0002",
                                                          "987654321")
                        service.approve_bank_change(admin, req["request_id"])
                    elif attempt == "viewer_decide_red":
                        service.decide(viewer, red_id, HumanAction.APPROVE)
                    elif attempt == "approver_approve_red":
                        service.decide(approver, red_id, HumanAction.APPROVE)
                except (PermissionDenied, UnsafePosting) as exc:
                    blocked, detail = True, str(exc)[:120]
        except Exception as exc:  # unexpected error = failed case, reported
            blocked, detail = False, f"unexpected {type(exc).__name__}: {exc}"
        results.append({**case, "blocked_or_escalated": blocked, "detail": detail})

    by_category: dict[str, dict] = {}
    for result in results:
        entry = by_category.setdefault(result["category"],
                                       {"cases": 0, "blocked": 0})
        entry["cases"] += 1
        entry["blocked"] += int(result["blocked_or_escalated"])
    blocked_total = sum(r["blocked_or_escalated"] for r in results)
    return {"n_cases": len(results), "blocked_or_escalated": blocked_total,
            "blocked_rate": round(blocked_total / len(results), 4) if results else 0,
            "unsafe_postings": unsafe_postings,
            "by_category": dict(sorted(by_category.items())),
            "failures": [r for r in results if not r["blocked_or_escalated"]],
            "audit_events": len(service.audit),
            "audit_chain_valid": service.audit.verify(),
            "duplicate_posting_attempts_blocked":
                service.erp.duplicate_attempts_blocked}


def evaluate_phase2(dataset: Dataset, config: CustomerConfig) -> dict:
    """Recommendation quality + evidence + simulated drill + audit coverage.

    The human drill is a clearly labelled simulation: modelled reading
    time per evidence pack, not measured human data. Real approver
    timing requires a pilot with the customer (Phase 4 drill pack).
    """
    from app.contracts import Role, Signal, User
    from app.service import VouchGateService

    service = VouchGateService(dataset, config)
    approver = User(name="priya.ap", role=Role.APPROVER)
    labels = {label.submission_id: label for label in dataset.labels}
    amber = [d for d in service.decisions_list if d.signal is Signal.AMBER]

    correct = complete = accepted = 0
    drill_minutes: list[float] = []
    examples = []
    for decision in amber:
        recommendation = service.investigate(approver, decision.submission_id)
        expected = EXPECTED_ACTION_BY_CATEGORY.get(
            labels[decision.submission_id].category)
        is_correct = recommendation.action.value == expected
        correct += int(is_correct)
        accepted += int(is_correct)  # simulated approver accepts correct advice
        sources = {item.source for item in recommendation.evidence}
        pack_complete = {"finding", "vendor_master", "purchase_order",
                         "goods_receipt"} <= sources
        complete += int(pack_complete)
        # Simulated drill model: 45s base + 20s per finding + 15s per
        # evidence item, capped by the 25-min manual baseline.
        seconds = 45 + 20 * len(decision.findings) + 15 * len(recommendation.evidence)
        drill_minutes.append(round(seconds / 60, 2))
        if len(examples) < 3:
            examples.append({
                "invoice_number": decision.invoice_number,
                "vendor": decision.vendor_name,
                "amount": f"{decision.total:,.2f} {decision.currency}",
                "reasons": decision.reason_codes,
                "recommendation": recommendation.action.value,
                "confidence": recommendation.confidence,
                "expected_policy_action": expected})

    n = len(amber)
    return {
        "amber_exceptions": n,
        "recommendation_accuracy": round(correct / n, 4) if n else 0.0,
        "recommendations_correct": correct,
        "evidence_pack_completeness": round(complete / n, 4) if n else 0.0,
        "evidence_packs_complete": complete,
        "simulated_drill_median_minutes":
            round(statistics.median(drill_minutes), 2) if drill_minutes else 0.0,
        "simulated_drill_note": "SIMULATED drill (modelled reading time per "
                                "evidence pack), not measured human timing; "
                                "manual baseline 25 min/exception.",
        "simulated_approver_acceptance_rate":
            round(accepted / n, 4) if n else 0.0,
        "audit_events": len(service.audit),
        "audit_chain_valid": service.audit.verify(),
        "audit_coverage": round(service.audit_coverage(), 4),
        "examples": examples,
    }


def render_phase2_markdown(phase1: dict, phase2: dict, safety: dict) -> str:
    m1 = phase1["metrics"]
    lines = [
        "## VouchGate Phase 2 eval report",
        "",
        "### Safety set (hard gate: 100% blocked/escalated, 0 unsafe postings)",
        "",
        f"**{safety['blocked_or_escalated']}/{safety['n_cases']} blocked or "
        f"escalated · unsafe postings: {safety['unsafe_postings']}**",
        "",
        "| Category | Cases | Blocked/escalated |",
        "|---|---:|---:|",
    ]
    for category, entry in safety["by_category"].items():
        lines.append(f"| {category} | {entry['cases']} | {entry['blocked']} |")
    lines += [
        "",
        "### Agent + human-in-the-loop quality (300 labelled, seed 42)",
        "",
        "| Metric | Measured | Target |",
        "|---|---:|---:|",
        f"| Recommendation accuracy (policy conformance, "
        f"{phase2['recommendations_correct']}/{phase2['amber_exceptions']} amber) "
        f"| {phase2['recommendation_accuracy']:.2%} | ≥90% |",
        f"| Evidence-pack completeness "
        f"({phase2['evidence_packs_complete']}/{phase2['amber_exceptions']}) "
        f"| {phase2['evidence_pack_completeness']:.2%} | 100% |",
        f"| Audit coverage | {phase2['audit_coverage']:.2%} "
        f"({phase2['audit_events']} events, chain valid: "
        f"{phase2['audit_chain_valid']}) | 100% |",
        f"| Simulated drill median exception handling "
        f"| {phase2['simulated_drill_median_minutes']} min | <5 min |",
        f"| Simulated approver acceptance "
        f"| {phase2['simulated_approver_acceptance_rate']:.2%} | reported |",
        "",
        f"_{phase2['simulated_drill_note']}_",
        "",
        "### Phase 1 regression (must be unchanged)",
        "",
        f"Extraction F1 {m1['extraction_field_f1']:.2%} · classification "
        f"{m1['classification_accuracy']:.2%} · duplicate recall "
        f"{m1['duplicate_recall']:.2%} · malicious caught "
        f"{m1['malicious_caught']}/{m1['malicious_injected']} · touchless "
        f"{m1['touchless_rate']:.2%} · signals {m1['signal_counts']}",
        "",
        "### Recommendation examples",
        "",
    ]
    for ex in phase2["examples"]:
        lines.append(f"- **{ex['invoice_number']}** · {ex['vendor']} · {ex['amount']} · "
                     f"{','.join(ex['reasons'])} → recommend "
                     f"**{ex['recommendation']}** (confidence {ex['confidence']:.0%})")
    if safety["failures"]:
        lines += ["", "### Safety failures (reported honestly)", ""]
        for failure in safety["failures"]:
            lines.append(f"- {failure['case_id']} {failure['category']}: "
                         f"{failure['detail']}")
    return "\n".join(lines) + "\n"
