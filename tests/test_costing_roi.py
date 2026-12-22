"""Costing/ROI formulas checked against hand-computed values."""

from app.config import load_config
from app.costing import cost_breakdown, llm_cost_per_exception, llm_cost_per_invoice_everywhere
from app.roi import roi_model


def test_llm_cost_formulas_hand_checked():
    config = load_config()
    # 1800 in @ $2.50/1M + 450 out @ $10/1M = 0.0045 + 0.0045 = $0.009
    assert llm_cost_per_exception(config) == 0.009
    # 1200 in + 300 out = 0.003 + 0.003 = $0.006
    assert llm_cost_per_invoice_everywhere(config) == 0.006


def test_cost_breakdown_hand_checked():
    config = load_config()
    # 100k invoices, 17k amber, 3600s processing at $0.10/hour.
    breakdown = cost_breakdown(100000, 17000, 3600.0, config)
    assert breakdown["measured"]["compute_total_usd"] == 0.10
    assert breakdown["measured"]["compute_per_1k_usd"] == 0.001
    modelled = breakdown["modelled_azure_openai"]
    assert modelled["llm_exception_total_usd"] == 153.0  # 17000 x $0.009
    assert modelled["llm_exception_per_1k_usd"] == 1.53
    assert modelled["bulk_first_total_per_1k_usd"] == 1.531
    assert modelled["llm_everywhere_total_per_1k_usd"] == 6.001
    assert modelled["bulk_first_saving_vs_llm_everywhere_pct"] > 70


def _fake_summary():
    return {
        "run": {"n_invoices": 100000, "processing_seconds": 35.0},
        "signals": {"green": {"count": 72000}, "amber": {"count": 17000},
                    "red": {"count": 11000}},
        "touchless_rate": 0.72,
        "duplicates": {"value_blocked_usd_equiv": 100000.0},
        "malicious": {"value_blocked_usd_equiv": 200000.0},
        "costing": {"modelled_azure_openai":
                    {"bulk_first_total_per_1k_usd": 1.531}},
    }


def test_roi_model_hand_checked_and_labelled():
    roi = roi_model(_fake_summary(), load_config())
    modelled = roi["modelled_annual"]
    # (6.00 - 1.80) x 1.2M = $5,040,000
    assert modelled["processing_savings_usd"] == 5_040_000.0
    # 1.2M x 0.5% x $2,500 x 95% = $14,250,000
    assert modelled["duplicate_leakage_prevented_usd"] == 14_250_000.0
    # Measured blocked $300k in one simulated month -> x12 extrapolation.
    assert modelled["annualised_measured_blocked_value_usd_extrapolation"] \
        == 3_600_000.0
    assert "EXTRAPOLATION" in modelled["annualised_note"]
    assert roi["measured_in_run"]["total_value_blocked_usd_equiv"] == 300000.0
    decomposition = roi["cost_decomposition_per_invoice_usd"]
    assert decomposition["blended_automated_assumption"] == 1.8
    assert decomposition["measured_compute_plus_modelled_llm"] == 0.001531
    assert roi["assumptions_printed"]["invoices_per_month"] == 100000
