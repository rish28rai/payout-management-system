"""
Domain entities / data classes.
These are plain Python dataclasses — no ORM dependency.
"""

from dataclasses import dataclass, field
from typing import Optional, List
from datetime import datetime
from enum import Enum


class SaleStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class PayoutType(str, Enum):
    ADVANCE = "advance"
    FINAL = "final"
    RECOVERY = "recovery"


class PayoutStatus(str, Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


ADVANCE_PAYOUT_RATE = 0.10          # 10%
WITHDRAWAL_COOLDOWN_HOURS = 24


@dataclass
class User:
    id: str
    name: str
    email: str
    created_at: Optional[datetime] = None


@dataclass
class Sale:
    id: str
    user_id: str
    brand: str
    status: SaleStatus
    earning: float
    advance_paid: float = 0.0
    advance_paid_at: Optional[datetime] = None
    reconciled_at: Optional[datetime] = None
    created_at: Optional[datetime] = None

    @property
    def is_eligible_for_advance(self) -> bool:
        """A pending sale that has NOT yet received an advance payout."""
        return self.status == SaleStatus.PENDING and self.advance_paid == 0.0

    @property
    def advance_amount(self) -> float:
        return round(self.earning * ADVANCE_PAYOUT_RATE, 2)

    def final_adjustment(self) -> float:
        """
        Compute per-sale final payout adjustment after reconciliation.
        Approved  → remaining = earning - advance_paid
        Rejected  → clawback  = -advance_paid  (must recover what was given)
        """
        if self.status == SaleStatus.APPROVED:
            return round(self.earning - self.advance_paid, 2)
        elif self.status == SaleStatus.REJECTED:
            return round(-self.advance_paid, 2)
        return 0.0


@dataclass
class PayoutTransaction:
    id: str
    user_id: str
    type: PayoutType
    amount: float
    status: PayoutStatus = PayoutStatus.PENDING
    initiated_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    failed_at: Optional[datetime] = None
    failure_reason: Optional[str] = None
    related_sale_ids: List[str] = field(default_factory=list)


@dataclass
class UserWallet:
    user_id: str
    withdrawable_balance: float = 0.0
    last_withdrawal_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    def can_withdraw(self) -> tuple[bool, str]:
        """Enforce 24-hour withdrawal cooldown."""
        if self.last_withdrawal_at is None:
            return True, ""
        hours_since = (datetime.utcnow() - self.last_withdrawal_at).total_seconds() / 3600
        if hours_since < WITHDRAWAL_COOLDOWN_HOURS:
            remaining = round(WITHDRAWAL_COOLDOWN_HOURS - hours_since, 1)
            return False, f"Withdrawal cooldown active. Try again in {remaining} hours."
        return True, ""
