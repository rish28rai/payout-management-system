# User Payout Management System

A comprehensive Low-Level Design (LLD) implementation of an affiliate sales payout management system — built in Python with FastAPI, SQLite, and full test coverage.

---

## Table of Contents

- [Problem Statement](#problem-statement)
- [Architecture & Design](#architecture--design)
- [Database Schema](#database-schema)
- [Class Design](#class-design)
- [API Endpoints](#api-endpoints)
- [Business Logic](#business-logic)
- [Edge Cases & Failure Handling](#edge-cases--failure-handling)
- [Getting Started](#getting-started)
- [Running Tests](#running-tests)
- [Design Decisions & Trade-offs](#design-decisions--trade-offs)

---

## Problem Statement

The system manages payouts for affiliate sales across two questions:

**Q1 — Payout Management**
- Every pending sale is eligible for a 10% advance payout (idempotent)
- Admin reconciles sales as `approved` or `rejected`
- Final payout = `approved earnings − advance paid` per sale; rejected sales claw back the advance

**Q2 — Failed Payout Recovery**
- If a completed payout is later cancelled/rejected/failed by the bank, credit the amount back to the user's withdrawable balance

---

## Architecture & Design

```
┌──────────────────────────────────────────────┐
│               FastAPI (REST API)              │
│   /users  /sales  /payouts/*                  │
└───────────────────┬──────────────────────────┘
                    │
┌───────────────────▼──────────────────────────┐
│            PayoutService (Business Logic)     │
│  process_advance_payout()                     │
│  reconcile_sales()                            │
│  report_payout_failure()                      │
│  withdraw()                                   │
└──────┬──────────────────────────┬────────────┘
       │                          │
┌──────▼──────┐          ┌────────▼──────────┐
│ Repositories│          │  Payment Gateway  │
│ (SQL layer) │          │  (simulated)      │
└──────┬──────┘          └───────────────────┘
       │
┌──────▼──────────────────────────────────────┐
│            SQLite Database                   │
│  users │ sales │ payout_transactions         │
│  user_wallets                                │
└─────────────────────────────────────────────┘
```

**Layered architecture:**
- `api/` — HTTP interface (FastAPI routes + Pydantic schemas)
- `services/` — Business logic (`PayoutService`) + Repository pattern for data access
- `models/` — Domain entities (pure Python dataclasses, no ORM)
- `database/` — Connection management + schema DDL

---

## Database Schema

### `users`
| Column | Type | Notes |
|--------|------|-------|
| id | TEXT PK | e.g. `john_doe` |
| name | TEXT | |
| email | TEXT UNIQUE | |
| created_at | TIMESTAMP | |

### `sales`
| Column | Type | Notes |
|--------|------|-------|
| id | TEXT PK | UUID |
| user_id | TEXT FK | → users |
| brand | TEXT | e.g. `brand_1` |
| status | TEXT | `pending` / `approved` / `rejected` |
| earning | REAL | Must be > 0 |
| advance_paid | REAL | 0.0 until advance processed |
| advance_paid_at | TIMESTAMP | Set when advance is transferred |
| reconciled_at | TIMESTAMP | Set on reconciliation |

**Key index:** `(user_id, status, advance_paid)` — used by advance payout eligibility query.

### `payout_transactions`
| Column | Type | Notes |
|--------|------|-------|
| id | TEXT PK | UUID |
| user_id | TEXT FK | → users |
| type | TEXT | `advance` / `final` / `recovery` |
| amount | REAL | |
| status | TEXT | `pending` / `completed` / `failed` / `cancelled` / `rejected` |
| initiated_at | TIMESTAMP | |
| completed_at | TIMESTAMP | |
| failed_at | TIMESTAMP | |
| failure_reason | TEXT | |
| related_sale_ids | TEXT | JSON array |

### `user_wallets`
| Column | Type | Notes |
|--------|------|-------|
| user_id | TEXT PK | → users |
| withdrawable_balance | REAL | Credited on final payout / recovery |
| last_withdrawal_at | TIMESTAMP | Used for 24h cooldown |

---

## Class Design

```
PayoutService
├── process_advance_payout(user_id)  → advance 10%, idempotent
├── reconcile_sales(items[])         → update statuses, compute final payouts
├── report_payout_failure(txn_id)    → Q2: credit back to wallet
├── withdraw(user_id, amount)        → with 24h cooldown
└── get_user_summary(user_id)        → full dashboard view

Repositories (data access, no business logic):
├── UserRepository          → CRUD for users
├── SaleRepository          → CRUD + eligibility query
├── PayoutTransactionRepository → CRUD + status updates
└── WalletRepository        → credit / debit / get

Entities (pure dataclasses):
├── Sale           → is_eligible_for_advance, advance_amount, final_adjustment()
├── UserWallet     → can_withdraw() → (bool, reason)
├── PayoutTransaction
└── User
```

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/users` | Create a user |
| `GET` | `/users/{user_id}/summary` | Wallet + sales summary |
| `POST` | `/sales` | Add a pending sale |
| `GET` | `/sales` | List all sales |
| `POST` | `/payouts/advance/{user_id}` | Process advance payout (idempotent) |
| `POST` | `/payouts/reconcile` | Admin: reconcile sales |
| `POST` | `/payouts/report-failure` | Report failed/cancelled payout (Q2) |
| `POST` | `/payouts/withdraw` | User withdrawal (24h cooldown) |

Full interactive docs available at `http://localhost:8000/docs` after running the server.

### Example: Advance Payout
```bash
POST /payouts/advance/john_doe
# Response:
{
  "success": true,
  "advance_amount": 12.0,
  "sales_processed": 3,
  "transaction_id": "adaec9a3-..."
}
```

### Example: Reconcile
```bash
POST /payouts/reconcile
{
  "items": [
    {"sale_id": "abc...", "new_status": "rejected"},
    {"sale_id": "def...", "new_status": "approved"},
    {"sale_id": "ghi...", "new_status": "approved"}
  ]
}
# Response:
{
  "total_final_payout": 68.0,
  "per_user_payouts": {"john_doe": 68.0}
}
```

---

## Business Logic

### Advance Payout (10%)
- Query: `WHERE status='pending' AND advance_paid=0`
- After payment succeeds → set `advance_paid = earning * 0.10` and `advance_paid_at = now()`
- **Idempotency**: the `advance_paid=0` filter means no sale ever gets double-paid

### Final Payout Calculation
```
Approved → final_adjustment = earning - advance_paid
Rejected → final_adjustment = -advance_paid  (clawback)
```

Assignment example (3 × ₹40, each advanced ₹4):
```
Rejected: -₹4
Approved: +₹36
Approved: +₹36
Total:     ₹68 ✓
```

### Failed Payout Recovery (Q2)
1. Mark original transaction as `failed/cancelled/rejected`
2. Credit amount back to `user_wallets.withdrawable_balance`
3. Create a `recovery` transaction for audit trail
4. User can now initiate a new withdrawal for that amount

### 24-Hour Withdrawal Cooldown
- Enforced via `user_wallets.last_withdrawal_at`
- On each withdrawal attempt: `(now - last_withdrawal_at) >= 24 hours`

---

## Edge Cases & Failure Handling

| Scenario | Handling |
|----------|----------|
| Advance job runs multiple times | Idempotent — `advance_paid > 0` sales are skipped |
| Reconciling an already-reconciled sale | Returns error in details array |
| Reconciling a non-existent sale | Returns error in details array |
| Payment gateway failure during advance | Transaction marked `failed`, no `advance_paid` set — eligible for retry |
| Payment gateway failure during final payout | Amount credited to wallet for manual withdrawal |
| Negative net payout (all rejected) | Clawback deducted from wallet (capped at balance) |
| Reporting a non-completed txn as failed | Returns 400 error |
| Withdrawal with zero/negative amount | Returns 400 error |
| Withdrawal exceeding balance | Returns 400 error |
| Second withdrawal within 24 hours | Returns 400 with remaining cooldown time |
| Unknown user | Returns 400 / 404 appropriately |

---

## Getting Started

```bash
# 1. Clone
git clone https://github.com/rish28rai/payout-management-system.git
cd payout-management-system

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run the assignment demo (matches spec example exactly)
python demo.py

# 4. Start API server
python main.py
# API docs → http://localhost:8000/docs
```

---

## Running Tests

```bash
pytest tests/ -v
```

19 tests covering:
- Advance payout (basic, idempotency, no pending sales)
- Reconciliation (spec example, all-approved, all-rejected, no advance taken)
- Edge cases (invalid status, double reconciliation, nonexistent sale)
- Q2 failed payout recovery
- 24-hour withdrawal cooldown
- Insufficient balance and negative amount guards

---

## Design Decisions & Trade-offs

### SQLite vs PostgreSQL
**Decision:** SQLite for zero-setup portability.  
**Trade-off:** Not suitable for multi-process production. Swap the connection string + driver to PostgreSQL; all SQL is ANSI-compatible.

### Repository Pattern
**Decision:** All SQL is isolated in repository classes; services contain only business logic.  
**Benefit:** Easy to swap storage layer; services are fully unit-testable without a DB.

### Idempotency via DB column
**Decision:** Idempotency for advance payout is enforced at the DB level (`WHERE advance_paid=0`) rather than application-level de-duplication.  
**Benefit:** Safe even under concurrent calls; no risk of race conditions introducing double payment.

### Payout Transaction Log
**Decision:** Every payout attempt (advance, final, recovery) is logged as a transaction row before the gateway call.  
**Benefit:** Audit trail; failed payments are recoverable; no silent data loss.

### Wallet for withdrawable balance
**Decision:** A separate `user_wallets` table holds the spendable balance (credited only after a successful or recovered payout).  
**Benefit:** Clean separation between "earned" (from reconciliation) and "withdrawable" (confirmed received), enabling proper clawback accounting.

### Payment Gateway as a seam
**Decision:** Gateway is behind `_simulate_payment_gateway()`, returning `(success, reason)`.  
**Benefit:** Drop in real Razorpay/Stripe SDK with one change; all retry/failure logic stays in service layer.
