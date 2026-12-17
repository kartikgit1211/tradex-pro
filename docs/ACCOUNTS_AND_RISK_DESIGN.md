# TRADEX PRO — Accounts, Double-Entry Ledger & Risk Engine Design

> **Phase:** 2 (Implemented & Verified — awaiting Phase 2 approval)
> **Scope:** Core (Phase 2 deliverable)

---

## 1. Exact Monetary Arithmetic & Precision

- **Zero Floating-Point Money:** `accounts.types.to_decimal()` explicitly raises `FloatMoneyError` (`TypeError`) if any `float` is passed for cash, prices, quantities, fees, rebates, or risk limits.
- **Boundary Quantization:** `ExchangeRules` converts `Decimal` prices and quantities to integer ticks/lots for `MatchingEngine` (`price_to_ticks`, `qty_to_lots`) and converts fill prices/quantities back to `Decimal` (`ticks_to_price`, `lots_to_qty`). Monetary values use `MONEY_QUANT = Decimal("0.00000001")` (`ROUND_HALF_UP`).

---

## 2. Double-Entry Ledger & Accounting Identity

Every financial event (`DEPOSIT`, `WITHDRAWAL`, `ADJUSTMENT`, `RESERVE`, `RELEASE`, `TRADE`, `FEE`, `REBATE`, `LIQUIDATION`) posts balanced `PostingLine`s under a single `tx_group_id` in `accounts/ledger.py`:

| Ledger Account | Normal Side | Tracks |
| :--- | :---: | :--- |
| `CASH` | Debit | Free unreserved cash available |
| `RESERVED_CASH` | Debit | Cash locked by active BUY orders |
| `POSITION_COST` | Debit | Signed exact cost basis of open positions |
| `FEES` | Debit | Cumulative trading fees paid |
| `CAPITAL` | Credit | Net deposits minus withdrawals and adjustments |
| `REALIZED_PNL` | Credit | Cumulative gross realized trading P&L |
| `REBATES` | Credit | Cumulative maker rebates earned |

**Invariants verified by `accounts/reconciliation.py`:**
1. $\sum \text{debit} = \sum \text{credit}$ for every `tx_group_id`.
2. `account.cash_balance == ledger.balance_of(CASH)` and `account.reserved_cash == ledger.balance_of(RESERVED_CASH)`.
3. $\sum \text{pos.cost\_basis} = \text{ledger.balance\_of(POSITION\_COST)}$ (tracked directly on `Position.cost_basis` to eliminate rounding drift on partial closes).
4. `account.total_realized_pnl() == ledger.balance_of(REALIZED_PNL)`, `account.total_fees == ledger.balance_of(FEES)`, `account.total_rebates == ledger.balance_of(REBATES)`.
5. **Portfolio Equity Identity:**
   $$\text{Equity} = \text{CAPITAL} + \text{REALIZED\_PNL} - \text{FEES} + \text{REBATES} + \text{UNREALIZED\_PNL}$$
6. Non-margin accounts strictly disallow negative cash, negative reserved cash, or negative holdings.

---

## 3. Pre-Trade Risk, Margin & Analytics

- **Pre-Trade Checks (`risk/limits.py`):**
  1. Sliding-window order-rate throttle (`ORDER_RATE_THROTTLE`)
  2. Max order quantity (`MAX_ORDER_QTY`)
  3. Max order notional (`MAX_ORDER_NOTIONAL`)
  4. Fat-finger price band around reference price (`PRICE_BAND_FAT_FINGER`)
  5. Holdings check when non-margin/short-disabled (`INSUFFICIENT_HOLDINGS`) and max position (`MAX_POSITION_QTY`)
  6. Buying power / short margin check (`INSUFFICIENT_BUYING_POWER`, `INSUFFICIENT_SHORT_MARGIN`)
  7. Projected gross exposure check (`MAX_GROSS_EXPOSURE`)
  8. User-configurable limits strictly bounded by `admin_max_limits`.
- **Margin & Forced Liquidation (`risk/margin.py`):**
  - `evaluate_margin()` checks `equity < gross_mv * maintenance_margin_ratio`.
  - `plan_forced_liquidation()` sorts open positions deterministically by largest gross market value and generates `MARKET`/`IOC` liquidation intents executed through `OrderRiskGateway` -> `MatchingEngine`.
- **Risk Analytics (`risk/analytics.py`):**
  - Annualized historical volatility (log returns), current & max drawdown %, gross/net exposure, leverage, single-symbol concentration & HHI, and breach alerts (`RiskEvent`).
- **Execution Bridge (`risk/gateway.py`):**
  - `OrderRiskGateway` chains `RiskEngine` -> `AccountManager.reserve_for_order` -> `MatchingEngine.submit_order` -> `AccountManager.settle_fill` / `release_order_reserve`.
- **CSV Export (`accounts/export.py`):**
  - `export_trades_csv`, `export_holdings_csv`, `export_ledger_csv`.

---

## 4. Measured Verification (2026-12-17)

- **Ruff (`ruff check engine accounts risk tests benchmarks scripts`):** Passed (`All checks passed!`)
- **Mypy (`mypy engine accounts risk tests` strict):** Passed (`Success: no issues found in 24 source files`)
- **Pytest (`pytest tests --cov --cov-report=term-missing -v`):** **35 passed in 2.43s** (unit, FSM, Hypothesis engine invariants, Hypothesis accounting reconciliation invariants, risk/margin/liquidation gateway tests).
- **Overall Statement + Branch Coverage (`engine`, `accounts`, `risk`):** **89% total** (`accounts/export.py` 91%, `accounts/ledger.py` 90%, `accounts/types.py` 85%, `accounts/account.py` 84%, `accounts/reconciliation.py` 81%, `risk/gateway.py` 94%, `risk/margin.py` 89%, `risk/limits.py` 85%, `risk/analytics.py` 83%, `engine/` 91%).
