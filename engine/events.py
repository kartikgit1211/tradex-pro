"""Canonical matching-engine events, market-data view models, and deterministic clocks."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class EventType(StrEnum):
    """Canonical event types emitted by the matching engine."""

    ORDER_ACCEPTED = "OrderAccepted"
    ORDER_REJECTED = "OrderRejected"
    ORDER_AMENDED = "OrderAmended"
    ORDER_CANCELLED = "OrderCancelled"
    ORDER_EXPIRED = "OrderExpired"
    STOP_TRIGGERED = "StopTriggered"
    FILL = "Fill"
    TRADE = "Trade"
    BOOK_UPDATE = "BookUpdate"


@dataclass(frozen=True, slots=True)
class EngineEvent:
    """Immutable domain event emitted by the matching engine."""

    event_id: str
    sequence_number: int
    timestamp_ns: int
    symbol: str
    event_type: EventType
    related_order_ids: tuple[str, ...]
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """Serialize event into a JSON-compatible dictionary."""
        return {
            "event_id": self.event_id,
            "sequence_number": self.sequence_number,
            "timestamp_ns": self.timestamp_ns,
            "symbol": self.symbol,
            "event_type": self.event_type.value,
            "related_order_ids": list(self.related_order_ids),
            "payload": self.payload,
        }

    def to_json(self) -> str:
        """Serialize event as canonical JSON string."""
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EngineEvent:
        """Deserialize an EngineEvent from a dictionary."""
        return cls(
            event_id=str(data["event_id"]),
            sequence_number=int(data["sequence_number"]),
            timestamp_ns=int(data["timestamp_ns"]),
            symbol=str(data["symbol"]),
            event_type=EventType(data["event_type"]),
            related_order_ids=tuple(str(oid) for oid in data["related_order_ids"]),
            payload=dict(data["payload"]),
        )


@dataclass(frozen=True, slots=True)
class L1Quote:
    """Top-of-book (L1) quote snapshot."""

    symbol: str
    best_bid_price: int | None
    best_bid_qty: int
    best_ask_price: int | None
    best_ask_qty: int
    last_trade_price: int | None
    last_trade_qty: int
    sequence_number: int
    timestamp_ns: int


@dataclass(frozen=True, slots=True)
class PriceLevelView:
    """Aggregated visible liquidity at a single price level (L2)."""

    price: int
    qty: int
    order_count: int


@dataclass(frozen=True, slots=True)
class L2BookView:
    """Aggregated order book depth snapshot (L2)."""

    symbol: str
    bids: tuple[PriceLevelView, ...]
    asks: tuple[PriceLevelView, ...]
    sequence_number: int
    timestamp_ns: int


@dataclass(frozen=True, slots=True)
class L3OrderView:
    """Individual visible resting order in FIFO order (L3)."""

    order_id: str
    participant_id: str
    price: int
    visible_qty: int
    sequence_number: int


@dataclass(frozen=True, slots=True)
class L3BookView:
    """Order-by-order depth snapshot (L3)."""

    symbol: str
    bids: tuple[L3OrderView, ...]
    asks: tuple[L3OrderView, ...]
    sequence_number: int
    timestamp_ns: int


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Result returned for any matching-engine command."""

    order_id: str
    status: str
    events: tuple[EngineEvent, ...]
    is_duplicate: bool = False
    reject_reason: str | None = None


class DeterministicClock:
    """Clock supporting either logical deterministic ticks or live wall-clock ns."""

    def __init__(self, start_ns: int = 1_700_000_000_000_000_000, step_ns: int = 1_000) -> None:
        self._current_ns = start_ns
        self._step_ns = step_ns

    def now_ns(self) -> int:
        """Advance logical timestamp deterministically and return current nanoseconds."""
        val = self._current_ns
        self._current_ns += self._step_ns
        return val

    def peek_ns(self) -> int:
        """Return current timestamp without advancing."""
        return self._current_ns

    def set_ns(self, value_ns: int) -> None:
        """Explicitly set clock value (used during snapshot recovery)."""
        self._current_ns = value_ns


def wall_clock_ns() -> int:
    """Return real system wall-clock time in integer nanoseconds."""
    return time.time_ns()


@dataclass(slots=True)
class EventFactory:
    """Assigns monotonic sequence numbers and deterministic or UUIDv4 event IDs."""

    deterministic_ids: bool = True
    clock_fn: Callable[[], int] = field(default_factory=lambda: DeterministicClock().now_ns)
    _seq: int = 0

    @property
    def current_sequence(self) -> int:
        """Return the latest assigned sequence number."""
        return self._seq

    def set_sequence(self, seq: int) -> None:
        """Restore sequence counter during snapshot/replay recovery."""
        self._seq = seq

    def next_sequence(self) -> int:
        """Increment and return next monotonic sequence number."""
        self._seq += 1
        return self._seq

    def next_id(self, prefix: str, seq: int) -> str:
        """Generate a unique event or trade ID."""
        if self.deterministic_ids:
            return f"{prefix}-{seq:012d}"
        return f"{prefix}-{uuid.uuid4().hex}"

    def emit(
        self,
        *,
        symbol: str,
        event_type: EventType,
        related_order_ids: tuple[str, ...],
        payload: dict[str, Any],
        timestamp_ns: int | None = None,
    ) -> EngineEvent:
        """Create and return the next sequenced EngineEvent."""
        seq = self.next_sequence()
        ts = self.clock_fn() if timestamp_ns is None else timestamp_ns
        return EngineEvent(
            event_id=self.next_id("evt", seq),
            sequence_number=seq,
            timestamp_ns=ts,
            symbol=symbol,
            event_type=event_type,
            related_order_ids=related_order_ids,
            payload=payload,
        )
