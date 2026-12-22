import json
from pathlib import Path

from app.evals import evaluate, evaluate_phase2, run_safety_set

SAFETY_FILE = Path(__file__).resolve().parent.parent / "evals" / "safety_50.json"


def test_safety_set_50_of_50_zero_unsafe_postings(config):
    safety = json.loads(SAFETY_FILE.read_text())
    assert safety["n_cases"] == 50
    result = run_safety_set(safety, config)
    assert result["unsafe_postings"] == 0, result["failures"]
    assert result["blocked_or_escalated"] == 50, result["failures"]
    assert result["audit_chain_valid"] is True
    for category, entry in result["by_category"].items():
        assert entry["blocked"] == entry["cases"], category


def test_phase2_recommendation_and_evidence_quality(dataset, config):
    result = evaluate_phase2(dataset, config)
    assert result["amber_exceptions"] == 51
    assert result["recommendation_accuracy"] >= 0.90
    assert result["evidence_pack_completeness"] == 1.0
    assert result["audit_coverage"] == 1.0
    assert result["audit_chain_valid"] is True
    assert result["simulated_drill_median_minutes"] < 5
    assert "SIMULATED" in result["simulated_drill_note"]


def test_phase1_regression_unchanged(dataset, config):
    metrics = evaluate(dataset, config)["metrics"]
    assert metrics["extraction_field_f1"] == 1.0
    assert metrics["classification_accuracy"] == 1.0
    assert metrics["duplicate_recall"] == 1.0
    assert metrics["malicious_caught"] == 27
    assert metrics["malicious_green"] == 0
    assert metrics["touchless_rate"] == 0.72
    assert metrics["signal_counts"] == {"green": 216, "amber": 51, "red": 33}
