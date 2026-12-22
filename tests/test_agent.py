import pytest

from app.contracts import HumanAction, RecommendationAction, Role, Signal, User
from app.providers import DeterministicProvider, get_provider, redact

APPROVER = User(name="priya.ap", role=Role.APPROVER)


def first(service, signal):
    return next(d for d in service.decisions_list if d.signal is signal)


def test_investigation_pauses_at_human_gate_no_posting(service):
    amber = first(service, Signal.AMBER)
    recommendation = service.investigate(APPROVER, amber.submission_id)
    assert recommendation.action is RecommendationAction.PAY_UNDISPUTED
    assert recommendation.confidence >= 0.9
    assert {e.source for e in recommendation.evidence} >= {
        "finding", "vendor_master", "purchase_order", "goods_receipt"}
    # Graph is paused: no posting exists until a human decides.
    assert service.erp.get(amber.submission_id) is None
    assert service.status[amber.submission_id] == "awaiting_human"


def test_human_approve_resumes_and_posts_undisputed(service):
    amber = first(service, Signal.AMBER)
    service.investigate(APPROVER, amber.submission_id)
    result = service.decide(APPROVER, amber.submission_id,
                            HumanAction.APPROVE, "evidence checked")
    assert result["status"] == "posted"
    posting = result["posting"]
    assert posting["basis"] == "human_approved"
    assert posting["approved_by"] == "priya.ap"
    assert 0 < posting["amount"] < amber.total  # undisputed portion only


def test_human_reject_posts_nothing(service):
    amber = first(service, Signal.AMBER)
    result = service.decide(APPROVER, amber.submission_id, HumanAction.REJECT)
    assert result == {"status": "rejected", "posting": None}
    assert service.erp.get(amber.submission_id) is None


def test_missing_po_recommendation_escalates_low_confidence(service):
    missing = next(d for d in service.decisions_list
                   if "MISSING_PO" in d.reason_codes)
    recommendation = service.investigate(APPROVER, missing.submission_id)
    assert recommendation.action is RecommendationAction.DISPUTE
    assert recommendation.confidence < service.config.agent_low_confidence_threshold
    assert recommendation.escalated is True


def test_red_recommendation_is_reject(service):
    red = first(service, Signal.RED)
    recommendation = service.investigate(APPROVER, red.submission_id)
    assert recommendation.action is RecommendationAction.REJECT


def test_provider_redaction_masks_bank_tax_email():
    text = ("pay account 123456789012, tax 29ABCDE1234F1Z5, "
            "contact jane.doe@vendor.example.com")
    redacted = redact(text)
    assert "123456789012" not in redacted and "****9012" in redacted
    assert "29ABCDE1234F1Z5" not in redacted
    assert "jane.doe@vendor.example.com" not in redacted


def test_deterministic_provider_is_default_and_offline():
    provider = get_provider()
    assert isinstance(provider, DeterministicProvider)
    assert provider.explain("Invoice total 100 USD.") == "Invoice total 100 USD."


def test_azure_provider_requires_env(monkeypatch):
    for var in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY",
                "AZURE_OPENAI_DEPLOYMENT"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(RuntimeError, match="not configured"):
        get_provider("azure")
