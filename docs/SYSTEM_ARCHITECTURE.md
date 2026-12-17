# TRADEX PRO — System Architecture & Technical Design

> **Phase:** 0 (Planning & Architecture — awaiting approval)
> **Status:** Draft for Phase 0 sign-off. No application code has been written yet.

---

## 1. Stated Assumptions & Observed Environment

Because the `PROJECT PARAMETERS` block was submitted with default placeholders and the prompt specifies proceeding with explicit assumptions when nothing blocks progress:

- **Degree / Department (assumed):** Final-year undergraduate/postgraduate CS or Quantitative Finance major project (e.g., B.Tech CSE / MCA / M.Sc. Finance) requiring viva defense, reproducibility, and zero paid APIs.
- **Time Available (assumed):** 16 weeks (~4 months) total budget, prioritizing **Core** (Phases 1–7, 10, 11) before **Extended** (Phase 8) and gating **Stretch** (Phase 9) behind explicit approval.
- **Hardware & OS (observed + assumed):**
  - **Observed OS:** Windows 11 (`Windows-11-10.0.26300-SP0`), 12 logical processors (`os.cpu_count() == 12`).
  - **Observed Python:** Python `3.12.4` (`C:\Program Files\Python312\python.exe`), `pip 24.0` (clean global environment; no third-party libraries installed yet).
  - **Observed Missing Prerequisites:** `node`, `npm`, `pnpm`, `git`, `docker`, `uv`, and `poetry` were not found on `PATH` or in standard `C:\Program Files\` locations. Node.js 20+ (Phase 5+), Git (version control/CI), and optionally Docker Desktop (Phase 10 container verification) must be installed before those phases.
  - **Assumed RAM:** 16 GB RAM (CIM query was unavailable inside the sandbox).

---

## 2. Technical Feasibility Analysis

| Dimension | Target Scope | Feasibility on Assumed Hardware & Time | Mitigation / Design Choice |
| :--- | :--- | :--- | :--- |
| **Core Matching Engine** | Pure Python 3.12+ with integer ticks, FIFO queues, O(1) lookup, event sourcing | **High.** Well-structured Python with `collections.deque` + `sortedcontainers` / `bisect` + `__slots__` comfortably handles tens of thousands of orders/sec in pure Python; hot paths can be profiled and optionally accelerated via Cython/Numba/C++ port later. | Keep `engine/` decoupled and dependency-free; benchmark honestly at 10k, 100k, and 1M orders without fabricating 100k+ claims. |
| **Accounts, Ledger & Risk** | Double-entry ledger, `Decimal`/integer ticks, pre-trade risk, margin | **High.** Fits naturally into SQLite/PostgreSQL transactions + in-memory pre-trade checks. | All financial quantities stored as integer ticks or `NUMERIC(20, 8)`. Zero float money. |
| **Market Simulation** | 5–20 symbols, GBM/Heston/Merton, Cholesky, Hawkes, 6+ agent classes | **High.** 12 logical cores + NumPy/SciPy handle 5–20 correlated symbols and hundreds of agent ticks/sec easily in 16 GB RAM. | Use seeded `numpy.random.Generator` per simulation run; route 100% of agent orders through the matching engine. |
| **Backend API & Auth** | FastAPI, JWT + refresh rotation, WebSockets, SQLite + Alembic | **High.** SQLite in WAL mode requires zero external DB installation and runs well within 16 GB RAM. | Keep SQLite as default (`DATABASE_URL=sqlite+aiosqlite:///...`); support PostgreSQL via `docker-compose.yml`. |
| **Frontend Terminal** | React, TypeScript, Vite, Tailwind, shadcn/ui, Lightweight Charts | **Medium-High** (requires Node.js 20+ installation). | Deliver **Phase 5 Minimal Dashboard** early as a working vertical slice, then expand in **Phase 7**. |
| **Sandboxed Strategy Execution** | Isolated subprocess execution with CPU/RAM/time/network/import limits | **Medium-High** on Windows. Windows lacks Linux `cgroups`/`seccomp` natively. | Enforce defense-in-depth on Windows (AST import/builtin whitelist + restricted execution environment + isolated worker subprocess with `CREATE_NO_WINDOW`, timeout killer, `psutil`/Job Object memory & CPU limits, disabled socket/network modules), and add Linux `resource.setrlimit` / Docker `--network=none` isolation in container mode. |
| **Time Budget (16 Weeks)** | Core + Extended + Stretch | **Core is solidly feasible in ~11–12 weeks.** Extended fits in ~2 weeks if Core stays on schedule; Stretch is realistic only if Core + Extended finish early. | Strictly follow priority order: `Correctness > Accounting Integrity > Determinism > Security > Tests > Performance > UI Polish > Feature Breadth`. |

---

## 3. High-Level System Architecture & Module Dependency Diagram

TRADEX PRO is structured as a **modular monolith** with strict unidirectional dependencies. The `engine/` package is pure domain logic with **zero** imports from `api/`, `storage/`, `frontend/`, or `market_data/`.

```mermaid
flowchart TD
    UI["frontend/ (React + TypeScript + Lightweight Charts)"]
    API["api/ (FastAPI REST /api/v1 + WebSockets + Auth)"]
    SIM["simulation/ (Clock, Scenarios, Auctions, Halts)"]
    AGENTS["agents/ (Noise, Market Maker, Momentum, Mean-Rev, Informed, TWAP/VWAP)"]
    STRAT["strategies/ (Strategy Base, Built-ins, Sandbox Runner)"]
    BT["backtest/ (Replay Loop, Fill Model, Metrics, Walk-Forward)"]
    RISK["risk/ (Pre-Trade Checks, Margin, Liquidation, Limits)"]
    ACCT["accounts/ (Double-Entry Ledger, Positions, P&L, Reconciliation)"]
    ENGINE["engine/ (Order Book, Matching, Order FSM, Events, Snapshots)"]
    SURV["surveillance/ (Extended: Spoofing, Layering, Wash, Alerts)"]
    MD["market_data/ (Synthetic Generators, CSV/Parquet, Stretch Adapters)"]
    STORE["storage/ (SQLAlchemy Models, Alembic, SQLite/Postgres, Parquet)"]

    UI -->|"HTTPS REST + WSS"| API
    API --> RISK
    API --> ACCT
    API --> ENGINE
    API --> SIM
    API --> BT
    API --> STRAT
    API --> SURV
    API --> STORE

    SIM --> AGENTS
    SIM --> ENGINE
    SIM --> MD
    AGENTS --> RISK
    AGENTS --> ENGINE

    BT --> ENGINE
    BT --> ACCT
    BT --> RISK
    BT --> STRAT
    BT --> MD

    RISK --> ACCT
    RISK --> ENGINE
    ACCT --> STORE
    SURV --> ENGINE
    SURV --> STORE
    MD --> STORE
```

### Clean Boundary Rules
1. `engine/` imports **only** Python standard library modules (`dataclasses`, `decimal`, `enum`, `collections`, `typing`, `uuid`, `time`, `json`). It never touches SQLAlchemy, FastAPI, Pydantic HTTP models, network sockets, or disk I/O directly (persistence adapters in `storage/` consume engine events).
2. `accounts/` and `risk/` depend on `engine/` event/order/trade contracts, never on `api/` or `frontend/`.
3. `agents/` and `strategies/` submit orders **only** through the pre-trade risk gate and `engine/` command interface—never by mutating positions, trades, or prices directly.
4. `market_data/` never sends orders; real/historical quotes are strictly read-only inputs tagged with `DATA_SOURCE` (`SIMULATED`, `HISTORICAL`, `DELAYED`, `SAMPLE`, `SYNTHETIC`).

---

## 4. Event-Driven Architecture & Deterministic Replay Design

Every state transition in TRADEX PRO produces an immutable, ordered domain event.

### 4.1 Event Categories & Envelope
Domain events are partitioned into eight streams:
1. **Exchange Events:** `SessionOpened`, `AuctionStarted`, `AuctionCleared`, `TradingHalted`, `CircuitBreakerTriggered`, `SessionClosed`
2. **Market Events:** `FundamentalTick`, `RegimeChanged`, `NewsShockInjected`, `LiquidityDroughtStarted`
3. **Participant Events:** `ParticipantRegistered`, `AgentSpawned`, `AgentPaused`
4. **Order Events:** `OrderAccepted`, `OrderRejected`, `OrderAmended`, `OrderCancelled`, `OrderExpired`, `StopTriggered`
5. **Trade / Book Events:** `Fill`, `Trade`, `BookUpdate` (L1/L2/L3 deltas)
6. **Account Events:** `CashDeposited`, `CashReserved`, `CashReleased`, `LedgerPosted`, `PositionUpdated`, `MarginCallIssued`, `ForcedLiquidationTriggered`
7. **Risk Events:** `RiskCheckPassed`, `RiskLimitBreached`, `OrderThrottled`
8. **Surveillance Events (Extended):** `SurveillanceAlertRaised`, `AlertStatusChanged`

Every persisted event shares a canonical envelope:
```text
EventEnvelope:
  event_id:        UUIDv4 (or deterministic UUIDv5 derived from run_id + seq in replay mode)
  sequence_number: int (strictly monotonic per engine/simulation stream: 1, 2, 3, ...)
  timestamp_ns:    int (logical simulation clock or UTC monotonic integer nanoseconds)
  stream:          str (exchange | market | participant | order | trade | account | risk | surveillance)
  event_type:      str
  entity_id:       str (order_id, trade_id, account_id, symbol, etc.)
  symbol:          str | None
  causation_id:    str | None (command / parent event ID)
  payload:         dict (canonical JSON; integer ticks / stringified Decimals)
```

### 4.2 Deterministic Replay, Snapshots & Recovery
1. **Command-to-Event Flow:** Commands (`SubmitOrder`, `CancelOrder`, `AmendOrder`, `StepSimulation`) pass idempotency and validation, are assigned the next deterministic `sequence_number`, mutate in-memory state, and emit ordered events.
2. **Event Persistence:** Events are appended in sequence order to `order_book_events` / `simulation_events` (and optionally streamed to Parquet for bulk simulation runs).
3. **Snapshots:** Every $K$ events (configurable, e.g., `K = 10,000`) or on session close, the engine serializes a deterministic `BookSnapshot` (all active orders in FIFO level order, stop book, sequence counter, idempotency cache window, and last trade price/seq).
4. **Recovery & Verification:**
   - **Cold Recovery:** Load latest snapshot at `seq = S`, then replay events with `sequence_number > S` in ascending order through `Engine.apply_event()`.
   - **Replay Determinism Guarantee:** Given identical `(seed, config_json, initial_state, input_commands, code_version)`, all RNG draws (`numpy.random.Generator(PCG64(seed))`), logical timestamps, sequence numbers, and resulting trade tapes are bit-for-bit identical.

```mermaid
sequenceDiagram
    participant C as Client / Agent / Backtest
    participant R as Risk Gate
    participant E as Matching Engine
    participant B as Event Bus
    participant S as Snapshot & Event Store

    C->>R: SubmitOrder(idempotency_key, ...)
    R->>R: Check limits & reserve buying power
    alt Rejected by Risk
        R-->>C: RiskRejected + RiskEvent
    else Approved
        R->>E: ProcessOrder(cmd)
        E->>E: Assign seq++, match FIFO, update book
        E->>B: Emit [OrderAccepted, Fill*, Trade*, BookUpdate]
        B->>S: Persist ordered events (and periodic snapshot)
        B-->>C: Ack + Execution Reports
    end
```

---

## 5. Strategy Execution Sandbox Design (Rule 9)

User-supplied strategy code **never** runs inside the FastAPI or matching engine process.

### 5.1 Isolation Architecture
1. **AST Static Pre-Check (before launch):**
   - Parse strategy source with Python `ast.parse`.
   - Reject prohibited imports (`os`, `sys`, `subprocess`, `socket`, `http`, `urllib`, `requests`, `pathlib`, `shutil`, `ctypes`, `importlib`, `multiprocessing`, `threading`, `pickle`).
   - Reject dangerous builtins/attributes (`eval`, `exec`, `compile`, `open`, `__import__`, `__subclasses__`, `__globals__`, `__builtins__` mutation).
   - Whitelist only safe quantitative modules: `math`, `statistics`, `decimal`, `collections`, `dataclasses`, `typing`, `numpy`, `pandas` (read-only slice), and `strategies.sdk` (`Strategy`, `OrderIntent`, `MarketSnapshot`).
2. **Isolated Subprocess Runner (`strategies/sandbox_runner.py`):**
   - Spawned with `python -I` (isolated mode: ignores `PYTHONPATH` and user site-packages) in an empty temporary working directory with sanitized `env={}` (only minimal system vars needed by Python/NumPy on Windows).
   - Communicates exclusively over **stdin/stdout length-prefixed JSON** (no shared memory, no sockets, no DB connection, no filesystem write access).
   - Network modules (`socket`, `urllib`, etc.) are blocked at import hook level inside the runner as a second layer of defense.
3. **Resource Limits & Watchdogs:**
   - **Wall-clock timeout per callback** (e.g., `on_tick` / `on_order_book` / `on_fill` max `200 ms`; initialization max `2000 ms`) and total run timeout.
   - **Memory cap** (e.g., 256 MB default): enforced via Windows Job Object (`JOB_OBJECT_LIMIT_PROCESS_MEMORY` via `ctypes` Win32 API when available, plus `psutil` RSS watchdog polling) on Windows, and `resource.setrlimit(RLIMIT_AS, ...)` on Linux/Docker.
   - **CPU & output caps:** CPU time quota / process priority `BELOW_NORMAL_PRIORITY_CLASS` on Windows; stdout/stderr log cap (e.g., 1 MB) to prevent log flooding.
   - **Container mode (Docker):** Optional secondary isolation using a dedicated worker container with `--network=none --read-only --memory=256m --cpus=0.5`.
4. **Failure Handling:** Any timeout, OOM, disallowed import, or unhandled exception terminates the subprocess immediately, records a structured `StrategyRunError` without crashing the host server, and cancels open strategy orders if configured.

---

## 6. Full Repository Structure

```text
tradex-pro/
├── engine/                     # Pure matching engine, order FSM, order book, events, snapshots
│   ├── __init__.py
│   ├── types.py                # Price/Qty ticks, Side, OrderType, TIF, STPPolicy, OrderStatus
│   ├── order.py                # Order entity, state transitions, validation
│   ├── book.py                 # PriceLevel FIFO queue, OrderBook (bids/asks/stops), L1/L2/L3
│   ├── matching.py             # Price-time matching, Market/Limit/Stop/Stop-Limit/Iceberg/Post-Only
│   ├── events.py               # Canonical event dataclasses & deterministic sequence counter
│   └── snapshot.py             # Snapshot serialization & deterministic event replay
├── simulation/                 # Multi-asset stochastic simulator, clock, auctions, halts, scenarios
├── agents/                     # Noise, Market Maker (Avellaneda-Stoikov), Momentum, Mean-Rev, Informed, TWAP/VWAP
├── risk/                       # Pre-trade checks, price bands, throttles, margin, liquidation, analytics
├── accounts/                   # Double-entry ledger, positions, P&L, fees/rebates, reconciliation, CSV export
├── market_data/                # Synthetic generator, CSV/Parquet loaders, Stretch free-tier adapters
├── backtest/                   # Backtest engine, fill/slippage/impact model, metrics, walk-forward, HTML reports
├── strategies/                 # Strategy SDK, built-in strategies, AST validator, sandbox subprocess runner
├── surveillance/               # [Extended] Spoofing, layering, wash trading, quote stuffing, momentum ignition
├── api/                        # FastAPI app (/api/v1), auth (JWT/Argon2), RBAC, WebSockets, rate limiting
├── frontend/                   # React + TypeScript + Vite + Tailwind + shadcn/ui + Lightweight Charts
├── storage/                    # SQLAlchemy models, Alembic migrations, repositories, SQLite/Postgres/Parquet
├── tests/                      # unit/, property/, integration/, security/, api/, accounting/, e2e/
├── benchmarks/                 # pytest-benchmark suites (10k, 100k, 1M) & profiling scripts
├── notebooks/                  # Stylized-facts validation notebook & reproducible experiments
├── docs/                       # Architecture, matching engine, math models, DB, API, testing, roadmap, viva
├── scripts/                    # Seed/reset demo data, synthetic dataset generator, benchmark runner
├── config/                     # Default YAML/TOML simulation configs, India/US market profiles
├── docker/                     # Backend, frontend, and sandbox runner Dockerfiles
├── .github/workflows/          # CI: Ruff, Mypy, pytest, coverage, frontend lint/test/build
├── README.md
├── Makefile
├── pyproject.toml
├── alembic.ini
├── docker-compose.yml
├── .env.example
└── PROJECT_STATUS.md
```

---

## 7. Technical Risks & Mitigations

| Risk | Likelihood | Impact | Mitigation |
| :--- | :--- | :--- | :--- |
| **Floating-point rounding drift in money/P&L** | High if unchecked | Critical | Enforce integer ticks (`int`) in `engine/` and `Decimal` / `NUMERIC(20, 8)` in `accounts/`, `risk/`, and DB. Add Hypothesis + daily ledger reconciliation tests. |
| **Missing Node.js / Git / Docker on local machine** | Confirmed (observed) | High for Phases 5, 7, 10 | Document installation prerequisites upfront; build Phases 1–4 in Python 3.12 while user installs Node.js 20+ and Git. |
| **Pure Python engine throughput below 100k orders/sec** | Medium | Medium | Optimize data structures (`__slots__`, `deque`, integer prices, dict-indexed levels); report real measured numbers honestly; isolate hot loop so Cython/Numba/C++ port is trivial if needed. |
| **Windows sandbox bypass or resource limit gaps** | Medium | High | Combine AST whitelist + isolated `python -I` subprocess + restricted import hook + Windows Job Object / `psutil` watchdog + no-network / no-FS IPC; verify with escape-attempt tests in Phase 10. |
| **SQLite write contention under heavy simulation** | Medium | Medium | Enable `PRAGMA journal_mode=WAL`, `busy_timeout`, batch event persistence on background writer, and keep matching/simulation in memory with async/batched flush. |
| **Look-ahead bias in backtesting** | Medium | High | Enforce strict causal bar/tick iterator (engine only reveals timestamps `<= current_t`); write unit tests that verify future-price mutation never alters earlier decisions. |
| **Scope creep delaying Core completion** | High | High | Gate Phase 8 (Extended) behind Core sign-off and Phase 9 (Stretch) behind explicit user approval. |
