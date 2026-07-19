"""
Repository layer — all SQL lives here.
Services call repositories; APIs call services.
"""

import json
import uuid
from datetime import datetime
from typing import Optional, List

from ..database import get_connection
from ..models import (
    User, Sale, PayoutTransaction, UserWallet,
    SaleStatus, PayoutType, PayoutStatus
)


def _now() -> str:
    return datetime.utcnow().isoformat()


# ──────────────────────────────────────────────
# User Repository
# ──────────────────────────────────────────────

class UserRepository:

    def create(self, user: User) -> User:
        conn = get_connection()
        conn.execute(
            "INSERT INTO users (id, name, email, created_at) VALUES (?,?,?,?)",
            (user.id, user.name, user.email, _now())
        )
        conn.execute(
            "INSERT OR IGNORE INTO user_wallets (user_id, withdrawable_balance) VALUES (?,?)",
            (user.id, 0.0)
        )
        conn.commit()
        return user

    def get(self, user_id: str) -> Optional[User]:
        row = get_connection().execute(
            "SELECT * FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not row:
            return None
        return User(id=row["id"], name=row["name"], email=row["email"])

    def list_all(self) -> List[User]:
        rows = get_connection().execute("SELECT * FROM users").fetchall()
        return [User(id=r["id"], name=r["name"], email=r["email"]) for r in rows]


# ──────────────────────────────────────────────
# Sale Repository
# ──────────────────────────────────────────────

class SaleRepository:

    def _row_to_sale(self, row) -> Sale:
        return Sale(
            id=row["id"],
            user_id=row["user_id"],
            brand=row["brand"],
            status=SaleStatus(row["status"]),
            earning=row["earning"],
            advance_paid=row["advance_paid"],
            advance_paid_at=datetime.fromisoformat(row["advance_paid_at"]) if row["advance_paid_at"] else None,
            reconciled_at=datetime.fromisoformat(row["reconciled_at"]) if row["reconciled_at"] else None,
            created_at=datetime.fromisoformat(row["created_at"]) if row["created_at"] else None,
        )

    def create(self, sale: Sale) -> Sale:
        sale.id = sale.id or str(uuid.uuid4())
        get_connection().execute(
            """INSERT INTO sales (id, user_id, brand, status, earning, advance_paid, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (sale.id, sale.user_id, sale.brand, sale.status.value,
             sale.earning, sale.advance_paid, _now())
        )
        get_connection().commit()
        return sale

    def get(self, sale_id: str) -> Optional[Sale]:
        row = get_connection().execute(
            "SELECT * FROM sales WHERE id=?", (sale_id,)
        ).fetchone()
        return self._row_to_sale(row) if row else None

    def get_by_user(self, user_id: str, status: Optional[SaleStatus] = None) -> List[Sale]:
        if status:
            rows = get_connection().execute(
                "SELECT * FROM sales WHERE user_id=? AND status=?",
                (user_id, status.value)
            ).fetchall()
        else:
            rows = get_connection().execute(
                "SELECT * FROM sales WHERE user_id=?", (user_id,)
            ).fetchall()
        return [self._row_to_sale(r) for r in rows]

    def get_eligible_for_advance(self, user_id: str) -> List[Sale]:
        """Pending sales where advance has NOT been paid yet."""
        rows = get_connection().execute(
            """SELECT * FROM sales
               WHERE user_id=? AND status='pending' AND advance_paid=0""",
            (user_id,)
        ).fetchall()
        return [self._row_to_sale(r) for r in rows]

    def mark_advance_paid(self, sale_id: str, amount: float):
        get_connection().execute(
            "UPDATE sales SET advance_paid=?, advance_paid_at=? WHERE id=?",
            (amount, _now(), sale_id)
        )
        get_connection().commit()

    def update_status(self, sale_id: str, new_status: SaleStatus):
        get_connection().execute(
            "UPDATE sales SET status=?, reconciled_at=? WHERE id=?",
            (new_status.value, _now(), sale_id)
        )
        get_connection().commit()

    def list_all(self) -> List[Sale]:
        rows = get_connection().execute("SELECT * FROM sales").fetchall()
        return [self._row_to_sale(r) for r in rows]


# ──────────────────────────────────────────────
# Payout Transaction Repository
# ──────────────────────────────────────────────

class PayoutTransactionRepository:

    def _row_to_txn(self, row) -> PayoutTransaction:
        sale_ids = json.loads(row["related_sale_ids"]) if row["related_sale_ids"] else []
        return PayoutTransaction(
            id=row["id"],
            user_id=row["user_id"],
            type=PayoutType(row["type"]),
            amount=row["amount"],
            status=PayoutStatus(row["status"]),
            initiated_at=datetime.fromisoformat(row["initiated_at"]) if row["initiated_at"] else None,
            completed_at=datetime.fromisoformat(row["completed_at"]) if row["completed_at"] else None,
            failed_at=datetime.fromisoformat(row["failed_at"]) if row["failed_at"] else None,
            failure_reason=row["failure_reason"],
            related_sale_ids=sale_ids,
        )

    def create(self, txn: PayoutTransaction) -> PayoutTransaction:
        txn.id = txn.id or str(uuid.uuid4())
        get_connection().execute(
            """INSERT INTO payout_transactions
               (id, user_id, type, amount, status, initiated_at, related_sale_ids)
               VALUES (?,?,?,?,?,?,?)""",
            (txn.id, txn.user_id, txn.type.value, txn.amount,
             txn.status.value, _now(), json.dumps(txn.related_sale_ids))
        )
        get_connection().commit()
        return txn

    def get(self, txn_id: str) -> Optional[PayoutTransaction]:
        row = get_connection().execute(
            "SELECT * FROM payout_transactions WHERE id=?", (txn_id,)
        ).fetchone()
        return self._row_to_txn(row) if row else None

    def update_status(self, txn_id: str, new_status: PayoutStatus,
                      failure_reason: Optional[str] = None):
        now = _now()
        if new_status == PayoutStatus.COMPLETED:
            get_connection().execute(
                "UPDATE payout_transactions SET status=?, completed_at=? WHERE id=?",
                (new_status.value, now, txn_id)
            )
        elif new_status in (PayoutStatus.FAILED, PayoutStatus.CANCELLED, PayoutStatus.REJECTED):
            get_connection().execute(
                "UPDATE payout_transactions SET status=?, failed_at=?, failure_reason=? WHERE id=?",
                (new_status.value, now, failure_reason, txn_id)
            )
        else:
            get_connection().execute(
                "UPDATE payout_transactions SET status=? WHERE id=?",
                (new_status.value, txn_id)
            )
        get_connection().commit()

    def get_by_user(self, user_id: str) -> List[PayoutTransaction]:
        rows = get_connection().execute(
            "SELECT * FROM payout_transactions WHERE user_id=? ORDER BY initiated_at DESC",
            (user_id,)
        ).fetchall()
        return [self._row_to_txn(r) for r in rows]


# ──────────────────────────────────────────────
# Wallet Repository
# ──────────────────────────────────────────────

class WalletRepository:

    def _row_to_wallet(self, row) -> UserWallet:
        return UserWallet(
            user_id=row["user_id"],
            withdrawable_balance=row["withdrawable_balance"],
            last_withdrawal_at=(
                datetime.fromisoformat(row["last_withdrawal_at"])
                if row["last_withdrawal_at"] else None
            ),
            updated_at=(
                datetime.fromisoformat(row["updated_at"])
                if row["updated_at"] else None
            ),
        )

    def get(self, user_id: str) -> Optional[UserWallet]:
        row = get_connection().execute(
            "SELECT * FROM user_wallets WHERE user_id=?", (user_id,)
        ).fetchone()
        return self._row_to_wallet(row) if row else None

    def credit(self, user_id: str, amount: float):
        get_connection().execute(
            """UPDATE user_wallets
               SET withdrawable_balance = withdrawable_balance + ?, updated_at=?
               WHERE user_id=?""",
            (amount, _now(), user_id)
        )
        get_connection().commit()

    def debit(self, user_id: str, amount: float):
        """Debit must not go negative — caller must check balance first."""
        get_connection().execute(
            """UPDATE user_wallets
               SET withdrawable_balance = withdrawable_balance - ?,
                   last_withdrawal_at=?, updated_at=?
               WHERE user_id=?""",
            (amount, _now(), _now(), user_id)
        )
        get_connection().commit()
