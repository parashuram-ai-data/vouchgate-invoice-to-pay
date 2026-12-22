"""Typed, allowlisted, MCP-compatible tools for the exception agent.

The agent can look things up and draft a vendor message. It cannot pay,
post, approve, or change vendor bank details — those tools do not exist
in the registry, and the absence is enforced by tests. This is the core
guardrail pattern: capability is removed by construction, not policed
by prompts. A prompt-injected invoice cannot talk the agent into a
payment because there is no payment tool to call.

Each tool declares an MCP-style descriptor (name, description, JSON
input schema) so the same registry can be exposed through an MCP server
in a customer deployment without changing the agent.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel

from app.contracts import Decision, GoodsReceipt, PurchaseOrder, Vendor, mask_account


class ToolNotAllowed(Exception):
    """Raised for any tool outside the allowlist — including pay/bank tools."""


@dataclass
class ToolContext:
    """Reference data the tools may read. No labels, ever."""

    vendors_by_id: dict[str, Vendor]
    vendors_by_tax_id: dict[str, Vendor]
    pos_by_number: dict[str, PurchaseOrder]
    receipts_by_po: dict[str, GoodsReceipt]
    decisions: list[Decision] = field(default_factory=list)
    payment_history_fn: Callable[[str], list] | None = None
    audit_fn: Callable[[str, str | None, dict], None] | None = None


class LookupVendorInput(BaseModel):
    vendor_id: str | None = None
    tax_id: str | None = None


class LookupPoInput(BaseModel):
    po_number: str


class LookupReceiptInput(BaseModel):
    po_number: str


class PriorInvoicesInput(BaseModel):
    vendor_id: str
    exclude_submission_id: str | None = None


class PaymentHistoryInput(BaseModel):
    vendor_id: str


class DraftEmailInput(BaseModel):
    vendor_name: str
    invoice_number: str
    issue_summary: str


def _lookup_vendor(ctx: ToolContext, args: LookupVendorInput) -> dict:
    vendor = None
    if args.vendor_id:
        vendor = ctx.vendors_by_id.get(args.vendor_id)
    if vendor is None and args.tax_id:
        vendor = ctx.vendors_by_tax_id.get(args.tax_id)
    if vendor is None:
        return {"found": False, "detail": "Vendor is not in the vendor master."}
    return {"found": True, "vendor_id": vendor.vendor_id, "name": vendor.name,
            "country": vendor.country, "currency": vendor.currency,
            "bank_account_masked": mask_account(vendor.bank_account),
            "payment_terms_days": vendor.payment_terms_days}


def _lookup_po(ctx: ToolContext, args: LookupPoInput) -> dict:
    po = ctx.pos_by_number.get(args.po_number)
    if po is None:
        return {"found": False, "detail": f"Purchase order {args.po_number} does not exist."}
    return {"found": True, "po_number": po.po_number, "vendor_id": po.vendor_id,
            "currency": po.currency, "total": po.total,
            "lines": [{"sku": line.sku, "quantity": line.quantity,
                       "unit_price": line.unit_price} for line in po.lines]}


def _lookup_receipt(ctx: ToolContext, args: LookupReceiptInput) -> dict:
    receipt = ctx.receipts_by_po.get(args.po_number)
    if receipt is None:
        return {"found": False,
                "detail": f"No goods receipt recorded for {args.po_number}."}
    return {"found": True, "receipt_id": receipt.receipt_id,
            "po_number": receipt.po_number,
            "received_date": receipt.received_date.isoformat(),
            "lines": [{"sku": line.sku, "quantity_received": line.quantity}
                      for line in receipt.lines]}


def _prior_invoices(ctx: ToolContext, args: PriorInvoicesInput) -> dict:
    prior = [d for d in ctx.decisions
             if d.vendor_id == args.vendor_id
             and d.submission_id != args.exclude_submission_id]
    return {"count": len(prior),
            "invoices": [{"invoice_number": d.invoice_number, "total": d.total,
                          "currency": d.currency, "signal": d.signal.value}
                         for d in prior[:10]]}


def _payment_history(ctx: ToolContext, args: PaymentHistoryInput) -> dict:
    postings = ctx.payment_history_fn(args.vendor_id) if ctx.payment_history_fn else []
    return {"count": len(postings),
            "payments": [{"posting_id": p.posting_id, "invoice_number": p.invoice_number,
                          "amount": p.amount, "currency": p.currency,
                          "basis": p.basis} for p in postings[:10]]}


def _draft_vendor_email(ctx: ToolContext, args: DraftEmailInput) -> dict:
    # Draft only. Sending is a human action outside the agent's tools.
    return {"draft": (
        f"Subject: Invoice {args.invoice_number} — clarification needed\n\n"
        f"Hello {args.vendor_name} team,\n\n"
        f"We are reviewing invoice {args.invoice_number} and found: "
        f"{args.issue_summary}\n"
        "Could you please confirm or issue a corrected invoice/credit note? "
        "Payment is on hold until this is resolved.\n\n"
        "Regards,\nAccounts Payable (draft prepared by VouchGate, "
        "sent only after human approval)")}


_TOOLS: dict[str, tuple[type[BaseModel], Callable, str]] = {
    "lookup_vendor": (LookupVendorInput, _lookup_vendor,
                      "Look up a vendor in the master (bank account masked)."),
    "lookup_purchase_order": (LookupPoInput, _lookup_po,
                              "Look up a purchase order and its lines."),
    "lookup_goods_receipt": (LookupReceiptInput, _lookup_receipt,
                             "Look up the goods receipt for a purchase order."),
    "prior_invoices": (PriorInvoicesInput, _prior_invoices,
                       "List prior invoices from the same vendor in this batch."),
    "payment_history": (PaymentHistoryInput, _payment_history,
                        "List ERP postings already made to this vendor."),
    "draft_vendor_email": (DraftEmailInput, _draft_vendor_email,
                           "Draft (never send) a clarification email to the vendor."),
}

ALLOWLIST = frozenset(_TOOLS)


def list_tools() -> list[dict]:
    """MCP-style tool descriptors for discovery by an MCP host."""
    return [{"name": name, "description": description,
             "inputSchema": model.model_json_schema()}
            for name, (model, _fn, description) in sorted(_TOOLS.items())]


def call_tool(ctx: ToolContext, name: str, arguments: dict,
              submission_id: str | None = None) -> dict:
    if name not in _TOOLS:
        raise ToolNotAllowed(
            f"Tool '{name}' is not in the allowlist {sorted(ALLOWLIST)}. "
            "The agent has no payment, posting, approval, or bank-change tool.")
    model, fn, _description = _TOOLS[name]
    result = fn(ctx, model.model_validate(arguments))
    if ctx.audit_fn is not None:
        ctx.audit_fn("tool_call", submission_id,
                     {"tool": name, "arguments": arguments,
                      "found": result.get("found", True)})
    return result
