"""Multi-market profiles (India NSE/BSE, US NYSE/NASDAQ), calendars, and FX guard."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class TradingSession:
    """Local exchange trading session hours."""

    name: str
    start_local: time
    end_local: time

    def contains(self, local_t: time) -> bool:
        return self.start_local <= local_t < self.end_local


@dataclass(frozen=True, slots=True)
class MarketProfile:
    """Configurable market calendar, timezone, currency, and session rules."""

    market_code: str
    name: str
    exchanges: tuple[str, ...]
    currency: str
    timezone_name: str
    pre_open_session: TradingSession
    regular_session: TradingSession
    holidays: tuple[date, ...] = ()
    weekend_days: tuple[int, ...] = (5, 6)  # Saturday, Sunday
    data_source: str = "SIMULATED"

    def local_now(self, ts_utc: datetime | None = None) -> datetime:
        """Convert UTC timestamp to market local timezone."""
        base = ts_utc or datetime.now(UTC)
        if base.tzinfo is None:
            base = base.replace(tzinfo=UTC)
        return base.astimezone(ZoneInfo(self.timezone_name))

    def session_status(self, ts_utc: datetime | None = None) -> str:
        """Classify current/given timestamp into MARKET session state."""
        loc = self.local_now(ts_utc)
        if loc.weekday() in self.weekend_days:
            return "WEEKEND"
        if loc.date() in self.holidays:
            return "HOLIDAY"
        t = loc.time()
        if self.regular_session.contains(t):
            return "OPEN"
        if self.pre_open_session.contains(t):
            return "PRE_OPEN"
        return "CLOSED"

    def with_holidays(self, holidays: list[date]) -> MarketProfile:
        """Return a new MarketProfile with updated configurable holiday dates."""
        return replace(self, holidays=tuple(sorted(set(holidays))))

    def to_dict(self, ts_utc: datetime | None = None) -> dict[str, Any]:
        """Serialize market profile state for API & dashboard display."""
        loc = self.local_now(ts_utc)
        status = self.session_status(ts_utc)
        return {
            "market_code": self.market_code,
            "name": self.name,
            "exchanges": list(self.exchanges),
            "currency": self.currency,
            "timezone": self.timezone_name,
            "local_time": loc.isoformat(),
            "session_status": status,
            "is_open": status == "OPEN",
            "pre_open": f"{self.pre_open_session.start_local.strftime('%H:%M')}-"
            f"{self.pre_open_session.end_local.strftime('%H:%M')}",
            "regular_hours": f"{self.regular_session.start_local.strftime('%H:%M')}-"
            f"{self.regular_session.end_local.strftime('%H:%M')}",
            "holidays": [d.isoformat() for d in self.holidays],
            "data_source": self.data_source,
        }


DEFAULT_IN_HOLIDAYS_2026 = (
    date(2026, 1, 26),  # Republic Day
    date(2026, 8, 15),  # Independence Day
    date(2026, 10, 2),  # Gandhi Jayanti
)

DEFAULT_US_HOLIDAYS_2026 = (
    date(2026, 1, 1),   # New Year's Day
    date(2026, 7, 3),   # Independence Day (Observed)
    date(2026, 12, 25), # Christmas Day
)


INDIA_MARKET_PROFILE = MarketProfile(
    market_code="IN",
    name="India Equities (NSE / BSE)",
    exchanges=("NSE", "BSE"),
    currency="INR",
    timezone_name="Asia/Kolkata",
    pre_open_session=TradingSession("PRE_OPEN", time(9, 0), time(9, 8)),
    regular_session=TradingSession("REGULAR", time(9, 15), time(15, 30)),
    holidays=DEFAULT_IN_HOLIDAYS_2026,
)

US_MARKET_PROFILE = MarketProfile(
    market_code="US",
    name="United States Equities (NYSE / NASDAQ)",
    exchanges=("NYSE", "NASDAQ"),
    currency="USD",
    timezone_name="America/New_York",
    pre_open_session=TradingSession("PRE_OPEN", time(4, 0), time(9, 30)),
    regular_session=TradingSession("REGULAR", time(9, 30), time(16, 0)),
    holidays=DEFAULT_US_HOLIDAYS_2026,
)


@dataclass(frozen=True, slots=True)
class FXRateSnapshot:
    """Explicit Decimal FX quote with mandatory timestamp and attribution."""

    base_currency: str
    quote_currency: str
    rate: Decimal
    as_of: datetime
    source: str = "MANUAL"

    def __post_init__(self) -> None:
        if isinstance(self.rate, float):
            raise TypeError("FX rate cannot be float; use Decimal")
        if self.rate <= Decimal("0"):
            raise ValueError("FX rate must be > 0")
        if self.as_of.tzinfo is None:
            raise ValueError("FXRateSnapshot.as_of must be timezone-aware")


@dataclass(frozen=True, slots=True)
class CombinedValuationResult:
    """Audit-safe multi-currency valuation with explicit FX rate and timestamp."""

    target_currency: str
    native_balances: dict[str, Decimal]
    converted_components: dict[str, Decimal]
    combined_total: Decimal
    fx_rates_used: dict[str, dict[str, str]] = field(default_factory=dict)


def combine_currency_balances_with_fx(
    *,
    balances: dict[str, Decimal],
    target_currency: str,
    fx_rates: dict[tuple[str, str], FXRateSnapshot],
) -> CombinedValuationResult:
    """Combine segregated INR/USD balances ONLY with explicit FX rate + timestamp."""
    target = target_currency.upper()
    total = Decimal("0")
    converted: dict[str, Decimal] = {}
    used: dict[str, dict[str, str]] = {}

    for curr_raw, amt in balances.items():
        if isinstance(amt, float):
            raise TypeError("Balances must be Decimal, never float")
        curr = curr_raw.upper()
        if curr == target:
            val = amt.quantize(Decimal("0.01"))
            converted[curr] = val
            total += val
            continue

        snap = fx_rates.get((curr, target))
        if snap is None:
            inv = fx_rates.get((target, curr))
            if inv is None:
                raise ValueError(
                    f"Cannot combine {curr} into {target}: explicit FX rate and timestamp required"
                )
            eff_rate = Decimal("1") / inv.rate
            as_of = inv.as_of
            src = inv.source
        else:
            eff_rate = snap.rate
            as_of = snap.as_of
            src = snap.source

        val = (amt * eff_rate).quantize(Decimal("0.01"))
        converted[curr] = val
        total += val
        used[f"{curr}/{target}"] = {
            "rate": str(eff_rate.quantize(Decimal("0.000001"))),
            "as_of": as_of.isoformat(),
            "source": src,
        }

    return CombinedValuationResult(
        target_currency=target,
        native_balances=dict(balances),
        converted_components=converted,
        combined_total=total.quantize(Decimal("0.01")),
        fx_rates_used=used,
    )
