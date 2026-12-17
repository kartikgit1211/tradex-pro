"""Causal fill simulation: latency delay, spread, slippage, queue fills, and market impact."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from accounts.types import ZERO, ExchangeRules, quantize_money
from engine.types import Side
from market_data.bars import BarData


@dataclass(frozen=True, slots=True)
class FillModelConfig:
    """Explicitly documented backtest execution assumptions."""

    bar_execution_delay: int = 1  # >=1 prevents look-ahead bias (signal at t executes at t+1)
    slippage_bps: Decimal = Decimal("2.0")
    market_impact_coeff: float = 0.10  # temporary impact factor: coeff * sqrt(qty / bar_vol)
    max_bar_participation_pct: Decimal = Decimal("0.25")  # partial fill cap per bar
    queue_fill_factor: Decimal = Decimal("0.50")  # passive limit participation at touch

    def assumptions_summary(self) -> dict[str, str]:
        """Return human-readable assumptions for backtest reports."""
        return {
            "bar_execution_delay": f"{self.bar_execution_delay} bar(s) (strictly causal)",
            "slippage_bps": f"{self.slippage_bps} bps",
            "market_impact_model": (
                f"Square-root temporary impact (coeff={self.market_impact_coeff})"
            ),
            "max_bar_participation_pct": f"{self.max_bar_participation_pct * 100}% of bar volume",
            "passive_queue_factor": f"{self.queue_fill_factor} at touched limit price",
        }


@dataclass(frozen=True, slots=True)
class SimulatedFillOutcome:
    """Outcome of attempting to execute a pending order on a causal market bar."""

    filled_qty: Decimal
    remaining_qty: Decimal
    exec_price: Decimal
    arrival_price: Decimal
    slippage_cost: Decimal
    is_maker: bool
    partial: bool


def simulate_bar_fill(
    *,
    side: Side,
    order_type: str,
    qty: Decimal,
    limit_price: Decimal | None,
    bar: BarData,
    rules: ExchangeRules,
    config: FillModelConfig,
) -> SimulatedFillOutcome | None:
    """Simulate realistic fill against a single OHLCV bar without future leakage."""
    if qty <= ZERO or bar.volume <= ZERO:
        return None

    # Arrival reference price is bar open (causal entry at start of bar t+delay)
    half_sp = max(rules.tick_size, (bar.ask - bar.bid) / Decimal("2"))
    arrival_mid = bar.open

    max_fillable = max(
        rules.lot_size,
        (bar.volume * config.max_bar_participation_pct // rules.lot_size) * rules.lot_size,
    )

    if order_type == "MARKET":
        fill_qty = min(qty, max_fillable)
        vol_ratio = float(fill_qty) / max(1.0, float(bar.volume))
        impact_frac = config.market_impact_coeff * math.sqrt(vol_ratio)
        slip_frac = float(config.slippage_bps) / 10_000.0 + impact_frac
        base_px = (
            bar.open + half_sp if side is Side.BUY else max(rules.tick_size, bar.open - half_sp)
        )
        mult = (
            Decimal(str(1.0 + slip_frac))
            if side is Side.BUY
            else Decimal(str(max(0.01, 1.0 - slip_frac)))
        )
        raw_exec = base_px * mult
        ticks = max(1, int(raw_exec / rules.tick_size))
        exec_px = rules.ticks_to_price(ticks)
        slip_cost = quantize_money(abs(exec_px - arrival_mid) * fill_qty)
        return SimulatedFillOutcome(
            filled_qty=fill_qty,
            remaining_qty=qty - fill_qty,
            exec_price=exec_px,
            arrival_price=arrival_mid,
            slippage_cost=slip_cost,
            is_maker=False,
            partial=fill_qty < qty,
        )

    # LIMIT order
    if limit_price is None:
        return None
    can_fill = (bar.low <= limit_price) if side is Side.BUY else (bar.high >= limit_price)
    if not can_fill:
        return None

    # Passive limit fill subject to queue participation factor
    queue_cap = max(
        rules.lot_size,
        (max_fillable * config.queue_fill_factor // rules.lot_size) * rules.lot_size,
    )
    fill_qty = min(qty, queue_cap)
    # If bar opens already through limit price, fill as taker at open; else passive maker at limit
    crossed_at_open = (bar.open <= limit_price) if side is Side.BUY else (bar.open >= limit_price)
    exec_px = bar.open if crossed_at_open else limit_price
    is_maker = not crossed_at_open
    slip_cost = quantize_money(abs(exec_px - arrival_mid) * fill_qty)
    return SimulatedFillOutcome(
        filled_qty=fill_qty,
        remaining_qty=qty - fill_qty,
        exec_price=exec_px,
        arrival_price=arrival_mid,
        slippage_cost=slip_cost,
        is_maker=is_maker,
        partial=fill_qty < qty,
    )
