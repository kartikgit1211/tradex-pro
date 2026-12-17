# TRADEX PRO — Stretch Modules Architecture (Phase 9 [STRETCH])

> **Phase:** 9 Complete (Implemented & Verified — awaiting Phase 9 approval)
> **Modules:** `market_data/providers.py`, `market_data/news.py`, `ml/pipeline.py`, `api/routers/stretch.py`, `frontend/src/components/StretchLabPanel.tsx`

---

## 1. Free-Tier Market Data Providers (`market_data/providers.py`)

- **Strict Execution Separation (Rule 5 & Section 6):** `ExternalQuote` carries `data_source` (`DELAYED`, `HISTORICAL`, or `SAMPLE`) and an explicit notice confirming external quotes supply **information only** while all virtual order matching executes exclusively inside local `MatchingEngine`.
- **Resilience Features (`ResilientFreeDataAdapter`):**
  - **TTL Cache:** In-memory thread-safe quote cache (`cache_ttl_sec=30.0`) tracking `cache_hits` and `cache_misses`.
  - **Rate Limiting:** Sliding-window quota limiter (`max_requests_per_min=20`) tracking `rate_limit_blocks`.
  - **Retries & Backoff:** Retries transient HTTP `429` / `5xx` errors (`max_retries=2`) with exponential backoff.
  - **Freshness Monitoring & Health Telemetry:** Tracks `age_seconds`, `is_stale` against `freshness_max_age_sec=900.0`, `last_success_iso`, and `last_error` (`HEALTHY | DEGRADED | FALLBACK`).
  - **Bundled CSV Fallback (`BundledSampleCSVProvider`):** Generates/reads deterministic offline CSVs (`storage/historical/{SYMBOL}_sample.csv`) strictly labeled `SAMPLE` ("Bundled Offline Reference CSV — Not Real Live Quotes") whenever offline or upstream endpoints fail.

---

## 2. Time-Aware ML Analytics (`ml/pipeline.py`)

> **Educational Disclaimer (`ML_EDUCATIONAL_DISCLAIMER`):** Evaluated strictly chronologically with zero random splits and a 1-bar purge gap. Financial time series exhibit regime shifts and low SNR; outputs are probabilistic indicators with explicit uncertainty and NOT trading advice.

- **Causal Features (`build_causal_feature_matrix`):** Computes 7 strictly causal features at index `t` using only bars `[0..t]`: `ret_1`, `ret_5`, `vol_10`, `ma_ratio_5_20`, `rsi_14`, `spread_bps`, `vol_ratio_10`.
- **Chronological Split & Purge (`train_and_evaluate_time_aware_model`):** Splits chronologically (`train_ratio=0.70` default) with a **1-bar purge gap** (`test_start = split_idx + 1`) so target `y[t] = (close[t+1] > close[t])` never leaks into test windows. Evaluates internal `TimeSeriesSplit` CV within training data only.
- **Supported Classifiers (`scikit-learn==1.6.1`):** `logistic_regression` (`StandardScaler` fit on train fold only), `random_forest`, and `gradient_boosting`.
- **Honest Metrics & Uncertainty:** Reports out-of-sample `accuracy`, `balanced_accuracy`, `baseline_majority_accuracy`, `precision`, `recall`, `f1_score`, `roc_auc`, `brier_score`, `cv_accuracy_mean`, `cv_accuracy_std`, sorted normalized `feature_importance`, and Shannon entropy uncertainty `H(p)` (`latest_entropy_uncertainty`, `latest_confidence`).

---

## 3. News Module (`market_data/news.py`)

- `PublicNewsFeedAdapter` reads public RSS feeds when live HTTP is explicitly enabled and parses real attributed `NewsHeadline` entries (`title`, `source`, `url`, `published_at`).
- When offline (`allow_live_http=False` default) or unreachable/empty, it returns `status="UNAVAILABLE"` with explicit reason `"Live external HTTP disabled in offline mode; synthetic news is prohibited."` and `headlines=()`.

---

## 4. Known Limitations

1. **Offline HTTP Default:** `TradingRuntime` initializes `ResilientFreeDataAdapter` and `PublicNewsFeedAdapter` with `allow_live_http=False` by default so offline runs never hang or emit unexpected external traffic; end-to-end provider cache/retry/RSS paths are tested offline via `httpx.MockTransport`.
2. **Sample Fallback Series:** Offline CSV fallback datasets are clearly tagged `SAMPLE`, not live/real historical prices.
3. **Tabular Horizon Scope:** Time-aware ML models predict 1-bar ahead direction over single-asset bars cleanly for pedagogical comparison rather than live high-frequency alpha execution.

---

## 5. Measured Verification (2026-12-17)

- **Backend Lint & Typecheck:** `ruff check` (`All checks passed!`), `mypy --strict` (`Success: no issues found in 77 source files`).
- **Backend Tests & Coverage (`pytest tests --cov --cov-report=term-missing -v`):** **`82 passed, 15 warnings in 39.91s`**, **`86%` total coverage** across `7,629` statements / `1,888` branches (`market_data/providers.py` `91%`, `market_data/news.py` `83%`, `ml/pipeline.py` `91%`).
- **Frontend:** `tsc --noEmit` (`0` errors), Vitest (`4 passed (4)` files, `10 passed (10)` tests), `vite build` (`1654 modules transformed`, `dist/assets/index-DxUvNIlN.js 474.03 kB`).
