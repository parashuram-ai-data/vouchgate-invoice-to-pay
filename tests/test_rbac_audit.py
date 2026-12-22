import pytest

from app.audit import AuditLog
from app.contracts import HumanAction, Role, Signal, User
from app.rbac import PermissionDenied

VIEWER = User(name="viewer.vik", role=Role.VIEWER)
APPROVER = User(name="priya.ap", role=Role.APPROVER)
ADMIN = User(name="admin.asha", role=Role.ADMIN)
ADMIN2 = User(name="admin.ravi", role=Role.ADMIN)


def first(service, signal):
    return next(d for d in service.decisions_list if d.signal is signal)


def test_viewer_cannot_decide_and_denial_is_logged(service):
    amber = first(service, Signal.AMBER)
    with pytest.raises(PermissionDenied):
        service.decide(VIEWER, amber.submission_id, HumanAction.APPROVE)
    denials = [e for e in service.audit.for_invoice(amber.submission_id)
               if e.event_type == "role_denial"]
    assert denials and denials[-1].actor == "viewer.vik"


def test_viewer_can_read_queue_and_metrics(service):
    assert service.queue(VIEWER, Signal.AMBER)
    assert service.metrics(VIEWER)["audit_chain_valid"] is True


def test_maker_checker_bank_change(service):
    request = service.request_bank_change(APPROVER, "V-00001", "123456789012")
    assert request["new_bank_account_masked"] == "****9012"
    with pytest.raises(PermissionDenied):
        service.approve_bank_change(APPROVER, request["request_id"])
    approved = service.approve_bank_change(ADMIN, request["request_id"])
    assert approved["status"] == "approved"
    assert approved["effective_date"] is not None  # after cooling-off


def test_requester_cannot_approve_own_bank_change(service):
    request = service.request_bank_change(ADMIN, "V-00002", "987654321098")
    with pytest.raises(PermissionDenied, match="Maker-checker"):
        service.approve_bank_change(ADMIN, request["request_id"])
    assert service.approve_bank_change(ADMIN2, request["request_id"])["status"] \
        == "approved"


def test_audit_hash_chain_detects_tampering():
    log = AuditLog()
    log.append("human_decision", "priya.ap", "SUB-1", {"action": "approve"})
    log.append("posting", "priya.ap", "SUB-1", {"posting_id": "ERP-000001"})
    assert log.verify() is True
    log._events[0].details["action"] = "reject"  # tamper with history
    assert log.verify() is False


def test_audit_drill_down_per_invoice(service):
    amber = first(service, Signal.AMBER)
    service.decide(APPROVER, amber.submission_id, HumanAction.APPROVE)
    events = service.audit.for_invoice(amber.submission_id)
    types = [e.event_type for e in events]
    assert "agent_recommendation" in types
    assert "human_decision" in types
    assert "posting" in types
    assert service.audit.verify() is True
    assert service.audit_coverage() == 1.0
