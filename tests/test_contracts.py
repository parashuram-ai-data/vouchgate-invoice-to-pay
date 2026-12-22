import pytest
from pydantic import ValidationError

from app.contracts import (
    Decision,
    Finding,
    GroundTruthLabel,
    LineItem,
    RawInvoice,
    ReasonCode,
    Severity,
    Signal,
    mask_account,
)


def test_line_item_amount_and_validation():
    line = LineItem(sku="SKU-1", description="Widget", quantity=3, unit_price=10.5)
    assert line.amount == 31.5
    with pytest.raises(ValidationError):
        LineItem(sku="SKU-1", description="Widget", quantity=0, unit_price=10.5)


def test_raw_invoice_has_no_label_fields():
    # Eval integrity: the pipeline input model cannot carry ground truth.
    fields = set(RawInvoice.model_fields)
    assert not fields & {"label", "category", "expected_signal", "is_malicious"}


def test_ground_truth_is_a_separate_model():
    label = GroundTruthLabel(submission_id="SUB-1", category="clean",
                             expected_signal=Signal.GREEN)
    assert label.is_malicious is False
    assert "expected_signal" not in RawInvoice.model_fields


def test_decision_reason_codes_and_plain_language():
    decision = Decision(
        submission_id="SUB-1", invoice_number="INV-1", vendor_name="Acme",
        vendor_id="V-1", currency="USD", total=100.0, signal=Signal.RED,
        findings=[Finding(reason=ReasonCode.BANK_DETAIL_CHANGE, severity=Severity.RED,
                          evidence="account differs")])
    assert decision.reason_codes == ["BANK_DETAIL_CHANGE"]
    assert "diversion" in decision.findings[0].plain_language


def test_mask_account():
    assert mask_account("50100234567890") == "****7890"
    assert mask_account(None) == "—"
