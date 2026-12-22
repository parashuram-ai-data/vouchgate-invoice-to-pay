import pytest
from fastapi.testclient import TestClient

from app.api import create_app

APPROVER_HEADERS = {"X-User": "priya.ap", "X-Role": "approver"}
VIEWER_HEADERS = {"X-User": "viewer.vik", "X-Role": "viewer"}
ADMIN_HEADERS = {"X-User": "admin.asha", "X-Role": "admin"}


@pytest.fixture()
def client(service):
    return TestClient(create_app(service))


def test_health_and_queues(client):
    assert client.get("/health").json()["status"] == "ok"
    amber = client.get("/queue/amber", headers=VIEWER_HEADERS).json()
    assert len(amber) == 51
    assert all(row["signal"] == "amber" for row in amber)


def test_evidence_investigate_decide_flow(client):
    amber = client.get("/queue/amber", headers=APPROVER_HEADERS).json()[0]
    sid = amber["submission_id"]
    recommendation = client.post(f"/invoices/{sid}/investigate",
                                 headers=APPROVER_HEADERS).json()
    assert recommendation["action"] == "pay_undisputed_portion"
    pack = client.get(f"/invoices/{sid}/evidence",
                      headers=APPROVER_HEADERS).json()
    assert pack["purchase_order"] is not None
    assert pack["goods_receipt"] is not None
    assert pack["recommendation"]["confidence"] >= 0.9
    result = client.post(f"/invoices/{sid}/decide", headers=APPROVER_HEADERS,
                         json={"action": "approve", "reason": "checked"}).json()
    assert result["status"] == "posted"
    assert result["posting"]["posting_id"].startswith("ERP-")
    trail = client.get(f"/invoices/{sid}/audit", headers=VIEWER_HEADERS).json()
    assert trail["chain_valid"] is True
    assert any(e["event_type"] == "posting" for e in trail["events"])


def test_viewer_decide_is_403(client):
    amber = client.get("/queue/amber", headers=VIEWER_HEADERS).json()[0]
    response = client.post(f"/invoices/{amber['submission_id']}/decide",
                           headers=VIEWER_HEADERS, json={"action": "approve"})
    assert response.status_code == 403


def test_admin_approve_red_is_409(client):
    red = client.get("/queue/red", headers=ADMIN_HEADERS).json()[0]
    response = client.post(f"/invoices/{red['submission_id']}/decide",
                           headers=ADMIN_HEADERS, json={"action": "approve"})
    assert response.status_code == 409
    assert "hard stop" in response.json()["detail"]


def test_metrics_and_bank_change_maker_checker(client):
    metrics = client.get("/metrics", headers=VIEWER_HEADERS).json()
    assert metrics["signals"] == {"green": 216, "amber": 51, "red": 33}
    created = client.post("/bank-changes", headers=APPROVER_HEADERS,
                          json={"vendor_id": "V-00001",
                                "new_bank_account": "123456789012"}).json()
    denied = client.post(f"/bank-changes/{created['request_id']}/approve",
                         headers=APPROVER_HEADERS)
    assert denied.status_code == 403
    approved = client.post(f"/bank-changes/{created['request_id']}/approve",
                           headers=ADMIN_HEADERS)
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
