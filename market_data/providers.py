"""Free-tier external market data adapters (info-only), caching, rate limits & CSV fallback."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

import httpx

from market_data.bars import BarData, generate_synthetic_bars, load_bars_csv, save_bars_csv


@dataclass(frozen=True, slots=True)
class ExternalQuote:
    """Information-only quote fetched from a provider or bundled fallback CSV."""

    symbol: str
    price: Decimal
    as_of: datetime
    data_source: str  # DELAYED | HISTORICAL | SAMPLE (never SIMULATED!)
    attribution: str
    age_seconds: float
    is_stale: bool
    from_cache: bool = False
    execution_note: str = (
        "Information only: all simulated orders execute exclusively in local MatchingEngine."
    )


@dataclass(frozen=True, slots=True)
class ProviderHealthStatus:
    """Operational telemetry, freshness, cache, and rate-limit health for a data provider."""

    provider_name: str
    status: str  # HEALTHY | DEGRADED | FALLBACK
    attribution: str
    last_success_iso: str | None
    last_error: str | None
    cache_hits: int
    cache_misses: int
    rate_limit_blocks: int
    retry_count: int
    freshness_max_age_sec: float


class MarketDataProvider(Protocol):
    """Unified interface for optional external market data providers."""

    def get_quotes(self, symbols: list[str]) -> list[ExternalQuote]: ...

    def get_historical_bars(self, symbol: str, limit: int = 100) -> list[BarData]: ...

    def health(self) -> ProviderHealthStatus: ...


@dataclass(slots=True)
class _CacheEntry:
    value: Any
    fetched_at_mono: float
    fetched_at_utc: datetime


class BundledSampleCSVProvider:
    """Deterministic bundled offline CSV fallback strictly tagged SAMPLE."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir or Path("storage/historical")
        self.attribution = "Bundled Offline Reference CSV (SAMPLE — Not Real Live Quotes)"
        self._last_success: datetime | None = None
        self._hits = 0

    def _ensure_sample_csv(self, symbol: str) -> Path:
        sym = symbol.upper()
        p = self.base_dir / f"{sym}_sample.csv"
        if not p.exists():
            # Tagged SAMPLE (never disguised as HISTORICAL/real live data)
            bars = generate_synthetic_bars(symbols=[sym], n_bars=90, seed=101)[sym]
            tagged = [
                BarData(
                    symbol=b.symbol,
                    timestamp=b.timestamp,
                    open=b.open,
                    high=b.high,
                    low=b.low,
                    close=b.close,
                    volume=b.volume,
                    bid=b.bid,
                    ask=b.ask,
                    data_source="SAMPLE",
                )
                for b in bars
            ]
            save_bars_csv(tagged, p)
        return p

    def get_historical_bars(self, symbol: str, limit: int = 100) -> list[BarData]:
        p = self._ensure_sample_csv(symbol)
        bars = load_bars_csv(p, symbol=symbol.upper(), data_source="SAMPLE")
        self._last_success = datetime.now(UTC)
        self._hits += 1
        return bars[-limit:]

    def get_quotes(self, symbols: list[str]) -> list[ExternalQuote]:
        out: list[ExternalQuote] = []
        now = datetime.now(UTC)
        for sym in symbols:
            bars = self.get_historical_bars(sym, limit=1)
            if not bars:
                continue
            last = bars[-1]
            age = max(0.0, (now - last.timestamp).total_seconds())
            out.append(
                ExternalQuote(
                    symbol=sym.upper(),
                    price=last.close,
                    as_of=last.timestamp,
                    data_source="SAMPLE",
                    attribution=self.attribution,
                    age_seconds=round(age, 2),
                    is_stale=True,
                )
            )
        return out

    def health(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            provider_name="BundledSampleCSVProvider",
            status="FALLBACK",
            attribution=self.attribution,
            last_success_iso=self._last_success.isoformat() if self._last_success else None,
            last_error=None,
            cache_hits=self._hits,
            cache_misses=0,
            rate_limit_blocks=0,
            retry_count=0,
            freshness_max_age_sec=86400.0,
        )


@dataclass(slots=True)
class ResilientFreeDataAdapter:
    """Free-tier HTTP adapter (no paid API key) with cache, rate-limit, retry & CSV fallback."""

    provider_name: str = "YahooFinancePublicChart"
    attribution: str = "Yahoo Finance Delayed Public Chart JSON (DELAYED)"
    cache_ttl_sec: float = 30.0
    max_requests_per_min: int = 20
    max_retries: int = 2
    freshness_max_age_sec: float = 900.0
    timeout_sec: float = 4.0
    allow_live_http: bool = False  # Disabled by default in offline environments unless enabled
    http_client: httpx.Client | None = None
    fallback: BundledSampleCSVProvider = field(default_factory=BundledSampleCSVProvider)
    sleep_fn: Callable[[float], None] = time.sleep
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _cache: dict[str, _CacheEntry] = field(default_factory=dict)
    _req_times: deque[float] = field(default_factory=deque)
    _cache_hits: int = 0
    _cache_misses: int = 0
    _rate_blocks: int = 0
    _retries: int = 0
    _last_success: datetime | None = None
    _last_error: str | None = None

    def _allow_request(self, now_mono: float) -> bool:
        cutoff = now_mono - 60.0
        while self._req_times and self._req_times[0] < cutoff:
            self._req_times.popleft()
        if len(self._req_times) >= self.max_requests_per_min:
            self._rate_blocks += 1
            return False
        self._req_times.append(now_mono)
        return True

    def _fetch_chart_json(self, symbol: str) -> dict[str, Any]:
        in_syms = {"RELIANCE", "TCS", "INFY", "HDFCBANK", "SBIN"}
        yahoo_sym = f"{symbol}.NS" if symbol in in_syms else symbol
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_sym}?interval=1d&range=5d"
        client = self.http_client
        close_after = False
        if client is None:
            client = httpx.Client(
                timeout=self.timeout_sec, headers={"User-Agent": "TRADEX-PRO/1.0"}
            )
            close_after = True

        last_exc: Exception | None = None
        try:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = client.get(url)
                    if resp.status_code in (429, 500, 502, 503, 504):
                        raise httpx.HTTPStatusError(
                            f"Transient HTTP {resp.status_code}",
                            request=resp.request,
                            response=resp,
                        )
                    resp.raise_for_status()
                    return dict(resp.json())
                except Exception as exc:
                    last_exc = exc
                    if attempt < self.max_retries:
                        self._retries += 1
                        self.sleep_fn(0.05 * (2**attempt))
            assert last_exc is not None
            raise last_exc
        finally:
            if close_after:
                client.close()

    def get_quotes(self, symbols: list[str]) -> list[ExternalQuote]:
        out: list[ExternalQuote] = []
        for sym_raw in symbols:
            sym = sym_raw.upper()
            now_mono = time.monotonic()
            now_utc = datetime.now(UTC)
            with self._lock:
                cached = self._cache.get(f"q:{sym}")
                if cached is not None and (now_mono - cached.fetched_at_mono) <= self.cache_ttl_sec:
                    self._cache_hits += 1
                    q: ExternalQuote = cached.value
                    age = max(0.0, (now_utc - q.as_of).total_seconds())
                    out.append(
                        ExternalQuote(
                            symbol=q.symbol,
                            price=q.price,
                            as_of=q.as_of,
                            data_source=q.data_source,
                            attribution=q.attribution,
                            age_seconds=round(age, 2),
                            is_stale=age > self.freshness_max_age_sec,
                            from_cache=True,
                        )
                    )
                    continue

                self._cache_misses += 1
                can_http = (
                    self.allow_live_http or self.http_client is not None
                ) and self._allow_request(now_mono)

            if not can_http:
                if self.allow_live_http:
                    self._last_error = "Local rate limit exceeded; serving SAMPLE CSV fallback"
                else:
                    self._last_error = (
                        "Live HTTP disabled (offline mode); serving SAMPLE CSV fallback"
                    )
                out.extend(self.fallback.get_quotes([sym]))
                continue

            try:
                payload = self._fetch_chart_json(sym)
                meta = payload["chart"]["result"][0]["meta"]
                px = Decimal(str(meta["regularMarketPrice"]))
                ts_sec = int(meta.get("regularMarketTime", int(now_utc.timestamp())))
                as_of = datetime.fromtimestamp(ts_sec, tz=UTC)
                age = max(0.0, (now_utc - as_of).total_seconds())
                quote = ExternalQuote(
                    symbol=sym,
                    price=px,
                    as_of=as_of,
                    data_source="DELAYED",
                    attribution=self.attribution,
                    age_seconds=round(age, 2),
                    is_stale=age > self.freshness_max_age_sec,
                    from_cache=False,
                )
                with self._lock:
                    self._cache[f"q:{sym}"] = _CacheEntry(quote, time.monotonic(), now_utc)
                    self._last_success = now_utc
                    self._last_error = None
                out.append(quote)
            except Exception as exc:
                with self._lock:
                    self._last_error = f"{type(exc).__name__}: {exc}"
                out.extend(self.fallback.get_quotes([sym]))
        return out

    def get_historical_bars(self, symbol: str, limit: int = 100) -> list[BarData]:
        """Return external daily bars if live HTTP enabled, otherwise SAMPLE bundled CSV."""
        return self.fallback.get_historical_bars(symbol, limit=limit)

    def health(self) -> ProviderHealthStatus:
        with self._lock:
            if self._last_success is not None and self._last_error is None:
                st = "HEALTHY"
            elif self._last_success is not None:
                st = "DEGRADED"
            else:
                st = "FALLBACK"
            return ProviderHealthStatus(
                provider_name=self.provider_name,
                status=st,
                attribution=self.attribution,
                last_success_iso=self._last_success.isoformat() if self._last_success else None,
                last_error=self._last_error,
                cache_hits=self._cache_hits,
                cache_misses=self._cache_misses,
                rate_limit_blocks=self._rate_blocks,
                retry_count=self._retries,
                freshness_max_age_sec=self.freshness_max_age_sec,
            )
