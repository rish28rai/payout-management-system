"""
Database Schema - SQLite (easily swappable to PostgreSQL/MySQL)
All tables, indexes, and relationships defined here.
"""

SCHEMA_SQL = """
-- Users table
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Sales table
CREATE TABLE IF NOT EXISTS sales (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    brand TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected
    earning REAL NOT NULL CHECK(earning >= 0),
    advance_paid REAL NOT NULL DEFAULT 0.0,
    advance_paid_at TIMESTAMP,
    reconciled_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

-- Payout transactions table
CREATE TABLE IF NOT EXISTS payout_transactions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    type TEXT NOT NULL,          -- advance | final | recovery
    amount REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | completed | failed | cancelled | rejected
    initiated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP,
    failed_at TIMESTAMP,
    failure_reason TEXT,
    related_sale_ids TEXT,       -- JSON array of sale IDs involved
    FOREIGN KEY (user_id) REFERENCES users(id)
);

-- User wallet / withdrawable balance
CREATE TABLE IF NOT EXISTS user_wallets (
    user_id TEXT PRIMARY KEY,
    withdrawable_balance REAL NOT NULL DEFAULT 0.0,
    last_withdrawal_at TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_sales_user_id ON sales(user_id);
CREATE INDEX IF NOT EXISTS idx_sales_status ON sales(status);
CREATE INDEX IF NOT EXISTS idx_payout_transactions_user_id ON payout_transactions(user_id);
CREATE INDEX IF NOT EXISTS idx_payout_transactions_status ON payout_transactions(status);
"""
