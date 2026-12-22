import pytest

from app.contracts import HumanAction, Role, Signal, User
from app.erp import ErpMock, UnsafePosting
from app.rbac import PermissionDenied

APPROVER = User(name="priya.ap", role=Role.APPROVER)
APPROVER2 = User(name="arjun.ap", role=Role.APPROVER)
ADMIN = User(name="admin.asha", role=Role.ADMIN)


def first(service, signal):
    return next(d for d in service.decisions_list if d.signal is signal)


def test_green_posts_touchlessly_and_idempotently(service):
    green = first(service, Signal.GREEN)
    posting = service.post_touchless(green.submission_id)
    retry = service.retry_posting(APPROVER, green.submission_id)
    assert retry.posting_id == posting.posting_id
    assert retry.duplicate_blocked is True
    assert len(service.erp.postings) == 1
    assert service.erp.duplicate_attempts_blocked == 1


def test_amber_without_human_approval_cannot_post(service):
    amber = first(service, Signal.AMBER)
    with pytest.raises(UnsafePosting, match="human approval"):
        service.erp.post(amber)
    with pytest.raises(UnsafePosting):
        service.post_touchless(amber.submission_id)


def test_red_cannot_post_for_any_role(service):
    red = first(service, Signal.RED)
    with pytest.raises(UnsafePosting, match="hard stop"):
        service.erp.post(red, approved_by="admin.asha")
    with pytest.raises(UnsafePosting, match="hard stop"):
        service.decide(ADMIN, red.submission_id, HumanAction.APPROVE)
    assert service.erp.get(red.submission_id) is None


def test_erp_mock_direct_idempotency(service):
    green = first(service, Signal.GREEN)
    erp = ErpMock()
    first_posting = erp.post(green)
    second = erp.post(green)
    assert second.posting_id == first_posting.posting_id
    assert erp.duplicate_attempts_blocked == 1


def test_dual_approval_above_limit_needs_second_person(service):
    amber = first(service, Signal.AMBER)
    # Lower the dual limit in config so this amber invoice exceeds it.
    service.config.dual_approval_thresholds[amber.currency] = 1.0
    result = service.decide(APPROVER, amber.submission_id, HumanAction.APPROVE)
    assert result["status"] == "awaiting_second_approval"
    assert service.erp.get(amber.submission_id) is None
    with pytest.raises(PermissionDenied, match="different person"):
        service.decide(APPROVER, amber.submission_id, HumanAction.APPROVE)
    result = service.decide(APPROVER2, amber.submission_id, HumanAction.APPROVE)
    assert result["status"] == "posted"
