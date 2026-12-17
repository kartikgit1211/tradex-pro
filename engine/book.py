"""Order book data structures: PriceLevel FIFO queue, StopBook, and OrderBook."""

from __future__ import annotations

from bisect import bisect_left, insort
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from engine.events import L1Quote, L2BookView, L3BookView, L3OrderView, PriceLevelView
from engine.order import Order, OrderNode
from engine.types import Side


@dataclass(slots=True)
class PriceLevel:
    """Intrusive doubly linked FIFO queue for all resting orders at one price."""

    price: int
    head: OrderNode | None = None
    tail: OrderNode | None = None
    order_count: int = 0
    total_visible_qty: int = 0

    @property
    def is_empty(self) -> bool:
        """Whether this price level currently holds no resting orders."""
        return self.head is None

    def append(self, node: OrderNode) -> None:
        """Append an order node to the tail of the FIFO queue in O(1)."""
        node.prev = self.tail
        node.next = None
        node.in_book = True
        if self.tail is not None:
            self.tail.next = node
        else:
            self.head = node
        self.tail = node
        self.order_count += 1
        self.total_visible_qty += node.order.visible_qty

    def remove(self, node: OrderNode) -> None:
        """Unlink an arbitrary order node from the FIFO queue in O(1)."""
        if not node.in_book:
            return
        if node.prev is not None:
            node.prev.next = node.next
        else:
            self.head = node.next
        if node.next is not None:
            node.next.prev = node.prev
        else:
            self.tail = node.prev
        node.prev = None
        node.next = None
        node.in_book = False
        self.order_count -= 1
        self.total_visible_qty -= node.order.visible_qty

    def recompute_visible_qty(self) -> None:
        """Recompute cached visible quantity across nodes (used after in-place qty amend)."""
        total = 0
        curr = self.head
        while curr is not None:
            total += curr.order.visible_qty
            curr = curr.next
        self.total_visible_qty = total


@dataclass(slots=True)
class StopBook:
    """Holds untriggered STOP and STOP_LIMIT orders indexed by stop price."""

    buy_stops: dict[int, list[OrderNode]] = field(default_factory=dict)
    sell_stops: dict[int, list[OrderNode]] = field(default_factory=dict)
    buy_stop_prices: list[int] = field(default_factory=list)  # ascending
    sell_stop_prices: list[int] = field(default_factory=list)  # ascending (highest at [-1])

    def add(self, node: OrderNode) -> None:
        """Insert a stop order into the appropriate stop price bucket."""
        order = node.order
        assert order.stop_price is not None
        sp = order.stop_price
        if order.side is Side.BUY:
            bucket = self.buy_stops.get(sp)
            if bucket is None:
                self.buy_stops[sp] = [node]
                insort(self.buy_stop_prices, sp)
            else:
                bucket.append(node)
        else:
            bucket = self.sell_stops.get(sp)
            if bucket is None:
                self.sell_stops[sp] = [node]
                insort(self.sell_stop_prices, sp)
            else:
                bucket.append(node)
        node.in_stop_book = True

    def remove(self, node: OrderNode) -> None:
        """Remove a cancelled or amended stop order."""
        if not node.in_stop_book:
            return
        order = node.order
        assert order.stop_price is not None
        sp = order.stop_price
        stops = self.buy_stops if order.side is Side.BUY else self.sell_stops
        prices = self.buy_stop_prices if order.side is Side.BUY else self.sell_stop_prices
        bucket = stops.get(sp)
        if bucket is not None:
            with suppress(ValueError):
                bucket.remove(node)
            if not bucket:
                del stops[sp]
                idx = bisect_left(prices, sp)
                if idx < len(prices) and prices[idx] == sp:
                    prices.pop(idx)
        node.in_stop_book = False

    def pop_triggered(self, last_trade_price: int) -> list[OrderNode]:
        """Pop all stop orders triggered by last_trade_price in deterministic sequence order."""
        triggered: list[OrderNode] = []

        # Buy stops trigger when trade price >= stop_price
        while self.buy_stop_prices and self.buy_stop_prices[0] <= last_trade_price:
            sp = self.buy_stop_prices.pop(0)
            bucket = self.buy_stops.pop(sp)
            for node in bucket:
                node.in_stop_book = False
                triggered.append(node)

        # Sell stops trigger when trade price <= stop_price
        while self.sell_stop_prices and self.sell_stop_prices[-1] >= last_trade_price:
            sp = self.sell_stop_prices.pop()
            bucket = self.sell_stops.pop(sp)
            for node in bucket:
                node.in_stop_book = False
                triggered.append(node)

        triggered.sort(key=lambda n: n.order.sequence_number)
        return triggered


class OrderBook:
    """Single-symbol limit order book with O(1) order lookup and FIFO price levels."""

    def __init__(self, symbol: str, tick_size: int = 1, lot_size: int = 1) -> None:
        if tick_size <= 0 or lot_size <= 0:
            raise ValueError("tick_size and lot_size must be positive integers")
        self.symbol = symbol
        self.tick_size = tick_size
        self.lot_size = lot_size

        self._orders: dict[str, OrderNode] = {}
        self._bid_levels: dict[int, PriceLevel] = {}
        self._ask_levels: dict[int, PriceLevel] = {}
        # _bid_prices sorted ascending -> best bid is [-1] (O(1) pop)
        self._bid_prices: list[int] = []
        # _neg_ask_prices stores -price sorted ascending -> best ask is -[-1] (O(1) pop)
        self._neg_ask_prices: list[int] = []

        self.stop_book = StopBook()
        self.last_trade_price: int | None = None
        self.last_trade_qty: int = 0
        self.last_sequence: int = 0
        self.last_timestamp_ns: int = 0

    @property
    def best_bid(self) -> int | None:
        """Highest bid price in ticks, or None if bid book is empty (O(1))."""
        return self._bid_prices[-1] if self._bid_prices else None

    @property
    def best_ask(self) -> int | None:
        """Lowest ask price in ticks, or None if ask book is empty (O(1))."""
        return -self._neg_ask_prices[-1] if self._neg_ask_prices else None

    @property
    def order_count(self) -> int:
        """Number of active orders (resting + untriggered stops) tracked in this book."""
        return len(self._orders)

    def get_node(self, order_id: str) -> OrderNode | None:
        """O(1) lookup of an order node by order ID."""
        return self._orders.get(order_id)

    def get_order(self, order_id: str) -> Order | None:
        """O(1) lookup of an Order by order ID."""
        node = self._orders.get(order_id)
        return node.order if node is not None else None

    def register_node(self, node: OrderNode) -> None:
        """Track an order node in the O(1) lookup dictionary."""
        self._orders[node.order.order_id] = node

    def unregister_node(self, order_id: str) -> OrderNode | None:
        """Remove an order node from the O(1) lookup dictionary."""
        return self._orders.pop(order_id, None)

    def best_opposite_level(self, incoming_side: Side) -> PriceLevel | None:
        """Return the best opposing PriceLevel in O(1), or None if empty."""
        if incoming_side is Side.BUY:
            if not self._neg_ask_prices:
                return None
            return self._ask_levels[-self._neg_ask_prices[-1]]
        if not self._bid_prices:
            return None
        return self._bid_levels[self._bid_prices[-1]]

    def add_resting(self, node: OrderNode) -> None:
        """Insert a resting order at the tail of its price level FIFO queue."""
        order = node.order
        assert order.price is not None
        price = order.price
        self._orders[order.order_id] = node
        if order.side is Side.BUY:
            level = self._bid_levels.get(price)
            if level is None:
                level = PriceLevel(price=price)
                self._bid_levels[price] = level
                insort(self._bid_prices, price)
            level.append(node)
        else:
            level = self._ask_levels.get(price)
            if level is None:
                level = PriceLevel(price=price)
                self._ask_levels[price] = level
                insort(self._neg_ask_prices, -price)
            level.append(node)

    def remove_resting(self, node: OrderNode) -> None:
        """Unlink a resting order in O(1) and delete the level if it becomes empty."""
        order = node.order
        if not node.in_book or order.price is None:
            return
        price = order.price
        if order.side is Side.BUY:
            level = self._bid_levels.get(price)
            if level is not None:
                level.remove(node)
                if level.is_empty:
                    del self._bid_levels[price]
                    if self._bid_prices and self._bid_prices[-1] == price:
                        self._bid_prices.pop()
                    else:
                        idx = bisect_left(self._bid_prices, price)
                        if idx < len(self._bid_prices) and self._bid_prices[idx] == price:
                            self._bid_prices.pop(idx)
        else:
            level = self._ask_levels.get(price)
            if level is not None:
                level.remove(node)
                if level.is_empty:
                    del self._ask_levels[price]
                    neg_p = -price
                    if self._neg_ask_prices and self._neg_ask_prices[-1] == neg_p:
                        self._neg_ask_prices.pop()
                    else:
                        idx = bisect_left(self._neg_ask_prices, neg_p)
                        if idx < len(self._neg_ask_prices) and self._neg_ask_prices[idx] == neg_p:
                            self._neg_ask_prices.pop(idx)

    def move_to_level_tail(self, node: OrderNode) -> None:
        """Move an existing resting order (e.g. replenished iceberg) to the tail of its level."""
        order = node.order
        assert order.price is not None
        levels = self._bid_levels if order.side is Side.BUY else self._ask_levels
        level = levels[order.price]
        level.remove(node)
        level.append(node)

    def adjust_level_visible_qty(self, order: Order, delta: int) -> None:
        """Adjust cached visible qty on a price level in O(1)."""
        if order.price is None:
            return
        levels = self._bid_levels if order.side is Side.BUY else self._ask_levels
        level = levels.get(order.price)
        if level is not None:
            level.total_visible_qty += delta

    def iter_resting_nodes(self) -> list[OrderNode]:
        """Return all resting order nodes in deterministic price-time order."""
        nodes: list[OrderNode] = []
        for price in reversed(self._bid_prices):
            curr = self._bid_levels[price].head
            while curr is not None:
                nodes.append(curr)
                curr = curr.next
        for neg_p in reversed(self._neg_ask_prices):
            curr = self._ask_levels[-neg_p].head
            while curr is not None:
                nodes.append(curr)
                curr = curr.next
        return nodes

    def iter_stop_nodes(self) -> list[OrderNode]:
        """Return all untriggered stop nodes in deterministic sequence order."""
        nodes: list[OrderNode] = []
        for sp in self.stop_book.buy_stop_prices:
            nodes.extend(self.stop_book.buy_stops[sp])
        for sp in self.stop_book.sell_stop_prices:
            nodes.extend(self.stop_book.sell_stops[sp])
        nodes.sort(key=lambda n: n.order.sequence_number)
        return nodes

    def get_l1(self) -> L1Quote:
        """Return top-of-book L1 market data view."""
        bb = self.best_bid
        ba = self.best_ask
        return L1Quote(
            symbol=self.symbol,
            best_bid_price=bb,
            best_bid_qty=self._bid_levels[bb].total_visible_qty if bb is not None else 0,
            best_ask_price=ba,
            best_ask_qty=self._ask_levels[ba].total_visible_qty if ba is not None else 0,
            last_trade_price=self.last_trade_price,
            last_trade_qty=self.last_trade_qty,
            sequence_number=self.last_sequence,
            timestamp_ns=self.last_timestamp_ns,
        )

    def get_l2(self, depth: int = 20) -> L2BookView:
        """Return aggregated price-level depth L2 view up to `depth` levels per side."""
        bids: list[PriceLevelView] = []
        for price in reversed(self._bid_prices):
            if len(bids) >= depth:
                break
            lvl = self._bid_levels[price]
            bids.append(
                PriceLevelView(
                    price=price,
                    qty=lvl.total_visible_qty,
                    order_count=lvl.order_count,
                )
            )

        asks: list[PriceLevelView] = []
        for neg_p in reversed(self._neg_ask_prices):
            if len(asks) >= depth:
                break
            price = -neg_p
            lvl = self._ask_levels[price]
            asks.append(
                PriceLevelView(
                    price=price,
                    qty=lvl.total_visible_qty,
                    order_count=lvl.order_count,
                )
            )

        return L2BookView(
            symbol=self.symbol,
            bids=tuple(bids),
            asks=tuple(asks),
            sequence_number=self.last_sequence,
            timestamp_ns=self.last_timestamp_ns,
        )

    def get_l3(self, depth: int = 20) -> L3BookView:
        """Return order-by-order L3 depth view up to `depth` levels per side."""
        bids: list[L3OrderView] = []
        for lvl_idx, price in enumerate(reversed(self._bid_prices)):
            if lvl_idx >= depth:
                break
            curr = self._bid_levels[price].head
            while curr is not None:
                o = curr.order
                bids.append(
                    L3OrderView(
                        order_id=o.order_id,
                        participant_id=o.participant_id,
                        price=price,
                        visible_qty=o.visible_qty,
                        sequence_number=o.sequence_number,
                    )
                )
                curr = curr.next

        asks: list[L3OrderView] = []
        for lvl_idx, neg_p in enumerate(reversed(self._neg_ask_prices)):
            if lvl_idx >= depth:
                break
            price = -neg_p
            curr = self._ask_levels[price].head
            while curr is not None:
                o = curr.order
                asks.append(
                    L3OrderView(
                        order_id=o.order_id,
                        participant_id=o.participant_id,
                        price=price,
                        visible_qty=o.visible_qty,
                        sequence_number=o.sequence_number,
                    )
                )
                curr = curr.next

        return L3BookView(
            symbol=self.symbol,
            bids=tuple(bids),
            asks=tuple(asks),
            sequence_number=self.last_sequence,
            timestamp_ns=self.last_timestamp_ns,
        )

    def available_match_qty(
        self,
        *,
        side: Side,
        limit_price: int | None,
        participant_id: str,
        stp_policy_name: str,
    ) -> int:
        """Compute total fillable opposite liquidity for FOK pre-checks without mutating book."""
        total = 0
        if side is Side.BUY:
            for neg_p in reversed(self._neg_ask_prices):
                ask_price = -neg_p
                if limit_price is not None and ask_price > limit_price:
                    break
                curr = self._ask_levels[ask_price].head
                while curr is not None:
                    if curr.order.participant_id == participant_id and stp_policy_name in (
                        "CANCEL_NEWEST",
                        "CANCEL_BOTH",
                        "DECREMENT_AND_CANCEL",
                    ):
                        return total
                    if curr.order.participant_id != participant_id or stp_policy_name == "NONE":
                        total += curr.order.remaining_qty
                    curr = curr.next
        else:
            for bid_price in reversed(self._bid_prices):
                if limit_price is not None and bid_price < limit_price:
                    break
                curr = self._bid_levels[bid_price].head
                while curr is not None:
                    if curr.order.participant_id == participant_id and stp_policy_name in (
                        "CANCEL_NEWEST",
                        "CANCEL_BOTH",
                        "DECREMENT_AND_CANCEL",
                    ):
                        return total
                    if curr.order.participant_id != participant_id or stp_policy_name == "NONE":
                        total += curr.order.remaining_qty
                    curr = curr.next
        return total

    def to_dict(self) -> dict[str, Any]:
        """Serialize book state in deterministic order for snapshotting."""
        return {
            "symbol": self.symbol,
            "tick_size": self.tick_size,
            "lot_size": self.lot_size,
            "last_trade_price": self.last_trade_price,
            "last_trade_qty": self.last_trade_qty,
            "last_sequence": self.last_sequence,
            "last_timestamp_ns": self.last_timestamp_ns,
            "resting_orders": [n.order.to_dict() for n in self.iter_resting_nodes()],
            "stop_orders": [n.order.to_dict() for n in self.iter_stop_nodes()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OrderBook:
        """Restore an OrderBook from a serialized dictionary snapshot."""
        book = cls(
            symbol=str(data["symbol"]),
            tick_size=int(data["tick_size"]),
            lot_size=int(data["lot_size"]),
        )
        book.last_trade_price = data["last_trade_price"]
        book.last_trade_qty = int(data["last_trade_qty"])
        book.last_sequence = int(data["last_sequence"])
        book.last_timestamp_ns = int(data["last_timestamp_ns"])

        for o_data in data["resting_orders"]:
            node = OrderNode(order=Order.from_dict(o_data))
            book.add_resting(node)
        for s_data in data["stop_orders"]:
            node = OrderNode(order=Order.from_dict(s_data))
            book.register_node(node)
            book.stop_book.add(node)
        return book
