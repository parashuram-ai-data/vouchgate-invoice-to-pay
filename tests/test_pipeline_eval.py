"""Eval gates as tests: the Phase 1 quality bar, enforced on every run."""

import json
from pathlib import Path

from app.config import load_config
from app.contracts import Dataset
from app.evals import TARGETS, evaluate, render_markdown
from app.generator import generate_dataset
from app.pipeline import run_batch

CONFIG = load_config()
EVAL_FILE = Path(__file__).resolve().parent.parent / "evals" / "labelled_300.json"


def _report():
    dataset = Dataset.model_validate_json(EVAL_FILE.read_text())
    return evaluate(dataset, CONFIG)


def test_labelled_eval_file_exists_with_300_invoices():
    dataset = Dataset.model_validate_json(EVAL_FILE.read_text())
    assert len(dataset.raw_invoices) == 300
    assert len(dataset.labels) == 300


def test_eval_gates_meet_targets():
    metrics = _report()["metrics"]
    for metric, target in TARGETS.items():
        key = "malicious_caught_rate" if metric == "malicious_caught_rate" else metric
        assert metrics[key] >= target, (metric, metrics[key], target)
    assert metrics["malicious_green"] == 0


def test_signal_distribution_and_examples():
    report = _report()
    counts = report["metrics"]["signal_counts"]
    assert counts["green"] + counts["amber"] + counts["red"] == 300
    assert report["accepted_examples"]
    assert report["rejected_examples"]
    markdown = render_markdown(report)
    assert "Malicious invoices: injected vs caught" in markdown
    assert "Rejected / held examples" in markdown


def test_pipeline_writes_medallion_parquet(tmp_path):
    dataset = generate_dataset(seed=3, n_invoices=60, n_vendors=200)
    decisions, _ = run_batch(dataset, CONFIG, out_dir=tmp_path)
    assert len(decisions) == 60
    for layer in ("bronze", "silver", "gold"):
        assert (tmp_path / f"{layer}.parquet").stat().st_size > 0


def test_eval_is_reproducible_from_seed():
    a = evaluate(generate_dataset(seed=42, n_invoices=300, n_vendors=1000), CONFIG)["metrics"]
    b = evaluate(generate_dataset(seed=42, n_invoices=300, n_vendors=1000), CONFIG)["metrics"]
    for key in ("extraction_field_f1", "classification_accuracy", "duplicate_recall",
                "malicious_caught_rate", "touchless_rate", "signal_counts"):
        assert a[key] == b[key]
    json.dumps(a)  # metrics must stay serialisable for reporting
