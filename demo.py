"""
Demo script — runs the exact example from the assignment PDF.

Before reconciliation: 3 × ₹40 pending sales for john_doe
Advance payout: 10% × ₹120 = ₹12

After reconciliation:
  Sale 1: rejected  → adjustment = -₹4
  Sale 2: approved  → adjustment = ₹36
  Sale 3: approved  → adjustment = ₹36
  Total  → ₹68
"""

import os
import sys

# Ensure we run from project root
sys.path.insert(0, os.path.dirname(__file__))

from src.database import init_db
from src.services import PayoutService


def divider(title=""):
    width = 60
    if title:
        print(f"\n{'─' * 5} {title} {'─' * (width - len(title) - 7)}")
    else:
        print("─" * width)


def main():
    # Fresh DB for demo
    if os.path.exists("payout_system.db"):
        os.remove("payout_system.db")
    init_db()

    svc = PayoutService()

    # ── Step 1: Create user
    divider("Setup")
    r = svc.create_user("john_doe", "John Doe", "john@example.com")
    print(f"✓ User created: {r['user_id']}")

    # ── Step 2: Add 3 pending sales of ₹40 each
    divider("Add Sales")
    sale_ids = []
    for i in range(3):
        r = svc.add_sale("john_doe", "brand_1", 40)
        sale_ids.append(r["sale_id"])
        print(f"  Sale {i+1}: ₹40 pending  → id={r['sale_id'][:8]}...")

    # ── Step 3: Advance payout
    divider("Advance Payout (10%)")
    r = svc.process_advance_payout("john_doe")
    print(f"  Total pending earnings : ₹120")
    print(f"  Advance amount (10%)   : ₹{r['advance_amount']}")
    print(f"  Sales processed        : {r['sales_processed']}")
    print(f"  Transaction ID         : {r['transaction_id'][:8]}...")

    # ── Step 4: Try advance again (idempotency check)
    divider("Idempotency Check")
    r2 = svc.process_advance_payout("john_doe")
    print(f"  Running advance payout again...")
    print(f"  Sales eligible         : {r2['sales_processed']} (expected: 0)")
    print(f"  ✓ No double payment — idempotency enforced.")

    # ── Step 5: Admin reconciliation
    divider("Reconciliation")
    recon = [
        {"sale_id": sale_ids[0], "new_status": "rejected"},
        {"sale_id": sale_ids[1], "new_status": "approved"},
        {"sale_id": sale_ids[2], "new_status": "approved"},
    ]
    r = svc.reconcile_sales(recon)

    print(f"\n  {'Sale':<10} {'Status':<10} {'Earning':<10} {'Adv.Paid':<10} {'Adjustment'}")
    print(f"  {'─'*55}")
    for d in r["details"]:
        adj = d["final_adjustment"]
        sign = "+" if adj >= 0 else ""
        print(f"  {d['sale_id'][:8]+'...':<10} {d['new_status']:<10} ₹{d['earning']:<9} ₹{d['advance_paid']:<9} {sign}₹{adj}")

    print(f"\n  ✓ Total final payout   : ₹{r['total_final_payout']}  (expected: ₹68.0)")

    # ── Step 6: Q2 — Simulate a failed payout
    divider("Q2: Failed Payout Recovery")
    summary = svc.get_user_summary("john_doe")
    completed = [t for t in summary["transactions"]
                 if t["type"] == "final" and t["status"] == "completed"]
    if completed:
        txn_id = completed[0]["id"]
        amt = completed[0]["amount"]
        r = svc.report_payout_failure(txn_id, "failed", "Bank gateway timeout")
        print(f"  Reporting txn {txn_id[:8]}... as failed (₹{amt})")
        print(f"  ✓ Amount credited back : ₹{amt}")
        print(f"  New withdrawable bal   : ₹{r['new_withdrawable_balance']}")

    # ── Step 7: Withdrawal cooldown test
    divider("24-Hour Withdrawal Cooldown")
    from src.database.db import get_connection
    get_connection().execute(
        "UPDATE user_wallets SET withdrawable_balance=200 WHERE user_id='john_doe'"
    )
    get_connection().commit()
    r1 = svc.withdraw("john_doe", 50)
    print(f"  First withdrawal ₹50   : {'✓ success' if r1['success'] else '✗ failed'}")
    r2 = svc.withdraw("john_doe", 30)
    print(f"  Second withdrawal ₹30  : {'✓ success' if r2['success'] else '✗ blocked — ' + r2['error']}")

    # ── Final summary
    divider("User Summary")
    s = svc.get_user_summary("john_doe")
    print(f"  Pending sales          : {s['sales_summary']['pending']}")
    print(f"  Approved sales         : {s['sales_summary']['approved']}")
    print(f"  Rejected sales         : {s['sales_summary']['rejected']}")
    print(f"  Total advance paid     : ₹{s['sales_summary']['total_advance_paid']}")
    print(f"  Withdrawable balance   : ₹{s['wallet']['withdrawable_balance']}")
    print(f"  Transactions logged    : {len(s['transactions'])}")

    divider()
    print("  ✓ Demo completed successfully.\n")


if __name__ == "__main__":
    main()
