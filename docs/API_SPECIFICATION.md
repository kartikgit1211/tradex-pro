# TRADEX PRO — API Specification

> **Phase:** 4 (Implemented & Verified — awaiting Phase 4 approval)
> **Base Path:** `/api/v1` | **OpenAPI Docs:** `/api/v1/docs` & `/api/v1/openapi.json`

---

## 1. Security, Auth & Conventions

- **Authentication:** `Authorization: Bearer <JWT_ACCESS_TOKEN>` (short-lived, e.g., 15 min) + HTTP-only / rotating refresh token endpoint (`POST /api/v1/auth/refresh` with token family revocation on reuse).
- **Password Hashing:** `argon2-cffi` (Argon2id) primary.
- **RBAC & Ownership:** Roles `USER` and `ADMIN`. Every user-scoped resource (`/orders`, `/accounts`, `/positions`, `/backtests`, `/strategies`) verifies `resource.user_id == current_user.id` unless `current_user.role == ADMIN`.
- **Rate Limiting:** Per-IP & per-user sliding window limiter on auth, order entry, and backtest triggers (`429 Too Many Requests` + `Retry-After`).
- **Idempotency:** Order creation requires `Idempotency-Key` header (or field).
- **Money Format:** Monetary/quantity JSON fields serialized as **decimal strings** (e.g., `"1523.50"`) alongside optional integer tick fields, never imprecise floats.
- **Pagination:** Cursor or `?limit=50&offset=0` returning `{ "items": [...], "total": int, "limit": int, "offset": int }`.
- **Standard Error Envelope:**
```json
{
  "error": {
    "code": "RISK_INSUFFICIENT_BUYING_POWER",
    "message": "Available cash 5000.00 is below required 12500.00",
    "request_id": "req_01J...",
    "details": {}
  }
}
```

---

## 2. REST Endpoints (`/api/v1`)

### 2.1 Auth & Health
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Liveness, DB check, active simulation state |
| `POST` | `/auth/register` | Public | Create `USER` account + initial virtual demo account |
| `POST` | `/auth/login` | Public | Issue JWT access + rotating refresh token |
| `POST` | `/auth/refresh` | Refresh | Rotate refresh token & issue new access token |
| `POST` | `/auth/logout` | Bearer | Revoke current refresh token family + audit log |
| `GET` | `/auth/me` | Bearer | Current user profile & roles |

### 2.2 Markets, Instruments & Order Book
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/markets` | Bearer | List configured markets/exchanges (`data_source` labeled) |
| `GET` | `/instruments` | Bearer | List symbols, tick/lot sizes, halt state, price bands |
| `GET` | `/instruments/{symbol}/book` | Bearer | L1/L2/L3 snapshot (`?depth=20&level=L2`) |
| `GET` | `/instruments/{symbol}/trades` | Bearer | Recent time & sales (`limit`, `offset`) |
| `GET` | `/instruments/{symbol}/candles` | Bearer | OHLCV bars (`?timeframe=1m&limit=500`) tagged with `data_source` |

### 2.3 Orders & Executions
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/orders` | Bearer | Submit order (`Idempotency-Key`, pre-trade risk -> matching engine) |
| `GET` | `/orders` | Bearer | List own orders (filter by `status`, `symbol`) |
| `GET` | `/orders/{order_id}` | Bearer | Get single order (ownership enforced) |
| `PATCH` | `/orders/{order_id}` | Bearer | Amend price/qty per exchange priority rules |
| `DELETE` | `/orders/{order_id}` | Bearer | Cancel open/partially filled order |
| `GET` | `/executions` | Bearer | User's fills/executions with maker/taker role & fees |

### 2.4 Accounts, Ledger & Risk
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/accounts` | Bearer | Accounts segregated by market/currency (INR/USD) |
| `GET` | `/accounts/{account_id}/positions` | Bearer | Positions, avg cost, realized/unrealized P&L |
| `GET` | `/accounts/{account_id}/ledger` | Bearer | Double-entry ledger history (paginated) |
| `GET` | `/accounts/{account_id}/export` | Bearer | CSV export (`?type=trades\|holdings\|transactions`) |
| `GET` | `/risk/summary` | Bearer | Volatility, drawdown, exposure, concentration, risk events |
| `PUT` | `/risk/limits` | Bearer | Update user-configurable limits (bounded by admin max) |

### 2.5 Simulation Control
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/simulation/status` | Bearer | Running/paused state, speed multiplier, seed, scenario, sim time |
| `POST` | `/simulation/control` | Bearer/Admin | `play`, `pause`, `step`, `set_speed`, `reset` (with seed & scenario) |
| `GET` | `/simulation/scenarios` | Bearer | List available scenarios (`normal`, `high_vol`, `flash_crash`, `liquidity_crisis`, `news_shock`) |

### 2.6 Strategies & Backtesting Lab
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/strategies` | Bearer | List built-in & user's saved strategies |
| `POST` | `/strategies` | Bearer | Save strategy config / sandboxed user strategy code (AST validated) |
| `POST` | `/strategies/{id}/start` | Bearer | Launch live sandboxed strategy runner |
| `POST` | `/strategies/{id}/stop` | Bearer | Stop running strategy & cancel open orders if requested |
| `POST` | `/backtests` | Bearer | Run backtest / parameter sweep / walk-forward job |
| `GET` | `/backtests/{id}` | Bearer | Metrics, equity curve, drawdown, blotter, overfitting warnings |
| `GET` | `/backtests/{id}/report` | Bearer | Download HTML (and PDF where supported) report |

### 2.7 Extended Endpoints (Phase 8 Only)
- `/api/v1/surveillance/alerts` (search, filter, update investigation status)
- `/api/v1/alerts` (price alerts & notifications)
- `/api/v1/admin/*` (users, global risk limits, halts, fee schedules, audit logs, system health — strictly `ADMIN` role)

---

## 3. WebSocket Channels

| Channel | Auth | Streams |
| :--- | :--- | :--- |
| `/ws/v1/market/{symbol}` | Query/Header JWT or First-Message Auth | `book_l2` delta/snapshot, `trade`, `ticker_l1`, `sim_status` |
| `/ws/v1/private` | Mandatory JWT Auth | `order_update`, `fill`, `account_update`, `risk_alert`, `strategy_log`, `notification` |

**Reliability Protocol:**
- Server sends `ping` heartbeat every `15s`; client replies `pong` (timeout `45s` closes cleanly).
- Every market message includes `sequence_number`. If client detects a gap (`msg.seq != last_seq + 1`), client requests a fresh REST snapshot (`/instruments/{symbol}/book`) and resumes.

## 4. Phase 4 Implementation Notes & Demo Credentials

- **Implemented Routers:** `api/routers/auth.py`, `markets.py`, `orders.py`, `accounts.py`, `simulation.py`, and `ws_routes.py`, mounted by `api/app.py` (`create_app`).
- **Implemented Security Controls:**
  - `argon2-cffi` password hashing (`api/security.py`).
  - JWT access tokens (`15m` default) + rotating refresh tokens tracked in `refresh_tokens`; reuse of any previously rotated refresh token commits immediate revocation of the entire `family_id` before returning `401 REFRESH_TOKEN_REUSE`.
  - Strict ownership enforcement on orders, accounts, positions, ledger, CSV exports, and risk limits (`403 FORBIDDEN` on cross-user access unless `ADMIN`); `/api/v1/admin/audit-logs` restricted to `ADMIN`.
  - Sliding-window per-IP rate limiting (`429` + `Retry-After`), `X-Request-ID` + structured JSON logging, and float-rejecting Pydantic v2 validators (`422 VALIDATION_ERROR`).
- **Demo Seed (`python -m scripts.seed_demo [--reset]`):**
  - Seeds `IN` (`NSE`: `RELIANCE`, `TCS`, `INFY`, `HDFCBANK`, `SBIN`, INR) and `US` (`NASDAQ`: `AAPL`, `MSFT`, `NVDA`, `TSLA`, `JPM`, USD) labeled `SYNTHETIC`, plus `demo / DemoPass123!` (`USER`, INR 1,000,000 + USD 25,000) and `admin / AdminPass123!` (`ADMIN`).
- **Not Yet Implemented (Deferred to Later Phases):**
  - `/api/v1/strategies*` & `/api/v1/backtests*` -> Phase 6
  - `/api/v1/surveillance/*`, `/api/v1/alerts*`, full admin controls -> Phase 8
