"""Order domain model, strict finite state machine, and O(1) FIFO queue node."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.types import (
    ACTIVE_STATUSES,
    VALID_TRANSITIONS,
    InvalidOrderTransitionError,
    OrderStatus,
    OrderType,
    Side,
    STPPolicy,
    TimeInForce,
)


@dataclass(slots=True)
class Order:
    """Represents a single trading order with strict state transitions and integer quantities."""

    order_id: str
    symbol: str
    participant_id: str
    side: Side
    order_type: OrderType
    tif: TimeInForce
    original_qty: int
    price: int | None = None
    stop_price: int | None = None
    display_qty: int | None = None
    stp_policy: STPPolicy = STPPolicy.CANCEL_NEWEST
    idempotency_key: str | None = None
    sequence_number: int = 0
    created_ns: int = 0
    updated_ns: int = 0

    status: OrderStatus = OrderStatus.CREATED
    filled_qty: int = 0
    cancelled_qty: int = 0
    visible_qty: int = 0
    hidden_qty: int = 0
    triggered: bool = False
    effective_type: OrderType | None = None

    def __post_init__(self) -> None:
        if self.effective_type is None:
            self.effective_type = self.order_type
        if self.status is OrderStatus.CREATED:
            if self.order_type is OrderType.ICEBERG:
                disp = self.display_qty if self.display_qty is not None else self.original_qty
                self.visible_qty = min(disp, self.original_qty)
                self.hidden_qty = self.original_qty - self.visible_qty
            else:
                self.visible_qty = self.original_qty
                self.hidden_qty = 0

    @property
    def remaining_qty(self) -> int:
        """Total unfilled and uncancelled quantity."""
        return self.original_qty - self.filled_qty - self.cancelled_qty

    @property
    def is_active(self) -> bool:
        """Whether the order can still match or rest in the book."""
        return self.status in ACTIVE_STATUSES

    def transition_to(self, new_status: OrderStatus, timestamp_ns: int = 0) -> None:
        """Transition to a valid target status or raise InvalidOrderTransitionError."""
        allowed = VALID_TRANSITIONS[self.status]
        if new_status not in allowed:
            raise InvalidOrderTransitionError(
                f"Illegal transition for order {self.order_id}: "
                f"{self.status.value} -> {new_status.value}"
            )
        self.status = new_status
        if timestamp_ns:
            self.updated_ns = timestamp_ns

    def apply_fill(self, qty: int, timestamp_ns: int = 0) -> None:
        """Record an execution fill against this order and advance its FSM status."""
        if qty <= 0 or qty > self.remaining_qty:
            raise InvalidOrderTransitionError(
                f"Invalid fill qty {qty} for order {self.order_id} "
                f"(remaining={self.remaining_qty})"
            )
        self.filled_qty += qty
        if self.order_type is OrderType.ICEBERG:
            vis_take = min(self.visible_qty, qty)
            self.visible_qty -= vis_take
            rem_take = qty - vis_take
            if rem_take > 0:
                self.hidden_qty = max(0, self.hidden_qty - rem_take)
        else:
            self.visible_qty = self.remaining_qty
        target = OrderStatus.FILLED if self.remaining_qty == 0 else OrderStatus.PARTIALLY_FILLED
        self.transition_to(target, timestamp_ns)

    def replenish_iceberg(self) -> int:
        """Replenish visible slice from hidden reserve; return new visible qty."""
        if self.order_type is not OrderType.ICEBERG or self.hidden_qty <= 0:
            return 0
        disp = self.display_qty if self.display_qty is not None else self.original_qty
        replenish = min(disp, self.hidden_qty)
        self.visible_qty = replenish
        self.hidden_qty -= replenish
        return replenish

    def apply_cancel(self, qty: int | None = None, timestamp_ns: int = 0) -> int:
        """Cancel either a partial STP decrement or the entire remaining quantity."""
        cancel_amt = self.remaining_qty if qty is None else qty
        if cancel_amt < 0 or cancel_amt > self.remaining_qty:
            raise InvalidOrderTransitionError(
                f"Invalid cancel qty {cancel_amt} for order {self.order_id}"
            )
        self.cancelled_qty += cancel_amt
        if self.order_type is OrderType.ICEBERG:
            # Reduce visible first, then hidden if partial decrement exceeds visible slice.
            vis_take = min(self.visible_qty, cancel_amt)
            self.visible_qty -= vis_take
            rem_take = cancel_amt - vis_take
            if rem_take > 0:
                self.hidden_qty = max(0, self.hidden_qty - rem_take)
            if self.visible_qty == 0 and self.hidden_qty > 0 and self.remaining_qty > 0:
                self.replenish_iceberg()
        else:
            self.visible_qty = self.remaining_qty

        if self.remaining_qty == 0:
            self.transition_to(OrderStatus.CANCELLED, timestamp_ns)
        elif timestamp_ns:
            self.updated_ns = timestamp_ns
        return cancel_amt

    def apply_expire(self, timestamp_ns: int = 0) -> int:
        """Expire remaining quantity (e.g. DAY order at session close)."""
        expired_amt = self.remaining_qty
        self.cancelled_qty += expired_amt
        self.visible_qty = 0
        self.hidden_qty = 0
        self.transition_to(OrderStatus.EXPIRED, timestamp_ns)
        return expired_amt

    def apply_amend(
        self,
        *,
        new_price: int | None = None,
        new_qty: int | None = None,
        timestamp_ns: int = 0,
    ) -> None:
        """Update order price and/or total quantity in-place after validation."""
        if new_price is not None:
            self.price = new_price
        if new_qty is not None:
            self.original_qty = new_qty
            if self.order_type is OrderType.ICEBERG:
                disp = self.display_qty if self.display_qty is not None else new_qty
                rem = self.remaining_qty
                self.visible_qty = min(disp, rem)
                self.hidden_qty = rem - self.visible_qty
            else:
                self.visible_qty = self.remaining_qty
                self.hidden_qty = 0
        if timestamp_ns:
            self.updated_ns = timestamp_ns

    def to_dict(self) -> dict[str, Any]:
        """Serialize order state for deterministic snapshotting."""
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "participant_id": self.participant_id,
            "side": self.side.value,
            "order_type": self.order_type.value,
            "tif": self.tif.value,
            "original_qty": self.original_qty,
            "price": self.price,
            "stop_price": self.stop_price,
            "display_qty": self.display_qty,
            "stp_policy": self.stp_policy.value,
            "idempotency_key": self.idempotency_key,
            "sequence_number": self.sequence_number,
            "created_ns": self.created_ns,
            "updated_ns": self.updated_ns,
            "status": self.status.value,
            "filled_qty": self.filled_qty,
            "cancelled_qty": self.cancelled_qty,
            "visible_qty": self.visible_qty,
            "hidden_qty": self.hidden_qty,
            "triggered": self.triggered,
            "effective_type": self.effective_type.value if self.effective_type else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Order:
        """Reconstruct an Order from snapshot dictionary."""
        return cls(
            order_id=str(data["order_id"]),
            symbol=str(data["symbol"]),
            participant_id=str(data["participant_id"]),
            side=Side(data["side"]),
            order_type=OrderType(data["order_type"]),
            tif=TimeInForce(data["tif"]),
            original_qty=int(data["original_qty"]),
            price=data["price"],
            stop_price=data["stop_price"],
            display_qty=data["display_qty"],
            stp_policy=STPPolicy(data["stp_policy"]),
            idempotency_key=data["idempotency_key"],
            sequence_number=int(data["sequence_number"]),
            created_ns=int(data["created_ns"]),
            updated_ns=int(data["updated_ns"]),
            status=OrderStatus(data["status"]),
            filled_qty=int(data["filled_qty"]),
            cancelled_qty=int(data["cancelled_qty"]),
            visible_qty=int(data["visible_qty"]),
            hidden_qty=int(data["hidden_qty"]),
            triggered=bool(data["triggered"]),
            effective_type=(
                OrderType(data["effective_type"]) if data["effective_type"] is not None else None
            ),
        )


@dataclass(slots=True)
class OrderNode:
    """Intrusive doubly linked list node for O(1) FIFO queue removal."""

    order: Order
    prev: OrderNode | None = field(default=None, repr=False)
    next: OrderNode | None = field(default=None, repr=False)
    in_book: bool = False
    in_stop_book: bool = False
