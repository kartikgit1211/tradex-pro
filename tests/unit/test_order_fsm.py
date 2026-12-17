"""Unit tests for the Order entity and strict finite state machine."""

import pytest

from engine.order import Order
from engine.types import (
    InvalidOrderTransitionError,
    OrderStatus,
    OrderType,
    Side,
    TimeInForce,
)


def _make_limit_order(qty: int = 100) -> Order:
    return Order(
        order_id="ord-1",
        symbol="AAPL",
        participant_id="p-1",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        tif=TimeInForce.GTC,
        original_qty=qty,
        price=1000,
    )


def test_valid_transitions_to_filled() -> None:
    o = _make_limit_order(100)
    assert o.status is OrderStatus.CREATED
    o.transition_to(OrderStatus.VALIDATED, 1)
    o.transition_to(OrderStatus.OPEN, 2)
    o.apply_fill(40, 3)
    assert o.status.value == OrderStatus.PARTIALLY_FILLED.value
    assert o.remaining_qty == 60
    o.apply_fill(60, 4)
    assert o.status.value == OrderStatus.FILLED.value
    assert o.remaining_qty == 0
    assert o.filled_qty + o.cancelled_qty + o.remaining_qty == o.original_qty


@pytest.mark.parametrize(
    ("start", "target"),
    [
        (OrderStatus.CREATED, OrderStatus.OPEN),
        (OrderStatus.CREATED, OrderStatus.FILLED),
        (OrderStatus.CREATED, OrderStatus.CANCELLED),
        (OrderStatus.FILLED, OrderStatus.OPEN),
        (OrderStatus.FILLED, OrderStatus.CANCELLED),
        (OrderStatus.CANCELLED, OrderStatus.OPEN),
        (OrderStatus.REJECTED, OrderStatus.VALIDATED),
        (OrderStatus.EXPIRED, OrderStatus.OPEN),
    ],
)
def test_illegal_transitions_raise(start: OrderStatus, target: OrderStatus) -> None:
    o = _make_limit_order(10)
    o.status = start
    with pytest.raises(InvalidOrderTransitionError):
        o.transition_to(target)


def test_invalid_fill_and_cancel_quantities_raise() -> None:
    o = _make_limit_order(50)
    o.transition_to(OrderStatus.VALIDATED)
    o.transition_to(OrderStatus.OPEN)

    with pytest.raises(InvalidOrderTransitionError):
        o.apply_fill(0)
    with pytest.raises(InvalidOrderTransitionError):
        o.apply_fill(51)
    with pytest.raises(InvalidOrderTransitionError):
        o.apply_cancel(51)


def test_iceberg_slice_and_replenish() -> None:
    o = Order(
        order_id="ice-1",
        symbol="AAPL",
        participant_id="p-1",
        side=Side.SELL,
        order_type=OrderType.ICEBERG,
        tif=TimeInForce.GTC,
        original_qty=100,
        price=1000,
        display_qty=30,
    )
    o.transition_to(OrderStatus.VALIDATED)
    o.transition_to(OrderStatus.OPEN)
    assert o.visible_qty == 30
    assert o.hidden_qty == 70

    o.apply_fill(30)
    assert o.visible_qty == 0
    assert o.hidden_qty == 70
    replenished = o.replenish_iceberg()
    assert replenished == 30
    assert o.visible_qty == 30
    assert o.hidden_qty == 40
