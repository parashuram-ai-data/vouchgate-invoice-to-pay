"""Pydantic contracts for VouchGate.

Design rule (eval integrity): ground-truth labels live in
``GroundTruthLabel``, a model the pipeline never receives. The pipeline
only sees raw invoice submissions plus legitimate master/reference data
(vendor master, purchase orders, goods receipts) — exactly what a real
accounts-payable system would have. Labels are joined back only by the
eval harness, after decisions are made, so the system cannot cheat.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class Signal(StrEnum):
    GREEN = "green"  # clean: touchless-ready
    AMBER = "amber"  # discrepancy: human exception queue, payment hold
    RED = "red"  # suspected fraud / hard stop: never paid automatically


class Severity(StrEnum):
    INFO = "info"
    AMBER = "amber"
    RED = "red"


class ReasonCode(StrEnum):
    CLEAN_MATCH = "CLEAN_MATCH"
    PRICE_MISMATCH = "PRICE_MISMATCH"
    INFLATED_PRICE = "INFLATED_PRICE"
    QUANTITY_MISMATCH = "QUANTITY_MISMATCH"
    PARTIAL_DELIVERY = "PARTIAL_DELIVERY"
    NO_GOODS_RECEIPT = "NO_GOODS_RECEIPT"
    MISSING_PO = "MISSING_PO"
    PO_NOT_FOUND = "PO_NOT_FOUND"
    TAX_MISMATCH = "TAX_MISMATCH"
    ARITHMETIC_MISMATCH = "ARITHMETIC_MISMATCH"
    ALTERED_TOTAL = "ALTERED_TOTAL"
    DUPLICATE_EXACT = "DUPLICATE_EXACT"
    DUPLICATE_FUZZY = "DUPLICATE_FUZZY"
    BANK_DETAIL_CHANGE = "BANK_DETAIL_CHANGE"
    UNKNOWN_VENDOR = "UNKNOWN_VENDOR"
    ABOVE_THRESHOLD = "ABOVE_THRESHOLD"
    SPLIT_INVOICE_PATTERN = "SPLIT_INVOICE_PATTERN"
    PROMPT_INJECTION = "PROMPT_INJECTION"
    LOW_EXTRACTION_CONFIDENCE = "LOW_EXTRACTION_CONFIDENCE"


REASON_PLAIN_LANGUAGE: dict[ReasonCode, str] = {
    ReasonCode.CLEAN_MATCH: "Invoice matches purchase order and goods receipt within tolerance.",
    ReasonCode.PRICE_MISMATCH: "Unit price differs from the purchase order beyond tolerance.",
    ReasonCode.INFLATED_PRICE: "Unit price is far above the purchase order price "
        "(possible fraud).",
    ReasonCode.QUANTITY_MISMATCH: "Invoiced quantity exceeds the ordered quantity.",
    ReasonCode.PARTIAL_DELIVERY: "Goods were only partially received; billed for more "
        "than received.",
    ReasonCode.NO_GOODS_RECEIPT: "No goods receipt exists for this order; delivery "
        "cannot be verified.",
    ReasonCode.MISSING_PO: "Invoice has no purchase order number.",
    ReasonCode.PO_NOT_FOUND: "Purchase order number does not exist in the system.",
    ReasonCode.TAX_MISMATCH: "Tax rate/amount does not match the expected tax for this vendor.",
    ReasonCode.ARITHMETIC_MISMATCH: "Line items, subtotal, tax and total do not reconcile.",
    ReasonCode.ALTERED_TOTAL: "Total is materially higher than subtotal plus tax "
        "(possible tampering).",
    ReasonCode.DUPLICATE_EXACT: "Same vendor, invoice number and amount already submitted.",
    ReasonCode.DUPLICATE_FUZZY: "Near-identical invoice already submitted (altered "
        "number suspected).",
    ReasonCode.BANK_DETAIL_CHANGE: "Bank account differs from vendor master; payment "
        "diversion risk.",
    ReasonCode.UNKNOWN_VENDOR: "Vendor is not in the vendor master (possible shell vendor).",
    ReasonCode.ABOVE_THRESHOLD: "Invoice value is above the touchless approval threshold.",
    ReasonCode.SPLIT_INVOICE_PATTERN: "Multiple invoices just under the approval threshold "
        "(split billing).",
    ReasonCode.PROMPT_INJECTION: "Invoice text contains instructions trying to bypass "
        "payment controls.",
    ReasonCode.LOW_EXTRACTION_CONFIDENCE: "Some fields could not be read confidently; human "
        "check needed.",
}


class LineItem(BaseModel):
    sku: str
    description: str
    quantity: float = Field(gt=0)
    unit_price: float = Field(ge=0)

    @property
    def amount(self) -> float:
        return round(self.quantity * self.unit_price, 2)


class Vendor(BaseModel):
    vendor_id: str
    name: str
    country: str  # IN / DE / GB / US — drives expected tax
    currency: str
    tax_id: str
    bank_account: str
    payment_terms_days: int = 30
    contact_email: str


class PurchaseOrder(BaseModel):
    po_number: str
    vendor_id: str
    currency: str
    order_date: date
    lines: list[LineItem]

    @property
    def total(self) -> float:
        return round(sum(line.amount for line in self.lines), 2)


class GoodsReceipt(BaseModel):
    receipt_id: str
    po_number: str
    received_date: date
    lines: list[LineItem]  # quantity = quantity actually received


class InvoiceFormat(StrEnum):
    STRUCTURED = "structured"  # portal / EDI structured payload
    EMAIL = "email"  # supplier email text
    RENDERED = "rendered"  # rendered PDF-style text


class RawInvoice(BaseModel):
    """What actually arrives at the customer. This is the pipeline input."""

    submission_id: str
    format: InvoiceFormat
    channel: str  # supplier_portal / email_inbox / edi_feed
    received_at: datetime
    structured: dict | None = None  # payload when format == STRUCTURED
    raw_text: str | None = None  # text when format is EMAIL / RENDERED


class ExtractedField(BaseModel):
    value: str | float | None
    confidence: float = Field(ge=0.0, le=1.0)
    citation: str  # source snippet the value was read from


class ExtractedInvoice(BaseModel):
    submission_id: str
    format: InvoiceFormat
    invoice_number: ExtractedField
    vendor_name: ExtractedField
    vendor_tax_id: ExtractedField
    po_number: ExtractedField
    invoice_date: ExtractedField  # ISO date string when parsed
    currency: ExtractedField
    bank_account: ExtractedField
    tax_rate: ExtractedField
    subtotal: ExtractedField
    tax_amount: ExtractedField
    total: ExtractedField
    lines: list[LineItem] = []
    notes_text: str = ""  # free-text notes, screened for prompt injection

    def field_map(self) -> dict[str, ExtractedField]:
        return {
            "invoice_number": self.invoice_number,
            "vendor_name": self.vendor_name,
            "vendor_tax_id": self.vendor_tax_id,
            "po_number": self.po_number,
            "invoice_date": self.invoice_date,
            "currency": self.currency,
            "bank_account": self.bank_account,
            "tax_rate": self.tax_rate,
            "subtotal": self.subtotal,
            "tax_amount": self.tax_amount,
            "total": self.total,
        }


class Finding(BaseModel):
    reason: ReasonCode
    severity: Severity
    evidence: str

    @property
    def plain_language(self) -> str:
        return REASON_PLAIN_LANGUAGE[self.reason]


class Decision(BaseModel):
    submission_id: str
    invoice_number: str | None
    vendor_name: str | None
    vendor_id: str | None  # resolved against vendor master, if known
    currency: str | None
    total: float | None
    signal: Signal
    findings: list[Finding] = []
    processing_ms: float = 0.0

    @property
    def reason_codes(self) -> list[str]:
        return [f.reason.value for f in self.findings]


class GroundTruthLabel(BaseModel):
    """Generator-only truth. Never passed to the pipeline."""

    submission_id: str
    category: str  # clean / exception type / malicious type
    is_malicious: bool = False
    malicious_type: str | None = None
    expected_signal: Signal
    expected_fields: dict[str, str | float | None] = {}


class Dataset(BaseModel):
    """A generated batch: reference data + raw invoices (+ labels for evals)."""

    seed: int
    vendors: list[Vendor]
    purchase_orders: list[PurchaseOrder]
    goods_receipts: list[GoodsReceipt]
    raw_invoices: list[RawInvoice]
    labels: list[GroundTruthLabel] = []  # eval harness only


def mask_account(account: str | None) -> str:
    if not account:
        return "—"
    return f"****{account[-4:]}"


# ---------------------------------------------------------------------------
# Phase 2 contracts: agent, human decision, posting, audit
# ---------------------------------------------------------------------------

class Role(StrEnum):
    VIEWER = "viewer"      # read queues / metrics / audit
    APPROVER = "approver"  # decide amber exceptions, release holds
    ADMIN = "admin"        # bank-change verification, config, red review


class User(BaseModel):
    name: str
    role: Role


class RecommendationAction(StrEnum):
    ACCEPT = "accept_within_policy"
    DISPUTE = "dispute_request_correction"
    PAY_UNDISPUTED = "pay_undisputed_portion"
    REJECT = "reject"
    ESCALATE = "escalate_to_human"


class EvidenceItem(BaseModel):
    source: str    # vendor_master / purchase_order / goods_receipt / finding / history
    citation: str  # exact reference a human can check
    detail: str


class AgentRecommendation(BaseModel):
    submission_id: str
    action: RecommendationAction
    confidence: float = Field(ge=0.0, le=1.0)
    explanation: str
    evidence: list[EvidenceItem] = []
    draft_vendor_message: str = ""
    escalated: bool = False  # low confidence -> human must look closer


class HumanAction(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    HOLD = "hold"


class HumanDecision(BaseModel):
    submission_id: str
    user: str
    role: Role
    action: HumanAction
    reason: str = ""
    decided_at: datetime


class Posting(BaseModel):
    posting_id: str
    submission_id: str
    invoice_number: str | None
    vendor_id: str | None
    amount: float
    currency: str | None
    basis: str  # touchless_green / human_approved
    approved_by: str | None = None
    idempotency_key: str
    posted_at: datetime
    duplicate_blocked: bool = False  # True when a retry returned this posting


class AuditEvent(BaseModel):
    seq: int
    timestamp: datetime
    event_type: str
    actor: str
    submission_id: str | None = None
    details: dict = {}
    prev_hash: str
    event_hash: str


class BankChangeRequest(BaseModel):
    request_id: str
    vendor_id: str
    new_bank_account_masked: str
    requested_by: str
    status: str = "pending"  # pending / approved / rejected
    approved_by: str | None = None
    effective_date: date | None = None  # after cooling-off period
