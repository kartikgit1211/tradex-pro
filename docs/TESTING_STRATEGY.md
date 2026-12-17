# TRADEX PRO — Testing Strategy & Benchmarking Plan

> **Phase:** 0 (Planning & Architecture — awaiting approval)
> **Rule:** Never fabricate benchmarks, coverage, or test passes. Report actual command outputs at the end of every phase.

---

## 1. Quality Gates & Tooling Stack

| Layer | Tools | Scope |
| :--- | :--- | :--- |
| **Static Analysis & Typing** | `Ruff` (lint + format), `Mypy` (`strict` on `engine/`, `accounts/`, `risk/`), TypeScript `tsc --noEmit` | Enforced on every phase and in GitHub Actions CI |
| **Unit & Integration Tests** | `pytest`, `pytest-asyncio`, `httpx` (`TestClient` / `AsyncClient`) | Deterministic domain logic, API endpoints, DB migrations, auth |
| **Property-Based Testing** | `Hypothesis` | Order book invariants, ledger double-entry invariants, state transitions |
| **Financial & Replay Suites** | Custom `pytest` invariant suites | Ledger reconciliation, zero negative balances, deterministic replay |
| **Microbenchmarks** | `pytest-benchmark`, `tracemalloc` | Matching engine latency & throughput (10k, 100k, 1M orders) |
| **Frontend & E2E** | `Vitest`, `React Testing Library`, `Playwright` | UI component states (loading/error/empty) & full user journeys |
| **Security Tests** | Custom `pytest` security suite | Ownership/IDOR checks, JWT tamper/replay, SQLi, sandbox escapes |

---

## 2. Phase-by-Phase Test & Invariant Suites

### Phase 1: Matching Engine & Event System (Target: >90% coverage on `engine/`)
- **Unit Tests:** All order types (`MARKET`, `LIMIT`, `STOP`, `STOP_LIMIT`, `ICEBERG`, `POST_ONLY`), all TIFs (`GTC`, `IOC`, `FOK`, `DAY`), partial fills, multi-level price sweeps, cancel, amend (priority preserved vs. lost), all 4 self-trade prevention policies, invalid inputs, duplicate idempotency keys, illegal FSM transitions, thread/async command serialization.
- **Hypothesis Properties:**
  1. **No crossed book:** After any continuous matching step, `best_bid < best_ask` (when both sides non-empty).
  2. **Quantity conservation:** For every order, `filled_qty + remaining_qty + cancelled_qty == original_qty` (at terminal states) and `executed_qty <= submitted_qty`.
  3. **Price-time FIFO:** Older resting orders at the same price always fill before newer orders (unless priority was lost by amend or iceberg replenishment).
  4. **Cancelled never executes:** Cancelled or rejected orders produce zero subsequent `Fill` events.
  5. **Replay determinism:** Feeding serialized events/commands into a fresh engine or recovering from snapshot + delta events yields identical book state and trade tape.

### Phase 2: Accounts, Ledger & Risk Engine
- **Double-entry balance:** $\sum \text{debit} == \sum \text{credit}$ per transaction group and per currency.
- **Reconciliation:** Account cash + reserved cash + positions + realized P&L + fees reconcile identically against `ledger_entries`.
- **Risk blocking:** Insufficient buying power, short-without-borrow/holdings, oversized order, fat-finger price band breach, and rate-throttle violations are deterministically blocked before reaching `engine/`.
- **Margin & liquidation:** Margin call thresholds and forced liquidation orders behave deterministically and never leave phantom balances.

### Phase 3: Market Simulation & Mathematical Models
- **Replay Determinism:** Same `(seed, config, inputs, code_version)` across two independent runs yields byte-identical trade tapes and event hashes.
- **Statistical & Structural Checks:** Cholesky output sample correlation matches target $\Sigma$; Hawkes branching ratio $\alpha / \beta < 1$; auctions, volatility halts, and circuit breakers trigger and reopen per documented rules.
- **Stylized Facts Notebook:** Measured excess kurtosis, ACF of $|r_t|$ vs. $r_t$, spread dynamics, volume clustering, and impact regression with honest commentary.

### Phase 4 & 6: API Security, Auth & Backtesting Integrity
- **Auth & Ownership:** User A cannot read, amend, cancel, or export User B's orders, accounts, ledger, strategies, or backtests (`403`/`404`). Expired/reused refresh tokens invalidate the token family.
- **Look-Ahead Bias Prevention:** Mutating market data at $t > t_k$ must produce identical strategy signals and orders up to $t_k$.
- **Sandbox Escape Suite (Rule 9):** Tests attempting `import os`, `import socket`, `open(...)`, `eval(...)`, infinite loops (CPU/wall-time kill), and memory bombs (RSS kill) must all terminate cleanly inside the sandbox without affecting the host API.

### Phase 5, 7 & 10: Frontend & End-to-End (Playwright)
- **Full User Journey:** Register -> Login -> View live order book & candlestick chart -> Place limit/market order -> Observe partial fill / open order -> Cancel remainder -> Verify updated portfolio, P&L, and double-entry ledger -> Run a backtest and verify report rendering.

---

## 3. Benchmarking Methodology

1. Run `pytest benchmarks/ --benchmark-json=benchmarks/latest.json` on quiet local machine (no background browsers/heavy tasks).
2. Capture and report verbatim:
   - CPU model/threads, OS, Python version, RAM
   - Workload mix (e.g., 70% limit add, 20% cancel, 10% aggressive market/crossing limit)
   - Scale tiers: **10,000**, **100,000**, and **1,000,000** orders
   - Metrics: `orders/sec`, `mean`, `P50`, `P95`, `P99` latency (microseconds), and peak Python heap (`tracemalloc`).
3. Only measured numbers are ever placed in documentation.

---

## 4. CI Pipeline (`.github/workflows/ci.yml`)

1. **Backend Job:** Checkout -> Python 3.12 -> Install pinned deps -> `ruff check` -> `mypy` -> `pytest` (unit + property + integration + accounting + security, with coverage report).
2. **Frontend Job (from Phase 5+):** Node 20 -> `npm ci` -> `tsc --noEmit` -> `vitest run` -> `npm run build`.
3. **E2E Job (Phase 10):** Build & start stack -> Playwright E2E suite.
