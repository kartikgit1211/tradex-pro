# TRADEX PRO — Strategy SDK, Sandbox & Backtesting Lab Design

> **Phase:** 6 (Implemented & Verified — awaiting Phase 6 approval)
> **Modules:** `market_data/`, `strategies/`, `backtest/`, `api/routers/strategies.py`, `scripts/generate_synthetic_bars.py`
> **Verification:** `73 passed` in `pytest` (`86%` total coverage), `ruff check` clean, `mypy --strict` clean (`64 source files`), synthetic CSV/Parquet dataset generated (`120` bars/symbol, `seed=42`).

---

## 1. Architecture Overview

Phase 6 introduces the quantitative strategy development, isolated user-code execution, causal backtesting, statistical research, and tear-sheet reporting pipeline while preserving TRADEX PRO's core non-negotiable rules:

1. **No look-ahead bias (Rule 8):** Strategies receive strictly sequential `TickEvent` / `TimerEvent` / `FillEvent` records up to `bar_idx` and never see future prices or future volume.
2. **Process-isolated user strategies (Rule 9):** Custom user Python strategies (`SANDBOXED_USER`) are statically validated via AST inspection and executed inside an isolated subprocess (`python -I -B`) communicating over JSON-lines stdio IPC, never inside the main FastAPI/backtest host process.
3. **Decimal financial accounting (Rule 3 & Phase 2 reuse):** Backtest cash reserves, average cost, realized/unrealized P&L, maker/taker fees, rebates, and double-entry ledger reconciliation run directly through `accounts.AccountManager` and `accounts.reconcile_account`.
4. **Explicit data attribution (Rule 5):** Every `BarData`, `TickEvent`, `BacktestResult`, and HTML/PDF report carries an explicit `data_source` label (`SYNTHETIC`, `HISTORICAL`, `SIMULATED`, `DELAYED`, or `SAMPLE`).

```
Bar CSV / Parquet / generate_synthetic_bars()
   │  (BarData labeled SYNTHETIC or HISTORICAL)
   ▼
backtest/engine.py :: run_backtest()
   ├─ Built-in: strategies/builtins.py (13 BUILTIN_STRATEGY_REGISTRY strategies)
   └─ Custom:   strategies/sandbox.py (AST check + python -I -B subprocess IPC)
                     │
                     ▼ intents delayed by bar_execution_delay >= 1
               backtest/fill_model.py :: simulate_bar_fill()
                     │
                     ▼ Decimal settlement + reconciliation
               accounts/AccountManager & double-entry ledger
                     │
                     ▼
               backtest/metrics.py  -> BacktestMetrics
               backtest/research.py -> Parameter sweep, Walk-forward, Overfitting warnings
               backtest/reports.py  -> Self-contained dark HTML & vector PDF tear sheets
```

---

## 2. Market Data & Reproducible Synthetic Generator (`market_data/`, `scripts/generate_synthetic_bars.py`)

- **`BarData` (`market_data/bars.py`):** Immutable dataclass storing `symbol`, `timestamp`, `Decimal` OHLCV + `bid`/`ask`, and validated `data_source` in `{"SIMULATED", "HISTORICAL", "DELAYED", "SAMPLE", "SYNTHETIC"}`.
- **CSV & Parquet I/O:** `load_bars_csv`, `save_bars_csv`, `load_bars_parquet`, `save_bars_parquet` powered by `pandas==2.2.3` and `pyarrow==18.1.0`. `_dataframe_to_bars` validates OHLCV inputs, converts monetary strings cleanly into `Decimal`, and guarantees strictly ascending timestamp ordering.
- **Reproducible Generator:** `generate_synthetic_bars(symbols, n_bars, seed, ...)` and CLI `python -m scripts.generate_synthetic_bars --bars 120 --seed 42` generate deterministic correlated synthetic OHLCV CSV and Parquet datasets under `storage/datasets/` tagged `SYNTHETIC`.

---

## 3. Strategy SDK & 13 Built-In Strategies (`strategies/sdk.py`, `strategies/builtins.py`)

### 3.1 SDK Contract (`strategies/sdk.py`)
- **`Strategy` base class:** Lifecycle callbacks `on_tick(ctx, tick)`, `on_order_book(ctx, book)`, `on_fill(ctx, fill)`, and `on_timer(ctx, timer)`.
- **Causal Events:** `TickEvent`, `OrderBookSnapshot`, `FillEvent`, `TimerEvent` serialized with string `Decimal` representations so no float money leaks across IPC boundaries.
- **`StrategyContext`:** Exposes current causal `cash` and `positions` plus `submit_order(...)`, `cancel_order(...)`, `log(...)`, and `pop_actions()`.

### 3.2 Built-In Strategy Catalog (`BUILTIN_STRATEGY_REGISTRY`)
All 13 required strategies inherit `Strategy` and operate strictly causally:

1. `sma_crossover` (`SMACrossoverStrategy`) — Fast/slow simple moving average crossover.
2. `ema_crossover` (`EMACrossoverStrategy`) — Fast/slow exponential moving average crossover.
3. `rsi` (`RSIStrategy`) — Wilder RSI oversold/overbought threshold signals.
4. `macd` (`MACDStrategy`) — MACD line vs. EMA signal line crossover.
5. `bollinger_bands` (`BollingerBandsStrategy`) — Rolling mean ± `k` standard deviation band mean-reversion.
6. `market_making` (`MarketMakingStrategy`) — Inventory-skewed two-sided quoting around mid-price.
7. `pairs_trading` (`PairsTradingStrategy`) — Rolling spread z-score pairs strategy across correlated symbols.
8. `momentum` (`MomentumStrategy`) — Lookback log-return momentum signal.
9. `mean_reversion` (`MeanReversionStrategy`) — Rolling return z-score reversal entries/exits.
10. `twap` (`TWAPStrategy`) — Time-weighted uniform slice execution schedule.
11. `vwap` (`VWAPStrategy`) — U-shaped intraday volume profile slice execution schedule.
12. `almgren_chriss` (`AlmgrenChrissStrategy`) — Implementation Shortfall optimal execution schedule via `agents.traders.compute_almgren_chriss_schedule`.
13. `buy_and_hold` (`BuyAndHoldBenchmarkStrategy`) — Baseline passive benchmark buying and holding across the test horizon.

---

## 4. Isolated User Strategy Sandbox (`strategies/sandbox.py`, `strategies/sandbox_runner.py`)

To satisfy **Non-Negotiable Rule 9**, arbitrary user strategy code is validated and isolated at multiple layers before and during execution:

1. **Static AST Validation (`validate_strategy_ast`):**
   - Parses user code with `ast.parse` and rejects any `PROHIBITED_MODULES` (`os`, `sys`, `subprocess`, `socket`, `ssl`, `http`, `urllib`, `requests`, `httpx`, `pathlib`, `shutil`, `ctypes`, `importlib`, `multiprocessing`, `threading`, `asyncio`, `pickle`, `marshal`, `tempfile`, `glob`, `io`, `builtins`, `pty`, `fcntl`, `signal`, `resource`) and any module outside `ALLOWED_IMPORTS` (`math`, `statistics`, `decimal`, `collections`, `dataclasses`, `typing`, `itertools`, `functools`, `strategies`, `strategies.sdk`).
   - Blocks `PROHIBITED_CALLS` (`eval`, `exec`, `compile`, `open`, `__import__`, `globals`, `locals`, `vars`) and `PROHIBITED_ATTRS` (`__subclasses__`, `__globals__`, `__builtins__`, `__code__`, `__closure__`, `__mro__`, `__bases__`, `__class__`, `__dict__`).
2. **Process & Environment Isolation (`SandboxedStrategyRunner`):**
   - Launches `python -I -B strategies/sandbox_runner.py` inside a clean temporary directory with stripped environment variables (`PYTHONNOUSERSITE=1`, `TRADEX_SANDBOX_MEM_MB`).
   - `sandbox_runner.py` installs a restricted `builtins.__import__` hook, restricts builtins inside `_build_safe_globals()`, and applies POSIX `RLIMIT_AS` when supported on Unix.
3. **Host Resource Supervision (`_rpc`, `_check_resources`):**
   - Enforces `SandboxLimits` defaults: `memory_limit_mb=256`, `callback_timeout_ms=500`, `init_timeout_ms=2000`, `max_total_runtime_sec=30.0`, `max_log_bytes=262144`.
   - Polls subprocess RSS memory via `psutil`, enforces wall-clock init/callback timeouts and total runtime caps, and terminates + cleans up offending child processes without crashing or blocking the host.
4. **Live API Integration (`api/routers/strategies.py`):**
   - `POST /api/v1/strategies`, `GET /api/v1/strategies`, `POST /api/v1/strategies/{id}/start`, `POST /api/v1/strategies/{id}/stop`, `POST /api/v1/backtests`, `GET /api/v1/backtests`, `GET /api/v1/backtests/{id}`, and `GET /api/v1/backtests/{id}/report`, all enforcing JWT authentication, ownership checks (403 on cross-user access), and audit logging.

---

## 5. Backtesting Engine, Fill Assumptions & Metrics (`backtest/`)

### 5.1 Fill Simulation Assumptions (`backtest/fill_model.py :: FillModelConfig`)
Every assumption is exposed verbatim in `BacktestResult.assumptions` and printed inside generated reports:
- **Causal Latency (`bar_execution_delay = 1`):** Order intents emitted after observing bar `t` become eligible only at bar `t + bar_execution_delay` (`>= 1`), preventing same-bar look-ahead leakage.
- **Spread & Base Slippage (`slippage_bps = Decimal("2.0")`):** Market orders pay half-spread plus explicit configurable basis-point slippage from causal arrival `bar.open`.
- **Temporary Market Impact (`market_impact_coeff = 0.10`):** Square-root temporary price impact $\text{coeff} \times \sqrt{\text{fill\_qty} / \text{bar\_volume}}$.
- **Partial Fill Cap (`max_bar_participation_pct = Decimal("0.25")`):** Fills per bar are capped at `25%` of bar volume (rounded down to lot size, minimum 1 lot).
- **Passive Queue Participation (`queue_fill_factor = Decimal("0.50")`):** Resting `LIMIT` orders fill when bar `low <= limit_price` (buy) or `high >= limit_price` (sell), throttled by `queue_fill_factor`; orders opening already through limit price settle as taker at `bar.open`, otherwise as maker at `limit_price`.

### 5.2 Quantitative Metrics (`backtest/metrics.py :: BacktestMetrics`)
- **Return & Risk-Adjusted:** `total_return_pct`, `annualized_return_pct`, `sharpe_ratio`, `sortino_ratio`, `calmar_ratio`, `max_drawdown_pct`.
- **Trade & Execution Quality:** `win_rate_pct`, `profit_factor`, `turnover_ratio`, `total_slippage_cost`, `implementation_shortfall_bps`, `avg_holding_bars`, `total_fees`, `n_trades`.

### 5.3 Research Lab & Overfitting Diagnostics (`backtest/research.py`)
- **`run_parameter_sweep`:** Deterministic Cartesian grid search over `param_grid` ranked by `(sharpe_ratio, total_return_pct)`.
- **`run_walk_forward`:** Anchored expanding training windows split by `train_ratio` across `n_folds` folds, selecting best in-sample parameters and evaluating strictly out-of-sample (OOS).
- **`compare_strategies`:** Side-by-side comparison on identical market bars with automatic `buy_and_hold` benchmark inclusion.
- **`detect_overfitting_warnings`:** Emits explicit diagnostics for multiple testing (`n_param_trials >= 12`), low statistical sample size (`n_oos_trades < 30`), severe OOS Sharpe decay (`oos_sharpe < 0.5 * is_sharpe` when `is_sharpe > 0.5`), and OOS return sign flips (`is_return > 2.0%` and `oos_return < 0.0%`).

### 5.4 Reporting (`backtest/reports.py`)
- **`generate_html_report`:** Renders a dark-themed self-contained HTML tear sheet with embedded base64 Matplotlib equity curve & drawdown chart, data-source attribution badge, metric cards, explicit fill/latency assumptions table, overfitting warnings, and trade blotter.
- **`generate_pdf_report`:** Multi-page vector PDF output via Matplotlib `PdfPages` (Page 1: equity/drawdown chart; Page 2: monospace metrics & assumptions summary).

---

## 6. Known Limitations

1. **OS-Level Memory Cap on Windows:** POSIX `resource.RLIMIT_AS` is applied inside `sandbox_runner.py` on Unix; on Windows (`nt`), memory enforcement relies on host-side `psutil` RSS polling in `SandboxedStrategyRunner._check_resources()`, so sudden sub-millisecond allocations between RPC polls can briefly overshoot before process termination unless run in a Linux container (Phase 10 Docker).
2. **Subprocess Coverage Measurement:** `strategies/sandbox_runner.py` executes inside `python -I -B` subprocesses where `pytest-cov` in the parent process does not trace child execution (`0%` parent coverage reported for that file), even though it is exercised end-to-end by `tests/security/test_sandbox_isolation.py` and `tests/integration/test_backtest_research_and_api.py`.
3. **Simulated Strategy Console Execution (`/api/v1/strategies/{id}/start`):** Runs one on-demand evaluation cycle and tracks in-memory run logs rather than dispatching continuous multi-worker daemon loops across restarts; persistent multi-strategy background scheduling and Strategy Console UI are scoped to Phase 7.
4. **Portfolio Metrics Scope in API:** Parameter sweeps and walk-forward research (`backtest/research.py`) have library and test coverage; exposing interactive sweep/walk-forward controls in the UI is deferred to Phase 7 (`Full Trading Terminal`).

---

## 7. Measured Verification (2026-12-17)

- **Linter (`ruff check` across source and test packages):** `All checks passed!`
- **Static Type Checker (`mypy` strict across 64 source files):** `Success: no issues found in 64 source files`
- **Full Test Suite (`pytest tests --cov --cov-report=term-missing -v`):** **`73 passed, 15 warnings in 27.67s`** (`86%` total branch+statement coverage across 6,385 statements / 1,626 branches):
  - `market_data/bars.py`: `93%`
  - `strategies/sdk.py`: `97%`
  - `strategies/builtins.py`: `96%`
  - `strategies/sandbox.py`: `82%`
  - `backtest/engine.py`: `92%`
  - `backtest/fill_model.py`: `94%`
  - `backtest/metrics.py`: `95%`
  - `backtest/reports.py`: `99%`
  - `backtest/research.py`: `92%`
  - `api/routers/strategies.py`: `72%`
- **Reproducible Dataset Script (`python -m scripts.generate_synthetic_bars --bars 120 --seed 42`):** `Generated 120 SYNTHETIC bars per symbol (seed=42) in storage\datasets`
- *(Phase 1/3 standalone engine fix applied during Hypothesis regression check: fixed incoming aggressive `ICEBERG` partial fill handling in `engine/order.py`, `engine/matching.py`, and `engine/snapshot.py` so `test_matching_invariants_and_replay_determinism` passes all invariants.)*
