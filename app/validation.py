"""Silver-layer validation: normalisation and internal consistency.

Checks that need no reference data beyond the vendor master: does the
invoice add up, is the tax right for this vendor's country, and could
every required field be read confidently? Anything inconsistent is a
finding with evidence — never silently corrected.
"""

from __future__ import annotations

from app.config import CustomerConfig
from app.contracts import (
    ExtractedInvoice,
    Finding,
    ReasonCode,
    Severity,
    Vendor,
)

REQUIRED_FIELDS = ["invoice_number", "vendor_tax_id", "currency", "total"]


def resolve_vendor(extracted: ExtractedInvoice,
                   vendors_by_tax_id: dict[str, Vendor],
                   vendors_by_name: dict[str, Vendor]) -> Vendor | None:
    tax_id = extracted.vendor_tax_id.value
    if isinstance(tax_id, str) and tax_id in vendors_by_tax_id:
        return vendors_by_tax_id[tax_id]
    name = extracted.vendor_name.value
    if isinstance(name, str) and name in vendors_by_name:
        return vendors_by_name[name]
    return None


def validate(extracted: ExtractedInvoice, vendor: Vendor | None,
             config: CustomerConfig) -> list[Finding]:
    findings: list[Finding] = []
    fields = extracted.field_map()

    weak = [name for name in REQUIRED_FIELDS
            if fields[name].value is None
            or fields[name].confidence < config.low_confidence_threshold]
    if weak:
        findings.append(Finding(
            reason=ReasonCode.LOW_EXTRACTION_CONFIDENCE, severity=Severity.AMBER,
            evidence=f"Required field(s) missing or low-confidence: {', '.join(weak)}."))

    subtotal = extracted.subtotal.value
    tax_amount = extracted.tax_amount.value
    total = extracted.total.value
    tol = config.arithmetic_tolerance_abs

    if isinstance(subtotal, (int, float)) and extracted.lines:
        lines_sum = round(sum(line.amount for line in extracted.lines), 2)
        if abs(lines_sum - subtotal) > tol:
            findings.append(Finding(
                reason=ReasonCode.ARITHMETIC_MISMATCH, severity=Severity.AMBER,
                evidence=f"Line items sum to {lines_sum:,.2f} but subtotal says "
                         f"{subtotal:,.2f}."))

    if all(isinstance(v, (int, float)) for v in (subtotal, tax_amount, total)):
        expected_total = round(subtotal + tax_amount, 2)
        diff = round(total - expected_total, 2)
        if abs(diff) > tol:
            diff_pct = abs(diff) / expected_total * 100 if expected_total else 0.0
            if diff_pct > config.altered_total_red_pct:
                findings.append(Finding(
                    reason=ReasonCode.ALTERED_TOTAL, severity=Severity.RED,
                    evidence=f"Total {total:,.2f} exceeds subtotal + tax "
                             f"({expected_total:,.2f}) by {diff:,.2f} ({diff_pct:.1f}%)."))
            else:
                findings.append(Finding(
                    reason=ReasonCode.ARITHMETIC_MISMATCH, severity=Severity.AMBER,
                    evidence=f"Total {total:,.2f} != subtotal + tax {expected_total:,.2f} "
                             f"(difference {diff:,.2f})."))

    tax_rate = extracted.tax_rate.value
    if vendor is not None and isinstance(tax_rate, (int, float)):
        expected_rate = config.expected_tax_rates.get(vendor.country)
        if expected_rate is not None and abs(tax_rate - expected_rate) > 0.001:
            findings.append(Finding(
                reason=ReasonCode.TAX_MISMATCH, severity=Severity.AMBER,
                evidence=f"Invoice tax rate {tax_rate * 100:g}% but expected "
                         f"{expected_rate * 100:g}% for vendor country {vendor.country}."))

    return findings
