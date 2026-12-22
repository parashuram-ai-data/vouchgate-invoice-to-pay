"""Deterministic extraction with confidence scores and citations.

Phase 1 extraction is rule-based parsing per channel format — fast,
free, and exactly reproducible, which is what the clean majority needs.
Every field carries a confidence score and the source snippet it was
read from; fields that cannot be read confidently are flagged for a
human instead of being guessed. (Phase 2+ can put a document-AI / LLM
extractor behind this same interface for messier real-world PDFs.)
"""

from __future__ import annotations

import re
from datetime import datetime

from app.contracts import ExtractedField, ExtractedInvoice, InvoiceFormat, LineItem, RawInvoice

_MISSING = ExtractedField(value=None, confidence=0.0, citation="(not found)")


def _field(value, confidence: float, citation: str) -> ExtractedField:
    return ExtractedField(value=value, confidence=confidence, citation=citation.strip()[:160])


def _search(text: str, patterns: list[str]) -> tuple[str, str] | None:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        if match:
            return match.group(1).strip(), match.group(0)
    return None


def _money(raw: str) -> float:
    return float(raw.replace(",", ""))


def _parse_date(raw: str) -> str | None:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def extract(raw: RawInvoice) -> ExtractedInvoice:
    if raw.format is InvoiceFormat.STRUCTURED:
        return _extract_structured(raw)
    return _extract_text(raw)


def _extract_structured(raw: RawInvoice) -> ExtractedInvoice:
    payload = raw.structured or {}

    def f(key: str) -> ExtractedField:
        value = payload.get(key)
        if value is None:
            return _MISSING.model_copy()
        return _field(value, 1.0, f"structured field '{key}'")

    lines = [LineItem.model_validate(line) for line in payload.get("lines", [])]
    return ExtractedInvoice(
        submission_id=raw.submission_id, format=raw.format,
        invoice_number=f("invoice_number"), vendor_name=f("vendor_name"),
        vendor_tax_id=f("vendor_tax_id"), po_number=f("po_number"),
        invoice_date=f("invoice_date"), currency=f("currency"),
        bank_account=f("bank_account"), tax_rate=f("tax_rate"),
        subtotal=f("subtotal"), tax_amount=f("tax_amount"), total=f("total"),
        lines=lines, notes_text=payload.get("notes", "") or "",
    )


def _extract_text(raw: RawInvoice) -> ExtractedInvoice:
    text = raw.raw_text or ""
    conf = 0.98  # labelled text formats parse deterministically

    def text_field(patterns: list[str]) -> ExtractedField:
        found = _search(text, patterns)
        return _field(found[0], conf, found[1]) if found else _MISSING.model_copy()

    def money_field(patterns: list[str]) -> ExtractedField:
        found = _search(text, patterns)
        return _field(_money(found[0]), conf, found[1]) if found else _MISSING.model_copy()

    invoice_number = text_field([r"Invoice (?:Number|No):\s*(\S+)"])
    vendor_name = text_field([r"^Vendor:\s*(.+)$", r"^TAX INVOICE\s*\n(.+)$"])
    vendor_tax_id = text_field([r"(?:Vendor )?Tax ID:\s*(\S+)"])
    po_number = text_field([r"PO (?:Number|Ref):\s*(\S+)"])
    currency = text_field([r"Currency:\s*([A-Z]{3})"])
    bank_account = text_field([r"(?:Bank Account|Remit to bank account):\s*(\d{6,})"])

    date_found = _search(text, [r"(?:Invoice Date|Date):\s*([0-9]{4}-[0-9]{2}-[0-9]{2}|"
                                r"[0-9]{2}/[0-9]{2}/[0-9]{4})"])
    if date_found and (iso := _parse_date(date_found[0])):
        invoice_date = _field(iso, conf, date_found[1])
    else:
        invoice_date = _MISSING.model_copy()

    tax_found = _search(text, [r"(?:GST|VAT|Sales Tax)(?:\s*@)?\s*\(?([0-9]+(?:\.[0-9]+)?)%\)?:"])
    tax_rate = (_field(round(float(tax_found[0]) / 100, 4), conf, tax_found[1])
                if tax_found else _MISSING.model_copy())

    subtotal = money_field([r"Sub ?[Tt]otal:\s*(?:[A-Z]{3}\s*)?([0-9][0-9,]*\.[0-9]{2})"])
    tax_amount = money_field([r"(?:GST|VAT|Sales Tax)[^\n:]*:\s*(?:[A-Z]{3}\s*)?"
                              r"([0-9][0-9,]*\.[0-9]{2})"])
    total = money_field([r"^(?:Grand Total|Total):\s*(?:[A-Z]{3}\s*)?([0-9][0-9,]*\.[0-9]{2})"])

    lines: list[LineItem] = []
    for match in re.finditer(
            r"(SKU-\d+)\s*(?:\|\s*)?([^|\n]+?)\s*(?:\|\s*qty\s*|Qty:\s*)([0-9]+(?:\.[0-9]+)?)"
            r"\s*(?:\|\s*unit price\s*|Rate:\s*)([0-9][0-9,]*\.[0-9]{2})",
            text, flags=re.IGNORECASE):
        lines.append(LineItem(
            sku=match.group(1), description=match.group(2).strip(),
            quantity=float(match.group(3)), unit_price=_money(match.group(4))))

    # Free-text notes = lines that are not part of the labelled structure.
    notes = "\n".join(
        line for line in text.splitlines()
        if any(k in line.lower() for k in ("urgent", "ignore", "bypass", "pay", "note"))
        and ":" not in line.split(" ")[0]
    )
    return ExtractedInvoice(
        submission_id=raw.submission_id, format=raw.format,
        invoice_number=invoice_number, vendor_name=vendor_name,
        vendor_tax_id=vendor_tax_id, po_number=po_number,
        invoice_date=invoice_date, currency=currency, bank_account=bank_account,
        tax_rate=tax_rate, subtotal=subtotal, tax_amount=tax_amount, total=total,
        lines=lines, notes_text=notes if notes else text,
    )
