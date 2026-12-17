# TRADEX PRO — Mathematical Models & Market Simulation Plan

> **Phase:** 3 (Implemented & Verified — awaiting Phase 3 approval)
> **Scope:** Core (Phase 3 simulation models + Phase 6 execution models)

---

## 1. Arithmetic Boundary: Continuous Math vs. Exact Execution

Stochastic price processes, volatility surfaces, and optimal control formulas operate in `float64` (NumPy/SciPy) to compute **latent fundamental values** $V_t$ and **agent target prices/quantities**. Before any order enters `risk/` or `engine/`, values are quantized to exact instrument tick and lot increments (`int` ticks / `Decimal`). Thus, continuous simulation math never introduces floating-point drift into cash, positions, or the double-entry ledger.

---

## 2. Fundamental Value & Multi-Asset Correlation Models

### 2.1 Geometric Brownian Motion (GBM)
**SDE:**
$$dV_t = \mu V_t \, dt + \sigma V_t \, dW_t$$
**Exact log-Euler discretization:**
$$V_{t+\Delta t} = V_t \exp\!\left(\left(\mu - \frac{1}{2}\sigma^2\right)\Delta t + \sigma \sqrt{\Delta t}\, Z\right), \quad Z \sim \mathcal{N}(0, 1)$$
- **Parameters:** drift $\mu$, annualized volatility $\sigma > 0$, time step $\Delta t$, initial value $V_0 > 0$.
- **Assumptions & Limitations:** Constant volatility, log-normal returns, zero jumps—fails to produce fat tails or volatility clustering on its own (used as baseline/benchmark).
- **Reference:** Black & Scholes (1973); Glasserman (2003), *Monte Carlo Methods in Financial Engineering*.

### 2.2 Heston Stochastic Volatility Model
**Coupled SDEs:**
$$dV_t = \mu V_t \, dt + \sqrt{v_t} V_t \, dW_t^{(1)}$$
$$dv_t = \kappa (\theta - v_t) \, dt + \xi \sqrt{v_t} \, dW_t^{(2)}, \quad \text{Corr}(dW_t^{(1)}, dW_t^{(2)}) = \rho$$
**Discretization (Full Truncation Euler-Maruyama):**
$$v_{t+\Delta t} = v_t + \kappa(\theta - v_t^+)\Delta t + \xi\sqrt{v_t^+\Delta t}\,Z_2, \quad v_t^+ = \max(v_t, 0)$$
$$V_{t+\Delta t} = V_t \exp\!\left(\left(\mu - \frac{1}{2}v_t^+\right)\Delta t + \sqrt{v_t^+\Delta t}\,Z_1\right)$$
where $Z_1 = \rho Z_2 + \sqrt{1-\rho^2}\,Z_\perp$ with independent $Z_2, Z_\perp \sim \mathcal{N}(0,1)$.
- **Parameters:** mean-reversion speed $\kappa > 0$, long-run variance $\theta > 0$, vol-of-vol $\xi > 0$, leverage correlation $\rho \in (-1, 1)$, initial variance $v_0 > 0$. Monitor Feller condition $2\kappa\theta > \xi^2$.
- **Assumptions & Limitations:** Captures volatility clustering and leverage skew ($\rho < 0$), but continuous paths without discrete jumps; full-truncation prevents negative square roots when Feller is violated.
- **Reference:** Heston (1993), *Review of Financial Studies*; Lord, Koekkoek & Van Dijk (2010).

### 2.3 Merton Jump-Diffusion Model
**SDE:**
$$\frac{dV_t}{V_{t^-}} = (\mu - \lambda \bar{k})\,dt + \sigma\,dW_t + (J - 1)\,dN_t$$
where $N_t \sim \text{Poisson}(\lambda t)$, $\ln J \sim \mathcal{N}(\mu_J, \sigma_J^2)$, and $\bar{k} = \mathbb{E}[J - 1] = \exp(\mu_J + \frac{1}{2}\sigma_J^2) - 1$.
- **Parameters:** diffusion $(\mu, \sigma)$, jump intensity $\lambda \ge 0$, jump log-mean $\mu_J$, jump log-std $\sigma_J > 0$.
- **Assumptions & Limitations:** Produces heavy tails and sudden discontinuities (news shocks / flash moves), though jump intensity $\lambda$ is static unless combined with Hawkes/regime switching.
- **Reference:** Merton (1976), *Journal of Financial Economics*.

### 2.4 Correlated Multi-Asset Generation (Cholesky)
Given $N$ symbols with target correlation matrix $\Sigma \in \mathbb{R}^{N \times N}$ (symmetric positive semi-definite):
1. Validate symmetry and eigenvalues ($\lambda_{\min}(\Sigma) > 0$; apply nearest-SPD projection if user supplies a near-singular matrix and log a warning).
2. Compute lower-triangular Cholesky factor $L$ such that $\Sigma = L L^\top$.
3. Transform independent standard normals $Z \sim \mathcal{N}(0, I_N)$ via $\tilde{Z} = L Z$.
4. **Empirical validation:** Measure sample Pearson correlation matrix of simulated log-returns and assert deviation against $\Sigma$ within Monte Carlo tolerance.

---

## 3. Order Arrival & Microstructure Agent Models

### 3.1 Hawkes Self-Exciting Arrival Process
**Conditional intensity (exponential kernel):**
$$\lambda(t) = \mu_0 + \sum_{t_i < t} \alpha \, e^{-\beta (t - t_i)}$$
- **Stability condition:** Branching ratio $n^* = \alpha / \beta < 1$.
- **Simulation:** Ogata's thinning algorithm (exact, $O(1)$ recursive update of $A(t) = \sum e^{-\beta(t-t_i)}$).
- **Purpose:** Models order-flow clustering, bursts of activity during news shocks, and liquidity cascades.
- **Reference:** Hawkes (1971); Bacry, Mastromatteo & Muzy (2015).

### 3.2 Avellaneda-Stoikov Inventory-Aware Market Maker
- **Reservation (indifference) price:**
$$r(s, q, t) = s - q \gamma \sigma^2 (T - t)$$
- **Optimal total spread:**
$$\delta^a + \delta^b = \gamma \sigma^2 (T - t) + \frac{2}{\gamma} \ln\!\left(1 + \frac{\gamma}{k}\right)$$
where $s$ is current mid/reference price, $q$ is signed inventory, $\gamma > 0$ is risk-aversion, $\sigma^2$ is local variance estimate, $T - t$ is remaining horizon (or rolling horizon $\tau$ in continuous sessions), and $k$ is order-book intensity decay parameter.
- **Quotes emitted:** Bid at $\lfloor r - \delta/2 \rfloor_{\text{tick}}$, Ask at $\lceil r + \delta/2 \rceil_{\text{tick}}$, routed strictly as `LIMIT` (or `POST_ONLY`) orders through the matching engine.
- **Limitations:** Assumes symmetric exponential fill intensity; inventory limits and volatility halts cap runaway quoting in crisis regimes.
- **Reference:** Avellaneda & Stoikov (2008), *Quantitative Finance*.

### 3.3 Almgren-Chriss Optimal Execution & Implementation Shortfall
Given target parent quantity $X$ over horizon $T$ split into $N$ slices $x_1, \dots, x_N$ ($\sum x_k = X$):
- **Linear temporary + permanent impact model:**
  - Permanent impact: $g(v) = \gamma_{\text{perm}} v$
  - Temporary impact: $h(v) = \epsilon\,\text{sgn}(v) + \eta v$
- **Optimal trajectory** minimizes $\mathbb{E}[\text{IS}] + \lambda_{\text{risk}}\,\text{Var}[\text{IS}]$, yielding closed-form hyperbolic-sine schedule controlled by urgency parameter $\kappa_{\text{AC}} = \sqrt{\lambda_{\text{risk}} \sigma^2 / \eta}$.
- **Metrics reported:** Implementation Shortfall (arrival mid vs. realized VWAP + fees), TWAP/VWAP tracking error.
- **Reference:** Almgren & Chriss (2001), *Journal of Risk*.

### 3.4 Additional Agent Classes (All Trade via Matching Engine Only)
1. **Noise Traders:** Poisson/Hawkes arrivals, random side, size drawn from log-normal/power-law distribution, mix of aggressive (`MARKET`/crossing `LIMIT`) and passive (`LIMIT`) orders.
2. **Momentum Agents:** Trade in direction of short-vs-long EMA/return signal when signal exceeds threshold.
3. **Mean-Reversion Agents:** Fade deviations of mid-price from rolling fair/VWAP estimate beyond z-score band.
4. **Informed Traders:** Observe noisy fundamental signal $\hat{V}_t = V_t + \varepsilon_t$ and trade when $|s_t - \hat{V}_t|$ exceeds half-spread + transaction fee.
5. **Institutional Execution Agents:** Execute large parent orders via TWAP, VWAP, or Almgren-Chriss schedules.

---

## 4. Stylized Facts Validation & Auction/Halt Rules (Phase 3 Implemented)

### 4.1 Implemented Session, Auction & Halt Rules (`simulation/auctions.py`)
1. **Call Auctions (`OPENING_AUCTION`, `REOPEN_AUCTION`, `CLOSING_AUCTION`):**
   - Buffers `LIMIT` and `MARKET` orders without continuous matching.
   - Solves single equilibrium clearing price $p^*$ that: (1) maximizes executable matched volume $\min(D(p), S(p))$, (2) minimizes absolute order imbalance $|D(p) - S(p)|$, and (3) minimizes $|p - p_{\text{ref}}|$.
   - Clears eligible orders in price-time priority (`MARKET` first, then aggressive `LIMIT`, then sequence FIFO); remaining `GTC`/`DAY` limit orders carry over into `CONTINUOUS` trading via `MatchingEngine`.
2. **Volatility Halts & Circuit Breakers:**
   - **Volatility Halt:** Triggered if any continuous trade price deviates by $\ge 8\%$ (`volatility_halt_pct = 0.08`) from the symbol's last reference/auction price.
   - **Circuit Breaker:** Triggered if any continuous trade price deviates by $\ge 15\%$ (`circuit_breaker_pct = 0.15`) from `day_open_price`.
   - Halted symbols suspend continuous matching for `halt_duration_steps` (default `8` steps), then transition to `REOPEN_AUCTION` -> `CONTINUOUS`.
3. **Latency Model (`simulation/latency.py`):**
   - Every agent order passes through a deterministic min-heap `DelayedOrderScheduler` adding `participant_delay_ns + network_delay_ns + exchange_delay_ns + deterministic_jitter_ns` before delivery to `MatchingEngine`.
4. **Hawkes Stability Fix:**
   - During crisis/shock regimes (`arrival_multiplier > 1`), only the baseline arrival rate $\mu_0$ is scaled (`eff_mu = mu0 * mult`) while keeping the self-exciting branching ratio $\alpha / \beta < 1$ strictly subcritical.

### 4.2 Observed Stylized-Facts Experiment (`notebooks/stylized_facts_validation.ipynb`)
Executed 450 steps across 5 correlated symbols (`AAPL`, `MSFT`, `NVDA`, `TSLA`, `JPM`), `seed=42`, `Heston` fundamentals (`kappa=2.5, theta=0.05, xi=0.45, rho=-0.65`), `target_corr=0.45`, and `ScenarioKind.LIQUIDITY_DROUGHT`:

| Metric (`AAPL`) | Measured Value | Interpretation |
| :--- | :---: | :--- |
| **Total Sim Trades (5 symbols)** | 3,145 (631 `AAPL` continuous) | All routed through `MatchingEngine` |
| **Excess Kurtosis / Skewness** | `23.1390` / `1.5226` | **Fat tails emerged** strongly |
| **Mean Spread / Std** | `2.4626` / `4.2123` | **Spread dynamics emerged** (widened in drought) |
| **Lag-1 Return ACF ($r_t$)** | `-0.1384` | Mild bid-ask bounce on short 1-min mid moves |
| **Lag-1 Abs Return ACF ($|r_t|$)** | `+0.1528` | **Volatility clustering emerged** |
| **Lag-1 Volume ACF ($V_t$)** | `+0.5872` | **Volume clustering emerged** |
| **Unsigned Impact $\hat{\delta}$ / $R^2$** | `-0.3667` / `0.0308` | **Did not emerge as $+0.5$** on unsigned bar volume (two-sided noise volume vs. thin drought jumps; requires signed order-imbalance regression) |
| **1-Min Mid-Return Cross-Corr** | `-0.066` to `+0.094` | **Muted at 1-min bar scale** because 1-min fundamental step std (~0.07%) < MM spread & informed edge threshold (`0.3%`); Cholesky correlation on fundamental engine itself verified `< 0.06` max error over 4,000 steps |
