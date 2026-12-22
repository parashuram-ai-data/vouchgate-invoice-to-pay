"""Bulk 3-way matching: invoice vs purchase order vs goods receipt.

This is the deterministic heart of VouchGate. The clean majority of
invoices match here in milliseconds with no LLM involved — that is how
100k invoices/month stay cheap. Tolerances come from customer config,
agreed during discovery, not hard-coded.
"""

from __future__ import annotations

from app.config import CustomerConfig
from app.contracts import (
    ExtractedInvoice,
    Finding,
    GoodsReceipt,
    PurchaseOrder,
    ReasonCode,
    Severity,
)


def match(extracted: ExtractedInvoice,
          pos_by_number: dict[str, PurchaseOrder],
          receipts_by_po: dict[str, GoodsReceipt],
          config: CustomerConfig) -> list[Finding]:
    findings: list[Finding] = []
    po_number = extracted.po_number.value

    if not po_number:
        return [Finding(reason=ReasonCode.MISSING_PO, severity=Severity.AMBER,
                        evidence="No purchase order number on the invoice; "
                                 "3-way match cannot be performed.")]
    po = pos_by_number.get(str(po_number))
    if po is None:
        return [Finding(reason=ReasonCode.PO_NOT_FOUND, severity=Severity.AMBER,
                        evidence=f"Purchase order {po_number} does not exist.")]

    po_lines = {line.sku: line for line in po.lines}
    for line in extracted.lines:
        po_line = po_lines.get(line.sku)
        if po_line is None:
            findings.append(Finding(
                reason=ReasonCode.QUANTITY_MISMATCH, severity=Severity.AMBER,
                evidence=f"{line.sku} is not on purchase order {po.po_number}."))
            continue
        if po_line.unit_price > 0:
            variance_pct = (line.unit_price - po_line.unit_price) / po_line.unit_price * 100
            variance_abs = abs(line.unit_price - po_line.unit_price)
            if variance_pct > config.inflated_price_red_pct:
                findings.append(Finding(
                    reason=ReasonCode.INFLATED_PRICE, severity=Severity.RED,
                    evidence=f"{line.sku} billed at {line.unit_price:,.2f} vs PO price "
                             f"{po_line.unit_price:,.2f} (+{variance_pct:.1f}%)."))
            elif (variance_pct > config.price_tolerance_pct
                  and variance_abs > config.price_tolerance_abs):
                findings.append(Finding(
                    reason=ReasonCode.PRICE_MISMATCH, severity=Severity.AMBER,
                    evidence=f"{line.sku} billed at {line.unit_price:,.2f} vs PO price "
                             f"{po_line.unit_price:,.2f} (+{variance_pct:.1f}%, tolerance "
                             f"{config.price_tolerance_pct:g}%)."))
        if line.quantity > po_line.quantity:
            findings.append(Finding(
                reason=ReasonCode.QUANTITY_MISMATCH, severity=Severity.AMBER,
                evidence=f"{line.sku} billed quantity {line.quantity:g} exceeds ordered "
                         f"quantity {po_line.quantity:g}."))

    receipt = receipts_by_po.get(po.po_number)
    if receipt is None:
        findings.append(Finding(
            reason=ReasonCode.NO_GOODS_RECEIPT, severity=Severity.RED,
            evidence=f"No goods receipt recorded for {po.po_number}; "
                     "delivery of the billed goods cannot be verified."))
    else:
        received = {line.sku: line.quantity for line in receipt.lines}
        for line in extracted.lines:
            received_qty = received.get(line.sku, 0)
            po_line = po_lines.get(line.sku)
            # Partial delivery = receipt short of the order while the invoice
            # bills the full ordered quantity. (Billing more than ordered is
            # already reported as QUANTITY_MISMATCH above.)
            if (po_line is not None and received_qty < po_line.quantity
                    and line.quantity > received_qty
                    and line.quantity <= po_line.quantity):
                findings.append(Finding(
                    reason=ReasonCode.PARTIAL_DELIVERY, severity=Severity.AMBER,
                    evidence=f"{line.sku}: received {received_qty:g} of "
                             f"{po_line.quantity:g} ordered, but billed "
                             f"{line.quantity:g}."))

    return findings
