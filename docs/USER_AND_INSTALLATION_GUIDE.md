# TRADEX PRO — Installation Guide, User Manual & Screenshot Guide

This document provides step-by-step installation instructions, a complete operator user manual for all implemented workspaces in TRADEX PRO, and a structured screenshot capture guide for academic project reports and viva presentations.

---

## 1. Installation Guide

### 1.1 Prerequisites
- **Operating System:** Windows 10/11, macOS, or Linux (tested on Windows 11 with 12 logical CPUs).
- **Python:** Python `3.11` or `3.12+` (verified on Python `3.12.4`).
- **Node.js & npm:** Node.js `20+` LTS (verified on `v26.15.0`) for building/running the React terminal.
- **Optional:** Docker & Docker Compose (for containerized deployment), PostgreSQL 16+ (optional profile; SQLite in WAL mode is used by default with zero setup).

### 1.2 Local Setup (Zero-Setup SQLite + Vite)
1. **Create and activate a virtual environment, then install pinned packages:**
   ```bash
   cd tradex-pro
   python -m venv .venv
   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
   # macOS/Linux:       source .venv/bin/activate
   pip install --upgrade pip
   pip install -e ".[dev]"
   ```
2. **Configure environment variables (`.env`):**
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and replace `JWT_SECRET_KEY` with a strong random 64-character hex string. Never commit `.env`.
3. **Run Alembic database migrations and seed deterministic demo data:**
   ```bash
   alembic upgrade head
   python -m scripts.seed_demo
   python -m scripts.generate_synthetic_bars --bars 120 --seed 42
   ```
   This initializes the SQLite database (`storage/tradex_pro.db`) in WAL mode with 20+ normalized tables, seeded India (`INR`) and US (`USD`) instruments (`RELIANCE`, `TCS`, `INFY`, `HDFCBANK`, `SBIN`, `AAPL`, `MSFT`, `NVDA`, `TSLA`, `JPM`), demo `USER` (`demo` / `DemoPass123!`) and `ADMIN` (`admin` / `AdminPass123!`) accounts, initial resting book liquidity, and synthetic historical CSV/Parquet datasets under `storage/datasets/`.
4. **Start the FastAPI backend:**
   ```bash
   uvicorn api.app:create_app --factory --host 127.0.0.1 --port 8000
   ```
   Interactive OpenAPI documentation is available at `http://127.0.0.1:8000/api/v1/docs`.
5. **Install frontend packages and launch the React terminal:**
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
   Access the UI at `http://localhost:5173`. Vite proxies `/api/*` and `/ws/*` to `http://127.0.0.1:8000`.

### 1.3 Docker Compose Setup
```bash
cp .env.example .env
# Set a strong JWT_SECRET_KEY inside .env
docker compose up --build -d
```
- Frontend is exposed on port `3000` (Nginx SPA + API/WS reverse proxy).
- Backend is exposed on port `8000`.
- Optional PostgreSQL can be enabled via `docker compose --profile postgres up --build -d`.

---

## 2. User Manual

> Every panel displays an explicit attribution badge (`SIMULATED`, `SYNTHETIC`, `VIRTUAL`, `DELAYED`, or `SAMPLE`). All trades use virtual money inside the local simulated matching engine.

### 2.1 Authentication (`AuthView`)
- **Sign In:** Use `demo` / `DemoPass123!` (`USER`) or `admin` / `AdminPass123!` (`ADMIN`). Access and refresh JWTs rotate automatically when expired.
- **Register:** Creates a new `USER`, paired `HUMAN` participant, segregated `IN` (`Rs 10,00,000 INR`) and `US` (`$25,000 USD`) virtual cash accounts, and posts double-entry `DEPOSIT` ledger entries.

### 2.2 Header Controls, Simulation Bar & KPI Widgets
- **Symbol Selector:** Switches the active instrument (`RELIANCE`, `TCS`, `INFY`, `HDFCBANK`, `SBIN`, `AAPL`, `MSFT`, `NVDA`, `TSLA`, `JPM`). Currency (`INR` vs. `USD`) switches automatically in the Order Entry Ticket.
- **Simulation Toolbar:** Click **Play** / **Pause**, advance deterministically via **Step**, change **Speed** (`0.5x`, `1x`, `2x`, `5x`), set a deterministic **Seed**, pick a **Scenario** (`Normal`, `High Volatility`, `Flash Crash`, `Liquidity Drought`, `News Shock`), and click **Reset** to replay from a clean state.
- **Dashboard Widgets:** Summarizes active quote (`Bid`/`Ask`/`Spread`/`Last`), segregated India (`INR`) and US (`USD`) equity & buying power, and current market regime + step counter.

### 2.3 Trading Terminal Workspace
- **Order Book (`OrderBookViews`):** Switch between `L1` (top-of-book & imbalance bar), `L2` (aggregated click-to-fill ladder), `L3` (individual resting FIFO orders with participant/order IDs), `Depth` (cumulative SVG depth curve), and `Heatmap` (12-frame liquidity intensity grid).
- **Candlestick Chart (`CandlestickChart`):** Toggle `VWAP`, `EMA 12/26`, `BB(20,2)`, and the `RSI(14)` oscillator sub-pane.
- **Order Entry Ticket (`OrderEntryTicket`):** Select `BUY`/`SELL`, order type (`LIMIT`, `MARKET`, `POST_ONLY`, `ICEBERG`, `STOP`, `STOP_LIMIT`), TIF (`GTC`, `IOC`, `FOK`, `DAY`), quantity, and price. Clicking any L2 price level auto-populates the limit price. Submitting attaches a unique `Idempotency-Key`.
- **Bottom Dock Tabs:**
  - **Open Orders:** Modify quantity/price inline (`Amend`) or cancel active orders (`Cancel`).
  - **Order History:** Filter submitted orders across all lifecycle statuses (`OPEN`, `PARTIALLY_FILLED`, `FILLED`, `CANCELLED`, `REJECTED`).
  - **Executions:** Inspect matched fills (`seq`, price, qty, maker/taker order IDs).
  - **Ledger & CSV:** View balanced double-entry debit/credit postings per account and export CSVs (`trades`, `holdings`, `transactions`).

### 2.4 Risk Analytics & Settings Workspaces
- **Risk Analytics:** Displays real-time gross/net exposure, leverage, HHI concentration, exposure utilization bars vs. configured limits, and recent risk breach alerts.
- **Settings & Limits:** Edit per-account risk thresholds (`max_order_qty`, `max_order_notional`, `max_position_qty`, `max_gross_exposure`, `price_band_pct`, `max_orders_per_window`), bounded strictly by admin maximum ceilings.

### 2.5 Strategy Console & Backtesting Lab Workspace
- **Strategy Console:** Create either `BUILTIN` (13 classic & execution algorithms) or custom `SANDBOXED_USER` Python strategies (validated via AST and executed inside an isolated `-I -B` subprocess). Use **Start**, **Step**, and **Stop** to track live virtual P&L, equity, position, and execution logs.
- **Backtesting Lab:** Run causal historical/synthetic backtests (`bar_execution_delay >= 1` bar, square-root impact, slippage, partial-fill caps). Inspect the SVG equity curve, 16 quantitative metrics, trade blotter, and open the downloadable self-contained dark HTML tear sheet.

### 2.6 Extended & Stretch Workspaces (`Surveillance`, `Alerts & Markets`, `Admin`, `Stretch Lab`)
- **Surveillance (`ADMIN`):** Scan live engine events or run the synthetic manipulation benchmark (`Run Synthetic Evaluation`), filter alerts by type/severity/status, view evidence payloads, and append timestamped investigation notes.
- **Alerts & Markets:** View India (`Asia/Kolkata`, `NSE`/`BSE`) & US (`America/New_York`, `NYSE`/`NASDAQ`) session clocks/holidays, compute combined valuations only with explicit FX rates + UTC timestamps, and configure live mark price alerts.
- **Admin (`ADMIN`):** Monitor system health, toggle per-symbol trading halts, update NSE/NASDAQ maker/taker fees, manage user activation status, and review the immutable security audit log.
- **Stretch Lab:** Inspect free-tier adapter health (`SAMPLE` fallback vs. `DELAYED` attribution), view real attributed RSS news or explicit `UNAVAILABLE` fallback, and train chronological zero-shuffle ML direction models (`logistic_regression`, `random_forest`, `gradient_boosting`) with feature importance and Shannon entropy uncertainty.

---

## 3. Screenshot Guide (Recommended Captures for Project Report / Viva)

| Capture # | Screen / Workspace | Recommended Setup State Before Capture | Key Visual Elements to Highlight in Caption |
| :-: | :--- | :--- | :--- |
| 1 | **Authentication Screen** | Initial `/` load before login | `TRADEX PRO` branding, Sign In / Register tabs, virtual-money disclaimer |
| 2 | **Trading Terminal (Full Overview)** | Logged in as `demo`, symbol `AAPL`, simulation stepped 10 times | `SIMULATED · VIRTUAL MONEY` header badge, KPI strip, L2 book, candlesticks + VWAP/EMA/RSI, Order Ticket, Time & Sales |
| 3 | **Order Book L3, Depth & Heatmap** | Click `L3`, `Depth`, and `Heatmap` tabs inside `OrderBookViews` | Individual FIFO order queue IDs (`L3`), bid/ask cumulative SVG walls (`Depth`), multi-step depth grid (`Heatmap`) |
| 4 | **Partial Fill, Open Orders & Amend** | Submit `BUY LIMIT 30` crossing best ask `25 @ 225.01`; click `Amend` | `PARTIALLY_FILLED (filled 25)` banner + inline `Save` / `Cancel` controls |
| 5 | **Segregated Portfolio & Ledger CSV** | Trade settled in `AAPL` (`USD`) + click `Ledger & CSV` dock tab | Separate `IN · INR` and `US · USD` cards, double-entry `DEBIT`/`CREDIT` lines, CSV export buttons |
| 6 | **Risk Analytics & Limit Breach** | Submit an oversized order (`qty=99999`) to trigger risk rejection, open `Risk Analytics` | Utilization progress bar + `MAX_ORDER_QTY` event alert row |
| 7 | **Strategy Console (Rule 9 Sandbox)** | Create & `Start` a safe custom Python `Strategy`, then `Step` once | Live virtual P&L, equity, position, and sandbox execution logs |
| 8 | **Backtest Lab & HTML Report** | Run `sma_crossover` backtest over 120 bars; open HTML tear sheet | 16 quantitative metrics grid, SVG equity curve, self-contained dark HTML chart report with `SYNTHETIC` badge |
| 9 | **Surveillance Dashboard (Admin)** | Logged in as `admin`, run `Run Synthetic Evaluation`, select an alert | Precision/Recall/F1/FPR table, experimental disclaimer banner, evidence JSON + investigation history |
| 10 | **Multi-Market Calendars & FX Guard** | Open `Alerts & Markets`, trigger a price alert, run `Compute FX-Stamped Valuation` | `Asia/Kolkata` & `America/New_York` open/closed status, triggered price alert badge, explicit FX rate + timestamp output |
| 11 | **Admin Control Panel** | Halt `AAPL` cleanly and display audit table | System health cards, `HALTED` badge on `AAPL`, NSE/NASDAQ fee editor, immutable audit logs |
| 12 | **Stretch Lab (ML & News/Provider Health)** | Open `Stretch Lab`, train `random_forest` model | Causal feature importance bars, OOS vs. majority baseline, Shannon entropy `H(p)`, honest `News Unavailable` state |
