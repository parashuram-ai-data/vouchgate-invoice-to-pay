"""Phase 3 scale tests: chunking, trace math, summary correctness."""

from app.config import load_config
from app.generator import generate_dataset, make_vendor_master
from app.pipeline import run_batch
from app.scale import azure_compare, run_load_test, run_ocr_noise_probe
from app.screening import IncrementalScreener, screen_batch


def test_chunked_load_test_summary_is_consistent(tmp_path):
    config = load_config()
    summary = run_load_test(2000, config, seed=99, chunk_size=1000,
                            out_dir=tmp_path, agent_sample=10)
    run = summary["run"]
    assert run["n_invoices"] == 2000
    assert run["chunks"] == 2
    assert sum(s["count"] for s in summary["signals"].values()) == 2000
    assert summary["touchless_rate"] == round(
        summary["signals"]["green"]["count"] / 2000, 4)
    assert run["latency_p50_ms"] <= run["latency_p95_ms"]
    assert run["throughput_processing_per_min"] > 0
    # Authenticity: malicious filtered, none green, examples present.
    mal = summary["malicious"]
    assert mal["injected"] == mal["red"] + mal["amber"] + mal["green"]
    assert mal["green"] == 0
    assert mal["misses"] == []
    assert summary["duplicates"]["recall"] >= 0.95
    assert summary["examples"]["accepted"]
    assert summary["examples"]["rejected_by_reason"]
    assert summary["examples"]["malicious_by_type"]
    # Parquet partitions written per chunk.
    assert run["parquet"]["files"] == 6
    assert (tmp_path / "chunk-0000" / "gold.parquet").exists()
    assert (tmp_path / "chunk-0001" / "bronze.parquet").exists()
    # Costing + ROI embedded with assumptions.
    assert summary["costing"]["measured"]["deterministic_llm_per_1k_usd"] == 0.0
    assert summary["roi"]["assumptions_printed"]["manual_cost_per_invoice_usd"] == 6.0


def test_incremental_screener_matches_batch_screening():
    """Blocking-key screener must not change Phase 1/2 decisions."""
    config = load_config()
    dataset = generate_dataset(seed=7, n_invoices=600)
    decisions, _ = run_batch(dataset, config)
    assert len(decisions) == 600
    # Direct equivalence: screen_batch vs incremental in received order.
    from app.extraction import extract
    from app.screening import detect_split_groups
    from app.validation import resolve_vendor

    vendors_by_tax = {v.tax_id: v for v in dataset.vendors}
    vendors_by_name = {v.name: v for v in dataset.vendors}
    items = []
    for raw in dataset.raw_invoices:
        extracted = extract(raw)
        items.append((raw, extracted,
                      resolve_vendor(extracted, vendors_by_tax, vendors_by_name)))
    batch = screen_batch(items, config)
    ordered = sorted(items, key=lambda i: (i[0].received_at, i[0].submission_id))
    screener = IncrementalScreener(config, detect_split_groups(ordered, config))
    for raw, extracted, vendor in ordered:
        incremental = screener.screen_one(raw, extracted, vendor)
        expected = batch.get(raw.submission_id, [])
        assert [f.reason for f in incremental] == [f.reason for f in expected]


def test_generator_chunk_ids_do_not_collide_and_vendors_shared():
    vendors = make_vendor_master(seed=42, count=5000)
    first = generate_dataset(seed=2026, n_invoices=300, vendors=vendors,
                             id_offset=0)
    second = generate_dataset(seed=2027, n_invoices=300, vendors=vendors,
                              id_offset=10000)
    assert [v.vendor_id for v in first.vendors] == [v.vendor_id for v in vendors]
    assert [v.bank_account for v in second.vendors] == \
        [v.bank_account for v in vendors]
    first_ids = {r.submission_id for r in first.raw_invoices}
    second_ids = {r.submission_id for r in second.raw_invoices}
    assert not first_ids & second_ids
    first_pos = {po.po_number for po in first.purchase_orders}
    second_pos = {po.po_number for po in second.purchase_orders}
    assert not first_pos & second_pos


def test_default_generator_unchanged_for_regression():
    dataset = generate_dataset(seed=42, n_invoices=300)
    assert dataset.raw_invoices[0].submission_id == "SUB-000001"
    assert len(dataset.vendors) == 5000
    assert len(dataset.labels) == 300


def test_ocr_noise_probe_reports_honest_limits():
    probe = run_ocr_noise_probe(load_config(), seed=777, n_invoices=300)
    assert 0.0 < probe["extraction_field_f1"] < 1.0  # noise must hurt
    assert probe["field_errors"]
    assert probe["malicious_injected"] > 0
    assert "Simulated OCR noise" in probe["note"]


def test_azure_compare_without_credentials_is_labelled_model(monkeypatch):
    for name in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY",
                 "AZURE_OPENAI_DEPLOYMENT"):
        monkeypatch.delenv(name, raising=False)
    result = azure_compare(load_config())
    assert result["status"] == "not_configured_in_env"
    assert result["configured"] is False
    assert result["modelled_llm_cost_per_exception_usd"] == 0.009
    assert "azure-compare" in result["command"]
