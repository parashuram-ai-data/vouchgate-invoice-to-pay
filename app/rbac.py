"""Role-based access control + maker-checker bank-change workflow.

Segregation of duties is the control that stops one compromised or
careless person from moving money alone:

- viewer: read queues, metrics, audit. Cannot decide anything.
- approver: decide amber exceptions, release holds, request bank changes.
- admin: approve bank changes (never their own request), review red,
  manage config.

Every denial raises ``PermissionDenied`` with a plain-language reason and
is written to the audit log by the service layer — attempted misuse is
evidence, not a silent failure.
"""

from __future__ import annotations

import itertools
from datetime import date, timedelta

from app.contracts import BankChangeRequest, Role, User, mask_account


class PermissionDenied(Exception):
    """Raised when a role attempts an action it does not hold."""


PERMISSIONS: dict[Role, set[str]] = {
    Role.VIEWER: {"read_queue", "read_metrics", "read_audit"},
    Role.APPROVER: {"read_queue", "read_metrics", "read_audit", "decide_amber",
                    "release_hold", "request_bank_change"},
    Role.ADMIN: {"read_queue", "read_metrics", "read_audit", "decide_amber",
                 "release_hold", "request_bank_change", "approve_bank_change",
                 "review_red", "manage_config"},
}


def has_permission(user: User, permission: str) -> bool:
    return permission in PERMISSIONS[user.role]


def require(user: User, permission: str) -> None:
    if not has_permission(user, permission):
        raise PermissionDenied(
            f"{user.name} ({user.role.value}) may not '{permission}'. "
            f"Role '{user.role.value}' holds: {sorted(PERMISSIONS[user.role])}.")


class BankChangeWorkflow:
    """Maker-checker vendor bank-detail changes with a cooling-off period.

    The requester can never approve their own change. Even after admin
    approval, payments to the new account wait out the cooling-off days —
    the window in which out-of-band verification (calling the vendor on
    the number already in the master) catches diversion fraud.
    """

    def __init__(self, cooling_off_days: int = 3) -> None:
        self.cooling_off_days = cooling_off_days
        self._requests: dict[str, BankChangeRequest] = {}
        self._counter = itertools.count(1)

    def request(self, user: User, vendor_id: str, new_bank_account: str) -> BankChangeRequest:
        require(user, "request_bank_change")
        request = BankChangeRequest(
            request_id=f"BCR-{next(self._counter):04d}", vendor_id=vendor_id,
            new_bank_account_masked=mask_account(new_bank_account),
            requested_by=user.name)
        self._requests[request.request_id] = request
        return request

    def approve(self, user: User, request_id: str,
                today: date | None = None) -> BankChangeRequest:
        require(user, "approve_bank_change")
        request = self._requests[request_id]
        if request.status != "pending":
            raise PermissionDenied(f"Bank change {request_id} is already {request.status}.")
        if request.requested_by == user.name:
            raise PermissionDenied(
                "Maker-checker: the person who requested a bank change cannot "
                "approve it. A different admin must verify out of band first.")
        request.status = "approved"
        request.approved_by = user.name
        request.effective_date = (today or date.today()) + timedelta(
            days=self.cooling_off_days)
        return request

    def reject(self, user: User, request_id: str) -> BankChangeRequest:
        require(user, "approve_bank_change")
        request = self._requests[request_id]
        request.status = "rejected"
        request.approved_by = user.name
        return request

    def get(self, request_id: str) -> BankChangeRequest:
        return self._requests[request_id]
