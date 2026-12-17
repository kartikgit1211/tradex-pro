"""Playwright E2E test: register, login, order, partial fill, cancel, ledger & backtest."""

from __future__ import annotations

import os
import re
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright

from api import Settings, create_app

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextmanager
def _live_server(tmp_path: Path) -> Iterator[str]:
    assert FRONTEND_DIST.exists(), "Build frontend/dist before running Playwright E2E tests"
    port = _free_port()
    db_file = tmp_path / "e2e.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret_key="test-secret-key-for-phase-10-playwright-e2e-32bytes",
        enable_background_sim=False,
        cors_origins=f"http://127.0.0.1:{port}",
        rate_limit_auth_per_min=100,
        rate_limit_api_per_min=2000,
    )
    app = create_app(settings)
    if not any(getattr(r, "name", None) == "spa" for r in app.routes):
        app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="spa")

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 15.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "Uvicorn E2E server failed to start"
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


@pytest.mark.e2e
def test_full_end_to_end_user_journey_in_browser(tmp_path: Path) -> None:
    msedge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    if not os.path.exists(msedge):
        pytest.skip("Microsoft Edge executable not present for headless Playwright E2E")

    with _live_server(tmp_path) as base_url, sync_playwright() as p:
        try:
            browser = p.chromium.launch(
                executable_path=msedge,
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-gpu",
                    "--disable-crash-reporter",
                    "--disable-features=RendererCodeIntegrity",
                ],
            )
        except Exception as exc:
            pytest.skip(f"Headless Chromium unavailable in current sandbox: {exc}")
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        try:
            page.goto(base_url, wait_until="networkidle")

            # 1. Register new trader account
            page.get_by_role("button", name="Register").click()
            page.get_by_placeholder("trader@university.edu").fill("e2e@tradex.local")
            inputs = page.locator("form input")
            inputs.nth(1).fill("e2euser")
            inputs.nth(2).fill("E2ePass123!")
            page.get_by_role("button", name="Create Demo Account").click()
            page.get_by_text("SIMULATED · VIRTUAL MONEY").wait_for(timeout=10_000)

            # 2. Logout and login with newly registered credentials
            page.get_by_role("button", name="Logout").click()
            page.get_by_role("button", name="Login to Terminal").wait_for(timeout=5_000)
            login_inputs = page.locator("form input")
            login_inputs.nth(0).fill("e2euser")
            login_inputs.nth(1).fill("E2ePass123!")
            page.get_by_role("button", name="Login to Terminal").click()
            page.get_by_text("SIMULATED · VIRTUAL MONEY").wait_for(timeout=10_000)

            # 3. BUY LIMIT order on AAPL exceeding best ask (25 @ 225.01) -> PARTIALLY_FILLED
            # Initial runtime seeds AAPL best ask lvl 1 = 225.00 + 0.01 = 225.01 with qty 25
            page.get_by_label("Order Quantity").fill("30")
            page.get_by_label("Order Limit Price").fill("225.01")
            page.get_by_role("button", name="Submit BUY Order").click()
            page.get_by_text(re.compile(r"PARTIALLY_FILLED \(filled 25\)")).wait_for(timeout=10_000)

            # 4. Verify Open Orders shows PARTIALLY_FILLED remainder and Cancel cancels it cleanly
            page.get_by_role("cell", name="PARTIALLY_FILLED").wait_for(timeout=10_000)
            page.get_by_role("button", name="Cancel").first.click()
            page.get_by_text("No active open orders.").wait_for(timeout=10_000)

            # 5. Verify Portfolio Position (AAPL qty 25) and Double-Entry Ledger rows
            page.get_by_role("cell", name="25", exact=True).first.wait_for(timeout=10_000)
            page.get_by_role("button", name="Ledger & CSV").click()
            acct_select = page.get_by_label("Ledger Account")
            usd_opt = acct_select.locator("option", has_text="USD").get_attribute("value")
            assert usd_opt is not None
            acct_select.select_option(usd_opt)
            page.get_by_role("cell", name="TRADE").first.wait_for(timeout=10_000)

            # 6. Navigate to Strategy & Backtest Lab and run a reproducible SYNTHETIC backtest
            page.get_by_role("button", name="Strategy & Backtest Lab").click()
            page.get_by_role("button", name="Run Backtest").click()
            page.get_by_text(re.compile(r"Equity Curve \(sma_crossover\)")).wait_for(timeout=15_000)
            page.get_by_role("button", name="HTML").first.wait_for(timeout=10_000)
        finally:
            browser.close()
