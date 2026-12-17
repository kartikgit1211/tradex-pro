"""Integration tests for parameter sweeps, walk-forward, HTML/PDF reports, and Phase 6 API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api import Settings, create_app
from backtest import (
    compare_strategies,
    detect_overfitting_warnings,
    generate_html_report,
    generate_pdf_report,
    run_backtest,
    run_parameter_sweep,
    run_walk_forward,
)
from market_data import generate_synthetic_bars


def test_sweeps_walk_forward_overfitting_and_reports(tmp_path: Path) -> None:
    bars = generate_synthetic_bars(symbols=["AAPL"], n_bars=120, seed=42, annual_vol=0.30)

    sweep, sweep_warn = run_parameter_sweep(
        bars_by_symbol=bars,
        strategy_name="sma_crossover",
        param_grid={"fast": [3, 5, 8], "slow": [15, 20]},
    )
    assert len(sweep) == 6
    assert sweep[0].sharpe_ratio >= sweep[-1].sharpe_ratio
    assert len(sweep_warn) >= 1  # <30 trades sample warning expected on 120 bars

    wf = run_walk_forward(
        bars_by_symbol=bars,
        strategy_name="sma_crossover",
        param_grid={"fast": [3, 5], "slow": [12, 18]},
        n_folds=3,
    )
    assert len(wf.folds) == 3

    overfit_msgs = detect_overfitting_warnings(
        in_sample_sharpe=2.4,
        out_of_sample_sharpe=-0.3,
        in_sample_return_pct=18.0,
        out_of_sample_return_pct=-4.0,
        n_oos_trades=12,
        n_param_trials=20,
    )
    assert len(overfit_msgs) == 4

    comp = compare_strategies(
        bars_by_symbol=bars,
        strategies=[("sma_crossover", {"fast": 5, "slow": 18}), ("rsi", {"period": 14})],
        include_benchmark=True,
    )
    assert any(r.strategy_name == "buy_and_hold" for r in comp)

    res = run_backtest(bars_by_symbol=bars, strategy_name="sma_crossover")
    html_out = tmp_path / "report.html"
    pdf_out = tmp_path / "report.pdf"
    html_str = generate_html_report(res, warnings=overfit_msgs, out_path=html_out)
    generate_pdf_report(res, pdf_out)
    assert html_out.exists() and "data:image/png;base64," in html_str
    assert "Overfitting / Sample Warnings" in html_str
    assert pdf_out.exists() and pdf_out.stat().st_size > 1000


def test_phase6_strategy_and_backtest_api_with_ownership(tmp_path: Path) -> None:
    db_file = tmp_path / "phase6_api.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret_key="test-secret-key-for-phase-6-testing-only-32bytes",
        enable_background_sim=False,
        rate_limit_auth_per_min=100,
        rate_limit_api_per_min=500,
    )
    with TestClient(create_app(settings)) as client:
        alice = client.post(
            "/api/v1/auth/register",
            json={"email": "a6@example.com", "username": "alice6", "password": "Password123!"},
        ).json()
        bob = client.post(
            "/api/v1/auth/register",
            json={"email": "b6@example.com", "username": "bob6", "password": "Password123!"},
        ).json()
        a_hdr = {"Authorization": f"Bearer {alice['access_token']}"}
        b_hdr = {"Authorization": f"Bearer {bob['access_token']}"}

        # Unsafe strategy rejected at AST check
        bad_strat = client.post(
            "/api/v1/strategies",
            headers=a_hdr,
            json={
                "name": "Evil",
                "strategy_type": "SANDBOXED_USER",
                "code_or_module": "import os\nclass S(Strategy): pass",
            },
        )
        assert bad_strat.status_code == 400
        assert bad_strat.json()["error"]["code"] == "SANDBOX_SECURITY_VIOLATION"

        # Safe custom strategy saved & evaluated in sandbox
        safe_code = (
            "class MyStrat(Strategy):\n"
            "    def on_tick(self, ctx, tick):\n"
            "        ctx.submit_order(symbol=tick.symbol, side='BUY', qty=2, order_type='MARKET')\n"
        )
        good_strat = client.post(
            "/api/v1/strategies",
            headers=a_hdr,
            json={
                "name": "SafeUser",
                "strategy_type": "SANDBOXED_USER",
                "code_or_module": safe_code,
            },
        )
        assert good_strat.status_code == 201
        sid = good_strat.json()["id"]

        start_res = client.post(f"/api/v1/strategies/{sid}/start?symbol=AAPL", headers=a_hdr)
        assert start_res.status_code == 200 and start_res.json()["running"] is True
        assert "live_pnl" in start_res.json() and "equity" in start_res.json()
        step_res = client.post(f"/api/v1/strategies/{sid}/step?symbol=AAPL", headers=a_hdr)
        assert step_res.status_code == 200 and step_res.json()["trades_count"] >= 1
        assert (
            client.post(f"/api/v1/strategies/{sid}/stop", headers=a_hdr).json()["running"] is False
        )

        # L3 order-by-order book endpoint
        l3_res = client.get("/api/v1/instruments/AAPL/book/l3?depth=10", headers=a_hdr)
        assert l3_res.status_code == 200
        assert l3_res.json()["symbol"] == "AAPL" and l3_res.json()["data_source"] == "SIMULATED"

        # Run backtest on built-in & download HTML report
        bt = client.post(
            "/api/v1/backtests",
            headers=a_hdr,
            json={"builtin_name": "sma_crossover", "symbols": ["AAPL"], "n_bars": 80, "seed": 5},
        )
        assert bt.status_code == 201
        bt_id = bt.json()["id"]
        assert bt.json()["data_source"] == "SYNTHETIC"

        assert client.get(f"/api/v1/backtests/{bt_id}", headers=a_hdr).status_code == 200
        rep = client.get(f"/api/v1/backtests/{bt_id}/report", headers=a_hdr)
        assert rep.status_code == 200 and "TRADEX PRO Backtest Report" in rep.text

        # Ownership enforcement: Bob cannot view Alice's backtest or report
        assert client.get(f"/api/v1/backtests/{bt_id}", headers=b_hdr).status_code == 403
        assert client.get(f"/api/v1/backtests/{bt_id}/report", headers=b_hdr).status_code == 403
