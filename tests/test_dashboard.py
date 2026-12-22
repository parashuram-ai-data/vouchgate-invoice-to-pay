"""Dashboard data layer tests (no Streamlit rendering)."""

import ast
from pathlib import Path

from app.config import load_config
from app.roi import dashboard_data
from app.scale import run_load_test

ROOT = Path(__file__).resolve().parent.parent


def test_dashboard_data_from_real_small_run(tmp_path):
    config = load_config()
    summary = run_load_test(1000, config, seed=5, chunk_size=1000,
                            out_dir=None, agent_sample=5)
    data = dashboard_data(summary, config)
    headline = data["headline"]
    assert headline["invoices"] == 1000
    assert headline["malicious_green"] == 0
    assert headline["cost_per_1k_bulk_first_usd"] < \
        headline["cost_per_1k_llm_everywhere_usd"]
    assert sum(row["count"] for row in data["signal_rows"]) == 1000
    assert data["reason_rows"]
    assert data["malicious_rows"]
    assert data["examples"]["accepted"]
    assert data["assumptions"]["manual_cost_per_invoice_usd"] == 6.0
    assert data["roi"]["modelled_annual"]["processing_savings_usd"] > 0


def test_streamlit_app_compiles_and_has_dashboard_section():
    source = (ROOT / "ui" / "streamlit_app.py").read_text()
    ast.parse(source)  # syntax valid without launching Streamlit
    assert "executive_dashboard" in source
    assert "scale_summary_100k" in source
