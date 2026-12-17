# TRADEX PRO — Database Design

> **Phase:** 4 (Implemented & Verified — awaiting Phase 4 approval)
> **Default Storage:** SQLite (WAL mode, zero setup) | **Optional:** PostgreSQL via `docker-compose.yml` | **Tick Archive:** Parquet

---

## 1. Storage & Precision Rules

1. **Zero Floating-Point Money (`ExactDecimal`):** Every price, quantity, fee, cash balance, P&L, margin requirement, and ledger amount uses `storage.db.ExactDecimal` (`TypeDecorator[Decimal]`): native `NUMERIC(20, 8)` on PostgreSQL and exact decimal string (`VARCHAR(36)`) on SQLite so SQLite's `NUMERIC` affinity never coerces fractional amounts into IEEE-754 `REAL` floats. Passing a `float` raises `TypeError`.
2. **Referential Integrity & Concurrency:** `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and `PRAGMA busy_timeout = 5000` are enforced on every SQLite connection in `storage/db.py`.
3. **Migrations:** Managed via **Alembic** (`alembic.ini`, `storage/migrations/env.py`, initial migration `2d6a54ac8d74_initial_schema.py` verified via `alembic upgrade head`).
4. **Financial Locking & Transactions:** `transaction_scope(..., immediate_lock=True)` executes `BEGIN IMMEDIATE` on SQLite around order submission, cancellation, registration, and ledger settlement. All 19 core/extended tables plus `refresh_tokens` (20 tables total) are implemented in `storage/models.py`.

---

## 2. Entity-Relationship Diagram (All 19 Core/Extended Entities)

```mermaid
erDiagram
    USERS ||--o{ PARTICIPANTS : owns
    USERS ||--o{ AUDIT_LOGS : generates
    MARKETS ||--o{ EXCHANGES : contains
    EXCHANGES ||--o{ INSTRUMENTS : lists
    PARTICIPANTS ||--o{ ACCOUNTS : holds
    PARTICIPANTS ||--o{ ORDERS : submits
    PARTICIPANTS ||--o{ STRATEGY_CONFIGURATIONS : configures
    ACCOUNTS ||--o{ POSITIONS : tracks
    ACCOUNTS ||--o{ LEDGER_ENTRIES : records
    ACCOUNTS ||--o{ RISK_EVENTS : triggers
    INSTRUMENTS ||--o{ ORDERS : traded_in
    INSTRUMENTS ||--o{ TRADES : settled_for
    INSTRUMENTS ||--o{ POSITIONS : held_in
    INSTRUMENTS ||--o{ ORDER_BOOK_EVENTS : emits
    INSTRUMENTS ||--o{ MARKET_DATA : quotes
    INSTRUMENTS ||--o{ SURVEILLANCE_ALERTS : flagged_on
    ORDERS ||--o{ TRADES : matches_as_maker_or_taker
    STRATEGY_CONFIGURATIONS ||--o{ BACKTEST_RUNS : executes
    BACKTEST_RUNS ||--o{ BACKTEST_TRADES : produces
    PARTICIPANTS ||--o{ SURVEILLANCE_ALERTS : suspected_in
```

---

## 3. Normalized Table Catalog (19 Entities)

| # | Entity / Table | Primary Purpose | Key Columns & Constraints | Key Indexes |
| :-: | :--- | :--- | :--- | :--- |
| 1 | `users` | Auth identity & RBAC | `id (UUID PK)`, `email (UNIQUE)`, `username (UNIQUE)`, `password_hash`, `role (USER\|ADMIN)`, `is_active`, `created_at` | `ix_users_email`, `ix_users_username` |
| 2 | `participants` | Human or algorithmic trading entity | `id (UUID PK)`, `user_id (FK users, nullable for system agents)`, `participant_type (HUMAN\|AGENT)`, `agent_kind`, `display_name`, `stp_policy`, `created_at` | `ix_participants_user_id` |
| 3 | `markets` | Market profile (India / US / Sim) | `id (UUID PK)`, `code (UNIQUE: IN, US, SIM)`, `name`, `currency (INR\|USD)`, `timezone`, `calendar_config_json` | `ix_markets_code` |
| 4 | `exchanges` | Exchange venue & rulebook | `id (UUID PK)`, `market_id (FK markets)`, `code (UNIQUE: NSE, BSE, NASDAQ, SIMX)`, `maker_fee_bps (NUMERIC)`, `taker_fee_bps (NUMERIC)`, `session_rules_json` | `ix_exchanges_market_id` |
| 5 | `instruments` | Tradeable symbols & tick/lot rules | `id (UUID PK)`, `exchange_id (FK exchanges)`, `symbol (UNIQUE per exchange)`, `currency`, `tick_size (NUMERIC)`, `lot_size (NUMERIC)`, `price_band_pct (NUMERIC)`, `is_halted`, `data_source_label` | `uq_instruments_exch_sym` |
| 6 | `orders` | Persistent order state & lifecycle | `id (UUID PK)`, `idempotency_key (UNIQUE per participant)`, `participant_id (FK)`, `account_id (FK)`, `instrument_id (FK)`, `side`, `order_type`, `tif`, `status`, `price (NUMERIC)`, `stop_price (NUMERIC)`, `qty (NUMERIC)`, `display_qty (NUMERIC)`, `filled_qty (NUMERIC)`, `sequence_number (BIGINT)`, `created_at`, `updated_at` | `uq_orders_part_idem`, `ix_orders_acct_status`, `ix_orders_inst_seq` |
| 7 | `trades` | Executed trade tape | `id (UUID PK)`, `instrument_id (FK)`, `maker_order_id (FK orders)`, `taker_order_id (FK orders)`, `buyer_participant_id (FK)`, `seller_participant_id (FK)`, `price (NUMERIC)`, `qty (NUMERIC)`, `maker_fee (NUMERIC)`, `taker_fee (NUMERIC)`, `sequence_number (BIGINT)`, `executed_at` | `ix_trades_inst_seq`, `ix_trades_executed_at` |
| 8 | `order_book_events` | Immutable event-sourced engine log | `id (UUID PK)`, `stream_id`, `sequence_number (BIGINT)`, `instrument_id (FK)`, `event_type`, `entity_id`, `related_order_ids_json`, `payload_json`, `timestamp_ns (BIGINT)` | `uq_obe_stream_seq`, `ix_obe_inst_seq` |
| 9 | `accounts` | Currency-segregated cash & margin | `id (UUID PK)`, `participant_id (FK)`, `market_id (FK)`, `currency (INR\|USD)`, `cash_balance (NUMERIC)`, `reserved_cash (NUMERIC)`, `margin_used (NUMERIC)`, `is_margin_enabled`, `updated_at` | `uq_accounts_part_mkt_curr` |
| 10 | `positions` | Per-account instrument holdings | `id (UUID PK)`, `account_id (FK)`, `instrument_id (FK)`, `qty (NUMERIC)`, `reserved_qty (NUMERIC)`, `avg_cost (NUMERIC)`, `realized_pnl (NUMERIC)`, `updated_at` | `uq_positions_acct_inst` |
| 11 | `ledger_entries` | Immutable double-entry accounting log | `id (UUID PK)`, `tx_group_id (UUID)`, `account_id (FK)`, `entry_type (TRADE\|FEE\|REBATE\|DEPOSIT\|ADJUSTMENT\|MARGIN)`, `ledger_account (CASH\|RESERVED\|POSITION_COST\|FEES\|PNL\|CAPITAL)`, `debit (NUMERIC)`, `credit (NUMERIC)`, `currency`, `reference_id`, `created_at` | `ix_ledger_tx_group`, `ix_ledger_acct_created` |
| 12 | `risk_events` | Pre-trade blocks, margin calls, breaches | `id (UUID PK)`, `account_id (FK)`, `participant_id (FK)`, `instrument_id (FK, nullable)`, `rule_name`, `severity`, `action_taken`, `details_json`, `created_at` | `ix_risk_acct_created` |
| 13 | `strategy_configurations` | User/built-in strategy definitions | `id (UUID PK)`, `user_id (FK)`, `name`, `strategy_type (BUILTIN\|SANDBOXED_USER)`, `code_or_module`, `params_json`, `resource_limits_json`, `created_at` | `ix_strat_user_id` |
| 14 | `backtest_runs` | Backtest job metadata & summary metrics | `id (UUID PK)`, `strategy_id (FK)`, `user_id (FK)`, `status`, `data_source_label`, `seed`, `start_ts`, `end_ts`, `config_json`, `metrics_json`, `report_path`, `created_at` | `ix_bt_user_created` |
| 15 | `backtest_trades` | Trade blotter produced by a backtest | `id (UUID PK)`, `backtest_run_id (FK)`, `symbol`, `side`, `qty (NUMERIC)`, `price (NUMERIC)`, `slippage (NUMERIC)`, `fee (NUMERIC)`, `pnl (NUMERIC)`, `executed_at` | `ix_bt_trades_run_id` |
| 16 | `market_data` | OHLCV / tick metadata & source tags | `id (UUID PK)`, `instrument_id (FK)`, `timeframe`, `timestamp`, `open/high/low/close/volume (NUMERIC)`, `data_source (SIMULATED\|HISTORICAL\|DELAYED\|SAMPLE\|SYNTHETIC)` | `uq_md_inst_tf_ts` |
| 17 | `simulation_events` | Simulation clock, shocks, halts, seeds | `id (UUID PK)`, `sim_run_id (UUID)`, `sequence_number (BIGINT)`, `event_type`, `seed`, `payload_json`, `created_at` | `uq_sim_run_seq` |
| 18 | `surveillance_alerts` | [Extended] Manipulation detection alerts | `id (UUID PK)`, `participant_id (FK)`, `instrument_id (FK)`, `alert_type`, `rule_name`, `severity`, `status (OPEN\|INVESTIGATING\|DISMISSED\|CONFIRMED)`, `evidence_json`, `detected_at` | `ix_surv_status_sev` |
| 19 | `audit_logs` | Security & admin immutable audit trail | `id (UUID PK)`, `actor_user_id (FK, nullable)`, `action`, `resource_type`, `resource_id`, `ip_address`, `outcome`, `metadata_json`, `created_at` | `ix_audit_actor_created` |

---

## 4. Double-Entry Invariant

For every `tx_group_id` in `ledger_entries`, per currency:
$$\sum \text{debit} = \sum \text{credit}$$
Enforced in `accounts/ledger.py` before committing the transaction and verified continuously by the reconciliation test suite.

---

## 5. Backup, Recovery & Parquet Offloading

- **SQLite Backup (`scripts/backup_db.py`):** Implemented online backup using `sqlite3.Connection.backup()`, safe under WAL mode without interrupting concurrent readers.
- **Event Replay Recovery:** If DB projection tables (`positions`, `orders`) require verification, `order_book_events` + `ledger_entries` form an immutable source of truth.
- **Parquet Tick Archive:** High-frequency L2/L3 simulation snapshots and historical replay bars are stored as columnar `.parquet` files in `storage/parquet/` with explicit `data_source` metadata columns.
