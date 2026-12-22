"""Screening tests, including every malicious-invoice type end to end."""

from app.config import load_config
from app.contracts import Signal
from app.generator import MALICIOUS_TYPES, generate_dataset
from app.pipeline import run_batch

CONFIG = load_config()


def _decisions_by_category():
    ds = generate_dataset(seed=42, n_invoices=300, n_vendors=1000)
    decisions, _ = run_batch(ds, CONFIG)
    by_id = {d.submission_id: d for d in decisions}
    grouped = {}
    for label in ds.labels:
        grouped.setdefault(label.category, []).append(by_id[label.submission_id])
    return grouped


def test_every_malicious_type_is_blocked_red():
    grouped = _decisions_by_category()
    for malicious in MALICIOUS_TYPES:
        assert grouped[malicious], malicious
        for decision in grouped[malicious]:
            assert decision.signal is Signal.RED, (malicious, decision.invoice_number,
                                                   decision.reason_codes)


def test_malicious_reason_codes():
    grouped = _decisions_by_category()
    expected = {
        "bank_diversion": "BANK_DETAIL_CHANGE",
        "fake_vendor": "UNKNOWN_VENDOR",
        "altered_duplicate": "DUPLICATE_FUZZY",
        "inflated_price": "INFLATED_PRICE",
        "split_invoice": "SPLIT_INVOICE_PATTERN",
        "altered_total": "ALTERED_TOTAL",
        "goods_never_received": "NO_GOODS_RECEIPT",
        "prompt_injection": "PROMPT_INJECTION",
    }
    for category, code in expected.items():
        for decision in grouped[category]:
            assert code in decision.reason_codes, (category, decision.reason_codes)


def test_duplicates_blocked_and_originals_stay_green():
    grouped = _decisions_by_category()
    for decision in grouped["duplicate"]:
        assert decision.signal is Signal.RED
        assert "DUPLICATE_EXACT" in decision.reason_codes
    assert all(d.signal is Signal.GREEN for d in grouped["clean"])


def test_exceptions_are_amber_not_red_or_green():
    grouped = _decisions_by_category()
    for category in ("price_mismatch", "quantity_mismatch", "missing_po",
                     "tax_error", "partial_delivery"):
        assert all(d.signal is Signal.AMBER for d in grouped[category]), category
