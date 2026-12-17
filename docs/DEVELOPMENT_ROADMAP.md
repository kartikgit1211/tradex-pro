# TRADEX PRO — Development Roadmap & Risk Register

> **Phase:** 0 (Planning & Architecture — awaiting approval)
> **Assumed Timeline:** 16 weeks (~4 months) | **Priority Order:** Correctness > Accounting Integrity > Determinism > Security > Tests > Performance > UI Polish > Breadth

---

## 1. Scope Tiers

- **CORE (Must be excellent — Phases 1–7, 10, 11):** Matching engine, event system & replay, accounts/ledger/risk, multi-agent market simulation, auth & FastAPI/WebSocket backend, minimal then full React dashboard, sandboxed strategy & backtesting lab, full tests/benchmarks/CI/Docker, final academic documentation.
- **EXTENDED (Phase 8 — only after Core is approved):** Surveillance detectors (spoofing, layering, wash trading, quote stuffing, momentum ignition), India/US dual-market profiles with segregated INR/USD accounting, price alerts, admin panel.
- **STRETCH (Phase 9 — only if time remains AND explicit user approval is given):** Free-tier market data adapters, time-aware ML analytics, attributed news module.

---

## 2. Phased Roadmap & Effort Estimates

| Phase | Name | Tier | Est. Duration | Key Deliverables & Exit Gate |
| :-: | :--- | :--- | :---: | :--- |
| **0** | Planning & Architecture | CORE | 0.5 wk | 8 planning docs in `docs/` + `PROJECT_STATUS.md`. **Gate: User approval.** |
| **1** | Matching Engine & Event System | CORE | 2.0 wks | `engine/` (book, 6 order types, 4 TIFs, STP, FSM, idempotency, events, snapshots, replay), Hypothesis & unit tests (>90% cov), 10k/100k/1M benchmarks, `MATCHING_ENGINE_DESIGN.md` updated with real numbers. |
| **2** | Accounts, Ledger & Risk Engine | CORE | 1.5 wks | `accounts/` & `risk/` (double-entry ledger, positions, P&L, margin/liquidation, pre-trade checks, maker/taker fees, reconciliation suite, CSV export). |
| **3** | Market Simulation | CORE | 2.0 wks | `simulation/` & `agents/` (5–20 symbols, GBM/Heston/Merton, Cholesky, Poisson/Hawkes, 6 agent types, latency, shocks, auctions/halts, replay determinism test, `notebooks/stylized_facts_validation.ipynb`, `MATHEMATICAL_MODELS.md` updated). |
| **4** | Backend API, Auth & Security | CORE | 2.0 wks | `storage/` (19 tables, SQLite WAL + Alembic) & `api/` (`/api/v1` REST, JWT+refresh, Argon2, RBAC, ownership checks, rate limit, audit log, WebSockets, `DATABASE_DESIGN.md` & `API_SPECIFICATION.md` updated). |
| **5** | Minimal Dashboard (Vertical Slice) | CORE | 1.5 wks | `frontend/` (login, L2 ladder, candlestick chart, order ticket, open orders, positions/P&L, time & sales, sim controls; dark theme; loading/error/empty states). *Requires Node.js 20+.* |
| **6** | Strategy & Backtesting Lab | CORE | 2.0 wks | `strategies/` & `backtest/` (SDK, Rule 9 isolated subprocess sandbox, 12 built-in strategies, fill/slippage/impact model, metrics, walk-forward, overfitting warnings, HTML/PDF reports). |
| **7** | Full Trading Terminal | CORE | 1.5 wks | Complete UI: depth chart, heatmap, L1/L2/L3, indicators, ledger/risk/strategy/backtest consoles, scenario selector, settings. |
| **8** | Surveillance & Multi-Market | EXTENDED | 1.5 wks | `surveillance/` (5 manipulation detectors, precision/recall/F1 eval), India/US profiles (INR/USD strict separation), price alerts, admin panel. *Only after Core approval.* |
| **9** | Stretch Modules | STRETCH | 1.0 wk (opt.) | Free-tier data adapters, time-aware ML, attributed news. *Only with explicit approval.* |
| **10** | Quality, Security & Deployment | CORE | 1.0 wk | Full E2E (Playwright), security/sandbox escape suite, profiling, Ruff/Mypy/CI, Docker Compose clean-checkout verification, demo seed/reset. |
| **11** | Final Academic Documentation | CORE | 0.5 wk | Consolidated report, UML/DFD/ER/Use-case Mermaid diagrams, installation/user/screenshot guides, 40 viva Q&As (describing only verified implemented behavior). |

**Total Core Estimate:** ~13.5 weeks (comfortably fits a 16-week / 4-month window, leaving ~2.5 weeks buffer for Extended Phase 8 or viva prep).

---

## 3. Approval Protocol

At the end of every phase, execution stops and reports:
1. Actual verbatim test/benchmark output
2. What was built, files changed, and technical decisions made
3. Known limitations and incomplete items
4. Documentation written/updated for that phase
5. Updated `PROJECT_STATUS.md`

Work on Phase $N+1$ begins **only** after explicit user approval.
