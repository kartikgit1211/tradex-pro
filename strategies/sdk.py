"""Strategy SDK base class, events, and causal StrategyContext."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class TickEvent:
    """Causal market bar/tick visible at timestamp <= current_t."""

    symbol: str
    timestamp_iso: str
    open: str
    high: str
    low: str
    close: str
    volume: str
    bid: str
    ask: str
    data_source: str


@dataclass(frozen=True, slots=True)
class OrderBookSnapshot:
    """Top-of-book / L2 view visible to strategy."""

    symbol: str
    timestamp_iso: str
    bids: tuple[tuple[str, str], ...]
    asks: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class FillEvent:
    """Execution fill notification delivered to strategy."""

    order_id: str
    symbol: str
    side: str
    qty: str
    price: str
    fee: str
    timestamp_iso: str


@dataclass(frozen=True, slots=True)
class TimerEvent:
    """Periodic timer event delivered to strategy."""

    timestamp_iso: str
    step_index: int


@dataclass(frozen=True, slots=True)
class StrategyOrderIntent:
    """Order instruction emitted by a strategy."""

    symbol: str
    side: str  # BUY | SELL
    order_type: str  # MARKET | LIMIT
    qty: str
    limit_price: str | None = None
    tif: str = "GTC"


@dataclass
class StrategyContext:
    """Causal execution context exposed to strategies (strictly no future data)."""

    cash: str = "0"
    positions: dict[str, str] = field(default_factory=dict)
    pending_orders: list[StrategyOrderIntent] = field(default_factory=list)
    pending_cancellations: list[str] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)

    def submit_order(
        self,
        *,
        symbol: str,
        side: str,
        qty: str | int,
        order_type: str = "MARKET",
        limit_price: str | None = None,
        tif: str = "GTC",
    ) -> None:
        """Queue an order intent to be processed after causal latency delay."""
        self.pending_orders.append(
            StrategyOrderIntent(
                symbol=symbol,
                side=side.upper(),
                order_type=order_type.upper(),
                qty=str(qty),
                limit_price=str(limit_price) if limit_price is not None else None,
                tif=tif.upper(),
            )
        )

    def cancel_order(self, order_id: str) -> None:
        """Queue cancellation for an open order ID."""
        self.pending_cancellations.append(order_id)

    def log(self, message: str) -> None:
        """Record a bounded diagnostic log line."""
        if len(self.logs) < 500:
            self.logs.append(str(message)[:300])

    def pop_actions(self) -> tuple[list[StrategyOrderIntent], list[str], list[str]]:
        """Drain queued intents and logs after callback completion."""
        orders = list(self.pending_orders)
        cancels = list(self.pending_cancellations)
        logs = list(self.logs)
        self.pending_orders.clear()
        self.pending_cancellations.clear()
        self.logs.clear()
        return orders, cancels, logs


class Strategy:
    """Base class for all built-in and user-supplied trading strategies."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        self.params: dict[str, Any] = dict(params or {})

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        """Called on each causal market tick/bar."""

    def on_order_book(self, ctx: StrategyContext, book: OrderBookSnapshot) -> None:
        """Called on order book depth updates."""

    def on_fill(self, ctx: StrategyContext, fill: FillEvent) -> None:
        """Called when a strategy order fills."""

    def on_timer(self, ctx: StrategyContext, timer: TimerEvent) -> None:
        """Called on periodic simulation/backtest timer ticks."""
