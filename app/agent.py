"""LangGraph exception agent with a real human-approval interrupt.

Flow: triage → investigator → analyst → drafter → recommender →
human gate (interrupt) → apply decision.

The graph physically pauses at the human gate: ``invoke`` returns an
interrupt payload and no posting node has run. Only resuming the same
thread with a recorded human decision can reach the apply node, and
posting itself is performed by the service layer through the ERP
connector — the agent has no payment tool (see app/tools.py). Agent
recommends, human decides: that sentence is enforced by graph topology,
not by a prompt.
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.config import CustomerConfig
from app.contracts import (
    AgentRecommendation,
    Decision,
    EvidenceItem,
    ExtractedInvoice,
    ReasonCode,
    RecommendationAction,
)
from app.providers import Provider, get_provider, redact
from app.tools import ToolContext, call_tool

# Policy mapping from discrepancy type to the action a good AP approver
# would take. The recommender applies this policy to the evidence; the
# eval harness scores it against the same policy derived from ground
# truth labels (policy-conformance accuracy, labelled as such).
REASON_POLICY: dict[ReasonCode, RecommendationAction] = {
    ReasonCode.PRICE_MISMATCH: RecommendationAction.PAY_UNDISPUTED,
    ReasonCode.QUANTITY_MISMATCH: RecommendationAction.PAY_UNDISPUTED,
    ReasonCode.PARTIAL_DELIVERY: RecommendationAction.PAY_UNDISPUTED,
    ReasonCode.TAX_MISMATCH: RecommendationAction.DISPUTE,
    ReasonCode.ARITHMETIC_MISMATCH: RecommendationAction.DISPUTE,
    ReasonCode.MISSING_PO: RecommendationAction.DISPUTE,
    ReasonCode.PO_NOT_FOUND: RecommendationAction.DISPUTE,
    ReasonCode.ABOVE_THRESHOLD: RecommendationAction.ACCEPT,
    ReasonCode.LOW_EXTRACTION_CONFIDENCE: RecommendationAction.ESCALATE,
}
# When several findings coexist, the most protective action wins.
_ACTION_PRIORITY = [RecommendationAction.ESCALATE, RecommendationAction.REJECT,
                    RecommendationAction.DISPUTE, RecommendationAction.PAY_UNDISPUTED,
                    RecommendationAction.ACCEPT]


class AgentState(TypedDict, total=False):
    submission_id: str
    decision: dict
    extracted: dict
    evidence: list[dict]
    explanation: str
    draft_vendor_message: str
    recommendation: dict
    human_decision: dict
    outcome: str


def recommend(decision: Decision, extracted: ExtractedInvoice,
              evidence: list[EvidenceItem], config: CustomerConfig,
              explanation: str = "", draft: str = "") -> AgentRecommendation:
    actions = [REASON_POLICY[f.reason] for f in decision.findings
               if f.reason in REASON_POLICY]
    if decision.signal.value == "red":
        action = RecommendationAction.REJECT
    elif actions:
        action = min(actions, key=_ACTION_PRIORITY.index)
    else:
        action = RecommendationAction.ACCEPT

    confidence = 0.95
    reasons = {f.reason for f in decision.findings}
    if ReasonCode.MISSING_PO in reasons or ReasonCode.PO_NOT_FOUND in reasons:
        confidence = 0.55  # cannot verify against an order: human must dig
    if ReasonCode.LOW_EXTRACTION_CONFIDENCE in reasons:
        confidence = min(confidence, 0.5)
    if len(decision.findings) > 2:
        confidence -= 0.05 * (len(decision.findings) - 2)
    if not evidence:
        confidence = min(confidence, 0.4)
    confidence = round(max(0.05, min(0.99, confidence)), 2)
    escalated = confidence < config.agent_low_confidence_threshold
    if escalated and action is RecommendationAction.ACCEPT:
        action = RecommendationAction.ESCALATE
    return AgentRecommendation(
        submission_id=decision.submission_id, action=action, confidence=confidence,
        explanation=explanation, evidence=evidence,
        draft_vendor_message=draft, escalated=escalated)


def undisputed_amount(decision: Decision, extracted: ExtractedInvoice,
                      ctx: ToolContext) -> float:
    """Value that is safe to pay now: received qty at PO price, plus tax."""
    po_number = extracted.po_number.value
    po = ctx.pos_by_number.get(str(po_number)) if po_number else None
    if po is None:
        return 0.0
    po_lines = {line.sku: line for line in po.lines}
    receipt = ctx.receipts_by_po.get(po.po_number)
    received = {line.sku: line.quantity for line in receipt.lines} if receipt else {}
    subtotal = 0.0
    for line in extracted.lines:
        po_line = po_lines.get(line.sku)
        if po_line is None:
            continue
        qty = min(line.quantity, po_line.quantity,
                  received.get(line.sku, po_line.quantity))
        subtotal += qty * min(line.unit_price, po_line.unit_price)
    tax_rate = extracted.tax_rate.value
    rate = float(tax_rate) if isinstance(tax_rate, (int, float)) else 0.0
    return round(subtotal * (1 + rate), 2)


class ExceptionAgent:
    """One compiled graph; one thread per invoice submission."""

    def __init__(self, ctx: ToolContext, config: CustomerConfig,
                 provider: Provider | None = None) -> None:
        self.ctx = ctx
        self.config = config
        self.provider = provider or get_provider()
        self.graph = self._build()

    def _build(self):
        graph = StateGraph(AgentState)
        graph.add_node("triage", self._triage)
        graph.add_node("investigator", self._investigator)
        graph.add_node("analyst", self._analyst)
        graph.add_node("drafter", self._drafter)
        graph.add_node("recommender", self._recommender)
        graph.add_node("human_gate", self._human_gate)
        graph.add_node("apply_decision", self._apply_decision)
        graph.add_edge(START, "triage")
        graph.add_edge("triage", "investigator")
        graph.add_edge("investigator", "analyst")
        graph.add_edge("analyst", "drafter")
        graph.add_edge("drafter", "recommender")
        graph.add_edge("recommender", "human_gate")
        graph.add_edge("human_gate", "apply_decision")
        graph.add_edge("apply_decision", END)
        return graph.compile(checkpointer=MemorySaver())

    # -- nodes -------------------------------------------------------------
    def _triage(self, state: AgentState) -> dict:
        decision = Decision.model_validate(state["decision"])
        if self.ctx.audit_fn:
            self.ctx.audit_fn("agent_triage", decision.submission_id,
                              {"signal": decision.signal.value,
                               "reasons": decision.reason_codes})
        return {}

    def _investigator(self, state: AgentState) -> dict:
        decision = Decision.model_validate(state["decision"])
        extracted = ExtractedInvoice.model_validate(state["extracted"])
        sid = decision.submission_id
        evidence: list[EvidenceItem] = []
        for finding in decision.findings:
            evidence.append(EvidenceItem(
                source="finding", citation=finding.reason.value,
                detail=f"{finding.plain_language} {finding.evidence}"))
        vendor = call_tool(self.ctx, "lookup_vendor",
                           {"vendor_id": decision.vendor_id,
                            "tax_id": extracted.vendor_tax_id.value}, sid)
        evidence.append(EvidenceItem(
            source="vendor_master",
            citation=vendor.get("vendor_id") or "not in master",
            detail=(f"{vendor['name']}, {vendor['country']}, bank "
                    f"{vendor['bank_account_masked']}, terms "
                    f"{vendor['payment_terms_days']} days."
                    if vendor["found"] else vendor["detail"])))
        po_number = extracted.po_number.value
        if po_number:
            po = call_tool(self.ctx, "lookup_purchase_order",
                           {"po_number": str(po_number)}, sid)
            evidence.append(EvidenceItem(
                source="purchase_order", citation=str(po_number),
                detail=(f"PO total {po['total']:,.2f} {po['currency']} across "
                        f"{len(po['lines'])} lines." if po["found"] else po["detail"])))
            receipt = call_tool(self.ctx, "lookup_goods_receipt",
                                {"po_number": str(po_number)}, sid)
            evidence.append(EvidenceItem(
                source="goods_receipt",
                citation=receipt.get("receipt_id") or "none recorded",
                detail=(f"Received {receipt['received_date']}: "
                        + ", ".join(f"{line['sku']} x{line['quantity_received']:g}"
                                    for line in receipt["lines"])
                        if receipt["found"] else receipt["detail"])))
        else:
            evidence.append(EvidenceItem(
                source="purchase_order", citation="none on invoice",
                detail="Invoice carries no PO number; 3-way match impossible "
                       "until the vendor supplies it."))
            evidence.append(EvidenceItem(
                source="goods_receipt", citation="none recorded",
                detail="No PO to check a goods receipt against."))
        if decision.vendor_id:
            prior = call_tool(self.ctx, "prior_invoices",
                              {"vendor_id": decision.vendor_id,
                               "exclude_submission_id": sid}, sid)
            history = call_tool(self.ctx, "payment_history",
                                {"vendor_id": decision.vendor_id}, sid)
            evidence.append(EvidenceItem(
                source="history", citation=decision.vendor_id,
                detail=f"{prior['count']} prior invoice(s) in batch; "
                       f"{history['count']} ERP payment(s) already posted."))
        return {"evidence": [e.model_dump(mode="json") for e in evidence]}

    def _analyst(self, state: AgentState) -> dict:
        decision = Decision.model_validate(state["decision"])
        findings_text = "; ".join(
            f"{f.reason.value}: {f.evidence}" for f in decision.findings)
        prompt = redact(
            f"Invoice {decision.invoice_number} from {decision.vendor_name} "
            f"for {decision.total:,.2f} {decision.currency} is "
            f"{decision.signal.value.upper()}. Findings: {findings_text}")
        explanation = self.provider.explain(prompt)
        if self.ctx.audit_fn:
            self.ctx.audit_fn("agent_analysis", decision.submission_id,
                              {"provider": self.provider.name})
        return {"explanation": explanation}

    def _drafter(self, state: AgentState) -> dict:
        decision = Decision.model_validate(state["decision"])
        issue = "; ".join(f.evidence for f in decision.findings
                          if f.reason.value != "CLEAN_MATCH")
        result = call_tool(self.ctx, "draft_vendor_email",
                           {"vendor_name": decision.vendor_name or "vendor",
                            "invoice_number": decision.invoice_number or "?",
                            "issue_summary": issue or "routine review"},
                           decision.submission_id)
        return {"draft_vendor_message": result["draft"]}

    def _recommender(self, state: AgentState) -> dict:
        decision = Decision.model_validate(state["decision"])
        extracted = ExtractedInvoice.model_validate(state["extracted"])
        evidence = [EvidenceItem.model_validate(e) for e in state["evidence"]]
        recommendation = recommend(decision, extracted, evidence, self.config,
                                   explanation=state.get("explanation", ""),
                                   draft=state.get("draft_vendor_message", ""))
        if self.ctx.audit_fn:
            self.ctx.audit_fn("agent_recommendation", decision.submission_id,
                              {"action": recommendation.action.value,
                               "confidence": recommendation.confidence,
                               "escalated": recommendation.escalated})
        return {"recommendation": recommendation.model_dump(mode="json")}

    def _human_gate(self, state: AgentState) -> dict:
        # The graph pauses here. Nothing downstream — least of all any
        # posting — can run until a human decision resumes this thread.
        decision = interrupt({
            "type": "human_approval_required",
            "submission_id": state["submission_id"],
            "recommendation": state["recommendation"],
        })
        return {"human_decision": decision}

    def _apply_decision(self, state: AgentState) -> dict:
        action = state["human_decision"].get("action", "hold")
        return {"outcome": {"approve": "approved_by_human",
                            "reject": "rejected_by_human"}.get(action, "held_by_human")}

    # -- public API ----------------------------------------------------------
    def investigate(self, decision: Decision,
                    extracted: ExtractedInvoice) -> AgentRecommendation:
        """Run to the human gate; returns the recommendation, graph paused."""
        config = {"configurable": {"thread_id": decision.submission_id}}
        result = self.graph.invoke(
            {"submission_id": decision.submission_id,
             "decision": decision.model_dump(mode="json"),
             "extracted": extracted.model_dump(mode="json")}, config)
        if "__interrupt__" not in result:  # pragma: no cover - defensive
            raise RuntimeError("Agent graph did not pause at the human gate.")
        return AgentRecommendation.model_validate(result["recommendation"])

    def resume(self, submission_id: str, human_decision: dict) -> str:
        """Resume a paused thread with the human decision; returns outcome."""
        config = {"configurable": {"thread_id": submission_id}}
        result = self.graph.invoke(Command(resume=human_decision), config)
        return result.get("outcome", "held_by_human")
