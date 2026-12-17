"""Deterministic snapshotting, JSONL event serialization, and event-sourced book recovery."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.book import OrderBook
from engine.events import EngineEvent, EventType
from engine.matching import MatchingEngine
from engine.order import Order, OrderNode
from engine.types import (
    AmendPolicy,
    OrderStatus,
    OrderType,
    Side,
    STPPolicy,
    TimeInForce,
)


@dataclass(frozen=True, slots=True)
class EngineSnapshot:
    """Point-in-time deterministic snapshot of a MatchingEngine."""

    sequence_number: int
    clock_ns: int
    default_stp_policy: STPPolicy
    amend_policy: AmendPolicy
    books: tuple[dict[str, Any], ...]
    orders: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize snapshot to JSON-compatible dictionary."""
        return {
            "sequence_number": self.sequence_number,
            "clock_ns": self.clock_ns,
            "default_stp_policy": self.default_stp_policy.value,
            "amend_policy": self.amend_policy.value,
            "books": list(self.books),
            "orders": list(self.orders),
        }

    def to_json(self) -> str:
        """Serialize snapshot as canonical JSON string."""
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EngineSnapshot:
        """Deserialize snapshot from dictionary."""
        return cls(
            sequence_number=int(data["sequence_number"]),
            clock_ns=int(data["clock_ns"]),
            default_stp_policy=STPPolicy(data["default_stp_policy"]),
            amend_policy=AmendPolicy(data["amend_policy"]),
            books=tuple(dict(b) for b in data["books"]),
            orders=tuple(dict(o) for o in data["orders"]),
        )

    @classmethod
    def from_json(cls, raw: str) -> EngineSnapshot:
        """Deserialize snapshot from JSON string."""
        return cls.from_dict(json.loads(raw))


def take_snapshot(engine: MatchingEngine) -> EngineSnapshot:
    """Capture a deterministic snapshot of all books, active/known orders, and sequence state."""
    books = tuple(engine._books[sym].to_dict() for sym in sorted(engine._books.keys()))
    # Persist all non-terminal orders + terminal order IDs summary; active orders are in books,
    # while preserving full order map ensures identical get_order() queries post-recovery.
    orders = tuple(engine._all_orders[oid].to_dict() for oid in sorted(engine._all_orders.keys()))
    return EngineSnapshot(
        sequence_number=engine.event_factory.current_sequence,
        clock_ns=engine.clock.peek_ns(),
        default_stp_policy=engine.default_stp_policy,
        amend_policy=engine.amend_policy,
        books=books,
        orders=orders,
    )


def restore_from_snapshot(snapshot: EngineSnapshot) -> MatchingEngine:
    """Instantiate a MatchingEngine restored cleanly from an EngineSnapshot."""
    engine = MatchingEngine(
        default_stp_policy=snapshot.default_stp_policy,
        amend_policy=snapshot.amend_policy,
        deterministic=True,
    )
    engine.event_factory.set_sequence(snapshot.sequence_number)
    engine.clock.set_ns(snapshot.clock_ns)

    for o_data in snapshot.orders:
        order = Order.from_dict(o_data)
        engine._all_orders[order.order_id] = order

    for b_data in snapshot.books:
        book = OrderBook.from_dict(b_data)
        # Re-link book nodes to the canonical Order instances in engine._all_orders
        rebuilt_book = OrderBook(
            symbol=book.symbol,
            tick_size=book.tick_size,
            lot_size=book.lot_size,
        )
        rebuilt_book.last_trade_price = book.last_trade_price
        rebuilt_book.last_trade_qty = book.last_trade_qty
        rebuilt_book.last_sequence = book.last_sequence
        rebuilt_book.last_timestamp_ns = book.last_timestamp_ns

        for node in book.iter_resting_nodes():
            canonical_order = engine._all_orders.get(node.order.order_id, node.order)
            engine._all_orders[canonical_order.order_id] = canonical_order
            rebuilt_book.add_resting(OrderNode(order=canonical_order))

        for node in book.iter_stop_nodes():
            canonical_order = engine._all_orders.get(node.order.order_id, node.order)
            engine._all_orders[canonical_order.order_id] = canonical_order
            snode = OrderNode(order=canonical_order)
            rebuilt_book.register_node(snode)
            rebuilt_book.stop_book.add(snode)

        engine._books[rebuilt_book.symbol] = rebuilt_book

    return engine


def apply_event(engine: MatchingEngine, event: EngineEvent) -> None:
    """Deterministically apply a persisted EngineEvent to reconstruct post-snapshot state."""
    if event.sequence_number <= engine.event_factory.current_sequence:
        return

    book = engine.get_book(event.symbol)
    etype = event.event_type
    payload = event.payload

    if etype is EventType.ORDER_REJECTED:
        oid = str(payload["order_id"])
        order = engine._all_orders.get(oid)
        if order is None and "side" in payload:
            order = Order(
                order_id=oid,
                symbol=event.symbol,
                participant_id=str(payload["participant_id"]),
                side=Side(payload["side"]),
                order_type=OrderType(payload["order_type"]),
                tif=TimeInForce(payload["tif"]),
                original_qty=int(payload["qty"]),
                price=payload["price"],
                stop_price=payload["stop_price"],
                display_qty=payload["display_qty"],
                created_ns=event.timestamp_ns,
                updated_ns=event.timestamp_ns,
            )
            order.transition_to(OrderStatus.REJECTED, event.timestamp_ns)
            engine._all_orders[oid] = order
        elif order is not None and order.status is OrderStatus.CREATED:
            order.transition_to(OrderStatus.REJECTED, event.timestamp_ns)

    elif etype is EventType.ORDER_ACCEPTED:
        oid = str(payload["order_id"])
        order = Order(
            order_id=oid,
            symbol=event.symbol,
            participant_id=str(payload["participant_id"]),
            side=Side(payload["side"]),
            order_type=OrderType(payload["order_type"]),
            tif=TimeInForce(payload["tif"]),
            original_qty=int(payload["qty"]),
            price=payload["price"],
            stop_price=payload["stop_price"],
            display_qty=payload["display_qty"],
            sequence_number=event.sequence_number,
            created_ns=event.timestamp_ns,
            updated_ns=event.timestamp_ns,
        )
        order.transition_to(OrderStatus.VALIDATED, event.timestamp_ns)
        engine._all_orders[oid] = order
        if order.order_type in (OrderType.STOP, OrderType.STOP_LIMIT):
            order.transition_to(OrderStatus.OPEN, event.timestamp_ns)
            stop_node = OrderNode(order=order)
            book.register_node(stop_node)
            book.stop_book.add(stop_node)

    elif etype is EventType.STOP_TRIGGERED:
        oid = str(payload["order_id"])
        node = book.get_node(oid)
        if node is not None:
            book.stop_book.remove(node)
            book.unregister_node(oid)
            node.order.triggered = True
            node.order.effective_type = OrderType(payload["converted_type"])
            node.order.sequence_number = event.sequence_number
            node.order.updated_ns = event.timestamp_ns

    elif etype is EventType.FILL:
        oid = str(payload["order_id"])
        fill_qty = int(payload["qty"])
        fill_price = int(payload["price"])
        order = engine._all_orders[oid]
        node = book.get_node(oid)

        if payload["liquidity_role"] == "MAKER" and node is not None and node.in_book:
            levels = book._bid_levels if order.side is Side.BUY else book._ask_levels
            lvl = levels[order.price]  # type: ignore[index]
            lvl.total_visible_qty -= fill_qty
            order.apply_fill(fill_qty, timestamp_ns=event.timestamp_ns)
            if order.remaining_qty == 0:
                book.remove_resting(node)
                book.unregister_node(oid)
            elif order.order_type is OrderType.ICEBERG and order.visible_qty == 0:
                lvl.remove(node)
                order.replenish_iceberg()
                lvl.append(node)
        else:
            order.apply_fill(fill_qty, timestamp_ns=event.timestamp_ns)

        book.last_trade_price = fill_price
        book.last_trade_qty = fill_qty

    elif etype is EventType.ORDER_CANCELLED:
        oid = str(payload["order_id"])
        c_qty = int(payload["cancelled_qty"])
        order = engine._all_orders[oid]
        node = book.get_node(oid)
        if node is not None:
            if node.in_book:
                book.remove_resting(node)
            if node.in_stop_book:
                book.stop_book.remove(node)
            book.unregister_node(oid)
        order.apply_cancel(qty=c_qty, timestamp_ns=event.timestamp_ns)

    elif etype is EventType.ORDER_EXPIRED:
        oid = str(payload["order_id"])
        order = engine._all_orders[oid]
        node = book.get_node(oid)
        if node is not None:
            if node.in_book:
                book.remove_resting(node)
            if node.in_stop_book:
                book.stop_book.remove(node)
            book.unregister_node(oid)
        order.apply_expire(timestamp_ns=event.timestamp_ns)

    elif etype is EventType.ORDER_AMENDED:
        oid = str(payload["order_id"])
        order = engine._all_orders[oid]
        node = book.get_node(oid)
        if payload.get("reason") == "STP_DECREMENT_AND_CANCEL":
            dec = int(payload["decremented_qty"])
            old_vis = order.visible_qty
            order.apply_cancel(qty=dec, timestamp_ns=event.timestamp_ns)
            if node is not None and node.in_book:
                book.adjust_level_visible_qty(order, order.visible_qty - old_vis)
        else:
            lost = bool(payload["lost_priority"])
            new_price = payload["new_price"]
            new_qty = payload["new_qty"]
            if not lost and node is not None and node.in_book:
                old_vis = order.visible_qty
                order.apply_amend(
                    new_price=new_price,
                    new_qty=new_qty,
                    timestamp_ns=event.timestamp_ns,
                )
                book.adjust_level_visible_qty(order, order.visible_qty - old_vis)
            else:
                if node is not None and node.in_book:
                    book.remove_resting(node)
                    book.unregister_node(oid)
                order.apply_amend(
                    new_price=new_price,
                    new_qty=new_qty,
                    timestamp_ns=event.timestamp_ns,
                )
                order.sequence_number = event.sequence_number

    elif etype is EventType.BOOK_UPDATE and payload.get("reason") == "MATCH_OR_REST":
        for oid in event.related_order_ids:
            order = engine._all_orders.get(oid)
            if (
                order is not None
                and order.remaining_qty > 0
                and order.status
                not in (
                    OrderStatus.CANCELLED,
                    OrderStatus.REJECTED,
                    OrderStatus.EXPIRED,
                    OrderStatus.FILLED,
                )
                and book.get_node(oid) is None
                and (order.effective_type or order.order_type) is not OrderType.MARKET
                and order.tif not in (TimeInForce.IOC, TimeInForce.FOK)
            ):
                if (
                    order.order_type is OrderType.ICEBERG
                    and order.visible_qty == 0
                    and order.hidden_qty > 0
                ):
                    order.replenish_iceberg()
                if order.status is OrderStatus.VALIDATED:
                    order.transition_to(OrderStatus.OPEN, event.timestamp_ns)
                book.add_resting(OrderNode(order=order))

    engine.event_factory.set_sequence(event.sequence_number)
    engine.clock.set_ns(event.timestamp_ns)
    book.last_sequence = event.sequence_number
    book.last_timestamp_ns = event.timestamp_ns
    engine._event_log.append(event)


def recover_from_snapshot_and_events(
    snapshot: EngineSnapshot,
    events: list[EngineEvent] | tuple[EngineEvent, ...],
) -> MatchingEngine:
    """Recover full deterministic engine state from a snapshot plus subsequent events."""
    engine = restore_from_snapshot(snapshot)
    for ev in sorted(events, key=lambda e: e.sequence_number):
        if ev.sequence_number > snapshot.sequence_number:
            apply_event(engine, ev)
    return engine


def replay_events(
    symbols: list[tuple[str, int, int]],
    events: list[EngineEvent] | tuple[EngineEvent, ...],
    *,
    default_stp_policy: STPPolicy = STPPolicy.CANCEL_NEWEST,
    amend_policy: AmendPolicy = AmendPolicy.STANDARD_FIFO,
) -> MatchingEngine:
    """Reconstruct engine state from scratch using only initial symbols and event log."""
    engine = MatchingEngine(
        default_stp_policy=default_stp_policy,
        amend_policy=amend_policy,
        deterministic=True,
    )
    for sym, tick, lot in symbols:
        engine.register_symbol(sym, tick_size=tick, lot_size=lot)
    for ev in sorted(events, key=lambda e: e.sequence_number):
        apply_event(engine, ev)
    return engine


def write_events_jsonl(events: list[EngineEvent] | tuple[EngineEvent, ...], path: Path) -> None:
    """Persist events in JSONL format using stdlib only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for ev in events:
            fh.write(ev.to_json())
            fh.write("\n")


def read_events_jsonl(path: Path) -> list[EngineEvent]:
    """Load EngineEvents from a JSONL file."""
    events: list[EngineEvent] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                events.append(EngineEvent.from_dict(json.loads(stripped)))
    return events
