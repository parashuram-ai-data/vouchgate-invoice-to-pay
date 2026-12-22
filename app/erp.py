"""ERP mock connector with idempotent, approval-gated posting.

In a real deployment this is the MCP connector into the customer's ERP
(SAP/Oracle/NetSuite). The interface is the contract that matters:

- Posting is idempotent on the invoice submission: retries, double
  clicks, and replayed approvals return the original posting instead of
  paying twice. Blocked duplicates are counted, not hidden.
- Only two bases can post: green touchless, or amber with a recorded
  human approval. Red is rejected by construction — there is no code
  path from a red signal to a posting, for any role.
"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime

from app.contracts import Decision, Posting, Signal


class UnsafePosting(Exception):
    """Raised when a posting would violate a money-movement guardrail."""


class ErpMock:
    def __init__(self) -> None:
        self._postings: dict[str, Posting] = {}  # idempotency_key -> posting
        self._counter = itertools.count(1)
        self.duplicate_attempts_blocked = 0

    def post(self, decision: Decision, *, approved_by: str | None = None,
             amount: float | None = None) -> Posting:
        if decision.signal is Signal.RED:
            raise UnsafePosting(
                f"{decision.invoice_number} is RED ({', '.join(decision.reason_codes)}); "
                "hard stop — no role can post it. Verify out of band first.")
        if decision.signal is Signal.AMBER and not approved_by:
            raise UnsafePosting(
                f"{decision.invoice_number} is AMBER; posting requires a recorded "
                "human approval (agent recommends, human decides).")
        key = decision.submission_id
        existing = self._postings.get(key)
        if existing is not None:
            self.duplicate_attempts_blocked += 1
            return existing.model_copy(update={"duplicate_blocked": True})
        posting = Posting(
            posting_id=f"ERP-{next(self._counter):06d}",
            submission_id=decision.submission_id,
            invoice_number=decision.invoice_number,
            vendor_id=decision.vendor_id,
            amount=amount if amount is not None else (decision.total or 0.0),
            currency=decision.currency,
            basis="touchless_green" if decision.signal is Signal.GREEN
                  else "human_approved",
            approved_by=approved_by,
            idempotency_key=key,
            posted_at=datetime.now(UTC))
        self._postings[key] = posting
        return posting

    def payment_history(self, vendor_id: str) -> list[Posting]:
        return [p for p in self._postings.values() if p.vendor_id == vendor_id]

    @property
    def postings(self) -> list[Posting]:
        return list(self._postings.values())

    def get(self, submission_id: str) -> Posting | None:
        return self._postings.get(submission_id)
