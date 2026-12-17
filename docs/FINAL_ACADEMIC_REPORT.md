# TRADEX PRO: Research-Grade Electronic Trading Simulator

**Final Academic Project Documentation (Consolidated Report)**
**Modules Covered:** Core (Phases 0–7, 10–11), Extended (Phase 8), Optional Stretch (Phase 9)
**Hardware & Environment (Measured):** Windows 11 (`Windows-11-10.0.26300-SP0`), 12 logical CPUs, Python `3.12.4`, Node.js `v26.15.0`

---

## 1. Abstract

**TRADEX PRO** is a full-stack, research-grade electronic trading simulator designed for quantitative microstructure research, algorithmic strategy backtesting, financial accounting verification, and interactive institutional trading education without paid APIs or external accounts. The platform centers on a zero-dependency deterministic matching engine (`engine/`) using exact integer tick/lot arithmetic, intrusive doubly linked FIFO price-level queues, finite-state-machine order lifecycle enforcement, four self-trade prevention policies, and event-sourced snapshot replay. Wrapped cleanly around this core are a `Decimal`-only double-entry accounting ledger and pre-trade/margin risk gateway (`accounts/`, `risk/`), a multi-asset correlated simulation suite (`simulation/`, `agents/`) combining GBM/Heston/Merton fundamentals, Hawkes self-exciting arrivals, Avellaneda-Stoikov market making, and call auctions/halts, an isolated AST-validated subprocess sandbox (`strategies/`) with causal fill-impact backtesting (`backtest/`), an institutional dark-mode FastAPI + React trading terminal (`api/`, `frontend/`), rule-based market surveillance with synthetic precision/recall/F1 benchmarking (`surveillance/`), India (`INR`, `Asia/Kolkata`) and US (`USD`, `America/New_York`) multi-market profiles, and chronological zero-shuffle ML models (`ml/`). Across final verification, the repository passes `ruff`, strict `mypy` (`78` source files), `90` Python tests (`86%` branch+statement coverage; `1` sandbox-blocked headless Chromium test skipped cleanly), Vitest (`10/10`), and Vite production bundling (`1654` modules).

---

## 2. Problem Statement

Open-source and academic trading projects frequently suffer from four systemic defects that limit their scientific credibility and engineering rigor:
1. **Floating-Point Accounting Drift:** Using IEEE-754 floats for prices, cash balances, fees, and P&L introduces compounding rounding errors and unbalanced journals.
2. **Coupled or Non-Deterministic Simulators:** Trading rules are frequently embedded inside HTTP handlers or database transactions, making deterministic replay, latency simulation, and order-book level-3 auditing impossible.
3. **Unsafe & Leaky Strategy Testing:** User-written backtest scripts often run via unsandboxed `exec()` inside the host web server and suffer from look-ahead leakage (same-bar fills, random cross-validation splits on financial time series).
4. **Conflation of Virtual and Real Data:** Simulators blur synthetic prices with live quotes or combine multi-currency (`INR` and `USD`) accounts implicitly without exchange-rate provenance.

TRADEX PRO solves these problems by enforcing strict module boundaries, exact arithmetic, deterministic event sourcing, causal execution delays, process-isolated user strategies, and explicit data/currency attribution across all layers.

---

## 3. Research Objectives

1. **Deterministic Microstructure Core:** Design an isolated central limit order book (`engine/`) supporting six order types (`MARKET`, `LIMIT`, `STOP`, `STOP_LIMIT`, `ICEBERG`, `POST_ONLY`), four TIF policies (`GTC`, `IOC`, `FOK`, `DAY`), idempotent submission, amend priority rules, STP, L1/L2/L3 views, and byte-identical event replay.
2. **Provable Financial Integrity:** Implement immutable double-entry ledger accounting (`ExactDecimal`) with automated reconciliation invariants and bounded pre-trade/margin risk enforcement.
3. **Realistic Agent-Based Simulation:** Build correlated multi-asset simulation (`5–20` symbols) with stochastic volatility/jumps, Hawkes clustering, market-microstructure agents trading solely through `MatchingEngine`, call auctions, and volatility/circuit-breaker halts.
4. **Causal Strategy Sandbox & Research Lab:** Isolate untrusted Python strategies via static AST rules + `python -I -B` subprocesses, simulate causal slippage/square-root impact fills, compute 16 metrics, and detect parameter-sweep/walk-forward overfitting.
5. **Security, Surveillance & Multi-Market Rigor:** Provide Argon2id + rotating JWT RBAC security, heuristic spoofing/layering/wash/quote-stuffing/momentum-ignition detectors evaluated against synthetic agents, India/US calendars with explicit FX valuation, and zero-shuffle ML diagnostics.

---

## 4. Scope

- **Core (Phases 1–7, 10–11):** Matching engine & event system; accounts, double-entry ledger & risk engine; correlated agent-based market simulation & stylized-facts notebook; FastAPI v1 REST/WebSockets, Argon2id/JWT auth, SQLite WAL + Alembic; full React/TypeScript dark-mode terminal (charts + VWAP/EMA/BB/RSI, L1/L2/L3, depth curve, heatmap, open/history/executions/ledger dock, risk, strategy console, backtests, settings); testing, security review, profiling, CI, and packaging.
- **Extended (Phase 8):** Five surveillance detectors + rules config + investigation workflow + synthetic precision/recall/F1/FPR evaluation; India (`NSE`/`BSE`, `INR`) & US (`NYSE`/`NASDAQ`, `USD`) profiles + FX guard; price alerts; RBAC Admin panel.
- **Stretch (Phase 9):** Info-only free-tier market data adapter (`DELAYED`/`SAMPLE` CSV fallback, cache, rate-limit, retry, health), real-only attributed RSS news module (`UNAVAILABLE` offline fallback), and time-aware sklearn ML (`logistic_regression`, `random_forest`, `gradient_boosting`) with entropy uncertainty.

---

## 5. Existing vs. Proposed System

| Aspect | Typical Existing Academic Simulators | TRADEX PRO (Proposed & Implemented System) |
| :--- | :--- | :--- |
| **Monetary Representation** | `float` prices & balances | `int` ticks/lots inside `engine/`; `Decimal` + `ExactDecimal` (`NUMERIC`) across ledger/DB |
| **Execution Architecture** | Trade directly at OHLC bar close | Price-time priority FIFO `OrderBook` + causal `bar_execution_delay >= 1` backtest fill model |
| **Accounting Model** | Single balance integer update | Balanced double-entry `DoubleEntryLedger` across 7 chart accounts with `reconcile_account()` |
| **Strategy Safety** | In-process `eval()` / `exec()` | AST whitelist validation + isolated `python -I -B` subprocess with child-tree RSS & timeout guards |
| **Determinism & Replay** | Non-reproducible wall-clock races | `DeterministicClock`, monotonic sequence IDs, immutable `EngineEvent` replay & snapshots |
| **Multi-Currency Handling** | Implicit summing or single currency | Separate `IN` (`INR`) & `US` (`USD`) ledgers; explicit `FXRateSnapshot` + timestamp required to combine |
| **ML Validation** | Random `train_test_split` (leaky) | Causal features + chronological split with **1-bar purge gap** + `TimeSeriesSplit` + entropy uncertainty |

---

## 6. Literature Review & Verified References

1. **Black, F., & Scholes, M. (1973).** *The Pricing of Options and Corporate Liabilities.* Journal of Political Economy, 81(3), 637–654. *(Baseline log-normal diffusion `GBM` foundation).*
2. **Merton, R. C. (1976).** *Option Pricing When Underlying Stock Returns Are Discontinuous.* Journal of Financial Economics, 3(1–2), 125–144. *(Compound Poisson jump-diffusion `Merton` model).*
3. **Heston, S. L. (1993).** *A Closed-Form Solution for Options with Stochastic Volatility with Applications to Bond and Currency Options.* Review of Financial Studies, 6(2), 327–343. *(Mean-reverting stochastic variance `Heston` model).*
4. **Lord, R., Koekkoek, R., & Van Dijk, D. (2010).** *A Comparison of Biased Simulation Schemes for Stochastic Volatility Models.* Quantitative Finance, 10(2), 177–194. *(Full Truncation Euler scheme used in `simulation/models.py`).*
5. **Hawkes, A. G. (1971).** *Spectra of Some Self-Exciting and Mutually Exciting Point Processes.* Biometrika, 58(1), 83–90. *(Self-exciting order arrival intensity `Hawkes` kernel).*
6. **Bacry, E., Mastromatteo, I., & Muzy, J.-F. (2015).** *Hawkes Processes in Finance.* Market Microstructure and Liquidity, 1(1), 1550005. *(Subcritical stability branching ratio & microstructure clustering).*
7. **Almgren, R., & Chriss, N. (2001).** *Optimal Execution of Portfolio Transactions.* Journal of Risk, 3, 5–40. *(Closed-form optimal execution schedule & Implementation Shortfall in `agents/traders.py` & `strategies/builtins.py`).*
8. **Avellaneda, M., & Stoikov, S. (2008).** *High-Frequency Trading in a Limit Order Book.* Quantitative Finance, 8(3), 217–224. *(Inventory-skewed reservation price & optimal spread quoting in `AvellanedaStoikovMarketMaker`).*
9. **Cont, R. (2001).** *Empirical Properties of Asset Returns: Stylized Facts and Statistical Issues.* Quantitative Finance, 1(2), 223–236. *(Stylized facts taxonomy tested in `notebooks/stylized_facts_validation.ipynb`).*
10. **Bailey, D. H., Borwein, J. M., Lopez de Prado, M., & Zhu, Q. J. (2014).** *Pseudo-Mathematics and Financial Charlatanry: The Effects of Backtest Overfitting.* Notices of the AMS, 61(5), 458–471. *(Walk-forward validation and multiple-testing overfitting warnings in `backtest/research.py`).*
11. **Harris, L. (2003).** *Trading and Exchanges: Market Microstructure for Practitioners.* Oxford University Press. *(Price-time priority, iceberg priority reset, STP, and call auction clearing rules).*

---

## 7. Software Requirements Specification (SRS)

### 7.1 Functional Requirements
- **FR-1 Matching & Book:** Support `MARKET`, `LIMIT`, `STOP`, `STOP_LIMIT`, `ICEBERG`, `POST_ONLY`; `GTC`, `IOC`, `FOK`, `DAY`; cancel/amend; STP; idempotency keys; L1/L2/L3; deterministic event log & snapshots.
- **FR-2 Accounting & Risk:** Track segregated INR/USD cash, reserved cash, positions, avg cost, realized/unrealized P&L, fees/rebates; enforce balanced double-entry postings, pre-trade limits, price bands, throttles, margin liquidation, and CSV exports.
- **FR-3 Simulation:** Simulate 5–20 correlated symbols (`GBM`/`Heston`/`Merton`), Cholesky correlation validation, Poisson/Hawkes arrivals, latency queue, 6 agent archetypes, auctions/halts, and deterministic seed replay.
- **FR-4 Auth, API & Database:** Versioned `/api/v1` + WebSockets; Argon2id + rotating refresh JWT; RBAC (`USER`/`ADMIN`); strict ownership checks; SQLite WAL + Alembic + PostgreSQL Docker profile.
- **FR-5 Strategy Lab & UI:** Built-in 13 strategies + Rule 9 isolated custom Python sandbox; causal backtesting, sweeps, walk-forward, HTML/PDF reports; full React trading terminal with indicators, depth, heatmap, risk, surveillance, admin, and stretch ML/news tabs.

### 7.2 Non-Functional Requirements
- **NFR-1 Correctness & Financial Integrity:** Zero floats in monetary/qty ledger paths; reconciliation invariants verified via Hypothesis property tests.
- **NFR-2 Determinism:** Identical seed + config + inputs guarantee identical event streams and simulation replay hashes (`BLAKE2b`/`SHA-256`).
- **NFR-3 Security:** Resource-limited process isolation for untrusted code (`python -I -B`, AST whitelist, memory/time kills), rate limiting, parameterized SQL, immutable audit logs.
- **NFR-4 Maintainability:** Modular monolith with zero cycles; Ruff clean, Mypy `--strict` clean (`78` source files), pinned dependency manifests.

---

## 8. System Architecture & Unified Diagrams (Mermaid)

### 8.1 Module Dependency Architecture
```mermaid
flowchart TD
    UI["frontend (React + TS + Lightweight Charts)"]
    API["api (FastAPI /api/v1 + WebSockets + Auth)"]
    SIM["simulation (Correlated Fundamentals, Auctions, Halts)"]
    AGENTS["agents (MM, Noise, Momentum, MeanRev, Informed, IS)"]
    STRAT["strategies (SDK, 13 Built-ins, Rule 9 Sandbox)"]
    BT["backtest (Causal Fill Model, Metrics, Walk-Forward, Reports)"]
    RISK["risk (Pre-Trade Limits, Margin, Analytics)"]
    ACCT["accounts (Double-Entry Ledger, Positions, CSV)"]
    ENGINE["engine (Order Book, FSM, STP, Events, Snapshots)"]
    SURV["surveillance (5 Detectors, Synthetic Eval)"]
    MD["market_data (CSV/Parquet, India/US Profiles, Providers, News)"]
    ML["ml (Causal Features, Purged Chronological Sklearn)"]
    STORE["storage (SQLAlchemy ExactDecimal, Alembic, SQLite/PG)"]

    UI --> API
    API --> RISK
    API --> ACCT
    API --> ENGINE
    API --> SIM
    API --> BT
    API --> STRAT
    API --> SURV
    API --> MD
    API --> ML
    API --> STORE
    SIM --> AGENTS
    SIM --> ENGINE
    SIM --> MD
    AGENTS --> RISK
    AGENTS --> ENGINE
    BT --> ENGINE
    BT --> ACCT
    BT --> STRAT
    BT --> MD
    ML --> MD
    SURV --> ENGINE
    RISK --> ACCT
    RISK --> ENGINE
    ACCT --> ENGINE
```

### 8.2 Event-Flow Sequence Diagram (User Order Lifecycle)
```mermaid
sequenceDiagram
    participant U as User / UI Client
    participant API as FastAPI /orders
    participant RISK as OrderRiskGateway
    participant ENG as MatchingEngine
    participant ACCT as DoubleEntryLedger
    participant DB as SQLite/Postgres + WS

    U->>API: POST /api/v1/orders (JWT + Idempotency-Key)
    API->>RISK: submit_order(account, symbol, side, qty, price)
    RISK->>ACCT: reserve_cash / holdings check
    RISK->>ENG: submit_order(OrderRequest ticks/lots)
    ENG-->>RISK: OrderAccepted + Trade + Fill + BookUpdate events
    RISK->>ACCT: settle_fill(DEBIT/CREDIT balanced journal)
    API->>DB: Commit BEGIN IMMEDIATE + Write AuditLog
    API-->>DB: Broadcast WS book_l2 & private order_update
    API-->>U: 201 OrderResponse (status, filled_qty)
```

### 8.3 Order Lifecycle State Diagram
```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> VALIDATED: validate()
    CREATED --> REJECTED: validation_failed
    VALIDATED --> OPEN: accepted_to_book
    VALIDATED --> REJECTED: post_only_cross / fok_unfilled
    VALIDATED --> PARTIALLY_FILLED: immediate_partial_fill
    VALIDATED --> FILLED: immediate_full_fill
    VALIDATED --> CANCELLED: ioc_no_fill / stp
    OPEN --> PARTIALLY_FILLED: partial_fill
    OPEN --> FILLED: full_fill
    OPEN --> CANCELLED: cancel / stp
    OPEN --> EXPIRED: day_session_close
    PARTIALLY_FILLED --> PARTIALLY_FILLED: partial_fill
    PARTIALLY_FILLED --> FILLED: final_fill
    PARTIALLY_FILLED --> CANCELLED: cancel / stp
    FILLED --> [*]
    CANCELLED --> [*]
    REJECTED --> [*]
    EXPIRED --> [*]
```

### 8.4 UML Class Diagram (Core Domain Contracts)
```mermaid
classDiagram
    class MatchingEngine {
        +register_symbol(symbol, tick, lot)
        +submit_order(req) CommandResult
        +cancel_order(symbol, order_id) CommandResult
        +amend_order(symbol, order_id, qty, price) CommandResult
        +get_l1(symbol) L1Quote
        +get_l2(symbol, depth) L2BookView
        +get_l3(symbol, depth) L3BookView
    }
    class OrderBook {
        +best_bid_price() int
        +best_ask_price() int
        +add_resting(node)
        +remove_resting(node)
    }
    class AccountManager {
        +create_account(id, currency, cash) Account
        +settle_fill(fill, rules) SettlementRecord
        +release_order(order_id)
    }
    class RiskEngine {
        +check_pre_trade(acct, symbol, qty, price) PreTradeCheckResult
        +set_user_limits(acct_id, limits) RiskLimits
    }
    class Strategy {
        <<abstract>>
        +on_tick(ctx, tick)
        +on_order_book(ctx, book)
        +on_fill(ctx, fill)
        +on_timer(ctx, timer)
    }
    class SurveillanceEngine {
        +analyze_events(events) list~SurveillanceAlert~
    }
    MatchingEngine *-- OrderBook
    RiskEngine --> AccountManager
    MatchingEngine ..> SurveillanceEngine : emits EngineEvent
```

### 8.5 Use-Case Diagram
```mermaid
flowchart LR
    TRADER["Trader (USER)"]
    ADMIN["Exchange Admin (ADMIN)"]
    QUANT["Quant Strategy Developer"]

    subgraph SYSTEM["TRADEX PRO Simulator Boundary"]
        UC1["(Register, Login & Rotate JWT Tokens)"]
        UC2["(Place, Amend & Cancel Orders + View L1/L2/L3)"]
        UC3["(Control Sim Speed, Seed & Shock Scenarios)"]
        UC4["(Inspect Ledger, Portfolio, Risk & Export CSV)"]
        UC5["(Run Sandboxed Strategy & Causal Backtests)"]
        UC6["(Investigate Surveillance Alerts & Benchmark)"]
        UC7["(Manage Halts, Fees, Users & Audit Logs)"]
    end

    TRADER --> UC1
    TRADER --> UC2
    TRADER --> UC3
    TRADER --> UC4
    QUANT --> UC5
    ADMIN --> UC1
    ADMIN --> UC6
    ADMIN --> UC7
```

### 8.6 Entity-Relationship Diagram (`storage/models.py`)
```mermaid
erDiagram
    USERS ||--o{ PARTICIPANTS : owns
    USERS ||--o{ REFRESH_TOKENS : rotates
    USERS ||--o{ PRICE_ALERTS : configures
    USERS ||--o{ AUDIT_LOGS : generates
    MARKETS ||--o{ EXCHANGES : contains
    EXCHANGES ||--o{ INSTRUMENTS : lists
    PARTICIPANTS ||--o{ ACCOUNTS : holds
    PARTICIPANTS ||--o{ ORDERS : submits
    PARTICIPANTS ||--o{ SURVEILLANCE_ALERTS : flagged_in
    ACCOUNTS ||--o{ POSITIONS : tracks
    ACCOUNTS ||--o{ LEDGER_ENTRIES : records
    ACCOUNTS ||--o{ RISK_EVENTS : logs
    INSTRUMENTS ||--o{ ORDERS : matches
    INSTRUMENTS ||--o{ TRADES : settles
    INSTRUMENTS ||--o{ ORDER_BOOK_EVENTS : emits
    INSTRUMENTS ||--o{ MARKET_DATA : bars
    STRATEGY_CONFIGURATIONS ||--o{ BACKTEST_RUNS : executes
    BACKTEST_RUNS ||--o{ BACKTEST_TRADES : produces
```

### 8.7 Level-1 Data Flow Diagram (DFD)
```mermaid
flowchart LR
    E1["External / User Terminal"] -->|"Order & Auth Requests"| P1["(1.0 Auth & Input Validator)"]
    P1 -->|"Verified Intent"| P2["(2.0 Pre-Trade Risk & Reserve)"]
    P2 -->|"Tick Order"| P3["(3.0 FIFO Matching Engine)"]
    P3 -->|"Fills & Trades"| P4["(4.0 Double-Entry Settlement)"]
    P4 --> D1["D1: SQLite/Postgres Ledger & Orders"]
    P3 -->|"EngineEvent Stream"| P5["(5.0 Surveillance & Telemetry)"]
    P5 --> D2["D2: Alerts & OrderBookEvents"]
    P3 -->|"L1/L2/L3 & Trades"| E1
```

---

## 9. Core Algorithms Explained

1. **FIFO Price-Time Matching with O(1) Cancel (`engine/book.py`, `engine/matching.py`):** Incoming crossing orders iterate the opposite side's best price level via sorted key arrays (`_ask_prices[0]` or `_bid_prices[-1]`). At each level, matching walks an intrusive doubly linked queue from `head` to `tail`. Cancels remove `OrderNode` pointers (`prev.next = next`) in O(1). Unfilled `ICEBERG` slices re-queue at `tail` on exhaustion.
2. **Double-Entry Settlement (`accounts/account.py`, `accounts/ledger.py`):** Every transaction emits balanced debit/credit pairs summed under `tx_group_id` with runtime conservation check `assert total_debit == total_credit`.
3. **Rule-Based Manipulation Detection (`surveillance/detectors.py`):** Single-pass deterministic scanner tracking open order lifetimes (`Spoofing`), distinct price-level cancel clusters (`Layering`), identical buyer/seller participants (`Wash Trading`), message rate windows (`Quote Stuffing`), and monotonic taker sweeps exceeding bps threshold (`Momentum Ignition`).
4. **Purged Chronological ML (`ml/pipeline.py`):** Computes causal features `[0..t]`, splits chronologically with a 1-bar purge gap between train last index and test first index, scales only inside training folds, and outputs probability entropy uncertainty.

---

## 10. Consolidated Performance Evaluation, Testing & Results

### 10.1 Matching Engine Benchmark (`scripts/run_phase1_benchmarks.py`)
Measured cleanly on Windows 11 (`Windows-11-10.0.26300-SP0`), Python `3.12.4`, 12 logical CPUs:

| Order Batch | Elapsed (s) | Throughput (orders/sec) | Mean Latency (µs) | P50 (µs) | P95 (µs) | P99 (µs) | Memory |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **10,000 orders** | `0.158` | `63,419.7` | `15.61` | `14.20` | `32.10` | `43.50` | `3.37 MB` peak Python |
| **100,000 orders** | `1.792` | `55,811.0` | `17.74` | `16.50` | `36.00` | `46.60` | `35.27 MB` peak Python |
| **1,000,000 orders** | `23.653` | `42,277.4` | `23.44` | `19.40` | `47.50` | `62.30` | `702.89 MB` proc RSS |

*Honest Benchmark Note:* Pure Python achieved **42.3k–63.4k orders/sec** across scales (below the aspirational 100k+ C++/Rust target; event object creation and sequential persistence/simulation overhead are quantified via `cProfile` in [`QUALITY_AND_SECURITY_REPORT.md`](file:///c:/Users/Kartik/.gemini/tradex-pro/docs/QUALITY_AND_SECURITY_REPORT.md)).

### 10.2 Automated Verification & Coverage Summary
- **Backend (`pytest tests --cov --cov-report=term-missing -v`):** **`90 passed, 1 skipped, 17 warnings in 48.62s`**, **`86%` total branch+statement coverage** across `7,641` statements / `1,892` branches (`ruff` clean, strict `mypy` clean across `78` source files).
- **Frontend (`npm run typecheck`, `npm test`, `npm run build`):** `tsc --noEmit` (`0` errors), Vitest **`4 passed (4)` files / `10 passed (10)` tests**, Vite bundle `1654 modules transformed` (`dist/assets/index-Dkfb56Nv.js 474.09 kB`).
- **Stylized Facts (`notebooks/stylized_facts_validation.ipynb`):** Fat tails (excess kurtosis `23.1390`), volatility clustering (`|r|` lag-1 ACF `+0.1528`), volume clustering (`+0.5872`), and drought spread dynamics emerged across `3,145` simulated trades.
- **Surveillance Synthetic Benchmark (`seed=42`, `309` events):** Overall Precision `1.0`, Recall `1.0`, F1 `1.0`, False-Positive Rate `0.0` (experimental synthetic baseline with mandatory legal disclaimer).

---

## 11. Security Analysis, Limitations, Future Work & Conclusion

### 11.1 Security Summary
- Password storage uses Argon2id; JWT refresh tokens rotate with family reuse revocation; RBAC separates `USER` and `ADMIN`; IDOR ownership checks protect orders, accounts, strategies, backtests, and price alerts; AST + `python -I -B` subprocess + recursive child-tree RSS polling isolate custom strategy code.
- **Audits:** `npm audit --omit=dev` found `0` vulnerabilities; `pip-audit --local` flagged `36` advisories across 6 pinned Python dependencies (`nbconvert`, `pip`, `pyarrow`, `pyjwt`, `pytest`, `starlette`), documented with upgrade versions.

### 11.2 Honest Limitations
1. **Docker & Headless Browser in Sandbox:** Docker CLI is unavailable on this host (live container Compose build untested locally), and headless Edge/Chromium skipped inside Windows AppContainer sandbox due to Crashpad pipe restrictions (`0x6D`).
2. **Unsigned Bar Impact Emergence:** Stylized-facts analysis did not exhibit classic $+0.5$ square-root impact exponent on unsigned aggregate 1-min bar volume during liquidity drought (`-0.3667`), requiring signed order-imbalance regression in future notebooks.
3. **Pure Python Throughput:** Sustained throughput (`42k–63k` orders/sec) reflects Python interpreter dispatch vs. native compiled languages.

### 11.3 Future Work
1. Port `engine/` to a **Rust (PyO3)** or **C++ (pybind11)** native extension targeting >500k orders/sec while keeping the exact `OrderRequest`/`EngineEvent` contract.
2. Expand CI runners on Linux to run live `docker compose up --build` smoke probes and Chromium Playwright E2E checks unconditionally.
3. Upgrade pinned advisory dependencies (`starlette>=1.0`, `pyjwt>=2.15`, `pyarrow>=23.0`) and add multi-factor/WebAuthn login for admin accounts.

### 11.4 Conclusion
**TRADEX PRO** demonstrates that an academic trading simulator can unite mathematically sound microstructure modeling, strict double-entry decimal accounting, isolated execution security, and modern full-stack observability without relying on paid APIs or fabricated metrics. Every core, extended, and optional stretch capability implemented is reproducible offline, transparently benchmarked, and rigorously documented for viva examination.
