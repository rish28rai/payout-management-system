"""
PayoutService — core business logic for the payout management system.

Handles:
  1. Advance payout processing (10% of pending earnings, idempotent)
  2. Reconciliation & final payout calculation
  3. Failed payout recovery (credit back to wallet)
  4. Withdrawal with 24-hour cooldown enforcement
"""

import uuid
import logging
from datetime import datetime
from typing import List, Dict, Any, Tuple

from ..models import (
    User, Sale, PayoutTransaction, UserWallet,
    SaleStatus, PayoutType, PayoutStatus,
    ADVANCE_PAYOUT_RATE
)
from .repository import (
    UserRepository, SaleRepository,
    PayoutTransactionRepository, WalletRepository
)

logger = logging.getLogger(__name__)


class PayoutService:
    """
    Single service class encapsulating all payout business logic.
    Each method is a use-case / application service.
    """

    def __init__(self):
        self.users = UserRepository()
        self.sales = SaleRepository()
        self.txns = PayoutTransactionRepository()
        self.wallets = WalletRepository()

    # ─────────────────────────────────────────
    # User / Sale management
    # ─────────────────────────────────────────

    def create_user(self, user_id: str, name: str, email: str) -> Dict:
        user = User(id=user_id, name=name, email=email)
        self.users.create(user)
        return {"success": True, "user_id": user_id, "message": "User created."}

    def add_sale(self, user_id: str, brand: str, earning: float) -> Dict:
        if not self.users.get(user_id):
            return {"success": False, "error": f"User '{user_id}' not found."}
        if earning <= 0:
            return {"success": False, "error": "Earning must be positive."}
        sale = Sale(
            id=str(uuid.uuid4()),
            user_id=user_id,
            brand=brand,
            status=SaleStatus.PENDING,
            earning=earning,
        )
        self.sales.create(sale)
        return {"success": True, "sale_id": sale.id, "earning": earning}

    # ─────────────────────────────────────────
    # Q1a — Advance Payout
    # ─────────────────────────────────────────

    def process_advance_payout(self, user_id: str) -> Dict:
        """
        Business rule: 10% of earnings for eligible pending sales.
        Idempotent — a sale that already received an advance is skipped.
        """
        if not self.users.get(user_id):
            return {"success": False, "error": f"User '{user_id}' not found."}

        eligible_sales = self.sales.get_eligible_for_advance(user_id)
        if not eligible_sales:
            return {
                "success": True,
                "message": "No eligible pending sales for advance payout.",
                "advance_amount": 0.0,
                "sales_processed": 0
            }

        total_advance = sum(s.advance_amount for s in eligible_sales)
        sale_ids = [s.id for s in eligible_sales]

        # Create transaction record first (idempotent marker)
        txn = PayoutTransaction(
            id=str(uuid.uuid4()),
            user_id=user_id,
            type=PayoutType.ADVANCE,
            amount=total_advance,
            status=PayoutStatus.PENDING,
            related_sale_ids=sale_ids,
        )
        self.txns.create(txn)

        # Simulate external payment gateway call
        payment_success, reason = self._simulate_payment_gateway(total_advance)

        if payment_success:
            # Mark each eligible sale as advance paid (idempotency guard)
            for sale in eligible_sales:
                self.sales.mark_advance_paid(sale.id, sale.advance_amount)
            self.txns.update_status(txn.id, PayoutStatus.COMPLETED)
            logger.info(f"Advance payout ₹{total_advance} completed for user {user_id}")
            return {
                "success": True,
                "transaction_id": txn.id,
                "advance_amount": total_advance,
                "sales_processed": len(eligible_sales),
                "sale_ids": sale_ids,
            }
        else:
            self.txns.update_status(txn.id, PayoutStatus.FAILED, reason)
            logger.error(f"Advance payout failed for user {user_id}: {reason}")
            return {
                "success": False,
                "transaction_id": txn.id,
                "error": f"Payment gateway error: {reason}",
                "advance_amount": total_advance,
            }

    # ─────────────────────────────────────────
    # Q1b — Reconciliation & Final Payout
    # ─────────────────────────────────────────

    def reconcile_sales(self, reconciliation_data: List[Dict]) -> Dict:
        """
        Admin endpoint: update sale statuses and compute final payouts.
        reconciliation_data: [{"sale_id": "...", "new_status": "approved"|"rejected"}, ...]

        Final payout per sale:
          Approved → earning - advance_paid
          Rejected → -advance_paid  (clawback)
        """
        results = []
        total_final_payout = 0.0
        user_payouts: Dict[str, float] = {}

        for item in reconciliation_data:
            sale_id = item.get("sale_id")
            new_status_str = item.get("new_status", "").lower()

            if new_status_str not in ("approved", "rejected"):
                results.append({"sale_id": sale_id, "error": "Invalid status."})
                continue

            sale = self.sales.get(sale_id)
            if not sale:
                results.append({"sale_id": sale_id, "error": "Sale not found."})
                continue
            if sale.status != SaleStatus.PENDING:
                results.append({
                    "sale_id": sale_id,
                    "error": f"Sale already reconciled with status '{sale.status.value}'."
                })
                continue

            new_status = SaleStatus(new_status_str)
            self.sales.update_status(sale_id, new_status)

            # Reload with updated status for calculation
            sale.status = new_status
            adjustment = sale.final_adjustment()
            total_final_payout += adjustment

            user_payouts[sale.user_id] = user_payouts.get(sale.user_id, 0.0) + adjustment

            results.append({
                "sale_id": sale_id,
                "user_id": sale.user_id,
                "new_status": new_status_str,
                "earning": sale.earning,
                "advance_paid": sale.advance_paid,
                "final_adjustment": adjustment,
            })

        # Credit/debit each user's wallet based on net final payout
        for user_id, net_payout in user_payouts.items():
            if net_payout > 0:
                txn = PayoutTransaction(
                    id=str(uuid.uuid4()),
                    user_id=user_id,
                    type=PayoutType.FINAL,
                    amount=net_payout,
                    status=PayoutStatus.PENDING,
                )
                self.txns.create(txn)

                pay_success, reason = self._simulate_payment_gateway(net_payout)
                if pay_success:
                    self.txns.update_status(txn.id, PayoutStatus.COMPLETED)
                else:
                    # Credit to wallet so user can withdraw manually
                    self.wallets.credit(user_id, net_payout)
                    self.txns.update_status(txn.id, PayoutStatus.FAILED, reason)

            elif net_payout < 0:
                # Clawback: deduct from wallet balance
                wallet = self.wallets.get(user_id)
                clawback = abs(net_payout)
                deductible = min(clawback, wallet.withdrawable_balance if wallet else 0.0)
                if deductible > 0:
                    self.wallets.debit(user_id, deductible)

        return {
            "success": True,
            "reconciled_count": len([r for r in results if "error" not in r]),
            "total_final_payout": round(total_final_payout, 2),
            "per_user_payouts": {uid: round(v, 2) for uid, v in user_payouts.items()},
            "details": results,
        }

    # ─────────────────────────────────────────
    # Q2 — Failed Payout Recovery
    # ─────────────────────────────────────────

    def report_payout_failure(self, transaction_id: str,
                              failure_type: str, reason: str = "") -> Dict:
        """
        When a payout is cancelled / rejected / failed externally,
        credit the amount back to the user's withdrawable balance.
        failure_type: 'cancelled' | 'rejected' | 'failed'
        """
        valid_failures = ("cancelled", "rejected", "failed")
        if failure_type not in valid_failures:
            return {"success": False, "error": f"failure_type must be one of {valid_failures}"}

        txn = self.txns.get(transaction_id)
        if not txn:
            return {"success": False, "error": "Transaction not found."}
        if txn.status != PayoutStatus.COMPLETED:
            return {
                "success": False,
                "error": f"Only completed payouts can be reported as failed. Current status: {txn.status.value}"
            }

        failure_status = PayoutStatus(failure_type)
        self.txns.update_status(transaction_id, failure_status, reason)
        self.wallets.credit(txn.user_id, txn.amount)

        # Create a recovery transaction for audit trail
        recovery_txn = PayoutTransaction(
            id=str(uuid.uuid4()),
            user_id=txn.user_id,
            type=PayoutType.RECOVERY,
            amount=txn.amount,
            status=PayoutStatus.COMPLETED,
            related_sale_ids=[transaction_id],
        )
        self.txns.create(recovery_txn)
        self.txns.update_status(recovery_txn.id, PayoutStatus.COMPLETED)

        wallet = self.wallets.get(txn.user_id)
        return {
            "success": True,
            "message": f"₹{txn.amount} credited back to wallet.",
            "recovery_transaction_id": recovery_txn.id,
            "new_withdrawable_balance": wallet.withdrawable_balance if wallet else 0.0,
        }

    # ─────────────────────────────────────────
    # Withdrawal (with 24-hr cooldown)
    # ─────────────────────────────────────────

    def withdraw(self, user_id: str, amount: float) -> Dict:
        """
        User-initiated withdrawal from withdrawable balance.
        Business rule: only one withdrawal per 24 hours.
        """
        wallet = self.wallets.get(user_id)
        if not wallet:
            return {"success": False, "error": "Wallet not found."}

        can_withdraw, cooldown_msg = wallet.can_withdraw()
        if not can_withdraw:
            return {"success": False, "error": cooldown_msg}

        if amount <= 0:
            return {"success": False, "error": "Withdrawal amount must be positive."}
        if amount > wallet.withdrawable_balance:
            return {
                "success": False,
                "error": f"Insufficient balance. Available: ₹{wallet.withdrawable_balance}",
            }

        txn = PayoutTransaction(
            id=str(uuid.uuid4()),
            user_id=user_id,
            type=PayoutType.FINAL,
            amount=amount,
            status=PayoutStatus.PENDING,
        )
        self.txns.create(txn)

        pay_success, reason = self._simulate_payment_gateway(amount)
        if pay_success:
            self.wallets.debit(user_id, amount)
            self.txns.update_status(txn.id, PayoutStatus.COMPLETED)
            return {
                "success": True,
                "transaction_id": txn.id,
                "amount_withdrawn": amount,
                "remaining_balance": round(wallet.withdrawable_balance - amount, 2),
            }
        else:
            self.txns.update_status(txn.id, PayoutStatus.FAILED, reason)
            return {
                "success": False,
                "transaction_id": txn.id,
                "error": f"Payment failed: {reason}",
            }

    # ─────────────────────────────────────────
    # Query helpers
    # ─────────────────────────────────────────

    def get_user_summary(self, user_id: str) -> Dict:
        user = self.users.get(user_id)
        if not user:
            return {"success": False, "error": "User not found."}
        wallet = self.wallets.get(user_id)
        sales = self.sales.get_by_user(user_id)
        txns = self.txns.get_by_user(user_id)

        return {
            "success": True,
            "user": {"id": user.id, "name": user.name, "email": user.email},
            "wallet": {
                "withdrawable_balance": wallet.withdrawable_balance if wallet else 0.0,
                "last_withdrawal_at": wallet.last_withdrawal_at.isoformat() if wallet and wallet.last_withdrawal_at else None,
            },
            "sales_summary": {
                "total": len(sales),
                "pending": len([s for s in sales if s.status == SaleStatus.PENDING]),
                "approved": len([s for s in sales if s.status == SaleStatus.APPROVED]),
                "rejected": len([s for s in sales if s.status == SaleStatus.REJECTED]),
                "total_advance_paid": round(sum(s.advance_paid for s in sales), 2),
            },
            "transactions": [
                {
                    "id": t.id,
                    "type": t.type.value,
                    "amount": t.amount,
                    "status": t.status.value,
                    "initiated_at": t.initiated_at.isoformat() if t.initiated_at else None,
                }
                for t in txns
            ],
        }

    def get_all_sales(self) -> Dict:
        sales = self.sales.list_all()
        return {
            "success": True,
            "count": len(sales),
            "sales": [
                {
                    "id": s.id, "user_id": s.user_id, "brand": s.brand,
                    "status": s.status.value, "earning": s.earning,
                    "advance_paid": s.advance_paid,
                }
                for s in sales
            ],
        }

    # ─────────────────────────────────────────
    # Payment gateway simulation
    # ─────────────────────────────────────────

    def _simulate_payment_gateway(self, amount: float) -> Tuple[bool, str]:
        """
        Simulate an external payment API call.
        In production, replace with real gateway SDK (Razorpay, Stripe, etc.)
        Returns (success, failure_reason)
        """
        # Always succeed for demo; inject failures via test overrides
        if amount < 0:
            return False, "Amount cannot be negative."
        return True, ""
