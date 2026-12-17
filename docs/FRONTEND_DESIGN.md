# TRADEX PRO — Frontend Dashboard Architecture (Phase 5 Minimal Slice & Phase 7 Full Terminal)

> **Phase:** 7 Complete (Implemented & Verified — awaiting Phase 7 approval)
> **Stack:** React 18, TypeScript 5.7, Vite 6, Tailwind CSS 3.4, TanStack Query 5, Zustand 5, TradingView Lightweight Charts 4.2, Lucide Icons, Vitest 2.1

---

## 1. Phase 5 Delivered Vertical Slice (`frontend/src/`)

- **Auth & Token Refresh (`components/AuthView.tsx`, `lib/apiClient.ts`, `store/useAuthStore.ts`):**
  - Real `POST /api/v1/auth/login` and `POST /api/v1/auth/register` authentication with Zustand + `localStorage` persistence.
  - Automatic transparent refresh-token rotation (`POST /api/v1/auth/refresh`) on `401` and real `POST /api/v1/auth/logout`.
- **Live Order Book Ladder (`components/OrderBookLadder.tsx`):**
  - Displays asks/bids with relative depth bars, spread, last trade price, sequence number, and `SIMULATED` data-source badge. Clicking any price level populates the Order Entry ticket.
- **Order-Entry Ticket, Positions & Simulation Controls (`OrderEntryTicket.tsx`, `PortfolioPanel.tsx`, `TimeAndSales.tsx`, `SimulationToolbar.tsx`):**
  - Full order types (`MARKET`, `LIMIT`, `POST_ONLY`, `ICEBERG`, `STOP`, `STOP_LIMIT`) and TIFs (`GTC`, `IOC`, `FOK`, `DAY`) with `Idempotency-Key`, segregated INR/USD balances, and WebSocket + REST fallback live updates.

---

## 2. Phase 7 Full Trading Terminal Architecture

Phase 7 expands `TradingDashboard.tsx` into a multi-workspace, dark-mode institutional trading terminal wired exclusively to real backend REST and WebSocket endpoints:

1. **Header Navigation & Dashboard Widgets (`DashboardWidgets.tsx`, `SimulationToolbar.tsx`):**
   - Workspace tabs: `Trading Terminal`, `Risk Analytics`, `Strategy & Backtest Lab`, and `Settings & Limits`.
   - Top KPI strip showing live symbol quote (`Bid`/`Ask`/`Spread`/`Last` tagged `SIMULATED`), segregated `India Account (INR)` and `US Account (USD)` equity + buying power + realized P&L cards, and live Simulation Regime + Seed status.
   - Scenario selector supporting `NORMAL`, `HIGH_VOLATILITY`, `FLASH_CRASH`, `LIQUIDITY_DROUGHT`, and `NEWS_SHOCK`.
2. **Chart Technical Indicators (`lib/indicators.ts`, `components/CandlestickChart.tsx`):**
   - Toggleable `VWAP`, `EMA 12/26`, and `BB(20,2)` (Bollinger Bands) overlays plotted cleanly via `lightweight-charts` `LineSeries` on top of deduplicated OHLCV candlesticks.
   - Toggleable `RSI(14)` Wilder oscillator rendered in a dedicated bottom chart pane.
3. **L1 / L2 / L3 Views, Depth Chart & Order-Book Heatmap (`components/OrderBookViews.tsx`):**
   - **`L1`:** Top-of-book best bid/ask, spread, mid-price, last trade price, and bid/ask imbalance gauge.
   - **`L2`:** Interactive click-to-fill price-level depth ladder (`OrderBookLadder`).
   - **`L3`:** Order-by-order FIFO resting queue powered by `GET /api/v1/instruments/{symbol}/book/l3`.
   - **`Depth`:** Responsive cumulative bid/ask liquidity SVG curve around spread.
   - **`Heatmap`:** Rolling 12-sequence price-depth intensity heatmap built live from incoming WebSocket/REST L2 book frames.
4. **Tabbed Terminal Dock (`OpenOrdersTable.tsx`, `ExecutionsTable.tsx`, `LedgerPanel.tsx`):**
   - **Open Orders:** Active `OPEN` / `PARTIALLY_FILLED` orders with inline **Amend** (`PATCH /api/v1/orders/{id}`) and **Cancel** (`DELETE /api/v1/orders/{id}`).
   - **Order History:** All statuses with live status filter.
   - **Executions:** Participant fills from `GET /api/v1/executions` showing maker/taker order IDs and sequence numbers.
   - **Double-Entry Ledger & CSV Export:** Paginated debit/credit ledger viewer (`GET /api/v1/accounts/{id}/ledger`) with authenticated CSV exports (`trades`, `holdings`, `transactions`).
5. **Risk Analytics (`RiskAnalyticsPanel.tsx`):**
   - Account exposure, leverage, HHI concentration, limit utilization bars, and recent `RiskEvent` limit breach alerts via `GET /api/v1/risk/summary`.
6. **Strategy Console & Backtest Lab (`StrategyConsoleAndBacktests.tsx`):**
   - Create `BUILTIN` or `SANDBOXED_USER` Python strategies (`POST /api/v1/strategies`), trigger **Start / Step / Stop** (`POST /api/v1/strategies/{id}/start|step|stop`), monitor live virtual P&L, equity, position, and logs.
   - Launch reproducible `SYNTHETIC` backtests (`POST /api/v1/backtests`), view equity SVG curve, 16 quantitative metrics, trade blotter (`GET /api/v1/backtests/{id}`), and open HTML tear sheets (`GET /api/v1/backtests/{id}/report`).
7. **Settings & Pre-Trade Limits (`SettingsPanel.tsx`):**
   - Edit per-account risk limits (`PUT /api/v1/risk/limits` bounded by admin caps), inspect instrument tick/lot rules, and verify WebSocket/session status.

---

## 3. Known Limitations

1. **Historical Sweep/Walk-Forward Controls in UI:** Library and API support exist for `run_backtest`, HTML reports, and Python research sweeps (`backtest/research.py`), while interactive sweep/walk-forward grid forms are not yet exposed in `StrategyConsoleAndBacktests.tsx` (backtests run single parameter sets from the UI).
2. **E2E Browser Playwright Coverage:** Unit/component behavior and backend routes are tested via Vitest (`jsdom`) + FastAPI `TestClient`; full browser Playwright E2E flows are scoped to Phase 10.

---

## 4. Measured Verification (2026-12-17)

- **TypeScript (`npm run typecheck` -> `tsc --noEmit`):** Passed with 0 errors.
- **Vitest (`npm test` -> `vitest run`):** `Test Files 2 passed (2)`, **`Tests 6 passed (6)`** (`dashboard.test.tsx` 3/3 + `terminal.test.tsx` 3/3 testing VWAP/EMA/BB/RSI math, L1/L2/L3/Depth/Heatmap views, DashboardWidgets, and Amend/History filtering).
- **Production Bundle (`npm run build` -> `tsc -b && vite build`):** Passed (`1650 modules transformed`, `dist/assets/index-DMkrDo1D.js 435.81 kB`).
- **Backend (`ruff`, `mypy`, `pytest --cov`):** `ruff check` clean, `mypy --strict` clean (`64 source files`), **`73 passed, 15 warnings in 33.14s`** (`86%` total branch+statement coverage across 6,457 statements / 1,646 branches).
