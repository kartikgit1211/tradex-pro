"""Unit tests for Phase 9 free-tier adapters, news module, and time-aware ML."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from market_data import (
    BarData,
    BundledSampleCSVProvider,
    PublicNewsFeedAdapter,
    ResilientFreeDataAdapter,
    generate_synthetic_bars,
)
from ml import (
    ML_EDUCATIONAL_DISCLAIMER,
    build_causal_feature_matrix,
    train_and_evaluate_time_aware_model,
)


def test_resilient_provider_cache_retries_ratelimit_staleness_and_fallback(tmp_path: Path) -> None:
    calls = {"n": 0}
    old_ts = int((datetime.now(UTC) - timedelta(hours=2)).timestamp())

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, json={"error": "temporary"})
        return httpx.Response(
            200,
            json={
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "regularMarketPrice": 226.45,
                                "regularMarketTime": old_ts,
                            }
                        }
                    ]
                }
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fallback = BundledSampleCSVProvider(base_dir=tmp_path / "hist")
    adapter = ResilientFreeDataAdapter(
        cache_ttl_sec=60.0,
        max_requests_per_min=1,
        max_retries=2,
        freshness_max_age_sec=900.0,
        allow_live_http=True,
        http_client=client,
        fallback=fallback,
        sleep_fn=lambda _s: None,
    )

    # First call retries 503 -> succeeds with DELAYED attribution and marks old timestamp stale
    q1 = adapter.get_quotes(["AAPL"])[0]
    assert q1.price == Decimal("226.45")
    assert q1.data_source == "DELAYED"
    assert q1.is_stale is True
    assert q1.from_cache is False

    # Second call for AAPL hits cache without consuming rate limit
    q2 = adapter.get_quotes(["AAPL"])[0]
    assert q2.from_cache is True

    # Different symbol MSFT triggers rate-limit block (max_requests_per_min=1) -> SAMPLE fallback
    q3 = adapter.get_quotes(["MSFT"])[0]
    assert q3.data_source == "SAMPLE"
    assert "Not Real Live Quotes" in q3.attribution

    hp = adapter.health()
    assert hp.cache_hits == 1
    assert hp.retry_count == 1
    assert hp.rate_limit_blocks == 1
    client.close()


def test_news_adapter_returns_unavailable_offline_or_attributed_rss() -> None:
    offline = PublicNewsFeedAdapter(allow_live_http=False)
    off_res = offline.fetch_headlines()
    assert off_res.status == "UNAVAILABLE"
    assert off_res.headlines == ()
    assert off_res.reason is not None and "synthetic news is prohibited" in off_res.reason

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Apple Reports Quarterly Revenue</title>
        <link>https://finance.yahoo.com/news/apple-q-revenue</link>
        <pubDate>Thu, 17 Dec 2026 10:00:00 GMT</pubDate>
      </item>
    </channel></rss>"""
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=rss_xml))
    )
    live = PublicNewsFeedAdapter(allow_live_http=True, http_client=client)
    ok_res = live.fetch_headlines(limit=5)
    assert ok_res.status == "AVAILABLE"
    assert len(ok_res.headlines) == 1
    assert ok_res.headlines[0].source == "Yahoo Finance RSS"
    assert ok_res.headlines[0].url.startswith("https://")
    client.close()


@pytest.mark.parametrize(
    "model_name",
    ["logistic_regression", "random_forest", "gradient_boosting"],
)
def test_time_aware_ml_models_zero_leakage_and_uncertainty(model_name: str) -> None:
    bars = generate_synthetic_bars(symbols=["AAPL"], n_bars=120, seed=7, annual_vol=0.28)["AAPL"]
    res = train_and_evaluate_time_aware_model(bars=bars, model_name=model_name, seed=42)
    assert res.disclaimer == ML_EDUCATIONAL_DISCLAIMER
    assert "Zero shuffle".lower() in res.split_method.lower()
    assert res.n_train + res.n_test < len(bars)  # purge gap + lookback excluded
    assert 0.0 <= res.accuracy <= 1.0
    assert 0.0 <= res.latest_prob_up <= 1.0
    assert 0.0 <= res.latest_entropy_uncertainty <= 1.01
    assert pytest.approx(sum(res.feature_importance.values()), abs=0.02) == 1.0

    # Strict causality check: modifying future bars at index >= 90 never alters earlier features!
    x1, _, _, _ = build_causal_feature_matrix(bars)
    mutated = list(bars)
    for k in range(95, len(mutated)):
        b = mutated[k]
        mutated[k] = BarData(
            symbol=b.symbol,
            timestamp=b.timestamp,
            open=b.open * Decimal("2"),
            high=b.high * Decimal("2"),
            low=b.low * Decimal("2"),
            close=b.close * Decimal("2"),
            volume=b.volume,
            bid=b.bid * Decimal("2"),
            ask=b.ask * Decimal("2"),
            data_source=b.data_source,
        )
    x2, _, _, _ = build_causal_feature_matrix(mutated)
    # Rows corresponding to t < 95 (start_idx=20 -> row 74 is bar 94) must be bit-identical
    assert (x1[:74] == x2[:74]).all()
