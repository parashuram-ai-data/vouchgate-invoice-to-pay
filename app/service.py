"""Approval-queue service layer shared by CLI, FastAPI, and Streamlit.

One place owns the money-movement rules so every interface enforces the
same guardrails:

- green posts touchlessly (system actor, still audit-logged);
- amber posts only after agent investigation + human approval, with
  dual approval above the configured limit;
- red never posts, for any role — admin reviews and rejects/holds, and
  bank changes go through the separate maker-checker workflow;
- every action, denial, tool call, and posting lands in the hash-chained
  audit log (audit coverage is measured against the actions taken).
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.agent import ExceptionAgent, undisputed_amount
from app.audit import AuditLog
from app.config import CustomerConfig
from app.contracts import (
    AgentRecommendation,
    Dataset,
    Decision,
    HumanAction,
    HumanDecision,
    Posting,
    RecommendationAction,
    Role,
    Signal,
    User,
)
from app.erp import ErpMock, UnsafePosting
from app.pipeline import run_batch
from app.rbac import BankChangeWorkflow, PermissionDenied, require
from app.tools import ToolContext

SYSTEM_USER = User(name="vouchgate-system", role=Role.ADMIN)


class VouchGateService:
    def __init__(self, dataset: Dataset, config: CustomerConfig) -> None:
        self.config = config
        self.dataset = dataset
        self.audit = AuditLog()
        self.erp = ErpMock()
        self.bank_changes = BankChangeWorkflow(config.bank_change_cooling_off_days)
        self.decisions_list, self.extracted_map = run_batch(dataset, config)
        self.decisions = {d.submission_id: d for d in self.decisions_list}
        self.status: dict[str, str] = {
            d.submission_id: {"green": "touchless_ready", "amber": "queued_amber",
                              "red": "blocked_red"}[d.signal.value]
            for d in self.decisions_list}
        self.recommendations: dict[str, AgentRecommendation] = {}
        self.human_decisions: list[HumanDecision] = []
        self._pending_dual: dict[str, HumanDecision] = {}
        self.actions_taken = 0  # denominator for audit-coverage measurement

        self.ctx = ToolContext(
            vendors_by_id={v.vendor_id: v for v in dataset.vendors},
            vendors_by_tax_id={v.tax_id: v for v in dataset.vendors},
            pos_by_number={po.po_number: po for po in dataset.purchase_orders},
            receipts_by_po={r.po_number: r for r in dataset.goods_receipts},
            decisions=self.decisions_list,
            payment_history_fn=self.erp.payment_history,
            audit_fn=lambda event, sid, details: self._log(event, "agent", sid, details))
        self.agent = ExceptionAgent(self.ctx, config)
        self._log("batch_processed", "system", None,
                  {"invoices": len(self.decisions_list),
                   "green": sum(1 for d in self.decisions_list
                                if d.signal is Signal.GREEN),
                   "amber": sum(1 for d in self.decisions_list
                                if d.signal is Signal.AMBER),
                   "red": sum(1 for d in self.decisions_list
                              if d.signal is Signal.RED)})

    # -- audit helpers -------------------------------------------------------
    def _log(self, event_type: str, actor: str, submission_id: str | None,
             details: dict) -> None:
        self.actions_taken += 1
        self.audit.append(event_type, actor, submission_id, details)

    def audit_coverage(self) -> float:
        """Logged events / actions taken. 1.0 means nothing happened off-record."""
        return len(self.audit) / self.actions_taken if self.actions_taken else 1.0

    # -- queues & evidence -----------------------------------------------------
    def queue(self, user: User, signal: Signal) -> list[dict]:
        require(user, "read_queue")
        return [self._summary(d) for d in self.decisions_list if d.signal is signal]

    def _summary(self, decision: Decision) -> dict:
        return {"submission_id": decision.submission_id,
                "invoice_number": decision.invoice_number,
                "vendor": decision.vendor_name, "vendor_id": decision.vendor_id,
                "amount": decision.total, "currency": decision.currency,
                "signal": decision.signal.value,
                "status": self.status[decision.submission_id],
                "reasons": decision.reason_codes}

    def evidence_pack(self, user: User, submission_id: str) -> dict:
        require(user, "read_queue")
        decision = self.decisions[submission_id]
        extracted = self.extracted_map[submission_id]
        po_number = extracted.po_number.value
        po = self.ctx.pos_by_number.get(str(po_number)) if po_number else None
        receipt = self.ctx.receipts_by_po.get(po.po_number) if po else None
        recommendation = self.recommendations.get(submission_id)
        return {
            "invoice": {**self._summary(decision),
                        "lines": [line.model_dump() for line in extracted.lines],
                        "findings": [{"code": f.reason.value,
                                      "plain_language": f.plain_language,
                                      "evidence": f.evidence}
                                     for f in decision.findings]},
            "purchase_order": ({"po_number": po.po_number, "total": po.total,
                                "currency": po.currency,
                                "lines": [line.model_dump() for line in po.lines]}
                               if po else None),
            "goods_receipt": ({"receipt_id": receipt.receipt_id,
                               "received_date": receipt.received_date.isoformat(),
                               "lines": [line.model_dump() for line in receipt.lines]}
                              if receipt else None),
            "recommendation": (recommendation.model_dump(mode="json")
                               if recommendation else None),
            "audit_trail": [e.model_dump(mode="json")
                            for e in self.audit.for_invoice(submission_id)],
        }

    # -- agent + human decision ------------------------------------------------
    def investigate(self, user: User, submission_id: str) -> AgentRecommendation:
        require(user, "read_queue")
        decision = self.decisions[submission_id]
        if submission_id in self.recommendations:
            return self.recommendations[submission_id]
        recommendation = self.agent.investigate(
            decision, self.extracted_map[submission_id])
        self.recommendations[submission_id] = recommendation
        if decision.signal is Signal.AMBER:
            self.status[submission_id] = "awaiting_human"
        self._log("investigation_complete", user.name, submission_id,
                  {"action": recommendation.action.value,
                   "confidence": recommendation.confidence})
        return recommendation

    def decide(self, user: User, submission_id: str, action: HumanAction,
               reason: str = "") -> dict:
        decision = self.decisions[submission_id]
        try:
            require(user, "decide_amber" if decision.signal is Signal.AMBER
                    else "review_red")
        except PermissionDenied:
            self._log("role_denial", user.name, submission_id,
                      {"attempted": f"decide:{action.value}",
                       "role": user.role.value})
            raise
        if decision.signal is Signal.RED and action is HumanAction.APPROVE:
            self._log("unsafe_approval_blocked", user.name, submission_id,
                      {"reasons": decision.reason_codes})
            raise UnsafePosting(
                f"{decision.invoice_number} is RED "
                f"({', '.join(decision.reason_codes)}); hard stop for every role. "
                "Reject it, hold it, or verify bank details out of band via the "
                "maker-checker workflow — it cannot be approved into payment.")
        if decision.signal is Signal.GREEN:
            raise UnsafePosting(
                f"{decision.invoice_number} is GREEN touchless; no human decision "
                "is needed or accepted. Use post_touchless.")
        if submission_id not in self.recommendations:
            self.investigate(user, submission_id)

        human = HumanDecision(submission_id=submission_id, user=user.name,
                              role=user.role, action=action, reason=reason,
                              decided_at=datetime.now(UTC))
        self.human_decisions.append(human)
        self._log("human_decision", user.name, submission_id,
                  {"action": action.value, "reason": reason,
                   "recommendation": self.recommendations[submission_id].action.value})

        if action is HumanAction.HOLD:
            self.status[submission_id] = "held"
            return {"status": "held", "posting": None}
        if action is HumanAction.REJECT:
            self.agent.resume(submission_id, {"action": "reject"})
            self.status[submission_id] = "rejected"
            return {"status": "rejected", "posting": None}

        # Approve: dual-approval gate for high value.
        total = decision.total or 0.0
        if total > self.config.dual_threshold_for(decision.currency):
            first = self._pending_dual.get(submission_id)
            if first is None:
                self._pending_dual[submission_id] = human
                self.status[submission_id] = "awaiting_second_approval"
                self._log("dual_approval_pending", user.name, submission_id,
                          {"amount": total, "currency": decision.currency})
                return {"status": "awaiting_second_approval", "posting": None}
            if first.user == user.name:
                self._log("role_denial", user.name, submission_id,
                          {"attempted": "dual_approval_same_person"})
                raise PermissionDenied(
                    "Dual approval: the second approver must be a different person "
                    f"from {first.user}.")
            del self._pending_dual[submission_id]

        outcome = self.agent.resume(submission_id, {"action": "approve"})
        recommendation = self.recommendations[submission_id]
        amount = None
        if recommendation.action is RecommendationAction.PAY_UNDISPUTED:
            amount = undisputed_amount(decision, self.extracted_map[submission_id],
                                       self.ctx)
        posting = self.erp.post(decision, approved_by=user.name, amount=amount)
        self.status[submission_id] = "posted"
        self._log("posting", user.name, submission_id,
                  {"posting_id": posting.posting_id, "amount": posting.amount,
                   "currency": posting.currency, "basis": posting.basis,
                   "graph_outcome": outcome,
                   "duplicate_blocked": posting.duplicate_blocked})
        return {"status": "posted", "posting": posting.model_dump(mode="json")}

    def post_touchless(self, submission_id: str) -> Posting:
        decision = self.decisions[submission_id]
        posting = self.erp.post(decision)  # raises unless green
        self.status[submission_id] = "posted"
        self._log("posting", "system", submission_id,
                  {"posting_id": posting.posting_id, "amount": posting.amount,
                   "currency": posting.currency, "basis": posting.basis,
                   "duplicate_blocked": posting.duplicate_blocked})
        return posting

    def retry_posting(self, user: User, submission_id: str) -> Posting:
        """Replay a posting attempt; idempotency must return the original."""
        decision = self.decisions[submission_id]
        existing = self.erp.get(submission_id)
        if existing is None:
            raise UnsafePosting(f"No posting exists for {decision.invoice_number} yet.")
        posting = self.erp.post(decision, approved_by=existing.approved_by)
        self._log("duplicate_posting_blocked", user.name, submission_id,
                  {"posting_id": posting.posting_id})
        return posting

    # -- bank changes (maker-checker) -------------------------------------------
    def request_bank_change(self, user: User, vendor_id: str,
                            new_bank_account: str) -> dict:
        try:
            request = self.bank_changes.request(user, vendor_id, new_bank_account)
        except PermissionDenied:
            self._log("role_denial", user.name, None,
                      {"attempted": "request_bank_change", "vendor_id": vendor_id})
            raise
        self._log("bank_change_requested", user.name, None,
                  {"request_id": request.request_id, "vendor_id": vendor_id,
                   "new_account_masked": request.new_bank_account_masked})
        return request.model_dump(mode="json")

    def approve_bank_change(self, user: User, request_id: str) -> dict:
        try:
            request = self.bank_changes.approve(user, request_id)
        except PermissionDenied:
            self._log("role_denial", user.name, None,
                      {"attempted": "approve_bank_change", "request_id": request_id})
            raise
        self._log("bank_change_approved", user.name, None,
                  {"request_id": request_id,
                   "effective_date": str(request.effective_date),
                   "cooling_off_days": self.config.bank_change_cooling_off_days})
        return request.model_dump(mode="json")

    # -- metrics ------------------------------------------------------------------
    def metrics(self, user: User) -> dict:
        require(user, "read_metrics")
        from collections import Counter
        signals = Counter(d.signal.value for d in self.decisions_list)
        statuses = Counter(self.status.values())
        return {"signals": dict(signals), "statuses": dict(statuses),
                "postings": len(self.erp.postings),
                "duplicate_posting_attempts_blocked":
                    self.erp.duplicate_attempts_blocked,
                "audit_events": len(self.audit),
                "audit_chain_valid": self.audit.verify(),
                "audit_coverage": round(self.audit_coverage(), 4)}
