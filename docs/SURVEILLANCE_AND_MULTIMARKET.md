# TRADEX PRO — Surveillance & Multi-Market Architecture (Phase 8 [EXTENDED])

> **Phase:** 8 Complete (Implemented & Verified — awaiting Phase 8 approval)
> **Modules:** `surveillance/`, `market_data/profiles.py`, `storage/models.py`, `storage/migrations/versions/8b2f1c4d9e01_phase8_alerts_and_investigation.py`, `api/routers/surveillance.py`, `api/routers/admin.py`, `api/routers/alerts_and_markets.py`, `frontend/src/components/` (`SurveillancePanel.tsx`, `AlertsAndMarketsPanel.tsx`, `AdminPanel.tsx`)

---

## 1. Market Surveillance Engine (`surveillance/`)

> **Experimental Disclaimer:** All surveillance detectors evaluate heuristic quantitative rules over synthetic or simulated matching-engine event streams (`EngineEvent`). Results are strictly experimental research metrics and **do NOT constitute legal or regulatory conclusions**.

### 1.1 Five Heuristic Detectors (`surveillance/detectors.py`)
`SurveillanceEngine.analyze_events(events)` consumes immutable `EngineEvent` logs and applies configurable thresholds from `SurveillanceRulesConfig`:

| Detector (`alert_type`) | Rule Identifier | Core Heuristic & Default Thresholds | Severity Escalation |
| :--- | :--- | :--- | :--- |
| **Spoofing** | `SPOOFING_LARGE_RAPID_CANCEL_V1` | Passive limit order `>= 100` qty cancelled within `<= 2.0s` (`<= 10%` filled) | `CRITICAL` if opposite-side fill occurs near cancel; else `HIGH` |
| **Layering** | `LAYERING_MULTI_LEVEL_CANCEL_V1` | Same participant & side cancels `>= 3` distinct price levels totaling `>= 60` qty within `<= 5.0s` | `HIGH` |
| **Wash Trading** | `WASH_TRADE_SELF_CROSS_V1` | Executed `Trade` where `buyer_participant_id == seller_participant_id` (`qty >= 1`) | `CRITICAL` |
| **Quote Stuffing** | `QUOTE_STUFFING_MSG_BURST_V1` | `>= 15` order accept/amend/cancel messages per `(participant, symbol)` within `<= 1.0s` | `HIGH` |
| **Momentum Ignition** | `MOMENTUM_IGNITION_BURST_V1` | `>= 4` same-side aggressive `TAKER` fills moving price monotonically `>= 50 bps` within `<= 5.0s` | `HIGH` (`>= 100 bps`) / `MEDIUM` |

Every alert persists `id`, `event_id`, `participant_id`, `symbol`, `alert_type`, `rule_name`, `severity`, `status` (`OPEN` | `INVESTIGATING` | `DISMISSED` | `ESCALATED`), `evidence_json`, `investigation_history_json`, and `detected_at`.

### 1.2 Measured Synthetic Evaluation (`surveillance/evaluation.py`, `seed=42`)
Executed against `run_surveillance_benchmark(seed=42)` across `309` matching-engine events (`5` symbols: `AAPL`, `MSFT`, `RELIANCE`, `TCS`, `NVDA`; `10` honest participants; `7` synthetic manipulative episodes across all 5 detectors):
- **Overall Precision:** `1.0` | **Overall Recall:** `1.0` | **Overall F1:** `1.0` | **Overall FPR:** `0.0`
- All 5 detectors (`SPOOFING` 2/2, `LAYERING` 1/1, `WASH_TRADING` 2/2, `QUOTE_STUFFING` 1/1, `MOMENTUM_IGNITION` 1/1) achieved `precision=1.0`, `recall=1.0`, `f1_score=1.0`, `false_positive_rate=0.0` on the clean deterministic synthetic corpus.

---

## 2. Multi-Market Profiles & FX Valuation Guard (`market_data/profiles.py`)

- **India Profile (`IN`):** Exchanges `NSE`, `BSE`; Currency `INR`; Timezone `Asia/Kolkata`; Pre-open `09:00–09:08 IST`; Regular session `09:15–15:30 IST`; configurable holiday calendar (`with_holidays(...)`).
- **US Profile (`US`):** Exchanges `NYSE`, `NASDAQ`; Currency `USD`; Timezone `America/New_York`; Pre-open `04:00–09:30 ET`; Regular session `09:30–16:00 ET`; configurable holiday calendar.
- **Segregated Accounting + Explicit FX Guard (`FXRateSnapshot`, `combine_currency_balances_with_fx`):**
  - INR and USD ledger accounts are never combined implicitly.
  - Combined valuation rejects `float` rates, non-positive rates, naive timestamps, or missing FX pairs, requiring an explicit `Decimal` rate and timezone-aware UTC timestamp (`as_of`).

---

## 3. Price Alerts, Notifications & Admin Panel

- **Price Alerts (`PriceAlertModel`, `api/routers/alerts_and_markets.py`):** Per-user `ABOVE` / `BELOW` Decimal price thresholds evaluated immediately on creation and on demand via `POST /api/v1/price-alerts/evaluate`.
- **RBAC Admin Control Panel (`api/routers/admin.py`, `AdminPanel.tsx`):** Strictly gated behind `require_admin` (`403` for regular `USER`s) with immutable `AuditLogModel` logging for user activation/role changes (`PATCH /admin/users/{id}`), trading halts (`POST /admin/instruments/{symbol}/halt` enforced inside `submit_user_order`), exchange fee updates (`PUT /admin/exchanges/{code}/fees`), risk limit overrides (`PUT /admin/risk/limits`), system health (`GET /admin/health`), and audit log inspection (`GET /admin/audit-logs`).

---

## 4. Known Limitations

1. **Synthetic Evaluation Scope:** High benchmark precision/recall/F1 (`1.0`) reflects separation between injected synthetic manipulation episodes and calm synthetic noise flow; real-world market calibration requires labeled exchange tick supervision not included here.
2. **Real-Time Alert Streaming:** `PriceAlertModel` evaluation triggers on creation, simulation demand, or `POST /price-alerts/evaluate` rather than an asynchronous external push notification email/SMS gateway (zero external accounts rule).
3. **Stretch Features Not Yet Built:** Phase 9 Stretch modules (free-tier external adapters, time-aware ML, news module) remain gated until explicitly requested.

---

## 5. Measured Verification (2026-12-17)

- **Frontend:** `tsc --noEmit` (`0` errors), Vitest (`3 passed (3)` files, `9 passed (9)` tests), `vite build` (`1653 modules transformed`, `dist/assets/index-C96aGN4q.js 464.22 kB`).
- **Backend Lint & Typecheck:** `ruff check` (`All checks passed!`), `mypy --strict` (`Success: no issues found in 72 source files`).
- **Backend Tests & Coverage (`pytest tests --cov --cov-report=term-missing -v`):** **`76 passed, 15 warnings in 28.14s`**, **`86%` total coverage** across `7,204` statements (`1,816` branches), including `surveillance/detectors.py` `91%`, `surveillance/evaluation.py` `100%`, `market_data/profiles.py` `91%`.
