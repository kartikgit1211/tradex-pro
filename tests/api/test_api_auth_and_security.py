"""API authentication, rotating refresh tokens, RBAC, ownership (IDOR), and rate-limit tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api import Settings, create_app


def _make_client(tmp_path: Path, *, auth_limit: int = 30) -> TestClient:
    db_file = tmp_path / "test_auth.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret_key="test-secret-key-for-phase-4-testing-only-32bytes",
        enable_background_sim=False,
        rate_limit_auth_per_min=auth_limit,
        rate_limit_api_per_min=500,
    )
    app = create_app(settings)
    return TestClient(app)


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_register_login_refresh_rotation_reuse_detection_and_logout(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": "alice@example.com", "username": "alice", "password": "Password123!"},
        )
        assert reg.status_code == 201
        d1 = reg.json()
        assert d1["user"]["role"] == "USER"
        r_tok1 = d1["refresh_token"]

        # Rotate refresh token once -> succeeds
        ref1 = client.post("/api/v1/auth/refresh", json={"refresh_token": r_tok1})
        assert ref1.status_code == 200
        d2 = ref1.json()
        r_tok2 = d2["refresh_token"]
        assert r_tok2 != r_tok1

        # Replay/reuse old r_tok1 -> 401 and revokes entire family (so r_tok2 also invalidated!)
        reuse = client.post("/api/v1/auth/refresh", json={"refresh_token": r_tok1})
        assert reuse.status_code == 401
        assert reuse.json()["error"]["code"] == "REFRESH_TOKEN_REUSE"

        after_reuse = client.post("/api/v1/auth/refresh", json={"refresh_token": r_tok2})
        assert after_reuse.status_code == 401

        # Login again & logout revokes refresh token
        login = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "alice", "password": "Password123!"},
        )
        assert login.status_code == 200
        ld = login.json()
        me = client.get("/api/v1/auth/me", headers=_auth_header(ld["access_token"]))
        assert me.status_code == 200 and me.json()["username"] == "alice"

        lo = client.post(
            "/api/v1/auth/logout",
            json={"refresh_token": ld["refresh_token"]},
            headers=_auth_header(ld["access_token"]),
        )
        assert lo.status_code == 200
        ref_after_logout = client.post(
            "/api/v1/auth/refresh", json={"refresh_token": ld["refresh_token"]}
        )
        assert ref_after_logout.status_code == 401


def test_ownership_isolation_idor_and_rbac(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        alice = client.post(
            "/api/v1/auth/register",
            json={"email": "alice@example.com", "username": "alice", "password": "Password123!"},
        ).json()
        bob = client.post(
            "/api/v1/auth/register",
            json={"email": "bob@example.com", "username": "bob", "password": "Password123!"},
        ).json()
        admin = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "admin", "password": "AdminPass123!"},
        ).json()

        a_hdr = _auth_header(alice["access_token"])
        b_hdr = _auth_header(bob["access_token"])
        adm_hdr = _auth_header(admin["access_token"])

        # Alice creates a resting BUY order on AAPL
        a_accts = client.get("/api/v1/accounts", headers=a_hdr).json()
        b_accts = client.get("/api/v1/accounts", headers=b_hdr).json()
        a_usd = next(a["id"] for a in a_accts if a["currency"] == "USD")
        b_usd = next(a["id"] for a in b_accts if a["currency"] == "USD")

        ord_res = client.post(
            "/api/v1/orders",
            headers=a_hdr,
            json={
                "symbol": "AAPL",
                "account_id": a_usd,
                "side": "BUY",
                "order_type": "LIMIT",
                "qty": "2",
                "price": "200.00",
                "tif": "GTC",
            },
        )
        assert ord_res.status_code == 201
        alice_oid = ord_res.json()["id"]

        # Bob cannot read/amend/cancel Alice's order or inspect Alice's account/export
        assert client.get(f"/api/v1/orders/{alice_oid}", headers=b_hdr).status_code == 403
        assert (
            client.patch(
                f"/api/v1/orders/{alice_oid}", headers=b_hdr, json={"new_qty": "1"}
            ).status_code
            == 403
        )
        assert client.delete(f"/api/v1/orders/{alice_oid}", headers=b_hdr).status_code == 403
        assert client.get(f"/api/v1/accounts/{a_usd}/positions", headers=b_hdr).status_code == 403
        assert client.get(f"/api/v1/accounts/{a_usd}/ledger", headers=b_hdr).status_code == 403
        assert client.get(f"/api/v1/accounts/{a_usd}/export", headers=b_hdr).status_code == 403

        # Alice cannot submit an order using Bob's account_id
        cross_submit = client.post(
            "/api/v1/orders",
            headers=a_hdr,
            json={
                "symbol": "AAPL",
                "account_id": b_usd,
                "side": "BUY",
                "order_type": "LIMIT",
                "qty": "1",
                "price": "200.00",
            },
        )
        assert cross_submit.status_code == 403

        # RBAC: regular USER cannot read admin audit logs; ADMIN can
        assert client.get("/api/v1/admin/audit-logs", headers=a_hdr).status_code == 403
        logs_res = client.get("/api/v1/admin/audit-logs", headers=adm_hdr)
        assert logs_res.status_code == 200
        assert any(row["action"] == "ORDER_SUBMIT" for row in logs_res.json())


def test_rate_limit_and_float_money_validation(tmp_path: Path) -> None:
    with _make_client(tmp_path, auth_limit=3) as client:
        for _ in range(3):
            res = client.post(
                "/api/v1/auth/login",
                json={"username_or_email": "demo", "password": "wrong"},
            )
            assert res.status_code == 401
        blocked = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "demo", "password": "wrong"},
        )
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers

        # Float money rejected by Pydantic validator (tested via fresh client below)
    with _make_client(tmp_path / "sub", auth_limit=30) as client2:
        tok = client2.post(
            "/api/v1/auth/login",
            json={"username_or_email": "demo", "password": "DemoPass123!"},
        ).json()["access_token"]
        bad = client2.post(
            "/api/v1/orders",
            headers=_auth_header(tok),
            json={
                "symbol": "AAPL",
                "side": "BUY",
                "order_type": "LIMIT",
                "qty": 1.5,
                "price": "225.00",
            },
        )
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "VALIDATION_ERROR"
