from datetime import date

from app.config import load_config
from app.contracts import (
    ExtractedField,
    ExtractedInvoice,
    GoodsReceipt,
    InvoiceFormat,
    LineItem,
    PurchaseOrder,
    ReasonCode,
)
from app.matching import match

CONFIG = load_config()


def _field(value):
    return ExtractedField(value=value, confidence=1.0, citation="test")


def _invoice(po_number="PO-1", lines=None):
    return ExtractedInvoice(
        submission_id="SUB-1", format=InvoiceFormat.STRUCTURED,
        invoice_number=_field("INV-1"), vendor_name=_field("Acme"),
        vendor_tax_id=_field("US-12-3456789"), po_number=_field(po_number),
        invoice_date=_field("2026-11-10"), currency=_field("USD"),
        bank_account=_field("12345678901234"), tax_rate=_field(0.08),
        subtotal=_field(1000.0), tax_amount=_field(80.0), total=_field(1080.0),
        lines=lines or [LineItem(sku="SKU-1", description="Widget",
                                 quantity=10, unit_price=1000.0)])


def _po():
    return PurchaseOrder(po_number="PO-1", vendor_id="V-1", currency="USD",
                         order_date=date(2026, 11, 1),
                         lines=[LineItem(sku="SKU-1", description="Widget",
                                         quantity=10, unit_price=1000.0)])


def _receipt(qty=10):
    return GoodsReceipt(receipt_id="GRN-1", po_number="PO-1",
                        received_date=date(2026, 11, 5),
                        lines=[LineItem(sku="SKU-1", description="Widget",
                                        quantity=qty, unit_price=1000.0)])


def _reasons(findings):
    return [f.reason for f in findings]


def test_clean_three_way_match_has_no_findings():
    assert match(_invoice(), {"PO-1": _po()}, {"PO-1": _receipt()}, CONFIG) == []


def test_missing_and_unknown_po():
    assert _reasons(match(_invoice(po_number=None), {}, {}, CONFIG)) == [ReasonCode.MISSING_PO]
    assert _reasons(match(_invoice(po_number="PO-9"), {}, {}, CONFIG)) == [ReasonCode.PO_NOT_FOUND]


def test_price_mismatch_amber_inflated_red():
    amber = _invoice(lines=[LineItem(sku="SKU-1", description="Widget",
                                     quantity=10, unit_price=1050.0)])
    assert _reasons(match(amber, {"PO-1": _po()}, {"PO-1": _receipt()}, CONFIG)) == [
        ReasonCode.PRICE_MISMATCH]
    red = _invoice(lines=[LineItem(sku="SKU-1", description="Widget",
                                   quantity=10, unit_price=1250.0)])
    assert _reasons(match(red, {"PO-1": _po()}, {"PO-1": _receipt()}, CONFIG)) == [
        ReasonCode.INFLATED_PRICE]


def test_quantity_mismatch_and_partial_delivery():
    over = _invoice(lines=[LineItem(sku="SKU-1", description="Widget",
                                    quantity=13, unit_price=1000.0)])
    assert ReasonCode.QUANTITY_MISMATCH in _reasons(
        match(over, {"PO-1": _po()}, {"PO-1": _receipt()}, CONFIG))
    assert _reasons(match(_invoice(), {"PO-1": _po()}, {"PO-1": _receipt(qty=6)},
                          CONFIG)) == [ReasonCode.PARTIAL_DELIVERY]


def test_no_goods_receipt_is_red():
    findings = match(_invoice(), {"PO-1": _po()}, {}, CONFIG)
    assert _reasons(findings) == [ReasonCode.NO_GOODS_RECEIPT]
    assert findings[0].severity.value == "red"
