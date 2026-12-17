"""Deterministic HTTP/API E2E journey: register, login, partial fill, cancel, ledger, backtest."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api import Settings, create_app


def test_complete_e2e_user_journey_via_live_app(tmp_path: Path) -> None:
    db_file = tmp_path / "e2e_api.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret_key="test-secret-key-for-phase-10-api-e2e-journey-32b",
        enable_background_sim=False,
        rate_limit_auth_per_min=100,
        rate_limit_api_per_min=2000,
    )
    with TestClient(create_app(settings)) as client:
        # 1. Register + Login
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "journey@tradex.local",
                "username": "journeyuser",
                "password": "JourneyPass123!",
            },
        )
        assert reg.status_code == 201
        login = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "journeyuser", "password": "JourneyPass123!"},
        )
        assert login.status_code == 200
        hdr = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # 2. Place BUY LIMIT 30 @ 225.01 on AAPL (best ask 25 @ 225.01) -> PARTIALLY_FILLED
        ord_res = client.post(
            "/api/v1/orders",
            headers={**hdr, "Idempotency-Key": "e2e-ord-1"},
            json={
                "symbol": "AAPL",
                "side": "BUY",
                "order_type": "LIMIT",
                "qty": "30",
                "price": "225.01",
                "tif": "GTC",
            },
        )
        assert ord_res.status_code == 201
        odata = ord_res.json()
        assert odata["status"] == "PARTIALLY_FILLED"
        assert odata["filled_qty"] == "25"

        # 3. Cancel remaining 5 units
        cancel_res = client.delete(f"/api/v1/orders/{odata['id']}", headers=hdr)
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "CANCELLED"

        # 4. Verify Portfolio Positions & Double-Entry Ledger
        accts = client.get("/api/v1/accounts", headers=hdr).json()
        usd_acct = next(a for a in accts if a["currency"] == "USD")
        positions = client.get(f"/api/v1/accounts/{usd_acct['id']}/positions", headers=hdr).json()
        assert positions[0]["symbol"] == "AAPL" and positions[0]["qty"] == "25"

        ledger = client.get(f"/api/v1/accounts/{usd_acct['id']}/ledger", headers=hdr).json()
        assert ledger["total"] >= 2
        assert any(row["entry_type"] == "TRADE" for row in ledger["items"])

        # 5. Run synthetic backtest & download HTML tear sheet
        bt = client.post(
            "/api/v1/backtests",
            headers=hdr,
            json={"builtin_name": "sma_crossover", "symbols": ["AAPL"], "n_bars": 80, "seed": 42},
        )
        assert bt.status_code == 201
        rep = client.get(f"/api/v1/backtests/{bt.json()['id']}/report", headers=hdr)
        assert rep.status_code == 200 and "SYNTHETIC" in rep.text
