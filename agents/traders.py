"""Agent traders: Noise, Avellaneda-Stoikov MM, Momentum, Mean-Rev, Informed, TWAP/VWAP/IS."""

from __future__ import annotations

import math
from collections import deque
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from agents.base import (
    AgentCancelIntent,
    AgentOrderIntent,
    BaseAgent,
    MarketObservation,
)
from engine.types import OrderType, Side, TimeInForce

if TYPE_CHECKING:
    from simulation.arrivals import HawkesArrivalProcess, PoissonArrivalProcess


def _quantize_price(raw_price: float, tick_size: Decimal) -> Decimal:
    ticks = max(1, int(Decimal(str(round(raw_price, 6))) / tick_size))
    return (Decimal(ticks) * tick_size).quantize(tick_size, rounding=ROUND_HALF_UP)


def _mid_price_decimal(obs: MarketObservation, symbol: str) -> float | None:
    q = obs.quotes.get(symbol)
    if q is None:
        return None
    ts = float(obs.tick_sizes[symbol])
    if q.best_bid_price is not None and q.best_ask_price is not None:
        return 0.5 * (q.best_bid_price + q.best_ask_price) * ts
    if q.last_trade_price is not None:
        return q.last_trade_price * ts
    if q.best_bid_price is not None:
        return q.best_bid_price * ts
    if q.best_ask_price is not None:
        return q.best_ask_price * ts
    return None


class NoiseTraderAgent(BaseAgent):
    """Noise trader driven by Poisson or Hawkes arrivals with random side & log-normal size."""

    def __init__(
        self,
        *,
        agent_id: str,
        account_id: str,
        symbols: list[str],
        arrival_mode: str = "HAWKES",
        base_rate: float = 2.0,
        hawkes_alpha: float = 1.2,
        hawkes_beta: float = 2.5,
        market_order_prob: float = 0.35,
        seed: int = 11,
    ) -> None:
        from simulation.arrivals import HawkesArrivalProcess, PoissonArrivalProcess

        super().__init__(agent_id=agent_id, account_id=account_id, seed=seed)
        self.symbols = list(symbols)
        self.arrival_mode = arrival_mode.upper()
        self.market_order_prob = market_order_prob
        self.poisson: PoissonArrivalProcess = PoissonArrivalProcess(
            rate_per_sec=base_rate, seed=seed + 1
        )
        self.hawkes: HawkesArrivalProcess = HawkesArrivalProcess(
            mu0=base_rate, alpha=hawkes_alpha, beta=hawkes_beta, seed=seed + 2
        )
        self._elapsed_sec = 0.0

    def on_step(
        self, obs: MarketObservation
    ) -> tuple[list[AgentOrderIntent], list[AgentCancelIntent]]:
        dt_sec = 1.0
        mult = obs.regime.arrival_multiplier
        if self.arrival_mode == "HAWKES":
            ts = self.hawkes.sample_events_in_window(
                self._elapsed_sec, self._elapsed_sec + dt_sec, intensity_multiplier=mult
            )
            n_arrivals = len(ts)
        else:
            n_arrivals = self.poisson.sample_count(dt_sec, rate_multiplier=mult)
        self._elapsed_sec += dt_sec

        orders: list[AgentOrderIntent] = []
        for _ in range(min(n_arrivals, 6)):
            sym = self.symbols[int(self.rng.integers(0, len(self.symbols)))]
            mid = _mid_price_decimal(obs, sym)
            if mid is None:
                continue
            side = Side.BUY if float(self.rng.random()) < 0.5 else Side.SELL
            qty_int = max(1, min(25, int(round(math.exp(float(self.rng.normal(1.2, 0.7)))))))
            qty = Decimal(qty_int)
            tick = obs.tick_sizes[sym]

            if float(self.rng.random()) < self.market_order_prob:
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=side,
                        order_type=OrderType.MARKET,
                        qty=qty,
                        tif=TimeInForce.IOC,
                    )
                )
            else:
                # Passive/near-touch limit placement
                offset_ticks = int(self.rng.integers(-2, 5))
                raw_px = (
                    mid - offset_ticks * float(tick)
                    if side is Side.BUY
                    else mid + offset_ticks * float(tick)
                )
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=side,
                        order_type=OrderType.LIMIT,
                        qty=qty,
                        limit_price=_quantize_price(max(float(tick), raw_px), tick),
                        tif=TimeInForce.GTC,
                    )
                )
        return orders, []


class AvellanedaStoikovMarketMaker(BaseAgent):
    """Inventory-aware market maker implementing Avellaneda-Stoikov reservation & spread."""

    def __init__(
        self,
        *,
        agent_id: str,
        account_id: str,
        symbols: list[str],
        gamma: float = 0.05,
        k_intensity: float = 1.5,
        quote_size: Decimal = Decimal("15"),
        max_inventory: Decimal = Decimal("200"),
        seed: int = 22,
    ) -> None:
        super().__init__(agent_id=agent_id, account_id=account_id, seed=seed)
        self.symbols = list(symbols)
        self.gamma = gamma
        self.k_intensity = k_intensity
        self.quote_size = quote_size
        self.max_inventory = max_inventory
        self._mid_history: dict[str, deque[float]] = {s: deque(maxlen=30) for s in self.symbols}

    def on_step(
        self, obs: MarketObservation
    ) -> tuple[list[AgentOrderIntent], list[AgentCancelIntent]]:
        orders: list[AgentOrderIntent] = []
        cancels: list[AgentCancelIntent] = []
        tau = max(0.05, (obs.total_steps - obs.step_idx) / max(1, obs.total_steps))

        for sym in self.symbols:
            # Cancel previous active quotes to maintain clean two-sided levels
            for oid in obs.active_order_ids.get(sym, ()):
                cancels.append(AgentCancelIntent(symbol=sym, order_id=oid))

            if float(self.rng.random()) > obs.regime.mm_participation:
                continue

            mid = _mid_price_decimal(obs, sym)
            if mid is None:
                continue
            hist = self._mid_history[sym]
            hist.append(mid)
            if len(hist) >= 5:
                arr = list(hist)
                rets = [math.log(arr[i] / arr[i - 1]) for i in range(1, len(arr)) if arr[i - 1] > 0]
                sigma_sq = (
                    sum(r * r for r in rets) / max(1, len(rets)) * (mid * mid)
                    if rets
                    else (0.002 * mid) ** 2
                )
            else:
                sigma_sq = (0.002 * mid) ** 2
            sigma_sq *= obs.regime.vol_multiplier

            q = float(obs.positions.get(sym, Decimal("0")))
            reservation = mid - q * self.gamma * sigma_sq * tau
            optimal_spread = (
                self.gamma * sigma_sq * tau
                + (2.0 / self.gamma) * math.log(1.0 + self.gamma / self.k_intensity)
            ) * obs.regime.spread_multiplier

            tick = obs.tick_sizes[sym]
            half_spread = max(float(tick), 0.5 * optimal_spread)
            bid_px = _quantize_price(max(float(tick), reservation - half_spread), tick)
            ask_px = _quantize_price(max(float(tick) * 2, reservation + half_spread), tick)
            if bid_px >= ask_px:
                ask_px = bid_px + tick

            sz = max(
                Decimal("1"),
                (self.quote_size * Decimal(str(obs.regime.mm_participation))).quantize(
                    Decimal("1")
                ),
            )
            if Decimal(str(q)) < self.max_inventory:
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=Side.BUY,
                        order_type=OrderType.LIMIT,
                        qty=sz,
                        limit_price=bid_px,
                        tif=TimeInForce.GTC,
                    )
                )
            if Decimal(str(q)) > -self.max_inventory:
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=Side.SELL,
                        order_type=OrderType.LIMIT,
                        qty=sz,
                        limit_price=ask_px,
                        tif=TimeInForce.GTC,
                    )
                )
        return orders, cancels


class MomentumTraderAgent(BaseAgent):
    """Follows short-vs-long EMA price trends through matching engine orders."""

    def __init__(
        self,
        *,
        agent_id: str,
        account_id: str,
        symbols: list[str],
        fast_span: int = 5,
        slow_span: int = 20,
        threshold_bps: float = 15.0,
        order_qty: Decimal = Decimal("5"),
        seed: int = 33,
    ) -> None:
        super().__init__(agent_id=agent_id, account_id=account_id, seed=seed)
        self.symbols = list(symbols)
        self.alpha_fast = 2.0 / (fast_span + 1.0)
        self.alpha_slow = 2.0 / (slow_span + 1.0)
        self.threshold = threshold_bps / 10_000.0
        self.order_qty = order_qty
        self._ema_fast: dict[str, float] = {}
        self._ema_slow: dict[str, float] = {}

    def on_step(
        self, obs: MarketObservation
    ) -> tuple[list[AgentOrderIntent], list[AgentCancelIntent]]:
        orders: list[AgentOrderIntent] = []
        for sym in self.symbols:
            mid = _mid_price_decimal(obs, sym)
            if mid is None:
                continue
            if sym not in self._ema_fast:
                self._ema_fast[sym] = mid
                self._ema_slow[sym] = mid
                continue
            ef = self.alpha_fast * mid + (1.0 - self.alpha_fast) * self._ema_fast[sym]
            es = self.alpha_slow * mid + (1.0 - self.alpha_slow) * self._ema_slow[sym]
            self._ema_fast[sym] = ef
            self._ema_slow[sym] = es
            rel_diff = (ef - es) / es if es > 0 else 0.0

            if rel_diff > self.threshold:
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=Side.BUY,
                        order_type=OrderType.MARKET,
                        qty=self.order_qty,
                        tif=TimeInForce.IOC,
                    )
                )
            elif rel_diff < -self.threshold:
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=Side.SELL,
                        order_type=OrderType.MARKET,
                        qty=self.order_qty,
                        tif=TimeInForce.IOC,
                    )
                )
        return orders, []


class MeanReversionTraderAgent(BaseAgent):
    """Fades extreme z-score deviations from rolling mid-price mean."""

    def __init__(
        self,
        *,
        agent_id: str,
        account_id: str,
        symbols: list[str],
        window: int = 20,
        z_entry: float = 1.6,
        order_qty: Decimal = Decimal("5"),
        seed: int = 44,
    ) -> None:
        super().__init__(agent_id=agent_id, account_id=account_id, seed=seed)
        self.symbols = list(symbols)
        self.z_entry = z_entry
        self.order_qty = order_qty
        self._prices: dict[str, deque[float]] = {s: deque(maxlen=window) for s in self.symbols}

    def on_step(
        self, obs: MarketObservation
    ) -> tuple[list[AgentOrderIntent], list[AgentCancelIntent]]:
        orders: list[AgentOrderIntent] = []
        for sym in self.symbols:
            mid = _mid_price_decimal(obs, sym)
            if mid is None:
                continue
            buf = self._prices[sym]
            buf.append(mid)
            if len(buf) < 10:
                continue
            mean_p = sum(buf) / len(buf)
            var = sum((x - mean_p) ** 2 for x in buf) / len(buf)
            std = math.sqrt(var)
            if std <= 1e-9:
                continue
            z = (mid - mean_p) / std
            tick = obs.tick_sizes[sym]
            if z < -self.z_entry:
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=Side.BUY,
                        order_type=OrderType.LIMIT,
                        qty=self.order_qty,
                        limit_price=_quantize_price(mid + float(tick), tick),
                        tif=TimeInForce.IOC,
                    )
                )
            elif z > self.z_entry:
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=Side.SELL,
                        order_type=OrderType.LIMIT,
                        qty=self.order_qty,
                        limit_price=_quantize_price(max(float(tick), mid - float(tick)), tick),
                        tif=TimeInForce.IOC,
                    )
                )
        return orders, []


class InformedTraderAgent(BaseAgent):
    """Observes noisy fundamental value V_hat and exploits mispricings via matching engine."""

    def __init__(
        self,
        *,
        agent_id: str,
        account_id: str,
        symbols: list[str],
        signal_noise_std: float = 0.002,
        edge_threshold_pct: float = 0.003,
        order_qty: Decimal = Decimal("8"),
        seed: int = 55,
    ) -> None:
        super().__init__(agent_id=agent_id, account_id=account_id, seed=seed)
        self.symbols = list(symbols)
        self.signal_noise_std = signal_noise_std
        self.edge_threshold_pct = edge_threshold_pct
        self.order_qty = order_qty

    def on_step(
        self, obs: MarketObservation
    ) -> tuple[list[AgentOrderIntent], list[AgentCancelIntent]]:
        orders: list[AgentOrderIntent] = []
        for sym in self.symbols:
            v_true = obs.fundamentals.get(sym)
            mid = _mid_price_decimal(obs, sym)
            if v_true is None or mid is None or mid <= 0:
                continue
            noisy_val = v_true * math.exp(float(self.rng.normal(0.0, self.signal_noise_std)))
            edge = (noisy_val - mid) / mid
            tick = obs.tick_sizes[sym]
            if edge > self.edge_threshold_pct:
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=Side.BUY,
                        order_type=OrderType.LIMIT,
                        qty=self.order_qty,
                        limit_price=_quantize_price(noisy_val, tick),
                        tif=TimeInForce.IOC,
                    )
                )
            elif edge < -self.edge_threshold_pct:
                orders.append(
                    AgentOrderIntent(
                        symbol=sym,
                        side=Side.SELL,
                        order_type=OrderType.LIMIT,
                        qty=self.order_qty,
                        limit_price=_quantize_price(max(float(tick), noisy_val), tick),
                        tif=TimeInForce.IOC,
                    )
                )
        return orders, []


class ExecutionAlgoKind(StrEnum):
    """Supported institutional execution schedules."""

    TWAP = "TWAP"
    VWAP = "VWAP"
    IMPLEMENTATION_SHORTFALL = "IMPLEMENTATION_SHORTFALL"


def compute_almgren_chriss_schedule(
    *,
    total_qty: int,
    n_slices: int,
    kappa: float = 0.25,
) -> list[int]:
    """Compute discrete Almgren-Chriss optimal trajectory summing exactly to total_qty."""
    if n_slices <= 0 or total_qty <= 0:
        return []
    if n_slices == 1:
        return [total_qty]
    if kappa <= 1e-6:
        # Linear TWAP limit as risk aversion -> 0
        base, rem = divmod(total_qty, n_slices)
        return [base + (1 if i < rem else 0) for i in range(n_slices)]

    # Remaining trajectory x_j = X * sinh(kappa * (N - j)) / sinh(kappa * N)
    denom = math.sinh(kappa * n_slices)
    raw_trades: list[float] = []
    for j in range(n_slices):
        x_curr = total_qty * math.sinh(kappa * (n_slices - j)) / denom
        x_next = total_qty * math.sinh(kappa * (n_slices - j - 1)) / denom
        raw_trades.append(max(0.0, x_curr - x_next))

    floored = [int(math.floor(x)) for x in raw_trades]
    diff = total_qty - sum(floored)
    # Allocate remainder by largest fractional part
    remainders = sorted(
        range(n_slices), key=lambda idx: raw_trades[idx] - floored[idx], reverse=True
    )
    for idx in remainders[:diff]:
        floored[idx] += 1
    return floored


class InstitutionalExecutionAgent(BaseAgent):
    """Executes a parent order via TWAP, VWAP (U-curve), or Almgren-Chriss IS."""

    def __init__(
        self,
        *,
        agent_id: str,
        account_id: str,
        symbol: str,
        side: Side,
        total_qty: int,
        start_step: int,
        end_step: int,
        algo: ExecutionAlgoKind = ExecutionAlgoKind.IMPLEMENTATION_SHORTFALL,
        ac_kappa: float = 0.30,
        seed: int = 66,
    ) -> None:
        super().__init__(agent_id=agent_id, account_id=account_id, seed=seed)
        self.symbol = symbol
        self.side = side
        self.total_qty = total_qty
        self.start_step = start_step
        self.end_step = max(start_step + 1, end_step)
        self.algo = algo
        self.n_slices = self.end_step - self.start_step
        self.schedule = self._build_schedule(ac_kappa)
        self.executed_qty_ordered = 0

    def _build_schedule(self, ac_kappa: float) -> list[int]:
        if self.algo is ExecutionAlgoKind.TWAP:
            base, rem = divmod(self.total_qty, self.n_slices)
            return [base + (1 if i < rem else 0) for i in range(self.n_slices)]
        if self.algo is ExecutionAlgoKind.VWAP:
            # Classic intraday U-shaped volume weights
            weights = [
                1.0 + 1.5 * ((2.0 * i / max(1, self.n_slices - 1) - 1.0) ** 2)
                for i in range(self.n_slices)
            ]
            w_sum = sum(weights)
            raw = [self.total_qty * w / w_sum for w in weights]
            floored = [int(math.floor(x)) for x in raw]
            diff = self.total_qty - sum(floored)
            order_idx = sorted(
                range(self.n_slices), key=lambda k: raw[k] - floored[k], reverse=True
            )
            for k in order_idx[:diff]:
                floored[k] += 1
            return floored
        return compute_almgren_chriss_schedule(
            total_qty=self.total_qty, n_slices=self.n_slices, kappa=ac_kappa
        )

    def on_step(
        self, obs: MarketObservation
    ) -> tuple[list[AgentOrderIntent], list[AgentCancelIntent]]:
        if obs.step_idx < self.start_step or obs.step_idx >= self.end_step:
            return [], []
        slice_idx = obs.step_idx - self.start_step
        q = self.schedule[slice_idx]
        if q <= 0:
            return [], []
        self.executed_qty_ordered += q
        return [
            AgentOrderIntent(
                symbol=self.symbol,
                side=self.side,
                order_type=OrderType.MARKET,
                qty=Decimal(q),
                tif=TimeInForce.IOC,
            )
        ], []
