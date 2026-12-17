"""Integration tests for Phase 8 Surveillance, Multi-Market, Price Alerts, and Admin API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api import Settings, create_app


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_phase8_surveillance_multimarket_alerts_and_admin_rbac(tmp_path: Path) -> None:
    db_file = tmp_path / "phase8.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret_key="test-secret-key-for-phase-8-testing-only-32bytes",
        enable_background_sim=False,
        rate_limit_auth_per_min=100,
        rate_limit_api_per_min=1000,
    )
    with TestClient(create_app(settings)) as client:
        user_hdr = _login(client, "demo", "DemoPass123!")
        admin_hdr = _login(client, "admin", "AdminPass123!")

        # 1. Non-admin blocked from Surveillance & Admin endpoints
        assert client.get("/api/v1/surveillance/alerts", headers=user_hdr).status_code == 403
        assert client.post("/api/v1/surveillance/evaluate", headers=user_hdr).status_code == 403
        assert client.get("/api/v1/admin/health", headers=user_hdr).status_code == 403
        assert client.get("/api/v1/admin/users", headers=user_hdr).status_code == 403

        # 2. Admin synthetic manipulation evaluation + alert persistence + search/investigate
        eval_res = client.post("/api/v1/surveillance/evaluate?seed=42", headers=admin_hdr)
        assert eval_res.status_code == 200
        body = eval_res.json()
        assert body["overall_f1"] >= 0.80
        assert "not constitute legal" in body["disclaimer"].lower()

        alerts = client.get(
            "/api/v1/surveillance/alerts?severity=CRITICAL", headers=admin_hdr
        ).json()
        assert len(alerts) >= 1
        target_id = alerts[0]["id"]

        inv = client.patch(
            f"/api/v1/surveillance/alerts/{target_id}",
            headers=admin_hdr,
            json={"status": "INVESTIGATING", "note": "Reviewing wash trade trace"},
        )
        assert inv.status_code == 200
        assert inv.json()["status"] == "INVESTIGATING"
        assert len(inv.json()["investigation_history"]) == 1

        rules = client.get("/api/v1/surveillance/rules", headers=admin_hdr).json()
        rules["spoofing_min_qty"] = 120
        assert (
            client.put("/api/v1/surveillance/rules", headers=admin_hdr, json=rules).json()[
                "spoofing_min_qty"
            ]
            == 120
        )

        # 3. Multi-market profiles & explicit FX valuation guard
        profs = client.get("/api/v1/markets/profiles", headers=user_hdr).json()
        codes = {p["market_code"]: p for p in profs}
        assert codes["IN"]["timezone"] == "Asia/Kolkata" and codes["IN"]["currency"] == "INR"
        assert codes["US"]["timezone"] == "America/New_York" and codes["US"]["currency"] == "USD"

        fx_val = client.post(
            "/api/v1/accounts/combined-valuation",
            headers=user_hdr,
            json={
                "target_currency": "INR",
                "fx_base": "USD",
                "fx_quote": "INR",
                "fx_rate": "85.00",
                "fx_timestamp": "2026-12-17T12:00:00Z",
            },
        )
        assert fx_val.status_code == 200
        assert fx_val.json()["combined_total"] == "3125000.00"

        # 4. Price alerts creation & evaluation
        pa = client.post(
            "/api/v1/price-alerts",
            headers=user_hdr,
            json={"symbol": "AAPL", "condition": "ABOVE", "target_price": "10.00"},
        )
        assert pa.status_code == 201 and pa.json()["status"] == "TRIGGERED"
        del_pa = client.delete(f"/api/v1/price-alerts/{pa.json()['id']}", headers=user_hdr)
        assert del_pa.status_code == 200

        # 5. Admin halt actually blocks trading, then resume allows it; fee update & health check
        assert (
            client.post(
                "/api/v1/admin/instruments/AAPL/halt",
                headers=admin_hdr,
                json={"is_halted": True},
            ).status_code
            == 200
        )
        blocked_ord = client.post(
            "/api/v1/orders",
            headers=user_hdr,
            json={
                "symbol": "AAPL",
                "side": "BUY",
                "order_type": "MARKET",
                "qty": "1",
                "tif": "IOC",
            },
        )
        assert blocked_ord.status_code == 400
        assert blocked_ord.json()["error"]["code"] == "INSTRUMENT_HALTED"

        client.post(
            "/api/v1/admin/instruments/AAPL/halt",
            headers=admin_hdr,
            json={"is_halted": False},
        )
        fee_res = client.put(
            "/api/v1/admin/exchanges/NASDAQ/fees",
            headers=admin_hdr,
            json={"maker_fee_bps": "0.5", "taker_fee_bps": "2.5"},
        )
        assert fee_res.status_code == 200
        assert client.get("/api/v1/admin/health", headers=admin_hdr).json()["status"] == "HEALTHY"
        assert len(client.get("/api/v1/admin/audit-logs", headers=admin_hdr).json()) >= 3
