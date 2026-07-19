"""
Test suite for PayoutService.
Covers all business rules, edge cases, and Q1/Q2 scenarios.
"""

import sys
import os
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.database import init_db, get_connection
from src.services import PayoutService


# ──────────────────────────────────────────────
# Fixtures
# ──────────────────────────────────────────────

@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    """Each test gets a clean in-memory database."""
    import src.database.db as db_module
    db_module.DB_PATH = str(tmp_path / "test.db")
    # Reset thread-local connection
    import threading
    db_module._local = threading.local()
    init_db(db_module.DB_PATH)
    yield
    import src.database.db as db_module2
    db_module2._local = threading.local()


@pytest.fixture
def svc():
    return PayoutService()


@pytest.fixture
def john(svc):
    svc.create_user("john_doe", "John Doe", "john@example.com")
    return "john_doe"


# ──────────────────────────────────────────────
# Helper
# ──────────────────────────────────────────────

def add_pending_sales(svc, user_id, earnings):
    """Add multiple pending sales and return their IDs."""
    ids = []
    for e in earnings:
        r = svc.add_sale(user_id, "brand_1", e)
        ids.append(r["sale_id"])
    return ids


# ──────────────────────────────────────────────
# Test: User creation
# ──────────────────────────────────────────────

def test_create_user(svc):
    r = svc.create_user("u1", "Alice", "alice@test.com")
    assert r["success"]
    assert r["user_id"] == "u1"


def test_advance_payout_unknown_user(svc):
    r = svc.process_advance_payout("ghost_user")
    assert not r["success"]
    assert "not found" in r["error"].lower()


# ──────────────────────────────────────────────
# Test: Advance payout — 10% rule
# ──────────────────────────────────────────────

def test_advance_payout_basic(svc, john):
    add_pending_sales(svc, john, [40, 40, 40])
    r = svc.process_advance_payout(john)
    assert r["success"]
    assert r["advance_amount"] == pytest.approx(12.0)
    assert r["sales_processed"] == 3


def test_advance_payout_single_sale(svc, john):
    svc.add_sale(john, "brand_1", 30)
    r = svc.process_advance_payout(john)
    assert r["success"]
    assert r["advance_amount"] == pytest.approx(3.0)


def test_advance_payout_idempotent(svc, john):
    """Running advance payout twice must NOT double-pay any sale."""
    add_pending_sales(svc, john, [40, 40, 40])
    r1 = svc.process_advance_payout(john)
    assert r1["advance_amount"] == pytest.approx(12.0)

    r2 = svc.process_advance_payout(john)
    # No eligible sales left — all already received advance
    assert r2["advance_amount"] == 0.0
    assert r2["sales_processed"] == 0


def test_advance_payout_no_pending_sales(svc, john):
    r = svc.process_advance_payout(john)
    assert r["success"]
    assert r["advance_amount"] == 0.0


# ──────────────────────────────────────────────
# Test: Reconciliation
# ──────────────────────────────────────────────

def test_reconcile_example_from_spec(svc, john):
    """
    Assignment example:
      3 × ₹40 pending, advance ₹12 (₹4 each)
      After: 1 rejected, 2 approved
      Expected final: -4 + 36 + 36 = ₹68
    """
    ids = add_pending_sales(svc, john, [40, 40, 40])
    svc.process_advance_payout(john)

    recon = [
        {"sale_id": ids[0], "new_status": "rejected"},
        {"sale_id": ids[1], "new_status": "approved"},
        {"sale_id": ids[2], "new_status": "approved"},
    ]
    r = svc.reconcile_sales(recon)
    assert r["success"]
    assert r["total_final_payout"] == pytest.approx(68.0)


def test_reconcile_all_approved(svc, john):
    ids = add_pending_sales(svc, john, [100])
    svc.process_advance_payout(john)
    r = svc.reconcile_sales([{"sale_id": ids[0], "new_status": "approved"}])
    assert r["total_final_payout"] == pytest.approx(90.0)  # 100 - 10


def test_reconcile_all_rejected(svc, john):
    ids = add_pending_sales(svc, john, [50])
    svc.process_advance_payout(john)
    r = svc.reconcile_sales([{"sale_id": ids[0], "new_status": "rejected"}])
    assert r["total_final_payout"] == pytest.approx(-5.0)  # -advance_paid


def test_reconcile_no_advance_taken(svc, john):
    """If no advance was taken, approved = full earning, rejected = ₹0."""
    ids = add_pending_sales(svc, john, [60, 40])
    r = svc.reconcile_sales([
        {"sale_id": ids[0], "new_status": "approved"},
        {"sale_id": ids[1], "new_status": "rejected"},
    ])
    # approved: 60 - 0 = 60; rejected: -0 = 0
    assert r["total_final_payout"] == pytest.approx(60.0)


def test_reconcile_invalid_status(svc, john):
    ids = add_pending_sales(svc, john, [40])
    r = svc.reconcile_sales([{"sale_id": ids[0], "new_status": "pending"}])
    assert "error" in r["details"][0]


def test_reconcile_already_reconciled(svc, john):
    """Cannot reconcile an already-approved/rejected sale."""
    ids = add_pending_sales(svc, john, [40])
    svc.reconcile_sales([{"sale_id": ids[0], "new_status": "approved"}])
    r = svc.reconcile_sales([{"sale_id": ids[0], "new_status": "rejected"}])
    assert "error" in r["details"][0]


def test_reconcile_nonexistent_sale(svc, john):
    r = svc.reconcile_sales([{"sale_id": "fake-id", "new_status": "approved"}])
    assert "error" in r["details"][0]


# ──────────────────────────────────────────────
# Test: Q2 — Failed Payout Recovery
# ──────────────────────────────────────────────

def test_failed_payout_recovery(svc, john):
    """
    After a completed payout is reported as failed,
    the amount should appear in the user's withdrawable balance.
    """
    # Simulate a completed final payout via reconcile
    ids = add_pending_sales(svc, john, [100])
    svc.process_advance_payout(john)
    svc.reconcile_sales([{"sale_id": ids[0], "new_status": "approved"}])

    # Find the completed final payout transaction
    summary = svc.get_user_summary(john)
    completed_txns = [
        t for t in summary["transactions"]
        if t["type"] == "final" and t["status"] == "completed"
    ]
    assert completed_txns, "Expected at least one completed final transaction"
    txn_id = completed_txns[0]["id"]

    # Report it as failed by bank
    r = svc.report_payout_failure(txn_id, "failed", "Bank rejected transfer")
    assert r["success"]
    assert r["new_withdrawable_balance"] == pytest.approx(90.0)


def test_recovery_invalid_failure_type(svc, john):
    ids = add_pending_sales(svc, john, [40])
    svc.process_advance_payout(john)
    svc.reconcile_sales([{"sale_id": ids[0], "new_status": "approved"}])
    summary = svc.get_user_summary(john)
    txn_id = summary["transactions"][0]["id"]
    r = svc.report_payout_failure(txn_id, "bounced")
    assert not r["success"]


# ──────────────────────────────────────────────
# Test: Withdrawal cooldown (24h)
# ──────────────────────────────────────────────

def test_withdrawal_cooldown(svc, john):
    """Second withdrawal within 24 hours must be blocked."""
    # Credit wallet manually via reconcile
    ids = add_pending_sales(svc, john, [200])
    svc.reconcile_sales([{"sale_id": ids[0], "new_status": "approved"}])

    # Force credit balance
    from src.database.db import get_connection
    get_connection().execute(
        "UPDATE user_wallets SET withdrawable_balance=500 WHERE user_id='john_doe'"
    )
    get_connection().commit()

    r1 = svc.withdraw(john, 100)
    assert r1["success"]

    r2 = svc.withdraw(john, 50)
    assert not r2["success"]
    assert "cooldown" in r2["error"].lower()


def test_withdrawal_insufficient_balance(svc, john):
    r = svc.withdraw(john, 9999)
    assert not r["success"]
    assert "insufficient" in r["error"].lower()


def test_withdrawal_negative_amount(svc, john):
    r = svc.withdraw(john, -10)
    assert not r["success"]


# ──────────────────────────────────────────────
# Test: User summary
# ──────────────────────────────────────────────

def test_user_summary(svc, john):
    add_pending_sales(svc, john, [40, 40])
    svc.process_advance_payout(john)
    summary = svc.get_user_summary(john)
    assert summary["success"]
    assert summary["sales_summary"]["total"] == 2
    assert summary["sales_summary"]["total_advance_paid"] == pytest.approx(8.0)
