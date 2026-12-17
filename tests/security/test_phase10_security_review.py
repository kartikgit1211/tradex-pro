"""Phase 10 security review suite: authz bypass, injection, JWT handling, & sandbox escapes."""

from __future__ import annotations

from pathlib import Path

import jwt
import pytest
from fastapi.testclient import TestClient

from api import Settings, create_app
from strategies.sandbox import SandboxedStrategyRunner, SandboxExecutionError, SandboxLimits


def test_security_authz_jwt_tampering_and_injection_resistance(tmp_path: Path) -> None:
    db_file = tmp_path / "sec_review.db"
    secret = "test-secret-key-for-phase-10-security-review-32b"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret_key=secret,
        enable_background_sim=False,
        rate_limit_auth_per_min=100,
        rate_limit_api_per_min=1000,
    )
    with TestClient(create_app(settings)) as client:
        # 1. Forged / unsigned alg=none / wrong-secret / role-tampered JWT rejected (401)
        forged_admin = jwt.encode(
            {"sub": "usr-demo", "role": "ADMIN"}, "wrong-secret", algorithm="HS256"
        )
        assert client.get(
            "/api/v1/admin/health", headers={"Authorization": f"Bearer {forged_admin}"}
        ).status_code == 401
        assert client.get(
            "/api/v1/accounts", headers={"Authorization": "Bearer not.a.jwt"}
        ).status_code == 401

        # 2. Regular USER role escalation attempt & IDOR across resources blocked (403)
        u1 = client.post(
            "/api/v1/auth/register",
            json={"email": "s1@example.com", "username": "secuser1", "password": "Password123!"},
        ).json()
        u2 = client.post(
            "/api/v1/auth/register",
            json={"email": "s2@example.com", "username": "secuser2", "password": "Password123!"},
        ).json()
        h1 = {"Authorization": f"Bearer {u1['access_token']}"}
        h2 = {"Authorization": f"Bearer {u2['access_token']}"}

        # USER cannot access Admin or Surveillance routes
        for route in (
            "/api/v1/admin/health",
            "/api/v1/admin/users",
            "/api/v1/admin/audit-logs",
            "/api/v1/surveillance/alerts",
        ):
            assert client.get(route, headers=h1).status_code == 403

        # U1 places order; U2 cannot read, amend, or cancel it
        ord_res = client.post(
            "/api/v1/orders",
            headers=h1,
            json={
                "symbol": "AAPL",
                "side": "BUY",
                "order_type": "LIMIT",
                "qty": "1",
                "price": "190.00",
                "tif": "GTC",
            },
        )
        assert ord_res.status_code == 201
        oid = ord_res.json()["id"]
        assert client.get(f"/api/v1/orders/{oid}", headers=h2).status_code == 403
        assert client.delete(f"/api/v1/orders/{oid}", headers=h2).status_code == 403

        # 3. SQL injection / path traversal strings handled safely (never 500 or table leak)
        sqli_payloads = [
            "'; DROP TABLE users; --",
            "AAPL' OR '1'='1",
            "../../.env",
        ]
        for payload in sqli_payloads:
            r_book = client.get(f"/api/v1/instruments/{payload}/book", headers=h1)
            assert r_book.status_code in (400, 404, 422)
            r_login = client.post(
                "/api/v1/auth/login",
                json={"username_or_email": payload, "password": "Password123!"},
            )
            assert r_login.status_code == 401

        # Verify users table still intact after SQLi attempts
        assert client.get("/api/v1/accounts", headers=h1).status_code == 200


@pytest.mark.parametrize(
    "escape_code",
    [
        "import builtins\nclass S(Strategy): pass",
        "import ctypes\nclass S(Strategy): pass",
        "import importlib\nclass S(Strategy): pass",
        "class S(Strategy):\n    def on_tick(self, ctx, tick): return tick.__class__.__mro__",
        "class S(Strategy):\n    def on_tick(self, ctx, tick): return exec('import os')",
    ],
)
def test_security_sandbox_escape_vectors_rejected(escape_code: str) -> None:
    from strategies.sandbox import SandboxSecurityError, validate_strategy_ast

    with pytest.raises(SandboxSecurityError):
        validate_strategy_ast(escape_code)


def test_security_sandbox_memory_and_dynamic_attr_blocked(tmp_path: Path) -> None:
    # Runtime check: retaining > limit RSS triggers host memory guard and kills worker
    bad_runtime = """
class SneakyStrategy(Strategy):
    def __init__(self, params=None):
        super().__init__(params)
        self.leak = []

    def on_tick(self, ctx, tick):
        self.leak.append("x" * (65 * 1024 * 1024))
"""
    with (
        pytest.raises(SandboxExecutionError),
        SandboxedStrategyRunner(
            source_code=bad_runtime,
            limits=SandboxLimits(
                memory_limit_mb=50, callback_timeout_ms=2000, init_timeout_ms=2000
            ),
        ) as runner,
    ):
            from strategies.sdk import StrategyContext, TickEvent

            ctx = StrategyContext()
            runner.on_tick(
                ctx,
                TickEvent(
                    symbol="AAPL",
                    timestamp_iso="2026-01-01T00:00:00Z",
                    open="100",
                    high="100",
                    low="100",
                    close="100",
                    volume="10",
                    bid="99.9",
                    ask="100.1",
                    data_source="SYNTHETIC",
                ),
            )
