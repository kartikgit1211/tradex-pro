"""End-to-end API trading, simulation, Alembic migrations, Decimal DB, and WebSocket tests."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from api import Settings, create_app
from scripts.backup_db import backup_sqlite_db
from storage.db import ExactDecimal, build_engine, create_session_factory, transaction_scope
from storage.models import ExchangeModel, InstrumentModel, MarketModel


def _make_client(tmp_path: Path) -> tuple[TestClient, Path]:
    db_file = tmp_path / "test_api.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret_key="test-secret-key-for-phase-4-testing-only-32bytes",
        enable_background_sim=False,
        rate_limit_auth_per_min=100,
        rate_limit_api_per_min=1000,
    )
    app = create_app(settings)
    return TestClient(app), db_file


def test_alembic_upgrade_sqlite_wal_and_exact_decimal(tmp_path: Path) -> None:
    db_path = tmp_path / "alembic_test.db"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    command.upgrade(cfg, "head")

    with sqlite3.connect(str(db_path)) as con:
        tables = {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    expected = {
        "users",
        "refresh_tokens",
        "participants",
        "markets",
        "exchanges",
        "instruments",
        "accounts",
        "positions",
        "orders",
        "trades",
        "order_book_events",
        "ledger_entries",
        "risk_events",
        "strategy_configurations",
        "backtest_runs",
        "backtest_trades",
        "market_data",
        "simulation_events",
        "surveillance_alerts",
        "audit_logs",
    }
    assert expected.issubset(tables)

    # ExactDecimal rejects float & round-trips 8-decimal precision without IEEE-754 drift
    ed = ExactDecimal()
    try:
        ed.process_bind_param(1.23, None)  # type: ignore[arg-type]
        raise AssertionError("Expected TypeError on float")
    except TypeError:
        pass

    eng = build_engine(f"sqlite:///{db_path.as_posix()}")
    sf = create_session_factory(eng)
    with transaction_scope(sf) as s:
        s.add(
            MarketModel(
                id="m1",
                code="US",
                name="US",
                currency="USD",
                timezone="UTC",
            )
        )
        s.flush()
        s.add(
            ExchangeModel(
                id="e1",
                market_id="m1",
                code="NASDAQ",
                maker_fee_bps=Decimal("1.0"),
                taker_fee_bps=Decimal("3.0"),
            )
        )
        s.flush()
        s.add(
            InstrumentModel(
                id="i1",
                exchange_id="e1",
                symbol="TEST",
                currency="USD",
                tick_size=Decimal("0.00000001"),
                lot_size=Decimal("1"),
                price_band_pct=Decimal("0.10"),
            )
        )
    with sf() as s:
        row = s.get(InstrumentModel, "i1")
        assert row is not None and row.tick_size == Decimal("0.00000001")

    backup_path = tmp_path / "backup.db"
    backup_sqlite_db(db_path, backup_path)
    assert backup_path.exists() and backup_path.stat().st_size > 0
    eng.dispose()


def test_full_trading_lifecycle_simulation_and_websockets(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    with client:
        # Health & OpenAPI
        h = client.get("/api/v1/health")
        assert h.status_code == 200 and h.json()["status"] == "ok"
        assert client.get("/api/v1/openapi.json").status_code == 200

        login = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "demo", "password": "DemoPass123!"},
        ).json()
        hdr = {"Authorization": f"Bearer {login['access_token']}"}

        # Markets, instruments, book, candles
        insts = client.get("/api/v1/instruments", headers=hdr).json()
        assert len(insts) == 10
        assert all(i["data_source_label"] == "SYNTHETIC" for i in insts)

        book = client.get("/api/v1/instruments/AAPL/book", headers=hdr).json()
        assert book["data_source"] == "SIMULATED"
        assert len(book["asks"]) >= 3 and len(book["bids"]) >= 3
        best_ask = Decimal(book["asks"][0]["price"])

        candles = client.get("/api/v1/instruments/AAPL/candles", headers=hdr).json()
        assert len(candles) == 30 and candles[0]["data_source"] == "SYNTHETIC"

        # Currency mismatch guard: buying RELIANCE (INR) using USD account must fail
        accts = client.get("/api/v1/accounts", headers=hdr).json()
        usd_acct = next(a for a in accts if a["currency"] == "USD")
        inr_acct = next(a for a in accts if a["currency"] == "INR")
        assert Decimal(usd_acct["cash_balance"]) == Decimal("25000")
        assert Decimal(inr_acct["cash_balance"]) == Decimal("1000000")

        bad_curr = client.post(
            "/api/v1/orders",
            headers=hdr,
            json={
                "symbol": "RELIANCE",
                "account_id": usd_acct["id"],
                "side": "BUY",
                "order_type": "LIMIT",
                "qty": "1",
                "price": "2500.00",
            },
        )
        assert bad_curr.status_code == 400
        assert bad_curr.json()["error"]["code"] == "CURRENCY_MISMATCH"

        # Idempotent BUY at best_ask fills immediately against seeded MM liquidity
        o1 = client.post(
            "/api/v1/orders",
            headers={**hdr, "Idempotency-Key": "idem-fill-1"},
            json={
                "symbol": "AAPL",
                "side": "BUY",
                "order_type": "LIMIT",
                "qty": "5",
                "price": str(best_ask),
                "tif": "IOC",
            },
        )
        assert o1.status_code == 201
        assert o1.json()["status"] == "FILLED"

        o1_dup = client.post(
            "/api/v1/orders",
            headers={**hdr, "Idempotency-Key": "idem-fill-1"},
            json={
                "symbol": "AAPL",
                "side": "BUY",
                "order_type": "LIMIT",
                "qty": "5",
                "price": str(best_ask),
                "tif": "IOC",
            },
        )
        assert o1_dup.status_code == 201
        assert o1_dup.json()["id"] == o1.json()["id"]

        # Verify updated positions, executions, ledger, and CSV export
        positions = client.get(f"/api/v1/accounts/{usd_acct['id']}/positions", headers=hdr).json()
        assert any(p["symbol"] == "AAPL" and Decimal(p["qty"]) == Decimal("5") for p in positions)

        execs = client.get("/api/v1/executions", headers=hdr).json()
        assert execs["total"] >= 1

        ledger = client.get(f"/api/v1/accounts/{usd_acct['id']}/ledger", headers=hdr).json()
        assert ledger["total"] >= 3

        csv_res = client.get(
            f"/api/v1/accounts/{usd_acct['id']}/export?type=transactions", headers=hdr
        )
        assert csv_res.status_code == 200 and "POSITION_COST" in csv_res.text

        # Place resting limit, amend it, then cancel it
        rest = client.post(
            "/api/v1/orders",
            headers=hdr,
            json={
                "symbol": "AAPL",
                "side": "BUY",
                "order_type": "LIMIT",
                "qty": "4",
                "price": "205.00",
                "tif": "GTC",
            },
        ).json()
        assert rest["status"] == "OPEN"
        amended = client.patch(f"/api/v1/orders/{rest['id']}", headers=hdr, json={"new_qty": "2"})
        assert amended.status_code == 200 and amended.json()["qty"] == "2"
        cancelled = client.delete(f"/api/v1/orders/{rest['id']}", headers=hdr)
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"

        # Risk summary & limits update
        rsum = client.get("/api/v1/risk/summary", headers=hdr)
        assert rsum.status_code == 200 and len(rsum.json()["accounts"]) == 2
        lim_upd = client.put(
            "/api/v1/risk/limits",
            headers=hdr,
            json={
                "account_id": usd_acct["id"],
                "max_order_qty": "500",
                "max_order_notional": "100000",
                "max_position_qty": "1000",
                "max_gross_exposure": "250000",
                "price_band_pct": "0.15",
                "max_orders_per_window": 50,
            },
        )
        assert lim_upd.status_code == 200 and lim_upd.json()["max_order_qty"] == "500"

        # Simulation control (step, speed, play, pause, reset)
        sim_step = client.post(
            "/api/v1/simulation/control", headers=hdr, json={"action": "step", "steps": 2}
        )
        assert sim_step.status_code == 200 and sim_step.json()["step_count"] == 2

        # Authenticated WebSockets: market & private channels
        with client.websocket_connect(
            f"/ws/v1/market/AAPL?token={login['access_token']}"
        ) as ws_mkt:
            init_msg = ws_mkt.receive_json()
            assert init_msg["type"] == "book_l2" and init_msg["symbol"] == "AAPL"
            ws_mkt.send_text("ping")
            assert ws_mkt.receive_json()["type"] == "pong"

        with client.websocket_connect(f"/ws/v1/private?token={login['access_token']}") as ws_priv:
            conn_msg = ws_priv.receive_json()
            assert conn_msg["type"] == "connected"
            # Submitting an order triggers a private order_update message
            client.post(
                "/api/v1/orders",
                headers=hdr,
                json={
                    "symbol": "MSFT",
                    "side": "BUY",
                    "order_type": "LIMIT",
                    "qty": "1",
                    "price": "400.00",
                },
            )
            upd = ws_priv.receive_json()
            assert upd["type"] == "order_update" and upd["symbol"] == "MSFT"
