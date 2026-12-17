"""Unit & benchmark tests for Phase 8 surveillance detectors, market profiles, and FX guard."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from market_data import (
    INDIA_MARKET_PROFILE,
    US_MARKET_PROFILE,
    FXRateSnapshot,
    combine_currency_balances_with_fx,
)
from surveillance import (
    EXPERIMENTAL_DISCLAIMER,
    SurveillanceRulesConfig,
    run_surveillance_benchmark,
)


def test_surveillance_benchmark_detects_all_five_manipulation_types() -> None:
    report = run_surveillance_benchmark(seed=42)
    assert report.data_source == "SYNTHETIC"
    assert report.disclaimer == EXPERIMENTAL_DISCLAIMER
    assert "do NOT constitute legal or regulatory conclusions" in report.disclaimer
    assert report.overall_precision >= 0.80
    assert report.overall_recall >= 0.80
    assert report.overall_f1 >= 0.80
    assert report.overall_false_positive_rate <= 0.10

    types_found = {a.alert_type for a in report.alerts_detected}
    assert types_found == {
        "SPOOFING",
        "LAYERING",
        "WASH_TRADING",
        "QUOTE_STUFFING",
        "MOMENTUM_IGNITION",
    }
    for alrt in report.alerts_detected:
        assert alrt.event_id
        assert alrt.participant_id
        assert alrt.symbol
        assert alrt.rule_name
        assert alrt.severity in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
        assert alrt.status == "OPEN"

    # Raising spoofing threshold cleanly suppresses smaller spoof episodes (configurable rules)
    strict = SurveillanceRulesConfig(spoofing_min_qty=500)
    strict_rep = run_surveillance_benchmark(seed=42, rules=strict)
    assert all(a.alert_type != "SPOOFING" for a in strict_rep.alerts_detected)


def test_india_and_us_market_profiles_and_fx_guard() -> None:
    assert INDIA_MARKET_PROFILE.currency == "INR"
    assert INDIA_MARKET_PROFILE.timezone_name == "Asia/Kolkata"
    assert INDIA_MARKET_PROFILE.exchanges == ("NSE", "BSE")
    assert US_MARKET_PROFILE.currency == "USD"
    assert US_MARKET_PROFILE.timezone_name == "America/New_York"
    assert US_MARKET_PROFILE.exchanges == ("NYSE", "NASDAQ")

    # Tuesday 10:00 IST (04:30 UTC) -> India OPEN, US CLOSED (Monday 23:30 EST)
    tue_ist = datetime(2026, 3, 3, 4, 30, tzinfo=UTC)
    assert INDIA_MARKET_PROFILE.session_status(tue_ist) == "OPEN"
    assert US_MARKET_PROFILE.session_status(tue_ist) == "CLOSED"

    # Tuesday 14:45 UTC (20:15 IST / 09:45 EST) -> India CLOSED, US OPEN
    us_open = datetime(2026, 3, 3, 14, 45, tzinfo=UTC)
    assert INDIA_MARKET_PROFILE.session_status(us_open) == "CLOSED"
    assert US_MARKET_PROFILE.session_status(us_open) == "OPEN"

    # Custom holiday override
    custom_in = INDIA_MARKET_PROFILE.with_holidays([date(2026, 3, 3)])
    assert custom_in.session_status(tue_ist) == "HOLIDAY"

    # FX valuation guard: never combine without explicit FX rate & tz-aware timestamp
    balances = {"INR": Decimal("1000000.00"), "USD": Decimal("25000.00")}
    with pytest.raises(ValueError, match="explicit FX rate"):
        combine_currency_balances_with_fx(balances=balances, target_currency="INR", fx_rates={})

    with pytest.raises(TypeError, match="float"):
        FXRateSnapshot("USD", "INR", 85.0, tue_ist)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="timezone-aware"):
        FXRateSnapshot("USD", "INR", Decimal("85.00"), datetime(2026, 3, 3, 4, 30))

    snap = FXRateSnapshot("USD", "INR", Decimal("85.00"), tue_ist, source="RBI_REF")
    res = combine_currency_balances_with_fx(
        balances=balances,
        target_currency="INR",
        fx_rates={("USD", "INR"): snap},
    )
    assert res.combined_total == Decimal("3125000.00")
    assert "USD/INR" in res.fx_rates_used
