"""FastAPI approval-queue service.

Thin HTTP layer over ``VouchGateService`` — all guardrails live in the
service, so the API cannot bypass them. Callers identify themselves with
``X-User`` / ``X-Role`` headers (a real deployment would put SSO/OIDC in
front; role semantics are identical).
"""

from __future__ import annotations

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from app.config import load_config
from app.contracts import HumanAction, Role, Signal, User
from app.erp import UnsafePosting
from app.generator import generate_dataset
from app.rbac import PermissionDenied
from app.service import VouchGateService


class DecisionRequest(BaseModel):
    action: HumanAction
    reason: str = ""


class BankChangeRequestBody(BaseModel):
    vendor_id: str
    new_bank_account: str


def create_app(service: VouchGateService | None = None) -> FastAPI:
    if service is None:
        service = VouchGateService(generate_dataset(seed=42, n_invoices=300),
                                     load_config())
    app = FastAPI(title="VouchGate approval queue", version="1.0.0")
    app.state.service = service

    def current_user(x_user: str = Header(default="viewer-demo"),
                     x_role: str = Header(default="viewer")) -> User:
        try:
            return User(name=x_user, role=Role(x_role))
        except ValueError:
            raise HTTPException(400, f"Unknown role '{x_role}'. "
                                     "Use viewer, approver, or admin.") from None

    def guard(fn):
        try:
            return fn()
        except PermissionDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except UnsafePosting as exc:
            raise HTTPException(409, str(exc)) from None
        except KeyError:
            raise HTTPException(404, "Invoice not found.") from None

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "vouchgate", "version": "1.0.0"}

    @app.get("/queue/{signal}")
    def queue(signal: Signal, user: User = Depends(current_user)) -> list[dict]:
        return guard(lambda: service.queue(user, signal))

    @app.get("/invoices/{submission_id}/evidence")
    def evidence(submission_id: str, user: User = Depends(current_user)) -> dict:
        return guard(lambda: service.evidence_pack(user, submission_id))

    @app.post("/invoices/{submission_id}/investigate")
    def investigate(submission_id: str, user: User = Depends(current_user)) -> dict:
        return guard(lambda: service.investigate(user, submission_id)
                     .model_dump(mode="json"))

    @app.post("/invoices/{submission_id}/decide")
    def decide(submission_id: str, body: DecisionRequest,
               user: User = Depends(current_user)) -> dict:
        return guard(lambda: service.decide(user, submission_id,
                                            body.action, body.reason))

    @app.post("/invoices/{submission_id}/post-touchless")
    def post_touchless(submission_id: str,
                       user: User = Depends(current_user)) -> dict:
        return guard(lambda: service.post_touchless(submission_id)
                     .model_dump(mode="json"))

    @app.get("/invoices/{submission_id}/audit")
    def audit_trail(submission_id: str, user: User = Depends(current_user)) -> dict:
        def _trail():
            from app.rbac import require
            require(user, "read_audit")
            return {"submission_id": submission_id,
                    "chain_valid": service.audit.verify(),
                    "events": [e.model_dump(mode="json") for e in
                               service.audit.for_invoice(submission_id)]}
        return guard(_trail)

    @app.get("/metrics")
    def metrics(user: User = Depends(current_user)) -> dict:
        return guard(lambda: service.metrics(user))

    @app.post("/bank-changes")
    def request_bank_change(body: BankChangeRequestBody,
                            user: User = Depends(current_user)) -> dict:
        return guard(lambda: service.request_bank_change(
            user, body.vendor_id, body.new_bank_account))

    @app.post("/bank-changes/{request_id}/approve")
    def approve_bank_change(request_id: str,
                            user: User = Depends(current_user)) -> dict:
        return guard(lambda: service.approve_bank_change(user, request_id))

    return app


app = create_app()
