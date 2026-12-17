# TRADEX PRO — Research-Grade Electronic Trading Simulator

**TRADEX PRO** is a modular, research-grade electronic exchange simulator built as a capstone/major academic project. It combines a standalone deterministic central limit order book (`engine/`), double-entry decimal accounting and pre-trade risk engine (`accounts/`, `risk/`), correlated agent-based market simulation (`simulation/`, `agents/`), isolated user-strategy execution (`strategies/`, `backtest/`), market surveillance & multi-market INR/USD calendars (`surveillance/`, `market_data/`), time-aware ML analytics (`ml/`), and a real-time dark-mode FastAPI + React trading terminal (`api/`, `frontend/`).

> **Important Notices**
> - **Virtual Money Only:** No real brokerage or exchange connectivity exists. Every order executes against simulated books with virtual INR/USD balances.
> - **Strict Data Attribution:** All views tag data explicitly as `SIMULATED`, `SYNTHETIC`, `HISTORICAL`, `DELAYED`, or `SAMPLE`. Fallback datasets are never presented as live quotes.
> - **Experimental Research Disclaimer:** Surveillance benchmarks use synthetic manipulative agents for evaluation and do not constitute legal or regulatory conclusions. Time-aware ML outputs include uncertainty metrics and do not constitute financial advice.

---

## Architecture & Repository Layout

```text
tradex-pro/
  engine/         # Standalone FIFO matching engine, FSM, STP, events, snapshots (0 external deps)
  accounts/       # Decimal-only double-entry ledger, maker/taker fees, positions, CSV export
  risk/           # Pre-trade limits, price bands, margin calls, liquidation, exposure analytics
  simulation/     # GBM/Heston/Merton, Cholesky, Poisson/Hawkes arrivals, auctions & halts
  agents/         # Noise, Avellaneda-Stoikov MM, Momentum, MeanReversion, Informed, TWAP/VWAP/IS
  market_data/    # Bar CSV/Parquet loaders, India/US profiles & FX guard, free-tier adapters, news
  strategies/     # Strategy SDK, 13 built-in strategies, AST + isolated subprocess sandbox (Rule 9)
  backtest/       # Causal fill/slippage/impact model, metrics, sweeps, walk-forward, HTML/PDF reports
  surveillance/   # Spoofing, layering, wash trading, quote stuffing, momentum ignition + benchmark
  ml/             # Causal feature matrix + Logistic Regression / Random Forest / Gradient Boosting
  storage/        # SQLAlchemy 2.0 models, ExactDecimal NUMERIC columns, Alembic migrations
  api/            # Versioned FastAPI REST (/api/v1) + WebSockets, Argon2id, JWT + rotating refresh
  frontend/       # React 18, TypeScript, Vite, Tailwind CSS, TradingView Lightweight Charts
  tests/          # Unit, property (Hypothesis), accounting, security, integration & E2E tests
  benchmarks/     # pytest-benchmark throughput/latency harness (10k / 100k / 1M orders)
  notebooks/      # Executed stylized-facts validation notebook
  docs/           # Architecture, design, math, database, API, security & deployment docs
```

---

## Quickstart (Zero-Setup Local SQLite)

### 1. Backend
```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux:       source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
alembic upgrade head
python -m scripts.seed_demo
uvicorn api.app:create_app --factory --host 127.0.0.1 --port 8000
```
OpenAPI docs are served at `http://127.0.0.1:8000/api/v1/docs`.

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173` and sign in with demo accounts seeded by `scripts/seed_demo.py`:
- **Trader (`USER`):** `demo` / `DemoPass123!`
- **Admin (`ADMIN`):** `admin` / `AdminPass123!`

### 3. Docker Compose
```bash
cp .env.example .env
# Edit .env and set a strong random JWT_SECRET_KEY
docker compose up --build -d
```
For PostgreSQL instead of SQLite, configure `DATABASE_URL` and start with `--profile postgres`.

---

## Verification Commands

```bash
# Backend lint, strict typecheck, tests & coverage
ruff check engine simulation agents risk accounts storage api market_data strategies backtest surveillance ml scripts tests
mypy engine simulation agents risk accounts storage api market_data strategies backtest surveillance ml scripts/generate_synthetic_bars.py scripts/profile_hotspots.py
pytest tests --cov --cov-report=term-missing -v

# Matching engine benchmarks & cProfile hotspots
python -m scripts.run_phase1_benchmarks
python -m scripts.profile_hotspots

# Frontend typecheck, unit/component tests & production build
cd frontend
npm run typecheck
npm test
npm run build
```
