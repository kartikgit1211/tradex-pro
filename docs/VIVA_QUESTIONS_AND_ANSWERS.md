# TRADEX PRO — 40 Viva Questions & Answers

## Section A: Matching Engine, Data Structures & Determinism (Q1–Q10)

**Q1. Why does the matching engine use integer ticks and lots instead of floats or even `Decimal` internally?**
Floating-point arithmetic (`float`) suffers from binary representation rounding errors (e.g., `0.1 + 0.2 != 0.3`). Inside `engine/`, integer `price_ticks` and `qty_lots` enable exact O(1) comparison, dictionary hashing by exact price key, and zero-overhead deterministic arithmetic without rounding drift, while boundaries convert cleanly to `Decimal` via `ExchangeRules`.

**Q2. What data structures power `OrderBook` and what are their time complexities?**
`_orders: dict[str, OrderNode]` gives O(1) lookup by order ID. Each `PriceLevel` stores an intrusive doubly linked list of `OrderNode` objects, giving O(1) append (tail) and O(1) arbitrary cancel (`prev`/`next` pointer unlinking). Sorted active prices (`_bid_prices`, `_ask_prices`) use binary search (`bisect`), providing O(1) best-price access (`_bid_prices[-1]`, `_ask_prices[0]`) and O(log P) price-level search across P active levels.

**Q3. Why use an intrusive doubly linked list instead of `collections.deque` for FIFO queues?**
Removing an arbitrary cancelled order from the middle of a `collections.deque` takes O(N) time or requires tombstones that slow matching iteration. An intrusive doubly linked list where each `OrderNode` holds `prev`/`next` unlinks cancelled orders in strict O(1) time.

**Q4. How is an `ICEBERG` order matched and replenished?**
An incoming or resting `ICEBERG` order splits its remaining quantity into `visible_qty` (`<= display_qty`) and `hidden_qty`. Only `visible_qty` is exposed in L2/L3 depth and matched by takers. When a resting slice reaches `visible_qty == 0` with `hidden_qty > 0`, the node is unlinked, replenished up to `display_qty`, and re-appended at the tail of that price level—losing time priority per exchange convention. *(Hypothesis property testing also uncovered and verified replenishment when an aggressive incoming iceberg partially fills before resting.)*

**Q5. How do `POST_ONLY`, `IOC`, and `FOK` behave differently from standard `GTC` `LIMIT` orders?**
`POST_ONLY` rejects immediately (`REJECTED`) if any portion would cross the opposite book. `IOC` fills all immediately matchable liquidity and cancels any unfilled remainder (`CANCELLED` / `FILLED`). `FOK` pre-checks cumulative available liquidity across crossing levels (accounting for self-trade prevention) and either fills completely or cancels atomically with zero partial fills.

**Q6. What is Self-Trade Prevention (STP) and which policies are supported?**
STP prevents a participant (`participant_id`) from trading with their own resting order. Supported policies in `STPPolicy` are `CANCEL_NEWEST`, `CANCEL_OLDEST`, `CANCEL_BOTH`, `DECREMENT_AND_CANCEL`, and `NONE` (used only in isolated surveillance wash-trade benchmarks).

**Q7. How does order amendment handle queue time priority?**
Under `AmendPolicy.STANDARD_FIFO`, reducing remaining quantity (`new_qty < current_qty` and `> filled_qty`) updates quantity in-place while retaining FIFO queue priority. Changing price or increasing quantity cancels and re-inserts at the level tail, forfeiting time priority.

**Q8. How are Stop and Stop-Limit orders triggered safely without look-ahead or cross-contamination?**
Untriggered `STOP`/`STOP_LIMIT` orders rest separately in `StopBook` indexed by `stop_price`. Whenever continuous matching produces a trade changing `last_trade_price`, eligible triggered stops (buy `last >= stop`, sell `last <= stop`) are collected into a queue and executed sequentially after the aggressor finishes matching.

**Q9. What guarantees deterministic replay and snapshot recovery?**
A single-writer command stream, `DeterministicClock` / monotonic `sequence_number`, seeded RNGs in callers, and immutable `EngineEvent` logs ensure two runs with identical commands emit byte-for-byte identical JSON event logs. Replaying `order_book_events` from genesis (`replay_events`) or restoring an `EngineSnapshot` plus trailing events reconstructs identical L2/L3 books, proven by Hypothesis property tests.

**Q10. What happens if a client submits the same order request twice over an unreliable network?**
Every `(participant_id, idempotency_key)` is cached in both `MatchingEngine._idempotency_cache` and the unique DB constraint `(participant_id, idempotency_key)` on `orders`. Duplicate requests return the original accepted/rejected order result (`is_duplicate=True`) without creating duplicate fills or ledger entries.

---

## Section B: Accounts, Double-Entry Ledger & Risk Controls (Q11–Q17)

**Q11. How does TRADEX PRO enforce "no floating-point money"?**
`accounts/types.py:to_decimal()` raises `FloatMoneyError` on any Python `float`; Pydantic schemas (`OrderCreateRequest`, `OrderAmendRequest`, `RiskLimitsUpdateRequest`, `PriceAlertCreateRequest`, FX inputs) validate inputs `mode="before"` to reject JSON floats (`422`); SQLAlchemy uses custom `ExactDecimal` mapping to `NUMERIC(20, 8)` on PostgreSQL and `VARCHAR(36)` on SQLite.

**Q12. How does double-entry accounting work when placing and filling a BUY order?**
On order acceptance, `RESERVE` debits `RESERVED_CASH` and credits `CASH`. On fill execution (`settle_fill`), `TRADE` moves notional from `RESERVED_CASH`/`CASH` into `POSITION_COST`, `FEE` debits `FEES` and credits `CASH` (or `REBATE` credits `REBATES`), and closing a position realizes gains/losses into `REALIZED_PNL`. Every `tx_group_id` must satisfy $\sum \text{debit} == \sum \text{credit}$ in `DoubleEntryLedger`.

**Q13. What does `reconcile_account()` verify?**
It checks ledger trial balance ($\sum \text{debits} == \sum \text{credits}$ per currency), compares derived cash (`CAPITAL + REALIZED_PNL + REBATES - FEES - RESERVED_CASH - net POSITION_COST`) against `Account.cash_balance`, verifies reserved cash/quantity invariants, and checks zero invalid negative non-margin balances.

**Q14. Why are INR and USD accounts never automatically summed into one portfolio balance?**
Combining INR and USD without a timestamped conversion rate mixes incompatible units of account and introduces silent FX ambiguity. `accounts/` stores separate currency ledgers; `market_data/profiles.py:combine_currency_balances_with_fx()` raises `ValueError` unless an explicit `Decimal` FX rate and timezone-aware UTC timestamp (`FXRateSnapshot`) are supplied.

**Q15. Which pre-trade checks run in `RiskEngine` before an order reaches `MatchingEngine`?**
Buying power / short-sale holdings check, `max_order_qty`, `max_order_notional`, fat-finger `price_band_pct` around reference mark, `max_position_qty`, `max_gross_exposure`, instrument halt flag, and sliding-window `max_orders_per_window` throttle.

**Q16. How do margin calls and forced liquidation work?**
In `risk/margin.py`, margin equity is compared against initial and maintenance margin ratios (`margin_ratio = equity / gross_exposure`). Breaches below `maintenance_margin_ratio` emit margin-call `RiskEvent` alerts; severe breaches below `liquidation_margin_ratio` trigger forced market/closing liquidation orders sequentially until healthy ratio is restored.

**Q17. How do user-configurable risk limits avoid weakening exchange safeguards?**
`PUT /api/v1/risk/limits` calls `RiskEngine.set_user_limits()`, which takes `min(requested, admin_max_limits)` for every quantitative threshold (`max_order_qty`, `max_gross_exposure`, etc.), preventing users from raising limits above admin ceilings.

---

## Section C: Market Simulation & Mathematical Models (Q18–Q24)

**Q18. How do continuous math models stay separated from exact exchange accounting?**
Stochastic models (GBM, Heston, Merton, Avellaneda-Stoikov) compute latent fair values and target quotes in NumPy `float64`, then quantize price and lot size into `Decimal`/`int` ticks before routing through `OrderRiskGateway` into `MatchingEngine`.

**Q19. Why implement Heston and Merton in addition to GBM?**
GBM assumes constant volatility and continuous paths, producing Gaussian returns without fat tails or volatility clustering. Heston adds mean-reverting stochastic variance $v_t$ with leverage correlation $\rho < 0$ (clustering & skew), while Merton adds Poisson compound log-normal jumps (flash spikes & heavy tails).

**Q20. How is the Full Truncation Euler scheme used for Heston and why?**
Variance $v_t$ can become slightly negative in discrete Euler steps when the Feller condition ($2\kappa\theta > \xi^2$) is tight. Replacing $v_t$ inside drift/diffusion square roots with $v_t^+ = \max(v_t, 0)$ (Lord et al., 2010) prevents domain errors while keeping unbiased convergence.

**Q21. Why scale only $\mu_0$ (baseline rate) rather than $\alpha$ when simulating Hawkes order bursts under shocks?**
Self-exciting Hawkes intensity $\lambda(t) = \mu_0 + \sum \alpha e^{-\beta(t-t_i)}$ becomes explosive (supercritical) if branching ratio $n^* = \alpha/\beta \ge 1$. Scaling only $\mu_0$ during volatility regimes increases order activity while strictly preserving subcritical stability.

**Q22. Explain the Avellaneda-Stoikov market maker's reservation price equation.**
$r(s, q, t) = s - q \gamma \sigma^2 (T - t)$ shifts the maker's indifference midpoint downward when holding excess long inventory ($q > 0$) so asks become more aggressive and bids step back, naturally mean-reverting inventory toward zero.

**Q23. What did the Stylized Facts validation experiment reveal?**
Across 450 simulation steps (`LIQUIDITY_DROUGHT`, `seed=42`, `AAPL`), fat tails (excess kurtosis `23.14`), volatility clustering (abs-return lag-1 ACF `+0.1528`), volume clustering (volume lag-1 ACF `+0.5872`), and spread widening emerged clearly. Unsigned bar-level square-root market impact ($\hat{\delta} = -0.3667$) did not emerge at the unsigned aggregate bar level because two-sided noise flow obscures directional impact without signed order imbalance—documented honestly in `notebooks/stylized_facts_validation.ipynb`.

**Q24. How do opening, closing, and volatility-halt reopening auctions clear orders?**
`CallAuctionEngine` buffers `LIMIT` and `MARKET` orders without matching, then maximizes tradable volume $\min(D(p), S(p))$, minimizes residual imbalance $|D(p) - S(p)|$, and minimizes distance to reference price $|p - p_{\text{ref}}|$.

---

## Section D: Backend API, Auth, DB & Strategy Sandbox (Q25–Q32)

**Q25. How is SQLite concurrency managed alongside exact decimal persistence?**
`storage/db.py` enables `PRAGMA journal_mode = WAL`, `PRAGMA foreign_keys = ON`, and `busy_timeout = 5000`, wraps financial writes in `BEGIN IMMEDIATE` transactions via `transaction_scope(..., immediate_lock=True)`, and locks in-memory state via `RLock`.

**Q26. How do rotating refresh tokens protect against stolen tokens?**
`RefreshTokenModel` hashes each issued refresh token and stores `revoked` + `replaced_by_id`. On `/auth/refresh`, presenting an already-revoked refresh token triggers reuse detection (`TOKEN_REUSE_DETECTED`) and immediately revokes all active refresh tokens for that user.

**Q27. How does WebSocket authentication work without exposing tokens cleanly in responses or leaking cross-user events?**
Market (`/ws/v1/market/{symbol}`) and private (`/ws/v1/private`) channels authenticate JWT access tokens before `websocket.accept()`, track connections per `user_id`, emit `ping` heartbeats, and send private fill/order messages exclusively to the owning user's sockets.

**Q28. Explain defense-in-depth inside the Rule 9 Strategy Sandbox.**
Layer 1: Static AST check (`validate_strategy_ast`) whitelists math/statistics/decimal/collections/SDK imports and rejects prohibited builtins (`eval`, `exec`, `open`) and dunder attributes (`__subclasses__`, `__mro__`). Layer 2: `python -I -B` subprocess runs in an isolated temporary directory with restricted `builtins.__import__`, restricted globals, POSIX `RLIMIT_AS` on Linux, and Windows/cross-platform `psutil` child-tree RSS polling + wall-clock timeout killers.

**Q29. What bug did Phase 10 security testing uncover in `SandboxedStrategyRunner`?**
On Windows `.venv`, `sys.executable` launches a ~4 MB launcher stub whose child process runs the real Python interpreter. Polling only `_proc.pid` missed allocations inside the child interpreter; Phase 10 fixed `_check_resources()` and `stop()` to traverse `p.children(recursive=True)`.

**Q30. How does `backtest/engine.py` prevent look-ahead bias?**
`bar_execution_delay >= 1` ensures intents emitted after observing bar `t` only become eligible for fill simulation at bar `t + delay` (`bar.open` causal arrival). `StrategyContext` receives only scalar/current bar fields, and `test_no_look_ahead_bias_future_mutation_does_not_alter_past` verifies future bar mutations leave all prior trades and equity unchanged.

**Q31. Why include parameter-sweep and walk-forward overfitting warnings?**
Grid searches over multiple combinations (`n_param_trials >= 12`), tiny OOS trade counts (`< 30`), OOS Sharpe collapse (`< 0.5 * IS`), or IS/OOS return sign flips indicate data snooping (Bailey et al., 2014). Surfacing automatic warnings prevents users from confusing in-sample curve fitting with robust generalization.

**Q32. Why keep matching-engine benchmarks separate from API/DB benchmarks?**
Pure `engine/` runs in-memory at **55k–63k orders/sec** (~15–18 µs/order at 10k–100k scale), whereas full persistence through SQLite `BEGIN IMMEDIATE` + Argon2/JWT checks reflects ACID I/O and risk overhead. Decoupling lets us isolate pure matching cost from DB latency during optimization.

---

## Section E: Surveillance, Multi-Market, Stretch ML & Deployment (Q33–Q40)

**Q33. How do the five Phase 8 surveillance detectors operate?**
`SurveillanceEngine` scans `EngineEvent` logs with configurable thresholds: **Spoofing** (large passive order cancelled within 2s mostly unfilled), **Layering** (`>= 3` distinct price levels on one side rapidly cancelled), **Wash Trading** (`buyer_participant_id == seller_participant_id`), **Quote Stuffing** (`>= 15` order/cancel messages in `<= 1.0s`), and **Momentum Ignition** (`>= 4` directional taker fills moving price `>= 50 bps`).

**Q34. What is the key caveat of the synthetic surveillance benchmark (`P=1.0, R=1.0, F1=1.0`)?**
Synthetic manipulation agents are parameterized clearly outside calm background noise flow, whereas real exchange order flow contains ambiguous institutional slicing and genuine fast cancellations. Accordingly, alerts and benchmarks display `EXPERIMENTAL_DISCLAIMER` stating results are non-legal research metrics.

**Q35. How do India and US market profiles co-exist inside one simulation?**
`MarketProfile` configures `IN` (`NSE`/`BSE`, `INR`, `Asia/Kolkata`, `09:15–15:30 IST`) and `US` (`NYSE`/`NASDAQ`, `USD`, `America/New_York`, `09:30–16:00 ET`), evaluating holidays/weekends/sessions via Python `zoneinfo` while keeping INR and USD ledgers strictly separate.

**Q36. Why did `test_india_and_us_market_profiles_and_fx_guard` reveal a subtle timezone insight?**
At `04:30 UTC` on Monday (`10:00 IST` in India = `OPEN`), New York (`UTC-5`) is `23:30 Sunday`—meaning the US exchange is in `WEEKEND` status rather than weekday after-hours `CLOSED`! Multi-market scheduling must account for day-boundary shifts across timezones.

**Q37. How does `ml/pipeline.py` enforce time-aware ML evaluation without leakage?**
Features use strictly trailing windows `[0..t]`, target `y[t] = (close[t+1] > close[t])` is separated from the OOS test set by a **1-bar purge gap** (`test_start = split_idx + 1`), `StandardScaler` fits on train folds only, CV uses `TimeSeriesSplit` inside the train block, and uncertainty is reported via Shannon entropy $H(p)$ and Brier score alongside majority-class baseline accuracy.

**Q38. How do external market data and news maintain strict separation from simulated execution?**
`ResilientFreeDataAdapter` caches external quotes with TTL, rate limits, backoff retries, and `SAMPLE` bundled CSV fallback (never pretending synthetic data is real), while `PublicNewsFeedAdapter` returns explicit `UNAVAILABLE` offline. External quotes remain read-only; all order matching runs solely in `MatchingEngine`.

**Q39. Why are there 36 findings in `pip-audit` while `npm audit --omit=dev` shows 0?**
Backend dependencies were pinned early in Phase 0/4 (`starlette 0.41.3`, `pyjwt 2.10.1`, `pyarrow 18.1.0`, `pytest 8.3.4`, `nbconvert 7.16.4`, `pip 24.0`), and upstream CVEs published against those pinned versions were detected honestly by `pip-audit`. Phase 10 documents exact patched upgrade versions without silently ignoring advisories.

**Q40. If porting TRADEX PRO to production low-latency C++ or Rust later, which module boundaries make that practical?**
Because `engine/` has **zero** imports from FastAPI, SQLAlchemy, Pydantic, or NumPy and communicates exclusively via `OrderRequest` commands and `EngineEvent` structs, `engine/` can be replaced by a pybind11/PyO3 C++/Rust extension implementing the identical command/event contract without rewriting `accounts/`, `risk/`, `api/`, or `frontend/`.
