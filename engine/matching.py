"""Core price-time priority matching engine with event emission and idempotency."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from engine.book import OrderBook
from engine.events import (
    CommandResult,
    DeterministicClock,
    EngineEvent,
    EventFactory,
    EventType,
    L1Quote,
    L2BookView,
    L3BookView,
)
from engine.order import Order, OrderNode
from engine.types import (
    AmendPolicy,
    EngineValidationError,
    LiquidityRole,
    OrderStatus,
    OrderType,
    Side,
    STPPolicy,
    SymbolNotRegisteredError,
    TimeInForce,
)


@dataclass(frozen=True, slots=True)
class OrderRequest:
    """Validated command payload for submitting a new order."""

    order_id: str
    symbol: str
    participant_id: str
    side: Side
    order_type: OrderType
    qty: int
    price: int | None = None
    stop_price: int | None = None
    display_qty: int | None = None
    tif: TimeInForce = TimeInForce.GTC
    stp_policy: STPPolicy | None = None
    idempotency_key: str | None = None


class MatchingEngine:
    """Pure standalone matching engine managing one or more symbol order books."""

    def __init__(
        self,
        *,
        default_stp_policy: STPPolicy = STPPolicy.CANCEL_NEWEST,
        amend_policy: AmendPolicy = AmendPolicy.STANDARD_FIFO,
        deterministic: bool = True,
        clock_fn: Callable[[], int] | None = None,
    ) -> None:
        self.default_stp_policy = default_stp_policy
        self.amend_policy = amend_policy
        self.deterministic = deterministic
        self.clock = DeterministicClock()
        self.event_factory = EventFactory(
            deterministic_ids=deterministic,
            clock_fn=clock_fn if clock_fn is not None else self.clock.now_ns,
        )
        self._books: dict[str, OrderBook] = {}
        self._all_orders: dict[str, Order] = {}
        # Maps (participant_id, idempotency_key) -> cached CommandResult
        self._idempotency_cache: dict[tuple[str, str], CommandResult] = {}
        self._event_log: list[EngineEvent] = []
        self._record_events = True

    @property
    def event_log(self) -> tuple[EngineEvent, ...]:
        """Return immutable tuple of all emitted events when recording is enabled."""
        return tuple(self._event_log)

    def register_symbol(self, symbol: str, tick_size: int = 1, lot_size: int = 1) -> OrderBook:
        """Register a tradeable symbol book."""
        if not symbol or not symbol.strip():
            raise EngineValidationError("Symbol must be a non-empty string")
        if symbol in self._books:
            return self._books[symbol]
        book = OrderBook(symbol=symbol, tick_size=tick_size, lot_size=lot_size)
        self._books[symbol] = book
        return book

    def get_book(self, symbol: str) -> OrderBook:
        """Return OrderBook for symbol or raise SymbolNotRegisteredError."""
        book = self._books.get(symbol)
        if book is None:
            raise SymbolNotRegisteredError(f"Unknown symbol: {symbol}")
        return book

    def get_order(self, order_id: str) -> Order | None:
        """Retrieve any known order (active or terminal) by order_id."""
        return self._all_orders.get(order_id)

    def get_l1(self, symbol: str) -> L1Quote:
        """Return L1 top-of-book quote for symbol."""
        return self.get_book(symbol).get_l1()

    def get_l2(self, symbol: str, depth: int = 20) -> L2BookView:
        """Return L2 aggregated depth for symbol."""
        return self.get_book(symbol).get_l2(depth=depth)

    def get_l3(self, symbol: str, depth: int = 20) -> L3BookView:
        """Return L3 order-by-order depth for symbol."""
        return self.get_book(symbol).get_l3(depth=depth)

    def submit_order(self, req: OrderRequest) -> CommandResult:
        """Validate, match, rest/trigger stops, and emit events for a new order."""
        if req.idempotency_key is not None:
            cache_key = (req.participant_id, req.idempotency_key)
            cached = self._idempotency_cache.get(cache_key)
            if cached is not None:
                return CommandResult(
                    order_id=cached.order_id,
                    status=cached.status,
                    events=(),
                    is_duplicate=True,
                    reject_reason=cached.reject_reason,
                )

        book = self.get_book(req.symbol)
        events: list[EngineEvent] = []
        stp_policy = req.stp_policy if req.stp_policy is not None else self.default_stp_policy

        order = Order(
            order_id=req.order_id,
            symbol=req.symbol,
            participant_id=req.participant_id,
            side=req.side,
            order_type=req.order_type,
            tif=req.tif,
            original_qty=req.qty,
            price=req.price,
            stop_price=req.stop_price,
            display_qty=req.display_qty,
            stp_policy=stp_policy,
            idempotency_key=req.idempotency_key,
        )

        # Reject duplicate order IDs explicitly
        if req.order_id in self._all_orders:
            reason = f"Duplicate order_id: {req.order_id}"
            ev = self._emit(
                book=book,
                event_type=EventType.ORDER_REJECTED,
                related_order_ids=(req.order_id,),
                payload={"order_id": req.order_id, "reason": reason},
            )
            events.append(ev)
            res = CommandResult(
                order_id=req.order_id,
                status=OrderStatus.REJECTED.value,
                events=tuple(events),
                reject_reason=reason,
            )
            self._store_idempotency(req, res)
            return res

        self._all_orders[order.order_id] = order

        reject_reason = self._validate_request(book, req)
        if reject_reason is not None:
            order.transition_to(OrderStatus.REJECTED, self.clock.peek_ns())
            ev = self._emit(
                book=book,
                event_type=EventType.ORDER_REJECTED,
                related_order_ids=(order.order_id,),
                payload={
                    "order_id": order.order_id,
                    "participant_id": order.participant_id,
                    "side": order.side.value,
                    "order_type": order.order_type.value,
                    "tif": order.tif.value,
                    "qty": order.original_qty,
                    "price": order.price,
                    "stop_price": order.stop_price,
                    "display_qty": order.display_qty,
                    "reason": reject_reason,
                },
            )
            events.append(ev)
            res = CommandResult(
                order_id=order.order_id,
                status=order.status.value,
                events=tuple(events),
                reject_reason=reject_reason,
            )
            self._store_idempotency(req, res)
            return res

        # Passed structural validation
        order.transition_to(OrderStatus.VALIDATED, self.clock.peek_ns())

        # Pre-trade book rules: POST_ONLY must not cross; FOK must have enough liquidity
        if order.order_type is OrderType.POST_ONLY and self._would_cross(book, order):
            reason = "POST_ONLY order would immediately match opposite liquidity"
            order.transition_to(OrderStatus.REJECTED, self.clock.peek_ns())
            ev = self._emit(
                book=book,
                event_type=EventType.ORDER_REJECTED,
                related_order_ids=(order.order_id,),
                payload={
                    "order_id": order.order_id,
                    "participant_id": order.participant_id,
                    "side": order.side.value,
                    "order_type": order.order_type.value,
                    "tif": order.tif.value,
                    "qty": order.original_qty,
                    "price": order.price,
                    "stop_price": order.stop_price,
                    "display_qty": order.display_qty,
                    "reason": reason,
                },
            )
            events.append(ev)
            res = CommandResult(
                order_id=order.order_id,
                status=order.status.value,
                events=tuple(events),
                reject_reason=reason,
            )
            self._store_idempotency(req, res)
            return res

        if order.tif is TimeInForce.FOK and order.order_type not in (
            OrderType.STOP,
            OrderType.STOP_LIMIT,
        ):
            avail = book.available_match_qty(
                side=order.side,
                limit_price=order.price if order.order_type is not OrderType.MARKET else None,
                participant_id=order.participant_id,
                stp_policy_name=order.stp_policy.value,
            )
            if avail < order.original_qty:
                reason = (
                    f"FOK insufficient liquidity: available={avail}, required={order.original_qty}"
                )
                order.transition_to(OrderStatus.REJECTED, self.clock.peek_ns())
                ev = self._emit(
                    book=book,
                    event_type=EventType.ORDER_REJECTED,
                    related_order_ids=(order.order_id,),
                    payload={
                        "order_id": order.order_id,
                        "participant_id": order.participant_id,
                        "side": order.side.value,
                        "order_type": order.order_type.value,
                        "tif": order.tif.value,
                        "qty": order.original_qty,
                        "price": order.price,
                        "stop_price": order.stop_price,
                        "display_qty": order.display_qty,
                        "reason": reason,
                    },
                )
                events.append(ev)
                res = CommandResult(
                    order_id=order.order_id,
                    status=order.status.value,
                    events=tuple(events),
                    reject_reason=reason,
                )
                self._store_idempotency(req, res)
                return res

        # Accept order
        accept_ev = self._emit(
            book=book,
            event_type=EventType.ORDER_ACCEPTED,
            related_order_ids=(order.order_id,),
            payload={
                "order_id": order.order_id,
                "participant_id": order.participant_id,
                "side": order.side.value,
                "order_type": order.order_type.value,
                "tif": order.tif.value,
                "qty": order.original_qty,
                "price": order.price,
                "stop_price": order.stop_price,
                "display_qty": order.display_qty,
            },
        )
        order.sequence_number = accept_ev.sequence_number
        order.created_ns = accept_ev.timestamp_ns
        order.updated_ns = accept_ev.timestamp_ns
        events.append(accept_ev)

        node = OrderNode(order=order)

        # Untriggered STOP / STOP_LIMIT orders wait in stop book
        if order.order_type in (OrderType.STOP, OrderType.STOP_LIMIT):
            order.transition_to(OrderStatus.OPEN, accept_ev.timestamp_ns)
            book.register_node(node)
            book.stop_book.add(node)
            # Standard exchange semantics trigger stops on subsequent trades.
            res = CommandResult(
                order_id=order.order_id,
                status=order.status.value,
                events=tuple(events),
            )
            self._store_idempotency(req, res)
            return res

        # Execute matching for active order + any cascading triggered stops
        stop_queue: deque[OrderNode] = deque()
        self._process_active_node(book, node, events, stop_queue)
        while stop_queue:
            triggered_node = stop_queue.popleft()
            self._activate_and_match_stop(book, triggered_node, events, stop_queue)

        res = CommandResult(
            order_id=order.order_id,
            status=order.status.value,
            events=tuple(events),
        )
        self._store_idempotency(req, res)
        return res

    def cancel_order(
        self, symbol: str, order_id: str, participant_id: str | None = None
    ) -> CommandResult:
        """Cancel an open, partially filled, or untriggered stop order."""
        book = self.get_book(symbol)
        node = book.get_node(order_id)
        if node is None:
            existing = self._all_orders.get(order_id)
            if existing is not None and existing.symbol == symbol:
                return CommandResult(
                    order_id=order_id,
                    status=existing.status.value,
                    events=(),
                    reject_reason=f"Order {order_id} is already terminal ({existing.status.value})",
                )
            return CommandResult(
                order_id=order_id,
                status=OrderStatus.REJECTED.value,
                events=(),
                reject_reason=f"Order {order_id} not found on {symbol}",
            )

        order = node.order
        if participant_id is not None and order.participant_id != participant_id:
            return CommandResult(
                order_id=order_id,
                status=order.status.value,
                events=(),
                reject_reason="Participant mismatch for cancel",
            )

        book_mutated = False
        if node.in_book:
            book.remove_resting(node)
            book_mutated = True
        if node.in_stop_book:
            book.stop_book.remove(node)
        book.unregister_node(order.order_id)

        ts = self.clock.peek_ns()
        cancelled_qty = order.apply_cancel(timestamp_ns=ts)
        events: list[EngineEvent] = [
            self._emit(
                book=book,
                event_type=EventType.ORDER_CANCELLED,
                related_order_ids=(order.order_id,),
                payload={
                    "order_id": order.order_id,
                    "cancelled_qty": cancelled_qty,
                    "reason": "USER_CANCEL",
                },
            )
        ]
        if book_mutated:
            events.append(self._emit_book_update(book, reason="CANCEL", related=(order.order_id,)))
        return CommandResult(
            order_id=order.order_id, status=order.status.value, events=tuple(events)
        )

    def amend_order(
        self,
        *,
        symbol: str,
        order_id: str,
        new_price: int | None = None,
        new_qty: int | None = None,
        participant_id: str | None = None,
    ) -> CommandResult:
        """Amend an active order's price and/or quantity with configurable priority rules."""
        book = self.get_book(symbol)
        node = book.get_node(order_id)
        if node is None:
            return CommandResult(
                order_id=order_id,
                status=OrderStatus.REJECTED.value,
                events=(),
                reject_reason=f"Active order {order_id} not found on {symbol}",
            )

        order = node.order
        if participant_id is not None and order.participant_id != participant_id:
            return CommandResult(
                order_id=order_id,
                status=order.status.value,
                events=(),
                reject_reason="Participant mismatch for amend",
            )
        if new_price is None and new_qty is None:
            return CommandResult(
                order_id=order_id,
                status=order.status.value,
                events=(),
                reject_reason="Amend requires new_price and/or new_qty",
            )
        if new_price is not None:
            if order.order_type is OrderType.MARKET:
                return CommandResult(
                    order_id=order_id,
                    status=order.status.value,
                    events=(),
                    reject_reason="Cannot amend price on MARKET order",
                )
            if new_price <= 0 or new_price % book.tick_size != 0:
                return CommandResult(
                    order_id=order_id,
                    status=order.status.value,
                    events=(),
                    reject_reason="Invalid new_price for instrument tick_size",
                )
        if new_qty is not None:
            if new_qty <= order.filled_qty + order.cancelled_qty:
                return CommandResult(
                    order_id=order_id,
                    status=order.status.value,
                    events=(),
                    reject_reason="new_qty must exceed already filled + cancelled qty",
                )
            if new_qty % book.lot_size != 0:
                return CommandResult(
                    order_id=order_id,
                    status=order.status.value,
                    events=(),
                    reject_reason="Invalid new_qty for instrument lot_size",
                )

        if node.in_stop_book:
            return CommandResult(
                order_id=order_id,
                status=order.status.value,
                events=(),
                reject_reason=(
                    "Amending untriggered stop orders is not supported; cancel and resubmit"
                ),
            )

        price_changed = new_price is not None and new_price != order.price
        size_increased = new_qty is not None and new_qty > order.original_qty
        lose_priority = (
            self.amend_policy is AmendPolicy.ALWAYS_LOSE_PRIORITY or price_changed or size_increased
        )

        old_price = order.price
        old_qty = order.original_qty
        events: list[EngineEvent] = []

        if not lose_priority:
            # Size decrease at same price: keep FIFO priority in place!
            old_vis = order.visible_qty
            order.apply_amend(
                new_price=new_price, new_qty=new_qty, timestamp_ns=self.clock.peek_ns()
            )
            book.adjust_level_visible_qty(order, order.visible_qty - old_vis)
            ev = self._emit(
                book=book,
                event_type=EventType.ORDER_AMENDED,
                related_order_ids=(order.order_id,),
                payload={
                    "order_id": order.order_id,
                    "old_price": old_price,
                    "new_price": order.price,
                    "old_qty": old_qty,
                    "new_qty": order.original_qty,
                    "lost_priority": False,
                },
            )
            events.append(ev)
            events.append(self._emit_book_update(book, reason="AMEND", related=(order.order_id,)))
            return CommandResult(
                order_id=order.order_id, status=order.status.value, events=tuple(events)
            )

        # Losing priority: remove from book, apply amend, check POST_ONLY / match if crosses
        book.remove_resting(node)
        if order.order_type is OrderType.POST_ONLY:
            # Temporarily test crossing with updated price
            temp_price = new_price if new_price is not None else order.price
            if self._price_would_cross(book, order.side, temp_price):
                # Restore original resting state and reject amend
                book.add_resting(node)
                return CommandResult(
                    order_id=order.order_id,
                    status=order.status.value,
                    events=(),
                    reject_reason="Amended POST_ONLY price would immediately cross book",
                )

        order.apply_amend(new_price=new_price, new_qty=new_qty, timestamp_ns=self.clock.peek_ns())
        ev = self._emit(
            book=book,
            event_type=EventType.ORDER_AMENDED,
            related_order_ids=(order.order_id,),
            payload={
                "order_id": order.order_id,
                "old_price": old_price,
                "new_price": order.price,
                "old_qty": old_qty,
                "new_qty": order.original_qty,
                "lost_priority": True,
            },
        )
        order.sequence_number = ev.sequence_number
        events.append(ev)

        stop_queue: deque[OrderNode] = deque()
        self._match_and_rest(book, node, events, stop_queue, already_open=True)
        while stop_queue:
            triggered_node = stop_queue.popleft()
            self._activate_and_match_stop(book, triggered_node, events, stop_queue)

        return CommandResult(
            order_id=order.order_id, status=order.status.value, events=tuple(events)
        )

    def expire_day_orders(self, symbol: str) -> list[EngineEvent]:
        """Expire all active DAY orders on a symbol (e.g., at session close)."""
        book = self.get_book(symbol)
        events: list[EngineEvent] = []
        to_expire = [
            node
            for node in list(book._orders.values())
            if node.order.tif is TimeInForce.DAY and node.order.is_active
        ]
        to_expire.sort(key=lambda n: n.order.sequence_number)
        book_mutated = False
        for node in to_expire:
            if node.in_book:
                book.remove_resting(node)
                book_mutated = True
            if node.in_stop_book:
                book.stop_book.remove(node)
            book.unregister_node(node.order.order_id)
            expired_qty = node.order.apply_expire(timestamp_ns=self.clock.peek_ns())
            events.append(
                self._emit(
                    book=book,
                    event_type=EventType.ORDER_EXPIRED,
                    related_order_ids=(node.order.order_id,),
                    payload={"order_id": node.order.order_id, "expired_qty": expired_qty},
                )
            )
        if book_mutated:
            events.append(self._emit_book_update(book, reason="DAY_EXPIRY", related=()))
        return events

    def _process_active_node(
        self,
        book: OrderBook,
        node: OrderNode,
        events: list[EngineEvent],
        stop_queue: deque[OrderNode],
    ) -> None:
        self._match_and_rest(book, node, events, stop_queue, already_open=False)

    def _activate_and_match_stop(
        self,
        book: OrderBook,
        node: OrderNode,
        events: list[EngineEvent],
        stop_queue: deque[OrderNode],
    ) -> None:
        order = node.order
        book.unregister_node(order.order_id)
        order.triggered = True
        order.effective_type = (
            OrderType.MARKET if order.order_type is OrderType.STOP else OrderType.LIMIT
        )
        trig_ev = self._emit(
            book=book,
            event_type=EventType.STOP_TRIGGERED,
            related_order_ids=(order.order_id,),
            payload={
                "order_id": order.order_id,
                "stop_price": order.stop_price,
                "converted_type": order.effective_type.value,
            },
        )
        order.sequence_number = trig_ev.sequence_number
        events.append(trig_ev)

        if order.tif is TimeInForce.FOK:
            avail = book.available_match_qty(
                side=order.side,
                limit_price=order.price if order.effective_type is not OrderType.MARKET else None,
                participant_id=order.participant_id,
                stp_policy_name=order.stp_policy.value,
            )
            if avail < order.remaining_qty:
                c_qty = order.apply_cancel(timestamp_ns=trig_ev.timestamp_ns)
                events.append(
                    self._emit(
                        book=book,
                        event_type=EventType.ORDER_CANCELLED,
                        related_order_ids=(order.order_id,),
                        payload={
                            "order_id": order.order_id,
                            "cancelled_qty": c_qty,
                            "reason": "TRIGGERED_FOK_UNFILLED",
                        },
                    )
                )
                return

        self._match_and_rest(book, node, events, stop_queue, already_open=True)

    def _match_and_rest(
        self,
        book: OrderBook,
        incoming_node: OrderNode,
        events: list[EngineEvent],
        stop_queue: deque[OrderNode],
        *,
        already_open: bool,
    ) -> None:
        incoming = incoming_node.order
        eff_type = incoming.effective_type or incoming.order_type
        limit_price = None if eff_type is OrderType.MARKET else incoming.price
        book_changed = False
        stp_cancelled_incoming = False

        while incoming.remaining_qty > 0:
            opp_level = book.best_opposite_level(incoming.side)
            if opp_level is None:
                break
            if limit_price is not None:
                if incoming.side is Side.BUY and opp_level.price > limit_price:
                    break
                if incoming.side is Side.SELL and opp_level.price < limit_price:
                    break

            resting_node = opp_level.head
            assert resting_node is not None
            resting = resting_node.order

            # Check self-trade prevention
            if (
                incoming.participant_id == resting.participant_id
                and incoming.stp_policy is not STPPolicy.NONE
            ):
                policy = incoming.stp_policy
                if policy is STPPolicy.CANCEL_NEWEST:
                    c_qty = incoming.apply_cancel(timestamp_ns=self.clock.peek_ns())
                    events.append(
                        self._emit(
                            book=book,
                            event_type=EventType.ORDER_CANCELLED,
                            related_order_ids=(incoming.order_id, resting.order_id),
                            payload={
                                "order_id": incoming.order_id,
                                "cancelled_qty": c_qty,
                                "reason": "STP_CANCEL_NEWEST",
                            },
                        )
                    )
                    stp_cancelled_incoming = True
                    break
                if policy is STPPolicy.CANCEL_OLDEST:
                    book.remove_resting(resting_node)
                    book.unregister_node(resting.order_id)
                    c_qty = resting.apply_cancel(timestamp_ns=self.clock.peek_ns())
                    events.append(
                        self._emit(
                            book=book,
                            event_type=EventType.ORDER_CANCELLED,
                            related_order_ids=(resting.order_id, incoming.order_id),
                            payload={
                                "order_id": resting.order_id,
                                "cancelled_qty": c_qty,
                                "reason": "STP_CANCEL_OLDEST",
                            },
                        )
                    )
                    book_changed = True
                    continue
                if policy is STPPolicy.CANCEL_BOTH:
                    book.remove_resting(resting_node)
                    book.unregister_node(resting.order_id)
                    c_rest = resting.apply_cancel(timestamp_ns=self.clock.peek_ns())
                    c_inc = incoming.apply_cancel(timestamp_ns=self.clock.peek_ns())
                    events.append(
                        self._emit(
                            book=book,
                            event_type=EventType.ORDER_CANCELLED,
                            related_order_ids=(resting.order_id, incoming.order_id),
                            payload={
                                "order_id": resting.order_id,
                                "cancelled_qty": c_rest,
                                "reason": "STP_CANCEL_BOTH",
                            },
                        )
                    )
                    events.append(
                        self._emit(
                            book=book,
                            event_type=EventType.ORDER_CANCELLED,
                            related_order_ids=(incoming.order_id, resting.order_id),
                            payload={
                                "order_id": incoming.order_id,
                                "cancelled_qty": c_inc,
                                "reason": "STP_CANCEL_BOTH",
                            },
                        )
                    )
                    book_changed = True
                    stp_cancelled_incoming = True
                    break
                if policy is STPPolicy.DECREMENT_AND_CANCEL:
                    dec = min(incoming.remaining_qty, resting.remaining_qty)
                    old_rest_vis = resting.visible_qty
                    c_rest = resting.apply_cancel(qty=dec, timestamp_ns=self.clock.peek_ns())
                    if resting.remaining_qty == 0:
                        # Undo visible adjustment by removing cleanly
                        resting.visible_qty = old_rest_vis
                        book.remove_resting(resting_node)
                        resting.visible_qty = 0
                        book.unregister_node(resting.order_id)
                        events.append(
                            self._emit(
                                book=book,
                                event_type=EventType.ORDER_CANCELLED,
                                related_order_ids=(resting.order_id, incoming.order_id),
                                payload={
                                    "order_id": resting.order_id,
                                    "cancelled_qty": c_rest,
                                    "reason": "STP_DECREMENT_AND_CANCEL",
                                },
                            )
                        )
                    else:
                        opp_level.total_visible_qty += resting.visible_qty - old_rest_vis
                        events.append(
                            self._emit(
                                book=book,
                                event_type=EventType.ORDER_AMENDED,
                                related_order_ids=(resting.order_id, incoming.order_id),
                                payload={
                                    "order_id": resting.order_id,
                                    "decremented_qty": c_rest,
                                    "remaining_qty": resting.remaining_qty,
                                    "reason": "STP_DECREMENT_AND_CANCEL",
                                },
                            )
                        )

                    c_inc = incoming.apply_cancel(qty=dec, timestamp_ns=self.clock.peek_ns())
                    if incoming.remaining_qty == 0:
                        events.append(
                            self._emit(
                                book=book,
                                event_type=EventType.ORDER_CANCELLED,
                                related_order_ids=(incoming.order_id, resting.order_id),
                                payload={
                                    "order_id": incoming.order_id,
                                    "cancelled_qty": c_inc,
                                    "reason": "STP_DECREMENT_AND_CANCEL",
                                },
                            )
                        )
                        stp_cancelled_incoming = True
                        book_changed = True
                        break
                    events.append(
                        self._emit(
                            book=book,
                            event_type=EventType.ORDER_AMENDED,
                            related_order_ids=(incoming.order_id, resting.order_id),
                            payload={
                                "order_id": incoming.order_id,
                                "decremented_qty": c_inc,
                                "remaining_qty": incoming.remaining_qty,
                                "reason": "STP_DECREMENT_AND_CANCEL",
                            },
                        )
                    )
                    book_changed = True
                    continue

            # Execute trade against visible slice of resting order
            trade_price = opp_level.price
            fill_qty = min(incoming.remaining_qty, resting.visible_qty)

            # Update resting node visible qty in book before potential replenish/removal
            opp_level.total_visible_qty -= fill_qty
            resting.apply_fill(fill_qty, timestamp_ns=self.clock.peek_ns())
            incoming.apply_fill(fill_qty, timestamp_ns=self.clock.peek_ns())
            book_changed = True

            # Handle resting order completion or iceberg replenishment
            if resting.remaining_qty == 0:
                book.remove_resting(resting_node)
                book.unregister_node(resting.order_id)
            elif resting.order_type is OrderType.ICEBERG and resting.visible_qty == 0:
                # Unlink while visible_qty==0, replenish hidden slice, then re-append at tail
                opp_level.remove(resting_node)
                resting.replenish_iceberg()
                opp_level.append(resting_node)

            # Emit Trade + Maker Fill + Taker Fill
            buyer_id = (
                incoming.participant_id if incoming.side is Side.BUY else resting.participant_id
            )
            seller_id = (
                resting.participant_id if incoming.side is Side.BUY else incoming.participant_id
            )
            trade_seq = self.event_factory.current_sequence + 1
            trade_id = self.event_factory.next_id("trd", trade_seq)
            trade_ev = self._emit(
                book=book,
                event_type=EventType.TRADE,
                related_order_ids=(resting.order_id, incoming.order_id),
                payload={
                    "trade_id": trade_id,
                    "maker_order_id": resting.order_id,
                    "taker_order_id": incoming.order_id,
                    "buyer_participant_id": buyer_id,
                    "seller_participant_id": seller_id,
                    "price": trade_price,
                    "qty": fill_qty,
                },
            )
            events.append(trade_ev)
            events.append(
                self._emit(
                    book=book,
                    event_type=EventType.FILL,
                    related_order_ids=(resting.order_id,),
                    payload={
                        "trade_id": trade_id,
                        "order_id": resting.order_id,
                        "participant_id": resting.participant_id,
                        "side": resting.side.value,
                        "price": trade_price,
                        "qty": fill_qty,
                        "leaves_qty": resting.remaining_qty,
                        "liquidity_role": LiquidityRole.MAKER.value,
                    },
                )
            )
            events.append(
                self._emit(
                    book=book,
                    event_type=EventType.FILL,
                    related_order_ids=(incoming.order_id,),
                    payload={
                        "trade_id": trade_id,
                        "order_id": incoming.order_id,
                        "participant_id": incoming.participant_id,
                        "side": incoming.side.value,
                        "price": trade_price,
                        "qty": fill_qty,
                        "leaves_qty": incoming.remaining_qty,
                        "liquidity_role": LiquidityRole.TAKER.value,
                    },
                )
            )

            book.last_trade_price = trade_price
            book.last_trade_qty = fill_qty

            # Queue any stop orders triggered by this trade price
            for triggered_node in book.stop_book.pop_triggered(trade_price):
                stop_queue.append(triggered_node)

        # Handle any remaining unfilled quantity on incoming order
        if not stp_cancelled_incoming and incoming.remaining_qty > 0:
            if eff_type is OrderType.MARKET or incoming.tif in (TimeInForce.IOC, TimeInForce.FOK):
                c_qty = incoming.apply_cancel(timestamp_ns=self.clock.peek_ns())
                events.append(
                    self._emit(
                        book=book,
                        event_type=EventType.ORDER_CANCELLED,
                        related_order_ids=(incoming.order_id,),
                        payload={
                            "order_id": incoming.order_id,
                            "cancelled_qty": c_qty,
                            "reason": (
                                "MARKET_NO_LIQUIDITY"
                                if eff_type is OrderType.MARKET
                                else f"{incoming.tif.value}_UNFILLED"
                            ),
                        },
                    )
                )
            else:
                if (
                    incoming.order_type is OrderType.ICEBERG
                    and incoming.visible_qty == 0
                    and incoming.hidden_qty > 0
                ):
                    incoming.replenish_iceberg()
                if not already_open and incoming.status is OrderStatus.VALIDATED:
                    incoming.transition_to(OrderStatus.OPEN, self.clock.peek_ns())
                book.add_resting(incoming_node)
                book_changed = True

        if book_changed:
            events.append(
                self._emit_book_update(book, reason="MATCH_OR_REST", related=(incoming.order_id,))
            )

    def _validate_request(self, book: OrderBook, req: OrderRequest) -> str | None:
        if not req.order_id or not req.participant_id:
            return "order_id and participant_id must be non-empty"
        if req.qty <= 0 or req.qty % book.lot_size != 0:
            return f"qty ({req.qty}) must be > 0 and a multiple of lot_size ({book.lot_size})"

        if req.order_type is OrderType.MARKET:
            if req.price is not None:
                return "MARKET order must not specify limit price"
            if req.tif in (TimeInForce.GTC, TimeInForce.DAY):
                # Enforce standard market order TIFs (IOC or FOK)
                return f"MARKET order does not support TIF={req.tif.value}; use IOC or FOK"
        elif req.order_type in (OrderType.LIMIT, OrderType.POST_ONLY, OrderType.ICEBERG):
            if req.price is None or req.price <= 0 or req.price % book.tick_size != 0:
                return f"Invalid limit price ({req.price}) for tick_size ({book.tick_size})"
            if req.order_type is OrderType.POST_ONLY and req.tif in (
                TimeInForce.IOC,
                TimeInForce.FOK,
            ):
                return f"POST_ONLY order does not support TIF={req.tif.value}"
            if req.order_type is OrderType.ICEBERG and (
                req.display_qty is None
                or req.display_qty <= 0
                or req.display_qty > req.qty
                or req.display_qty % book.lot_size != 0
            ):
                return (
                    f"ICEBERG display_qty ({req.display_qty}) must be in (0, qty] "
                    f"and a multiple of lot_size ({book.lot_size})"
                )
        elif req.order_type is OrderType.STOP:
            if (
                req.stop_price is None
                or req.stop_price <= 0
                or req.stop_price % book.tick_size != 0
            ):
                return f"Invalid stop_price ({req.stop_price}) for tick_size ({book.tick_size})"
            if req.price is not None:
                return "STOP order must not specify limit price; use STOP_LIMIT"
        elif req.order_type is OrderType.STOP_LIMIT:
            if (
                req.stop_price is None
                or req.stop_price <= 0
                or req.stop_price % book.tick_size != 0
            ):
                return f"Invalid stop_price ({req.stop_price}) for tick_size ({book.tick_size})"
            if req.price is None or req.price <= 0 or req.price % book.tick_size != 0:
                return f"Invalid limit price ({req.price}) for STOP_LIMIT"

        return None

    def _would_cross(self, book: OrderBook, order: Order) -> bool:
        return self._price_would_cross(book, order.side, order.price)

    def _price_would_cross(self, book: OrderBook, side: Side, price: int | None) -> bool:
        if price is None:
            return False
        if side is Side.BUY:
            ba = book.best_ask
            return ba is not None and price >= ba
        bb = book.best_bid
        return bb is not None and price <= bb

    def _emit(
        self,
        *,
        book: OrderBook,
        event_type: EventType,
        related_order_ids: tuple[str, ...],
        payload: dict[str, Any],
    ) -> EngineEvent:
        ev = self.event_factory.emit(
            symbol=book.symbol,
            event_type=event_type,
            related_order_ids=related_order_ids,
            payload=payload,
        )
        book.last_sequence = ev.sequence_number
        book.last_timestamp_ns = ev.timestamp_ns
        if self._record_events:
            self._event_log.append(ev)
        return ev

    def _emit_book_update(
        self,
        book: OrderBook,
        *,
        reason: str,
        related: tuple[str, ...],
    ) -> EngineEvent:
        bb = book.best_bid
        ba = book.best_ask
        return self._emit(
            book=book,
            event_type=EventType.BOOK_UPDATE,
            related_order_ids=related,
            payload={
                "reason": reason,
                "best_bid_price": bb,
                "best_bid_qty": book._bid_levels[bb].total_visible_qty if bb is not None else 0,
                "best_ask_price": ba,
                "best_ask_qty": book._ask_levels[ba].total_visible_qty if ba is not None else 0,
            },
        )

    def _store_idempotency(self, req: OrderRequest, res: CommandResult) -> None:
        if req.idempotency_key is not None:
            self._idempotency_cache[(req.participant_id, req.idempotency_key)] = res


class ConcurrentMatchingEngine:
    """Thread-safe synchronized wrapper around MatchingEngine for concurrent submission tests."""

    def __init__(self, engine: MatchingEngine | None = None) -> None:
        self._engine = engine if engine is not None else MatchingEngine()
        self._lock = threading.RLock()

    @property
    def engine(self) -> MatchingEngine:
        """Access underlying engine (caller must hold lock if mutating)."""
        return self._engine

    def register_symbol(self, symbol: str, tick_size: int = 1, lot_size: int = 1) -> OrderBook:
        with self._lock:
            return self._engine.register_symbol(symbol, tick_size=tick_size, lot_size=lot_size)

    def submit_order(self, req: OrderRequest) -> CommandResult:
        with self._lock:
            return self._engine.submit_order(req)

    def cancel_order(
        self, symbol: str, order_id: str, participant_id: str | None = None
    ) -> CommandResult:
        with self._lock:
            return self._engine.cancel_order(symbol, order_id, participant_id=participant_id)

    def amend_order(
        self,
        *,
        symbol: str,
        order_id: str,
        new_price: int | None = None,
        new_qty: int | None = None,
        participant_id: str | None = None,
    ) -> CommandResult:
        with self._lock:
            return self._engine.amend_order(
                symbol=symbol,
                order_id=order_id,
                new_price=new_price,
                new_qty=new_qty,
                participant_id=participant_id,
            )

    def get_l1(self, symbol: str) -> L1Quote:
        with self._lock:
            return self._engine.get_l1(symbol)

    def get_l2(self, symbol: str, depth: int = 20) -> L2BookView:
        with self._lock:
            return self._engine.get_l2(symbol, depth=depth)

    def get_l3(self, symbol: str, depth: int = 20) -> L3BookView:
        with self._lock:
            return self._engine.get_l3(symbol, depth=depth)
