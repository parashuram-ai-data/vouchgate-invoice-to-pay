"""Executive ROI model + dashboard data layer.

Measured vs modelled is kept explicit in every figure:
- Measured (from the load test): touchless rate, exceptions routed to
  humans, duplicate/malicious value blocked in the run, batch wall time.
- Modelled (discovery assumptions, printed): manual cost/invoice,
  blended automated cost/invoice, duplicate leakage rate/average/block
  rate, simulated exception-handling minutes.
Annualising a 100k run (= one simulated month) is an extrapolation and
is labelled as such wherever it appears.
"""

from __future__ import annotations

from app.config import CustomerConfig


def roi_model(summary: dict, config: CustomerConfig) -> dict:
    a = {**{"manual_cost_per_invoice_usd": 6.0,
            "automated_cost_per_invoice_usd": 1.8,
            "invoices_per_month": 100000},
         **config.roi_assumptions}
    c = config.cost_assumptions
    n = summary["run"]["n_invoices"]
    amber = summary["signals"]["amber"]["count"]
    months_in_run = n / a["invoices_per_month"] if a["invoices_per_month"] else 0.0
    annual_invoices = a["invoices_per_month"] * 12

    processing_savings_annual = (
        (a["manual_cost_per_invoice_usd"] - a["automated_cost_per_invoice_usd"])
        * annual_invoices)
    leakage_modelled_annual = (
        annual_invoices * c.get("duplicate_leakage_rate", 0.005)
        * c.get("duplicate_leakage_avg_invoice_usd", 2500)
        * c.get("duplicate_leakage_block_rate", 0.95))

    measured_blocked_usd = (summary["duplicates"]["value_blocked_usd_equiv"]
                            + summary["malicious"]["value_blocked_usd_equiv"])
    annualised_blocked = (measured_blocked_usd / months_in_run * 12
                          if months_in_run else 0.0)

    manual_exc_min = c.get("manual_exception_minutes", 25)
    drill_min = c.get("simulated_drill_minutes_per_exception", 2.33)
    amber_per_month = amber / months_in_run if months_in_run else 0.0
    exception_hours_saved_month = amber_per_month * (manual_exc_min - drill_min) / 60

    costing = summary.get("costing", {})
    measured_compute_llm_per_invoice = (
        costing.get("modelled_azure_openai", {}).get("bulk_first_total_per_1k_usd", 0.0)
        / 1000)

    return {
        "assumptions_printed": {
            **a,
            "manual_minutes_per_invoice": c.get("manual_minutes_per_invoice", 12),
            "manual_cycle_days": c.get("manual_cycle_days", 9),
            "manual_exception_minutes": manual_exc_min,
            "simulated_drill_minutes_per_exception": drill_min,
            "duplicate_leakage_rate": c.get("duplicate_leakage_rate", 0.005),
            "duplicate_leakage_avg_invoice_usd":
                c.get("duplicate_leakage_avg_invoice_usd", 2500),
            "duplicate_leakage_block_rate":
                c.get("duplicate_leakage_block_rate", 0.95),
            "fx_to_usd_for_value_reporting": config.fx_to_usd,
        },
        "measured_in_run": {
            "invoices": n,
            "touchless_rate": summary["touchless_rate"],
            "exceptions_to_humans_amber": amber,
            "red_hard_stops": summary["signals"]["red"]["count"],
            "duplicate_value_blocked_usd_equiv":
                summary["duplicates"]["value_blocked_usd_equiv"],
            "malicious_value_blocked_usd_equiv":
                summary["malicious"]["value_blocked_usd_equiv"],
            "total_value_blocked_usd_equiv": round(measured_blocked_usd, 2),
            "batch_processing_seconds": summary["run"]["processing_seconds"],
            "note": "USD equivalents use config FX assumptions; invoice "
                    "values themselves are synthetic.",
        },
        "modelled_annual": {
            "processing_savings_usd": round(processing_savings_annual, 2),
            "processing_savings_formula":
                f"({a['manual_cost_per_invoice_usd']:.2f} - "
                f"{a['automated_cost_per_invoice_usd']:.2f}) x "
                f"{annual_invoices:,.0f} invoices/year",
            "duplicate_leakage_prevented_usd": round(leakage_modelled_annual, 2),
            "duplicate_leakage_formula":
                "annual invoices x leakage rate x avg invoice x block rate "
                "(discovery assumptions, reported separately)",
            "annualised_measured_blocked_value_usd_extrapolation":
                round(annualised_blocked, 2),
            "annualised_note": "EXTRAPOLATION, not a forecast: measured blocked "
                               "value in this run scaled to 12 simulated months. "
                               "Synthetic malicious/duplicate injection rates "
                               "(~12% combined) and synthetic invoice values "
                               "(~US$17.6k average USD-equivalent) are far above "
                               "the discovery leakage assumptions (0.5% at "
                               "US$2,500 average), so this annualised figure is "
                               "an upper-bound illustration of the mechanism. "
                               "Use the discovery-assumption leakage model for "
                               "planning numbers.",
            "exception_hours_saved_per_month_simulated_drill":
                round(exception_hours_saved_month, 1),
            "exception_hours_note": "Uses SIMULATED drill minutes (Phase 2), "
                                    "not measured human timing.",
        },
        "cost_decomposition_per_invoice_usd": {
            "measured_compute_plus_modelled_llm":
                round(measured_compute_llm_per_invoice, 6),
            "blended_automated_assumption": a["automated_cost_per_invoice_usd"],
            "residual_human_and_platform_assumption":
                round(a["automated_cost_per_invoice_usd"]
                      - measured_compute_llm_per_invoice, 4),
            "note": "The blended US$1.80 assumption is mostly human exception "
                    "handling and platform cost; measured compute + modelled "
                    "LLM is a fraction of a cent. That is the bulk-first point.",
        },
        "cycle_time": {
            "before_manual_days_assumption": c.get("manual_cycle_days", 9),
            "after_clean_invoices": "touchless in the same batch run "
                                    f"({summary['run']['processing_seconds']:.1f}s "
                                    f"processing for {n:,} invoices, measured)",
            "after_exceptions": "human queue with evidence pack; simulated "
                                f"drill {drill_min} min vs {manual_exc_min} min "
                                "manual baseline (simulated, labelled)",
        },
    }


def dashboard_data(summary: dict, config: CustomerConfig) -> dict:
    """Flat, testable data layer for the Streamlit executive dashboard.

    Presentation lives in ui/streamlit_app.py; every number shown there
    comes from here so it can be unit-tested without rendering.
    """
    roi = summary.get("roi") or roi_model(summary, config)
    costing = summary.get("costing", {})
    return {
        "headline": {
            "invoices": summary["run"]["n_invoices"],
            "touchless_rate": summary["touchless_rate"],
            "throughput_per_minute": summary["run"]["throughput_processing_per_min"],
            "latency_p50_ms": summary["run"]["latency_p50_ms"],
            "latency_p95_ms": summary["run"]["latency_p95_ms"],
            "malicious_injected": summary["malicious"]["injected"],
            "malicious_blocked_or_escalated":
                summary["malicious"]["red"] + summary["malicious"]["amber"],
            "malicious_green": summary["malicious"]["green"],
            "value_blocked_usd_equiv":
                roi["measured_in_run"]["total_value_blocked_usd_equiv"],
            "cost_per_1k_bulk_first_usd":
                costing.get("modelled_azure_openai", {})
                .get("bulk_first_total_per_1k_usd"),
            "cost_per_1k_llm_everywhere_usd":
                costing.get("modelled_azure_openai", {})
                .get("llm_everywhere_total_per_1k_usd"),
            "processing_savings_annual_modelled_usd":
                roi["modelled_annual"]["processing_savings_usd"],
        },
        "signal_rows": [
            {"signal": name, "count": data["count"],
             "value_usd_equiv": data["value_usd_equiv"]}
            for name, data in summary["signals"].items()],
        "reason_rows": [
            {"reason": reason, "count": count}
            for reason, count in summary["reason_counts"].items()],
        "malicious_rows": [
            {"type": mtype, **entry}
            for mtype, entry in summary["malicious"]["by_type"].items()],
        "examples": summary["examples"],
        "roi": roi,
        "costing": costing,
        "assumptions": roi["assumptions_printed"],
    }
