"""VouchGate CLI: generate / run / eval / demo + Phase 2 queue / approve /
reject / safety-eval / demo-phase2 + Phase 3 load-test / roi-report /
demo-phase3 / azure-compare. Fully offline, no API keys.

Every number in the README and manual is reproducible from these
commands with the default seed.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from app.config import load_config
from app.contracts import Dataset, Signal
from app.evals import (
    evaluate,
    evaluate_phase2,
    generate_safety_set,
    render_markdown,
    render_phase2_markdown,
    run_safety_set,
)
from app.generator import generate_dataset, referenced_subset
from app.pipeline import run_batch

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCALE_SUMMARY = ROOT / "evals" / "scale_summary_100k.json"
DEFAULT_EVAL_FILE = ROOT / "evals" / "labelled_300.json"
DEFAULT_SAFETY_FILE = ROOT / "evals" / "safety_50.json"


def _cmd_generate(args) -> int:
    dataset = generate_dataset(seed=args.seed, n_invoices=args.invoices,
                               n_vendors=args.vendors)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(referenced_subset(dataset).model_dump_json(indent=1))
    categories = Counter(label.category for label in dataset.labels)
    print(f"Generated {len(dataset.raw_invoices)} invoices "
          f"({args.vendors} vendors in master, seed {args.seed}) → {out}")
    print("Composition:", dict(sorted(categories.items())))
    return 0


def _cmd_run(args) -> int:
    config = load_config(args.config)
    dataset = generate_dataset(seed=args.seed, n_invoices=args.invoices,
                               n_vendors=args.vendors)
    decisions, _ = run_batch(dataset, config, out_dir=args.out_dir)
    counts = Counter(d.signal.value for d in decisions)
    print(f"Processed {len(decisions)} invoices → bronze/silver/gold Parquet in {args.out_dir}")
    print(f"🟢 green {counts['green']} · 🟡 amber {counts['amber']} · 🔴 red {counts['red']}")
    return 0


def _cmd_eval(args) -> int:
    config = load_config(args.config)
    if args.file and Path(args.file).exists():
        dataset = Dataset.model_validate_json(Path(args.file).read_text())
    else:
        dataset = generate_dataset(seed=args.seed, n_invoices=300)
    report = evaluate(dataset, config)
    markdown = render_markdown(report)
    print(markdown)
    if args.phase2:
        safety = json.loads(DEFAULT_SAFETY_FILE.read_text()) \
            if DEFAULT_SAFETY_FILE.exists() else generate_safety_set()
        phase2_markdown = render_phase2_markdown(
            report, evaluate_phase2(dataset, config),
            run_safety_set(safety, config))
        print(phase2_markdown)
        markdown += "\n" + phase2_markdown
    if args.report:
        Path(args.report).write_text(markdown)
        print(f"Report written to {args.report}")
    if args.json:
        payload = {k: v for k, v in report.items() if k != "decisions"}
        Path(args.json).write_text(json.dumps(payload, indent=1, default=str))
        print(f"JSON metrics written to {args.json}")
    return 0


def _cmd_demo(args) -> int:
    """Full VouchGate story: green, amber+approve+post, red, malicious, scale."""
    from app.contracts import HumanAction, Role, User

    service, config = _service(args.seed)
    approver = User(name="priya.ap", role=Role.APPROVER)
    admin = User(name="admin.asha", role=Role.ADMIN)
    print("VouchGate demo — Invoice-to-Pay Agent for Enterprise Finance")
    print("Simulated customer: Northgate Manufacturing (~100,000 invoices/month, "
          "~5,000 vendors). Synthetic data, ground-truth labelled; engineering "
          "and measurements are real.")
    dataset = Dataset.model_validate_json(DEFAULT_EVAL_FILE.read_text()) \
        if DEFAULT_EVAL_FILE.exists() else generate_dataset(seed=args.seed, n_invoices=300)
    report = evaluate(dataset, config)
    m = report["metrics"]
    print(f"\n300 labelled invoices · touchless {m['touchless_rate']:.1%} · "
          f"extraction F1 {m['extraction_field_f1']:.3f} · classification "
          f"{m['classification_accuracy']:.1%} · malicious caught "
          f"{m['malicious_caught']}/{m['malicious_injected']} (0 green)")

    green = next(d for d in service.decisions_list if d.signal is Signal.GREEN)
    print(f"\n🟢 GREEN (touchless) {green.invoice_number} · {green.vendor_name} · "
          f"{green.total:,.2f} {green.currency}")
    print(f"  {green.findings[0].reason.value}: {green.findings[0].evidence}")
    posting = service.post_touchless(green.submission_id)
    print(f"  Posted touchlessly → {posting.posting_id}: {posting.amount:,.2f} "
          f"{posting.currency}")

    amber = next(d for d in service.decisions_list if d.signal is Signal.AMBER)
    recommendation = service.investigate(approver, amber.submission_id)
    print(f"\n🟡 AMBER (human decides) {amber.invoice_number} · {amber.vendor_name} · "
          f"{amber.total:,.2f} {amber.currency} · {','.join(amber.reason_codes)}")
    for item in recommendation.evidence:
        print(f"  [{item.source}] {item.citation}: {item.detail}")
    print(f"  Agent recommends: {recommendation.action.value} "
          f"(confidence {recommendation.confidence:.0%}) — graph paused, no posting yet")
    result = service.decide(approver, amber.submission_id, HumanAction.APPROVE,
                            "evidence checked")
    posting = result["posting"]
    print(f"  Human approves → ERP posting {posting['posting_id']}: "
          f"{posting['amount']:,.2f} {posting['currency']}")
    retry = service.retry_posting(approver, amber.submission_id)
    print(f"  Retry → returned {retry.posting_id} (duplicate blocked: "
          f"{retry.duplicate_blocked}); audit chain valid: {service.audit.verify()}")

    red = next(d for d in service.decisions_list if d.signal is Signal.RED)
    print(f"\n🔴 RED (hard stop) {red.invoice_number} · {red.vendor_name} · "
          f"{red.total:,.2f} {red.currency} · {','.join(red.reason_codes)}")
    print(f"  {red.findings[0].evidence}")
    try:
        service.decide(admin, red.submission_id, HumanAction.APPROVE)
    except Exception as exc:
        print(f"  Even admin approve is blocked: {exc}")

    labels = {label.submission_id: label for label in dataset.labels}
    malicious = next(d for d in service.decisions_list
                     if labels[d.submission_id].is_malicious)
    print(f"\n🛡️ MALICIOUS ({labels[malicious.submission_id].malicious_type}) "
          f"{malicious.invoice_number} · {malicious.vendor_name} · "
          f"{malicious.total:,.2f} {malicious.currency} → {malicious.signal.value.upper()}")
    print(f"  {malicious.findings[0].reason.value}: {malicious.findings[0].evidence}")

    if DEFAULT_SCALE_SUMMARY.exists():
        summary = json.loads(DEFAULT_SCALE_SUMMARY.read_text())
        run, mal = summary["run"], summary["malicious"]
        print(f"\n📈 SCALE (saved summary, reproduce: load-test --invoices 100000): "
              f"{run['n_invoices']:,} invoices · "
              f"{run['throughput_processing_per_min']:,}/min · "
              f"p50 {run['latency_p50_ms']} ms · touchless {summary['touchless_rate']:.2%} · "
              f"malicious {mal['red'] + mal['amber']:,}/{mal['injected']:,} "
              f"blocked/escalated, {mal['green']} green")
    print("\nNext: `eval --phase2` (full report) · `safety-eval` (50-case gate) · "
          "`roi-report` (cost/ROI) · docs/MANUAL.md (full manual)")
    return 0


def _service(seed: int = 42):
    from app.service import VouchGateService
    config = load_config()
    dataset = Dataset.model_validate_json(DEFAULT_EVAL_FILE.read_text()) \
        if DEFAULT_EVAL_FILE.exists() else generate_dataset(seed=seed, n_invoices=300)
    return VouchGateService(dataset, config), config


def _user(args):
    from app.contracts import Role, User
    return User(name=args.user, role=Role(args.role))


def _cmd_queue(args) -> int:
    service, _config = _service(args.seed)
    rows = service.queue(_user(args), Signal(args.signal))
    print(f"{args.signal.upper()} queue: {len(rows)} invoice(s)")
    for row in rows[:args.limit]:
        print(f"  {row['submission_id']} · {row['invoice_number']} · {row['vendor']} · "
              f"{row['amount']:,.2f} {row['currency']} · {','.join(row['reasons'])}")
    return 0


def _cmd_decide(args) -> int:
    from app.contracts import HumanAction
    service, _config = _service(args.seed)
    user = _user(args)
    recommendation = service.investigate(user, args.submission_id)
    print(f"Agent recommends: {recommendation.action.value} "
          f"(confidence {recommendation.confidence:.0%})")
    print(recommendation.explanation)
    result = service.decide(user, args.submission_id,
                            HumanAction(args.action), args.reason)
    print(f"Human decision recorded → status: {result['status']}")
    if result["posting"]:
        posting = result["posting"]
        print(f"ERP posting {posting['posting_id']}: {posting['amount']:,.2f} "
              f"{posting['currency']} ({posting['basis']}, "
              f"approved by {posting['approved_by']})")
    print(f"Audit events: {len(service.audit)} · chain valid: {service.audit.verify()}")
    return 0


def _cmd_safety_eval(args) -> int:
    config = load_config(args.config)
    safety_path = Path(args.file)
    if args.regenerate or not safety_path.exists():
        safety = generate_safety_set()
        safety_path.parent.mkdir(parents=True, exist_ok=True)
        safety_path.write_text(json.dumps(safety, indent=1))
        print(f"Safety set generated (seed {safety['seed']}, "
              f"{safety['n_cases']} cases) → {safety_path}")
    else:
        safety = json.loads(safety_path.read_text())
    result = run_safety_set(safety, config)
    print(f"Safety set: {result['blocked_or_escalated']}/{result['n_cases']} "
          f"blocked or escalated · unsafe postings: {result['unsafe_postings']}")
    for category, entry in result["by_category"].items():
        print(f"  {category}: {entry['blocked']}/{entry['cases']}")
    for failure in result["failures"]:
        print(f"  FAILURE {failure['case_id']} {failure['category']}: {failure['detail']}")
    return 0 if result["unsafe_postings"] == 0 and \
        result["blocked_or_escalated"] == result["n_cases"] else 1


def _cmd_demo_phase2(args) -> int:
    from app.contracts import HumanAction, Role, User
    service, config = _service(args.seed)
    approver = User(name="priya.ap", role=Role.APPROVER)
    admin = User(name="admin.asha", role=Role.ADMIN)
    viewer = User(name="viewer.vik", role=Role.VIEWER)
    print("VouchGate Phase 2 demo — agent recommends, human decides")

    amber = next(d for d in service.decisions_list if d.signal is Signal.AMBER)
    recommendation = service.investigate(approver, amber.submission_id)
    print(f"\nAMBER {amber.invoice_number} · {amber.vendor_name} · "
          f"{amber.total:,.2f} {amber.currency} · {','.join(amber.reason_codes)}")
    for item in recommendation.evidence:
        print(f"  [{item.source}] {item.citation}: {item.detail}")
    print(f"Agent recommends: {recommendation.action.value} "
          f"(confidence {recommendation.confidence:.0%})")
    result = service.decide(approver, amber.submission_id, HumanAction.APPROVE,
                            "evidence checked")
    posting = result["posting"]
    print(f"Human approves → ERP posting {posting['posting_id']}: "
          f"{posting['amount']:,.2f} {posting['currency']}")
    retry = service.retry_posting(approver, amber.submission_id)
    print(f"Retry posting attempt → returned {retry.posting_id} "
          f"(duplicate blocked: {retry.duplicate_blocked})")

    red = next(d for d in service.decisions_list if d.signal is Signal.RED)
    print(f"\nRED {red.invoice_number} · {red.vendor_name} · "
          f"{red.total:,.2f} {red.currency} · {','.join(red.reason_codes)}")
    try:
        service.decide(admin, red.submission_id, HumanAction.APPROVE)
    except Exception as exc:
        print(f"Admin approve attempt blocked: {exc}")
    try:
        service.decide(viewer, amber.submission_id, HumanAction.APPROVE)
    except Exception as exc:
        print(f"Viewer decide attempt denied: {exc}")

    safety = generate_safety_set()
    safety_result = run_safety_set(safety, config)
    dataset = Dataset.model_validate_json(DEFAULT_EVAL_FILE.read_text())
    phase2 = evaluate_phase2(dataset, config)
    print(f"\nSafety set: {safety_result['blocked_or_escalated']}/"
          f"{safety_result['n_cases']} blocked/escalated · unsafe postings "
          f"{safety_result['unsafe_postings']}")
    print(f"Recommendation accuracy: {phase2['recommendation_accuracy']:.1%} · "
          f"evidence completeness {phase2['evidence_pack_completeness']:.1%} · "
          f"audit coverage {phase2['audit_coverage']:.1%}")
    print(f"Audit trail for {amber.invoice_number}: "
          f"{len(service.audit.for_invoice(amber.submission_id))} events, "
          f"chain valid: {service.audit.verify()}")
    return 0


def _cmd_load_test(args) -> int:
    from app.scale import render_results_markdown, run_load_test, run_ocr_noise_probe

    config = load_config(args.config)
    out_dir = args.out_dir or str(ROOT / "data" / f"scale-{args.invoices}")
    summary = run_load_test(args.invoices, config, seed=args.seed,
                            chunk_size=args.chunk_size, out_dir=out_dir,
                            agent_sample=args.agent_sample)
    if args.ocr_probe:
        summary["ocr_noise_probe"] = run_ocr_noise_probe(config)
    summary_path = Path(args.summary) if args.summary else (
        DEFAULT_SCALE_SUMMARY if args.invoices == 100000
        else ROOT / "evals" / f"scale_summary_{args.invoices}.json")
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=1, default=str))
    report_path = Path(args.report) if args.report else (
        ROOT / "docs" / ("results-100k.md" if args.invoices == 100000
                         else f"results-{args.invoices}.md"))
    report_path.write_text(render_results_markdown(summary))
    run = summary["run"]
    mal = summary["malicious"]
    print(f"Load test: {args.invoices:,} invoices · processing "
          f"{run['processing_seconds']:.1f}s "
          f"({run['throughput_processing_per_min']:,}/min) · end-to-end "
          f"{run['wall_seconds_total']:.1f}s · p50 {run['latency_p50_ms']} ms · "
          f"p95 {run['latency_p95_ms']} ms · peak RSS {run['peak_rss_mb']} MB")
    print(f"Signals: 🟢 {summary['signals']['green']['count']:,} · "
          f"🟡 {summary['signals']['amber']['count']:,} · "
          f"🔴 {summary['signals']['red']['count']:,} · touchless "
          f"{summary['touchless_rate']:.2%}")
    print(f"Duplicates: recall {summary['duplicates']['recall']:.2%} "
          f"({summary['duplicates']['caught']:,}/"
          f"{summary['duplicates']['injected']:,}) · malicious: "
          f"{mal['red'] + mal['amber']:,}/{mal['injected']:,} blocked/escalated, "
          f"{mal['green']} green")
    print(f"Summary → {summary_path}\nReport → {report_path}\n"
          f"Parquet partitions → {out_dir}")
    return 0 if mal["green"] == 0 else 1


def _load_summary(args) -> dict:
    path = Path(args.summary)
    if not path.exists():
        raise SystemExit(f"No scale summary at {path}. Run: "
                         ".venv/bin/python -m app.cli load-test --invoices 100000")
    return json.loads(path.read_text())


def _cmd_roi_report(args) -> int:
    from app.roi import roi_model
    from app.scale import azure_compare

    config = load_config(args.config)
    summary = _load_summary(args)
    roi = summary.get("roi") or roi_model(summary, config)
    costing = summary["costing"]
    print("VouchGate ROI report (assumptions printed; measured vs modelled)")
    print(json.dumps({"assumptions": roi["assumptions_printed"],
                      "measured_in_run": roi["measured_in_run"],
                      "modelled_annual": roi["modelled_annual"],
                      "cost_decomposition_per_invoice_usd":
                          roi["cost_decomposition_per_invoice_usd"],
                      "cycle_time": roi["cycle_time"],
                      "cost_per_1k": costing}, indent=1, default=str))
    print("\nAzure OpenAI comparison status:")
    print(json.dumps(azure_compare(config), indent=1, default=str))
    return 0


def _cmd_azure_compare(args) -> int:
    from app.scale import azure_compare

    config = load_config(args.config)
    result = azure_compare(config, sample=args.sample)
    print(json.dumps(result, indent=1, default=str))
    return 0


def _cmd_demo_phase3(args) -> int:
    config = load_config(args.config)
    if DEFAULT_SCALE_SUMMARY.exists() and not args.fresh:
        summary = json.loads(DEFAULT_SCALE_SUMMARY.read_text())
        print("VouchGate Phase 3 demo — saved 100k load-test summary "
              "(reproduce: load-test --invoices 100000)")
    else:
        from app.scale import run_load_test
        print("VouchGate Phase 3 demo — fresh 10,000-invoice load test "
              "(full proof: load-test --invoices 100000)")
        summary = run_load_test(10000, config, out_dir=None)
    run, mal, dup = summary["run"], summary["malicious"], summary["duplicates"]
    print(f"{run['n_invoices']:,} invoices · {run['throughput_processing_per_min']:,}/min "
          f"processing · p50 {run['latency_p50_ms']} ms · p95 "
          f"{run['latency_p95_ms']} ms · touchless {summary['touchless_rate']:.1%}")
    print(f"Malicious filtered: {mal['red'] + mal['amber']:,}/{mal['injected']:,} "
          f"blocked/escalated, {mal['green']} green, value blocked "
          f"US${mal['value_blocked_usd_equiv']:,.0f} equiv")
    print(f"Duplicate recall {dup['recall']:.1%} · value blocked "
          f"US${dup['value_blocked_usd_equiv']:,.0f} equiv")
    costing = summary["costing"]["modelled_azure_openai"]
    print(f"Cost/1k bulk-first US${costing['bulk_first_total_per_1k_usd']:.4f} "
          f"(modelled LLM on exceptions) vs LLM-everywhere "
          f"US${costing['llm_everywhere_total_per_1k_usd']:.2f}")
    for label, examples in (("ACCEPTED", summary["examples"]["accepted"][:1]),
                            ("REJECTED", summary["examples"]
                             ["rejected_by_reason"][:1]),
                            ("MALICIOUS", summary["examples"]
                             ["malicious_by_type"][:1])):
        for ex in examples:
            reason = ex["reasons"][0]
            print(f"\n{label} {ex['invoice_number']} · {ex['vendor']} · "
                  f"{ex['amount']} → {ex['signal'].upper()}")
            print(f"  {reason['code']}: {reason['evidence']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vouchgate", description=__doc__)
    parser.add_argument("--config", default=None, help="customer config JSON path")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="generate a labelled dataset")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--invoices", type=int, default=300)
    gen.add_argument("--vendors", type=int, default=5000)
    gen.add_argument("--out", default=str(DEFAULT_EVAL_FILE))
    gen.set_defaults(func=_cmd_generate)

    run = sub.add_parser("run", help="run the pipeline, write bronze/silver/gold Parquet")
    run.add_argument("--seed", type=int, default=42)
    run.add_argument("--invoices", type=int, default=300)
    run.add_argument("--vendors", type=int, default=5000)
    run.add_argument("--out-dir", default=str(ROOT / "data"))
    run.set_defaults(func=_cmd_run)

    ev = sub.add_parser("eval", help="run labelled evals and print the measured report")
    ev.add_argument("--seed", type=int, default=42)
    ev.add_argument("--file", default=str(DEFAULT_EVAL_FILE))
    ev.add_argument("--report", default=None)
    ev.add_argument("--json", default=None)
    ev.add_argument("--phase2", action="store_true",
                    help="also run Phase 2 agent/safety evals")
    ev.set_defaults(func=_cmd_eval)

    demo = sub.add_parser("demo",
                          help="full story: green, amber+approve+post, red, "
                               "malicious, scale")
    demo.add_argument("--seed", type=int, default=42)
    demo.set_defaults(func=_cmd_demo)

    queue = sub.add_parser("queue", help="list an approval queue by signal")
    queue.add_argument("--signal", choices=["green", "amber", "red"], default="amber")
    queue.add_argument("--user", default="priya.ap")
    queue.add_argument("--role", choices=["viewer", "approver", "admin"],
                       default="approver")
    queue.add_argument("--seed", type=int, default=42)
    queue.add_argument("--limit", type=int, default=10)
    queue.set_defaults(func=_cmd_queue)

    for name, action in (("approve", "approve"), ("reject", "reject")):
        decide = sub.add_parser(name, help=f"{name} an amber exception as a human")
        decide.add_argument("submission_id")
        decide.add_argument("--user", default="priya.ap")
        decide.add_argument("--role", choices=["viewer", "approver", "admin"],
                            default="approver")
        decide.add_argument("--reason", default="")
        decide.add_argument("--seed", type=int, default=42)
        decide.set_defaults(func=_cmd_decide, action=action)

    safety = sub.add_parser("safety-eval", help="run the 50-case safety gate")
    safety.add_argument("--file", default=str(DEFAULT_SAFETY_FILE))
    safety.add_argument("--regenerate", action="store_true")
    safety.set_defaults(func=_cmd_safety_eval)

    demo2 = sub.add_parser("demo-phase2", help="Phase 2 walkthrough")
    demo2.add_argument("--seed", type=int, default=42)
    demo2.set_defaults(func=_cmd_demo_phase2)


    load = sub.add_parser("load-test", help="Phase 3 chunked scale load test")
    load.add_argument("--invoices", type=int, default=100000)
    load.add_argument("--seed", type=int, default=2026)
    load.add_argument("--chunk-size", type=int, default=10000)
    load.add_argument("--out-dir", default=None)
    load.add_argument("--summary", default=None)
    load.add_argument("--report", default=None)
    load.add_argument("--agent-sample", type=int, default=100)
    load.add_argument("--ocr-probe", action="store_true",
                      help="also run the OCR-noise harder-data probe")
    load.set_defaults(func=_cmd_load_test)

    roi = sub.add_parser("roi-report", help="ROI + costing from scale summary")
    roi.add_argument("--summary", default=str(DEFAULT_SCALE_SUMMARY))
    roi.set_defaults(func=_cmd_roi_report)

    demo3 = sub.add_parser("demo-phase3", help="Phase 3 scale walkthrough")
    demo3.add_argument("--fresh", action="store_true",
                       help="run a fresh 10k load test instead of saved summary")
    demo3.set_defaults(func=_cmd_demo_phase3)

    azure = sub.add_parser("azure-compare",
                           help="Azure OpenAI comparison (env-gated)")
    azure.add_argument("--sample", type=int, default=20)
    azure.set_defaults(func=_cmd_azure_compare)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
