"""Built-in strategy library (13 classic quantitative & execution strategies)."""

from __future__ import annotations

import math
from collections import defaultdict, deque
from decimal import Decimal
from typing import Any

from agents.traders import compute_almgren_chriss_schedule
from strategies.sdk import Strategy, StrategyContext, TickEvent


def _pos_qty(ctx: StrategyContext, symbol: str) -> Decimal:
    return Decimal(ctx.positions.get(symbol, "0"))


class BuyAndHoldBenchmarkStrategy(Strategy):
    """Buys target quantity on the first tick and holds until end of backtest."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.qty = str(self.params.get("qty", "50"))
        self.entered: set[str] = set()

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        if tick.symbol not in self.entered:
            self.entered.add(tick.symbol)
            ctx.submit_order(symbol=tick.symbol, side="BUY", qty=self.qty, order_type="MARKET")


class SMACrossoverStrategy(Strategy):
    """Simple moving average crossover (fast SMA > slow SMA -> long; < -> flat)."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.fast = int(self.params.get("fast", 5))
        self.slow = int(self.params.get("slow", 20))
        self.qty = int(self.params.get("qty", 25))
        self._prices: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=self.slow))
        self._prev_bull: dict[str, bool | None] = {}

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        buf = self._prices[tick.symbol]
        buf.append(float(tick.close))
        if len(buf) < self.slow:
            return
        vals = list(buf)
        sma_fast = sum(vals[-self.fast :]) / self.fast
        sma_slow = sum(vals) / self.slow
        bull = sma_fast > sma_slow
        prev = self._prev_bull.get(tick.symbol)
        self._prev_bull[tick.symbol] = bull
        pos = _pos_qty(ctx, tick.symbol)

        if bull and prev is False and pos <= 0:
            ctx.submit_order(symbol=tick.symbol, side="BUY", qty=self.qty, order_type="MARKET")
        elif not bull and prev is True and pos > 0:
            ctx.submit_order(symbol=tick.symbol, side="SELL", qty=str(pos), order_type="MARKET")


class EMACrossoverStrategy(Strategy):
    """Exponential moving average crossover strategy."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.fast = int(self.params.get("fast", 6))
        self.slow = int(self.params.get("slow", 18))
        self.qty = int(self.params.get("qty", 25))
        self._af = 2.0 / (self.fast + 1.0)
        self._as = 2.0 / (self.slow + 1.0)
        self._ef: dict[str, float] = {}
        self._es: dict[str, float] = {}
        self._seen: dict[str, int] = defaultdict(int)

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        px = float(tick.close)
        sym = tick.symbol
        self._seen[sym] += 1
        if sym not in self._ef:
            self._ef[sym] = px
            self._es[sym] = px
            return
        self._ef[sym] = self._af * px + (1.0 - self._af) * self._ef[sym]
        self._es[sym] = self._as * px + (1.0 - self._as) * self._es[sym]
        if self._seen[sym] < self.slow:
            return
        pos = _pos_qty(ctx, sym)
        if self._ef[sym] > self._es[sym] and pos <= 0:
            ctx.submit_order(symbol=sym, side="BUY", qty=self.qty, order_type="MARKET")
        elif self._ef[sym] < self._es[sym] and pos > 0:
            ctx.submit_order(symbol=sym, side="SELL", qty=str(pos), order_type="MARKET")


class RSIStrategy(Strategy):
    """Wilder RSI oversold/overbought strategy."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.period = int(self.params.get("period", 14))
        self.oversold = float(self.params.get("oversold", 30.0))
        self.overbought = float(self.params.get("overbought", 70.0))
        self.qty = int(self.params.get("qty", 25))
        self._prices: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=self.period + 1))

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        buf = self._prices[tick.symbol]
        buf.append(float(tick.close))
        if len(buf) < self.period + 1:
            return
        vals = list(buf)
        deltas = [vals[i] - vals[i - 1] for i in range(1, len(vals))]
        avg_gain = sum(max(0.0, d) for d in deltas) / self.period
        avg_loss = sum(max(0.0, -d) for d in deltas) / self.period
        rsi = 100.0 if avg_loss <= 1e-12 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))
        pos = _pos_qty(ctx, tick.symbol)
        if rsi <= self.oversold and pos <= 0:
            ctx.submit_order(symbol=tick.symbol, side="BUY", qty=self.qty, order_type="MARKET")
        elif rsi >= self.overbought and pos > 0:
            ctx.submit_order(symbol=tick.symbol, side="SELL", qty=str(pos), order_type="MARKET")


class MACDStrategy(Strategy):
    """MACD (12/26/9) signal-line crossover strategy."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.fast = int(self.params.get("fast", 12))
        self.slow = int(self.params.get("slow", 26))
        self.signal = int(self.params.get("signal", 9))
        self.qty = int(self.params.get("qty", 25))
        self._ef: dict[str, float] = {}
        self._es: dict[str, float] = {}
        self._sig: dict[str, float] = {}
        self._count: dict[str, int] = defaultdict(int)

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        sym = tick.symbol
        px = float(tick.close)
        self._count[sym] += 1
        af = 2.0 / (self.fast + 1.0)
        as_ = 2.0 / (self.slow + 1.0)
        asig = 2.0 / (self.signal + 1.0)
        if sym not in self._ef:
            self._ef[sym] = px
            self._es[sym] = px
            self._sig[sym] = 0.0
            return
        self._ef[sym] = af * px + (1.0 - af) * self._ef[sym]
        self._es[sym] = as_ * px + (1.0 - as_) * self._es[sym]
        macd = self._ef[sym] - self._es[sym]
        self._sig[sym] = asig * macd + (1.0 - asig) * self._sig[sym]
        if self._count[sym] < self.slow:
            return
        pos = _pos_qty(ctx, sym)
        if macd > self._sig[sym] and pos <= 0:
            ctx.submit_order(symbol=sym, side="BUY", qty=self.qty, order_type="MARKET")
        elif macd < self._sig[sym] and pos > 0:
            ctx.submit_order(symbol=sym, side="SELL", qty=str(pos), order_type="MARKET")


class BollingerBandsStrategy(Strategy):
    """Bollinger Bands mean-reversion entry/exit strategy."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.window = int(self.params.get("window", 20))
        self.num_std = float(self.params.get("num_std", 2.0))
        self.qty = int(self.params.get("qty", 25))
        self._buf: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=self.window))

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        b = self._buf[tick.symbol]
        px = float(tick.close)
        b.append(px)
        if len(b) < self.window:
            return
        mean = sum(b) / len(b)
        std = math.sqrt(sum((x - mean) ** 2 for x in b) / len(b))
        pos = _pos_qty(ctx, tick.symbol)
        if px < mean - self.num_std * std and pos <= 0:
            ctx.submit_order(symbol=tick.symbol, side="BUY", qty=self.qty, order_type="MARKET")
        elif px > mean + self.num_std * std and pos > 0:
            ctx.submit_order(symbol=tick.symbol, side="SELL", qty=str(pos), order_type="MARKET")


class MarketMakingStrategy(Strategy):
    """Inventory-skewed passive two-sided quoting strategy."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.half_spread_bps = float(self.params.get("half_spread_bps", 12.0))
        self.skew_bps = float(self.params.get("skew_bps", 2.0))
        self.quote_qty = int(self.params.get("quote_qty", 10))
        self.max_pos = int(self.params.get("max_pos", 60))

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        mid = 0.5 * (float(tick.bid) + float(tick.ask))
        pos = float(_pos_qty(ctx, tick.symbol))
        skew = pos * (self.skew_bps / 10_000.0) * mid
        hs = (self.half_spread_bps / 10_000.0) * mid
        bid_px = round(max(0.01, mid - hs - skew), 2)
        ask_px = round(max(bid_px + 0.01, mid + hs - skew), 2)

        if pos < self.max_pos:
            ctx.submit_order(
                symbol=tick.symbol,
                side="BUY",
                qty=self.quote_qty,
                order_type="LIMIT",
                limit_price=f"{bid_px:.2f}",
                tif="IOC",
            )
        if pos > -self.max_pos:
            ctx.submit_order(
                symbol=tick.symbol,
                side="SELL",
                qty=self.quote_qty,
                order_type="LIMIT",
                limit_price=f"{ask_px:.2f}",
                tif="IOC",
            )


class PairsTradingStrategy(Strategy):
    """Statistical arbitrage spread z-score strategy on two symbols."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.sym_a = str(self.params.get("sym_a", "AAPL"))
        self.sym_b = str(self.params.get("sym_b", "MSFT"))
        self.window = int(self.params.get("window", 20))
        self.z_entry = float(self.params.get("z_entry", 1.5))
        self.qty = int(self.params.get("qty", 15))
        self._last: dict[str, float] = {}
        self._spreads: deque[float] = deque(maxlen=self.window)

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        self._last[tick.symbol] = float(tick.close)
        if tick.symbol != self.sym_b or self.sym_a not in self._last:
            return
        spread = math.log(self._last[self.sym_a]) - math.log(self._last[self.sym_b])
        self._spreads.append(spread)
        if len(self._spreads) < self.window:
            return
        mean = sum(self._spreads) / len(self._spreads)
        std = math.sqrt(sum((x - mean) ** 2 for x in self._spreads) / len(self._spreads))
        if std <= 1e-9:
            return
        z = (spread - mean) / std
        pos_a = _pos_qty(ctx, self.sym_a)
        if z > self.z_entry and pos_a >= 0:
            ctx.submit_order(symbol=self.sym_a, side="SELL", qty=self.qty, order_type="MARKET")
            ctx.submit_order(symbol=self.sym_b, side="BUY", qty=self.qty, order_type="MARKET")
        elif z < -self.z_entry and pos_a <= 0:
            ctx.submit_order(symbol=self.sym_a, side="BUY", qty=self.qty, order_type="MARKET")
            ctx.submit_order(symbol=self.sym_b, side="SELL", qty=self.qty, order_type="MARKET")


class MomentumStrategy(Strategy):
    """N-bar rate-of-change momentum strategy."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.lookback = int(self.params.get("lookback", 10))
        self.threshold = float(self.params.get("threshold", 0.015))
        self.qty = int(self.params.get("qty", 25))
        self._buf: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=self.lookback + 1))

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        b = self._buf[tick.symbol]
        px = float(tick.close)
        b.append(px)
        if len(b) <= self.lookback:
            return
        roc = (px - b[0]) / b[0]
        pos = _pos_qty(ctx, tick.symbol)
        if roc > self.threshold and pos <= 0:
            ctx.submit_order(symbol=tick.symbol, side="BUY", qty=self.qty, order_type="MARKET")
        elif roc < -self.threshold and pos > 0:
            ctx.submit_order(symbol=tick.symbol, side="SELL", qty=str(pos), order_type="MARKET")


class MeanReversionStrategy(Strategy):
    """Rolling z-score mean-reversion strategy."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.window = int(self.params.get("window", 15))
        self.z_entry = float(self.params.get("z_entry", 1.5))
        self.qty = int(self.params.get("qty", 25))
        self._buf: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=self.window))

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        b = self._buf[tick.symbol]
        px = float(tick.close)
        b.append(px)
        if len(b) < self.window:
            return
        mean = sum(b) / len(b)
        std = math.sqrt(sum((x - mean) ** 2 for x in b) / len(b))
        if std <= 1e-9:
            return
        z = (px - mean) / std
        pos = _pos_qty(ctx, tick.symbol)
        if z < -self.z_entry and pos <= 0:
            ctx.submit_order(symbol=tick.symbol, side="BUY", qty=self.qty, order_type="MARKET")
        elif z > 0.0 and pos > 0:
            ctx.submit_order(symbol=tick.symbol, side="SELL", qty=str(pos), order_type="MARKET")


class _SlicedExecutionStrategy(Strategy):
    """Shared base for TWAP, VWAP, and Almgren-Chriss parent execution benchmarks."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params)
        self.total_qty = int(self.params.get("total_qty", 100))
        self.n_slices = int(self.params.get("n_slices", 20))
        self.side = str(self.params.get("side", "BUY")).upper()
        self.target_symbol = str(self.params.get("symbol", ""))
        self._step = 0
        self._schedule = self._build_schedule()

    def _build_schedule(self) -> list[int]:
        raise NotImplementedError

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        if self.target_symbol and tick.symbol != self.target_symbol:
            return
        if self._step >= len(self._schedule):
            return
        q = self._schedule[self._step]
        self._step += 1
        if q > 0:
            ctx.submit_order(symbol=tick.symbol, side=self.side, qty=q, order_type="MARKET")


class TWAPStrategy(_SlicedExecutionStrategy):
    """Time-Weighted Average Price equal-slice execution."""

    def _build_schedule(self) -> list[int]:
        base, rem = divmod(self.total_qty, max(1, self.n_slices))
        return [base + (1 if i < rem else 0) for i in range(max(1, self.n_slices))]


class VWAPStrategy(_SlicedExecutionStrategy):
    """Volume-Weighted Average Price U-curve execution."""

    def _build_schedule(self) -> list[int]:
        n = max(1, self.n_slices)
        weights = [1.0 + 1.5 * ((2.0 * i / max(1, n - 1) - 1.0) ** 2) for i in range(n)]
        w_sum = sum(weights)
        raw = [self.total_qty * w / w_sum for w in weights]
        floored = [int(math.floor(x)) for x in raw]
        diff = self.total_qty - sum(floored)
        for idx in sorted(range(n), key=lambda k: raw[k] - floored[k], reverse=True)[:diff]:
            floored[idx] += 1
        return floored


class AlmgrenChrissStrategy(_SlicedExecutionStrategy):
    """Almgren-Chriss Implementation Shortfall optimal execution schedule."""

    def _build_schedule(self) -> list[int]:
        kappa = float(self.params.get("kappa", 0.25))
        return compute_almgren_chriss_schedule(
            total_qty=self.total_qty,
            n_slices=max(1, self.n_slices),
            kappa=kappa,
        )


BUILTIN_STRATEGY_REGISTRY: dict[str, type[Strategy]] = {
    "sma_crossover": SMACrossoverStrategy,
    "ema_crossover": EMACrossoverStrategy,
    "rsi": RSIStrategy,
    "macd": MACDStrategy,
    "bollinger_bands": BollingerBandsStrategy,
    "market_making": MarketMakingStrategy,
    "pairs_trading": PairsTradingStrategy,
    "momentum": MomentumStrategy,
    "mean_reversion": MeanReversionStrategy,
    "twap": TWAPStrategy,
    "vwap": VWAPStrategy,
    "almgren_chriss": AlmgrenChrissStrategy,
    "buy_and_hold": BuyAndHoldBenchmarkStrategy,
}
