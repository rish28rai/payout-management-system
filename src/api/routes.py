"""
REST API routes using FastAPI.
All endpoints documented with request/response schemas.
"""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from typing import List, Optional
from ..services import PayoutService
from ..database import init_db

app = FastAPI(
    title="User Payout Management System",
    description="Affiliate sales payout management — advance payouts, reconciliation, and recovery.",
    version="1.0.0"
)

service = PayoutService()


@app.on_event("startup")
def startup():
    init_db()


# ──────────────────────────────────────────────
# Request / Response schemas (Pydantic)
# ──────────────────────────────────────────────

class CreateUserRequest(BaseModel):
    user_id: str = Field(..., example="john_doe")
    name: str = Field(..., example="John Doe")
    email: str = Field(..., example="john@example.com")


class AddSaleRequest(BaseModel):
    user_id: str
    brand: str = Field(..., example="brand_1")
    earning: float = Field(..., gt=0, example=40.0)


class ReconcileItem(BaseModel):
    sale_id: str
    new_status: str = Field(..., pattern="^(approved|rejected)$")


class ReconcileRequest(BaseModel):
    items: List[ReconcileItem]


class ReportFailureRequest(BaseModel):
    transaction_id: str
    failure_type: str = Field(..., pattern="^(cancelled|rejected|failed)$")
    reason: Optional[str] = ""


class WithdrawRequest(BaseModel):
    user_id: str
    amount: float = Field(..., gt=0)


# ──────────────────────────────────────────────
# User endpoints
# ──────────────────────────────────────────────

@app.post("/users", tags=["Users"], summary="Create a new user")
def create_user(req: CreateUserRequest):
    result = service.create_user(req.user_id, req.name, req.email)
    if not result["success"]:
        raise HTTPException(400, result["error"])
    return result


@app.get("/users/{user_id}/summary", tags=["Users"], summary="Get user wallet + sales summary")
def user_summary(user_id: str):
    result = service.get_user_summary(user_id)
    if not result["success"]:
        raise HTTPException(404, result["error"])
    return result


# ──────────────────────────────────────────────
# Sale endpoints
# ──────────────────────────────────────────────

@app.post("/sales", tags=["Sales"], summary="Add a new pending sale")
def add_sale(req: AddSaleRequest):
    result = service.add_sale(req.user_id, req.brand, req.earning)
    if not result["success"]:
        raise HTTPException(400, result["error"])
    return result


@app.get("/sales", tags=["Sales"], summary="List all sales")
def list_sales():
    return service.get_all_sales()


# ──────────────────────────────────────────────
# Payout endpoints
# ──────────────────────────────────────────────

@app.post("/payouts/advance/{user_id}", tags=["Payouts"],
          summary="Process advance payout (10% of pending earnings)")
def advance_payout(user_id: str):
    """
    Idempotent: safe to call multiple times — sales that already received
    an advance will be skipped automatically.
    """
    result = service.process_advance_payout(user_id)
    if not result["success"] and "error" in result:
        raise HTTPException(400, result["error"])
    return result


@app.post("/payouts/reconcile", tags=["Payouts"], summary="Admin: reconcile sales")
def reconcile(req: ReconcileRequest):
    """
    Update sale statuses and auto-calculate final payouts.
    Approved → pays (earning - advance_paid)
    Rejected → claws back advance_paid from wallet
    """
    items = [{"sale_id": i.sale_id, "new_status": i.new_status} for i in req.items]
    return service.reconcile_sales(items)


@app.post("/payouts/report-failure", tags=["Payouts"],
          summary="Report a completed payout as failed/cancelled/rejected")
def report_failure(req: ReportFailureRequest):
    """
    Q2: Credits the failed payout amount back to the user's withdrawable balance.
    """
    result = service.report_payout_failure(
        req.transaction_id, req.failure_type, req.reason
    )
    if not result["success"]:
        raise HTTPException(400, result["error"])
    return result


@app.post("/payouts/withdraw", tags=["Payouts"], summary="User withdrawal from wallet")
def withdraw(req: WithdrawRequest):
    """
    Business rule: only one withdrawal per 24 hours per user.
    """
    result = service.withdraw(req.user_id, req.amount)
    if not result["success"]:
        raise HTTPException(400, result["error"])
    return result
