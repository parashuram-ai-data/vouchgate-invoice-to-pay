from datetime import datetime

from app.contracts import InvoiceFormat, RawInvoice
from app.extraction import extract
from app.generator import generate_dataset


def test_extraction_matches_ground_truth_on_labelled_set():
    ds = generate_dataset(seed=42, n_invoices=300, n_vendors=500)
    labels = {label.submission_id: label for label in ds.labels}
    wrong = []
    for raw in ds.raw_invoices:
        extracted = extract(raw).field_map()
        for field, expected in labels[raw.submission_id].expected_fields.items():
            predicted = extracted[field].value
            if isinstance(expected, float):
                ok = predicted is not None and abs(expected - predicted) <= 0.01
            else:
                ok = expected == predicted
            if not ok:
                wrong.append((raw.submission_id, field, expected, predicted))
    assert wrong == []


def test_every_field_has_confidence_and_citation():
    ds = generate_dataset(seed=7, n_invoices=60, n_vendors=200)
    for raw in ds.raw_invoices:
        for field in extract(raw).field_map().values():
            assert 0.0 <= field.confidence <= 1.0
            assert field.citation


def test_rendered_subtotal_is_not_read_as_total():
    raw = RawInvoice(
        submission_id="SUB-X", format=InvoiceFormat.RENDERED, channel="edi_feed",
        received_at=datetime(2026, 11, 20),
        raw_text=("TAX INVOICE\nAcme Works\nTax ID: US-12-3456789\n"
                  "Invoice No: INV-1\nDate: 01/11/2026\nPO Ref: PO-1\n"
                  "Currency: USD\nItems:\n"
                  "1. SKU-1001  Brackets  Qty: 2  Rate: 100.00  Amount: 200.00\n"
                  "Sub Total: USD 200.00\nSales Tax @ 8%: USD 16.00\n"
                  "Grand Total: USD 216.00\nRemit to bank account: 12345678901234\n"))
    extracted = extract(raw)
    assert extracted.subtotal.value == 200.0
    assert extracted.total.value == 216.0
    assert extracted.invoice_date.value == "2026-11-01"
    assert extracted.lines[0].quantity == 2
