"""Historical and synthetic market data loaders (CSV, Parquet) with explicit source labels."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

VALID_DATA_SOURCES = frozenset({"SIMULATED", "HISTORICAL", "DELAYED", "SAMPLE", "SYNTHETIC"})


@dataclass(frozen=True, slots=True)
class BarData:
    """Single OHLCV + optional top-of-book bar with explicit data_source tag."""

    symbol: str
    timestamp: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    bid: Decimal
    ask: Decimal
    data_source: str = "SYNTHETIC"

    def __post_init__(self) -> None:
        if self.data_source not in VALID_DATA_SOURCES:
            raise ValueError(f"Invalid data_source label: {self.data_source}")


def _to_dec(val: object) -> Decimal:
    return Decimal(str(val))


def load_bars_csv(
    path: Path,
    *,
    symbol: str | None = None,
    data_source: str = "HISTORICAL",
) -> list[BarData]:
    """Load OHLCV bars from a CSV file sorted strictly ascending by timestamp."""
    df = pd.read_csv(path)
    return _dataframe_to_bars(df, symbol=symbol, default_source=data_source)


def load_bars_parquet(
    path: Path,
    *,
    symbol: str | None = None,
    data_source: str = "HISTORICAL",
) -> list[BarData]:
    """Load OHLCV bars from a Parquet file sorted strictly ascending by timestamp."""
    df = pd.read_parquet(path)
    return _dataframe_to_bars(df, symbol=symbol, default_source=data_source)


def save_bars_csv(bars: list[BarData], path: Path) -> None:
    """Save BarData sequence to CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _bars_to_dataframe(bars).to_csv(path, index=False)


def save_bars_parquet(bars: list[BarData], path: Path) -> None:
    """Save BarData sequence to Parquet."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _bars_to_dataframe(bars).to_parquet(path, index=False)


def _bars_to_dataframe(bars: list[BarData]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "symbol": b.symbol,
                "timestamp": b.timestamp.isoformat(),
                "open": str(b.open),
                "high": str(b.high),
                "low": str(b.low),
                "close": str(b.close),
                "volume": str(b.volume),
                "bid": str(b.bid),
                "ask": str(b.ask),
                "data_source": b.data_source,
            }
            for b in bars
        ]
    )


def _dataframe_to_bars(
    df: pd.DataFrame,
    *,
    symbol: str | None,
    default_source: str,
) -> list[BarData]:
    if df.empty:
        return []
    if symbol is not None and "symbol" in df.columns:
        df = df[df["symbol"] == symbol]
    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.sort_values("timestamp")

    bars: list[BarData] = []
    for row in df.itertuples(index=False):
        sym = str(getattr(row, "symbol", symbol or "UNKNOWN"))
        close_d = _to_dec(row.close)
        half_sp = max(Decimal("0.01"), (close_d * Decimal("0.0005")).quantize(Decimal("0.01")))
        bid_d = _to_dec(row.bid) if hasattr(row, "bid") else close_d - half_sp
        ask_d = _to_dec(row.ask) if hasattr(row, "ask") else close_d + half_sp
        src = str(getattr(row, "data_source", default_source))
        if src not in VALID_DATA_SOURCES:
            src = default_source
        bars.append(
            BarData(
                symbol=sym,
                timestamp=row.timestamp.to_pydatetime(),
                open=_to_dec(row.open),
                high=_to_dec(row.high),
                low=_to_dec(row.low),
                close=close_d,
                volume=_to_dec(row.volume),
                bid=bid_d,
                ask=ask_d,
                data_source=src,
            )
        )
    return bars


def generate_synthetic_bars(
    *,
    symbols: list[str] | None = None,
    n_bars: int = 250,
    seed: int = 42,
    initial_prices: dict[str, float] | None = None,
    annual_vol: float = 0.24,
    annual_drift: float = 0.08,
    tick_size: Decimal = Decimal("0.01"),
) -> dict[str, list[BarData]]:
    """Reproducibly generate correlated-regime synthetic OHLCV bars tagged SYNTHETIC."""
    syms = symbols or ["AAPL", "MSFT"]
    rng = np.random.Generator(np.random.PCG64(seed))
    dt = 1.0 / 252.0
    sqrt_dt = math.sqrt(dt)
    start_ts = datetime(2025, 1, 2, 9, 30, tzinfo=UTC)

    out: dict[str, list[BarData]] = {}
    # Shared market factor so multi-asset pairs/benchmarks correlate realistically
    market_shocks = rng.standard_normal(n_bars)

    for idx, sym in enumerate(syms):
        px = float((initial_prices or {}).get(sym, 100.0 + idx * 50.0))
        bars: list[BarData] = []
        for i in range(n_bars):
            idio = float(rng.standard_normal())
            z = 0.7 * float(market_shocks[i]) + math.sqrt(1.0 - 0.49) * idio
            ret = (annual_drift - 0.5 * annual_vol * annual_vol) * dt + annual_vol * sqrt_dt * z
            o_px = px
            c_px = max(float(tick_size), px * math.exp(ret))
            wick = abs(float(rng.normal(0.0, 0.004))) * max(o_px, c_px)
            h_px = max(o_px, c_px) + wick
            l_px = max(float(tick_size), min(o_px, c_px) - wick)
            vol = int(max(100, round(5000.0 * math.exp(float(rng.normal(0.0, 0.45))))))
            half_sp = max(
                tick_size, (Decimal(str(round(c_px, 2))) * Decimal("0.0004")).quantize(tick_size)
            )

            o_d = Decimal(str(round(o_px, 2))).quantize(tick_size)
            h_d = Decimal(str(round(h_px, 2))).quantize(tick_size)
            l_d = Decimal(str(round(l_px, 2))).quantize(tick_size)
            c_d = Decimal(str(round(c_px, 2))).quantize(tick_size)
            bars.append(
                BarData(
                    symbol=sym,
                    timestamp=start_ts + timedelta(days=i),
                    open=o_d,
                    high=max(h_d, o_d, c_d),
                    low=min(l_d, o_d, c_d),
                    close=c_d,
                    volume=Decimal(vol),
                    bid=max(tick_size, c_d - half_sp),
                    ask=c_d + half_sp,
                    data_source="SYNTHETIC",
                )
            )
            px = c_px
        out[sym] = bars
    return out
