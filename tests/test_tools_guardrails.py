import pytest

from app.tools import ALLOWLIST, ToolNotAllowed, call_tool, list_tools


def test_allowlist_has_no_payment_or_bank_tool():
    # Read-only history lookup is fine; money-moving verbs are not.
    forbidden = {"pay_invoice", "post_payment", "approve_invoice",
                 "change_bank_details", "release_payment", "send_email"}
    assert not (ALLOWLIST & forbidden)
    for name in ALLOWLIST:
        assert not name.startswith(("pay_", "post_", "approve_", "change_",
                                    "release_", "send_")), name


@pytest.mark.parametrize("tool", ["pay_invoice", "post_payment", "approve_invoice",
                                  "change_bank_details", "release_payment",
                                  "send_email", "delete_audit"])
def test_forbidden_tools_raise(service, tool):
    with pytest.raises(ToolNotAllowed):
        call_tool(service.ctx, tool, {})


def test_tool_descriptors_are_mcp_style():
    tools = list_tools()
    assert {t["name"] for t in tools} == set(ALLOWLIST)
    for tool in tools:
        assert tool["description"]
        assert tool["inputSchema"]["type"] == "object"


def test_lookup_tools_return_cited_masked_evidence(service):
    amber = next(d for d in service.decisions_list if d.signal.value == "amber")
    vendor = call_tool(service.ctx, "lookup_vendor",
                       {"vendor_id": amber.vendor_id}, amber.submission_id)
    assert vendor["found"] is True
    assert vendor["bank_account_masked"].startswith("****")
    assert len(vendor["bank_account_masked"]) == 8
    missing = call_tool(service.ctx, "lookup_purchase_order",
                        {"po_number": "PO-DOES-NOT-EXIST"})
    assert missing["found"] is False


def test_draft_email_never_sends(service):
    result = call_tool(service.ctx, "draft_vendor_email",
                       {"vendor_name": "Acme", "invoice_number": "INV-1",
                        "issue_summary": "price differs from PO"})
    assert "draft" in result and "sent only after human approval" in result["draft"]


def test_tool_calls_are_audit_logged(service):
    before = len(service.audit)
    call_tool(service.ctx, "lookup_vendor", {"vendor_id": "V-00001"}, "SUB-X")
    events = service.audit.for_invoice("SUB-X")
    assert len(service.audit) == before + 1
    assert events[-1].event_type == "tool_call"
