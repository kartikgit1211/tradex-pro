"""Core domain enumerations, constants, state machine transitions, and exceptions."""

from __future__ import annotations

from enum import StrEnum


class Side(StrEnum):
    """Order side in the order book."""

    BUY = "BUY"
    SELL = "SELL"

    @property
    def opposite(self) -> Side:
        """Return the opposing book side."""
        return Side.SELL if self is Side.BUY else Side.BUY


class OrderType(StrEnum):
    """Supported order types."""

    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"
    STOP_LIMIT = "STOP_LIMIT"
    ICEBERG = "ICEBERG"
    POST_ONLY = "POST_ONLY"


class TimeInForce(StrEnum):
    """Supported time-in-force policies."""

    GTC = "GTC"
    IOC = "IOC"
    FOK = "FOK"
    DAY = "DAY"


class OrderStatus(StrEnum):
    """Strict finite-state-machine statuses for an order."""

    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


TERMINAL_STATUSES: frozenset[OrderStatus] = frozenset(
    {
        OrderStatus.FILLED,
        OrderStatus.CANCELLED,
        OrderStatus.REJECTED,
        OrderStatus.EXPIRED,
    }
)

ACTIVE_STATUSES: frozenset[OrderStatus] = frozenset(
    {
        OrderStatus.OPEN,
        OrderStatus.PARTIALLY_FILLED,
    }
)

VALID_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.CREATED: frozenset({OrderStatus.VALIDATED, OrderStatus.REJECTED}),
    OrderStatus.VALIDATED: frozenset(
        {
            OrderStatus.OPEN,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
            OrderStatus.REJECTED,
        }
    ),
    OrderStatus.OPEN: frozenset(
        {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
            OrderStatus.EXPIRED,
        }
    ),
    OrderStatus.PARTIALLY_FILLED: frozenset(
        {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
            OrderStatus.EXPIRED,
        }
    ),
    OrderStatus.FILLED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
    OrderStatus.REJECTED: frozenset(),
    OrderStatus.EXPIRED: frozenset(),
}


class STPPolicy(StrEnum):
    """Self-trade prevention policy when incoming and resting share participant_id."""

    NONE = "NONE"
    CANCEL_NEWEST = "CANCEL_NEWEST"
    CANCEL_OLDEST = "CANCEL_OLDEST"
    CANCEL_BOTH = "CANCEL_BOTH"
    DECREMENT_AND_CANCEL = "DECREMENT_AND_CANCEL"


class AmendPolicy(StrEnum):
    """Queue-priority policy for order amendments."""

    STANDARD_FIFO = "STANDARD_FIFO"
    ALWAYS_LOSE_PRIORITY = "ALWAYS_LOSE_PRIORITY"


class LiquidityRole(StrEnum):
    """Whether an execution added or removed liquidity."""

    MAKER = "MAKER"
    TAKER = "TAKER"


class MatchingEngineError(Exception):
    """Base error for all matching-engine domain failures."""


class InvalidOrderTransitionError(MatchingEngineError):
    """Raised when an order attempts an illegal state transition."""


class EngineValidationError(MatchingEngineError):
    """Raised on structurally invalid engine configuration or command arguments."""


class SymbolNotRegisteredError(MatchingEngineError):
    """Raised when operating on an unregistered symbol."""
