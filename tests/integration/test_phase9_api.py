"""Integration tests for Phase 9 Stretch REST endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api import Settings, create_app


def test_phase9_stretch_api_endpoints(tmp_path: Path) -> None:
    db_file = tmp_path / "phase9.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret_key="test-secret-key-for-phase-9-testing-only-32bytes",
        enable_background_sim=False,
        rate_limit_auth_per_min=100,
        rate_limit_api_per_min=1000,
    )
    with TestClient(create_app(settings)) as client:
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": "ml@example.com", "username": "mluser", "password": "Password123!"},
        )
        hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        # Health & Quotes fallback strictly attributed
        h = client.get("/api/v1/stretch/providers/health", headers=hdr)
        assert h.status_code == 200
        assert "MatchingEngine performs all execution" in h.json()["execution_separation_policy"]

        q = client.get("/api/v1/stretch/providers/quotes?symbols=AAPL,MSFT", headers=hdr)
        assert q.status_code == 200
        assert len(q.json()["quotes"]) == 2
        assert all(item["data_source"] == "SAMPLE" for item in q.json()["quotes"])

        # News cleanly UNAVAILABLE in offline mode
        news = client.get("/api/v1/stretch/news", headers=hdr)
        assert news.status_code == 200
        assert news.json()["status"] == "UNAVAILABLE"
        assert news.json()["headlines"] == []

        # Time-aware ML models over REST
        for mdl in ("logistic_regression", "random_forest", "gradient_boosting"):
            ml = client.post(
                "/api/v1/stretch/ml/evaluate",
                headers=hdr,
                json={
                    "symbol": "AAPL",
                    "model_name": mdl,
                    "source": "SYNTHETIC",
                    "n_bars": 120,
                    "seed": 42,
                },
            )
            assert ml.status_code == 200
            data = ml.json()
            assert data["model_name"] == mdl
            assert "EDUCATIONAL" in data["disclaimer"]
            assert len(data["feature_importance"]) == 7
