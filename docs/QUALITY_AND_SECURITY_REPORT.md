# TRADEX PRO — Quality, Security, Profiling & Deployment Report (Phase 10 [CORE])

> **Phase:** 10 Complete (Implemented & Verified — awaiting Phase 10 approval)
> **Scope:** Security review, financial invariants & replay determinism, end-to-end tests, `cProfile` profiling, dependency audits, CI/CD, and Docker Compose packaging.

---

## 1. Security Review Summary (`tests/security/`)

| Control Area | Verification Evidence | Hardening Applied / Observed Outcome |
| :--- | :--- | :--- |
| **Authentication & JWT Handling** | `test_api_auth_and_security.py`, `test_phase10_security_review.py` | Argon2id password hashing; forged/wrong-secret JWTs return `401`; refresh token reuse revokes user token family; `logout` revokes active token. |
| **RBAC & IDOR Ownership Isolation** | `test_phase10_security_review.py`, `test_phase8_api.py` | Regular `USER` role receives `403` on `/admin/*` and `/surveillance/*`; cross-user access (`orders`, `accounts`, `positions`, `ledger`, `export`, `backtests`, `strategies`, `price-alerts`) blocked with `403`. |
| **Input & SQL Injection Resistance** | `test_phase10_security_review.py`, `api/schemas.py` | Parameterized SQLAlchemy ORM queries reject SQLi payloads (`401`/`404`/`422`); float money rejected by Pydantic `@field_validator` (`422`). |
| **Strategy Sandbox Isolation (Rule 9)** | `test_sandbox_isolation.py`, `test_phase10_security_review.py` | AST blocks prohibited imports (`os`, `builtins`, `ctypes`, `importlib`, `subprocess`, `socket`) & dunder escapes (`__mro__`, `__subclasses__`); runtime blocks recursive child RSS overshoot. **Finding fixed:** Updated `strategies/sandbox.py` `_check_resources()` and `stop()` to sum RSS across `p` and `p.children(recursive=True)` because Windows `.venv\Scripts\python.exe` spawns a 4 MB launcher stub around the real interpreter child. |
| **Secrets Hygiene** | `.gitignore`, `.env.example`, `docker-compose.yml` | `.env` ignored by Git; `docker-compose.yml` requires `${JWT_SECRET_KEY:?...}` without hardcoded production secrets. |

---

## 2. Dependency Audits (Measured 2026-12-17)

- **Python Consistency (`python -m pip check`):** `No broken requirements found.`
- **Python Vulnerability Scan (`.venv\Scripts\pip-audit.exe --local`):** Reported **36 known vulnerabilities across 6 pinned packages** (`tradex-pro 0.1.0` local editable skipped by PyPI lookup):
  - `nbconvert==7.16.4` (4 advisories; fixes `7.17.0`/`7.17.1`)
  - `pip==24.0` (6 advisories; fixes `25.3`–`26.2`)
  - `pyarrow==18.1.0` (1 advisory `PYSEC-2026-113`; fix `23.0.1`)
  - `pyjwt==2.10.1` (17 advisories; fixes `2.12.0`–`2.15.0`)
  - `pytest==8.3.4` (1 advisory `PYSEC-2026-1845`; fix `9.0.3`)
  - `starlette==0.41.3` (7 advisories; fixes `0.47.2`–`1.3.1`)
  - *Action Note:* Preserved pinned compatibility versions for Phase 10 regression stability; upgrade plan for production deployment should bump `pyjwt>=2.15.0`, `fastapi`/`starlette>=0.49.1`, `pyarrow>=23.0.1`, `nbconvert>=7.17.1`, and `pip>=26.2`.
- **Frontend Production Audit (`npm audit --omit=dev`):** **`found 0 vulnerabilities`**.

---

## 3. Performance Profiling (`scripts/profile_hotspots.py`)

Measured with `cProfile` (`pstats` sorted by `cumtime`):

1. **`MatchingEngine` (20,000 mixed LIMIT orders):** `1,335,305` function calls in **`1.242 seconds`**:
   - `engine/matching.py:submit_order`: `1.439s` cumtime (`0.264s` self)
   - `engine/matching.py:_match_and_rest`: `0.837s` cumtime (`0.196s` self)
   - `engine/matching.py:_emit` + `engine/events.py:emit`: `0.485s` cumtime (`65,998` events generated)
   - `engine/events.py:next_id`: `0.070s`
2. **`MarketSimulator` (5 symbols × 80 steps = 2,765 orders, 1,580 fills):** `1,163,266` function calls in **`0.898 seconds`**:
   - `risk/gateway.py:submit_order`: `0.618s` cumtime
   - `risk/gateway.py:_process_engine_events`: `0.188s` cumtime
   - `risk/limits.py:check_pre_trade`: `0.157s` cumtime
   - `accounts/account.py:settle_fill`: `0.136s` cumtime
   - `accounts/ledger.py:post`: `0.126s` cumtime (`5,507` double-entry lines)

*Profiling Insight:* Pure engine event-object allocation/string ID formatting accounts for ~34% of matching CPU time, while simulation gateway + double-entry decimal accounting run in < 0.35 ms/order end-to-end.

---

## 4. CI, Packaging & Verification Status

- **CI Pipeline (`.github/workflows/ci.yml`):** Runs Python Ruff lint, strict Mypy, full `pytest tests --cov`, plus Node 20 TypeScript check, Vitest, and Vite production build.
- **Deployment Artifacts:** [`Dockerfile`](file:///c:/Users/Kartik/.gemini/tradex-pro/Dockerfile), [`frontend/Dockerfile`](file:///c:/Users/Kartik/.gemini/tradex-pro/frontend/Dockerfile), [`frontend/nginx.conf`](file:///c:/Users/Kartik/.gemini/tradex-pro/frontend/nginx.conf), [`docker-compose.yml`](file:///c:/Users/Kartik/.gemini/tradex-pro/docker-compose.yml), [`.dockerignore`](file:///c:/Users/Kartik/.gemini/tradex-pro/.dockerignore), [`Makefile`](file:///c:/Users/Kartik/.gemini/tradex-pro/Makefile), [`.env.example`](file:///c:/Users/Kartik/.gemini/tradex-pro/.env.example) (fixed `DATABASE_URL` to synchronous SQLite driver `sqlite:///./storage/tradex_pro.db`), and [`README.md`](file:///c:/Users/Kartik/.gemini/tradex-pro/README.md).
- **Test & Quality Checks:**
  - `ruff check`: `All checks passed!`
  - `mypy` strict (`78 source files`): `Success: no issues found in 78 source files`
  - `pytest tests --cov --cov-report=term-missing -v`: **`90 passed, 1 skipped, 17 warnings in 48.62s`**, **`86%` total coverage** (`7,641` statements / `1,892` branches).
  - `frontend`: `tsc --noEmit` (`0` errors), Vitest (`4 passed (4)` / `10 passed (10)`), `vite build` (`1654 modules transformed`, `dist/assets/index-Dkfb56Nv.js 474.09 kB`).

---

## 5. Known Limitations (Honest Environment Constraints)

1. **Docker Daemon Not Installed Locally:** `docker` and `docker-compose` are not installed on this Windows host, so `docker compose up --build` could not be executed locally to verify live container build/startup from a clean checkout.
2. **Playwright Headless Browser Skip Inside Sandbox:** `tests/e2e/test_playwright_e2e.py` skipped cleanly on Windows AppContainer sandbox (`msedge.exe` failed Crashpad named-pipe creation `TransactNamedPipe: The pipe has been ended (0x6D)` and Playwright browser binary download was declined). The full register -> login -> partial fill -> cancel -> portfolio/ledger -> backtest flow is verified end-to-end against `TestClient` in [`tests/e2e/test_api_full_user_journey.py`](file:///c:/Users/Kartik/.gemini/tradex-pro/tests/e2e/test_api_full_user_journey.py), and CI/unrestricted hosts can run `pytest tests/e2e/test_playwright_e2e.py` directly.
3. **PyPI Dependency Advisories:** See Section 2 for the 6 packages flagged by `pip-audit --local`.
