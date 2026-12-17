"""Opening/closing call auctions, volatility halts, circuit breakers, and reopenings."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from engine.types import OrderType, Side, TimeInForce


class MarketSessionState(StrEnum):
    """Trading session phases per symbol."""

    PRE_OPEN = "PRE_OPEN"
    OPENING_AUCTION = "OPENING_AUCTION"
    CONTINUOUS = "CONTINUOUS"
    HALTED = "HALTED"
    REOPEN_AUCTION = "REOPEN_AUCTION"
    CLOSING_AUCTION = "CLOSING_AUCTION"
    CLOSED = "CLOSED"


@dataclass(slots=True)
class AuctionOrder:
    """Order buffered during an opening, reopening, or closing call auction."""

    order_id: str
    account_id: str
    participant_id: str
    symbol: str
    side: Side
    order_type: OrderType
    qty: int
    price: int | None  # None for MARKET orders
    tif: TimeInForce
    sequence_number: int


@dataclass(frozen=True, slots=True)
class AuctionFill:
    """Single matched pair from call-auction equilibrium clearing."""

    buy_order_id: str
    sell_order_id: str
    buyer_account_id: str
    seller_account_id: str
    price: int
    qty: int


@dataclass(frozen=True, slots=True)
class AuctionClearResult:
    """Outcome of clearing a call auction."""

    symbol: str
    clearing_price: int | None
    matched_volume: int
    fills: tuple[AuctionFill, ...]
    carryover_orders: tuple[AuctionOrder, ...]


@dataclass(frozen=True, slots=True)
class HaltRuleConfig:
    """Documented volatility halt and circuit-breaker thresholds."""

    volatility_halt_pct: float = 0.08  # +/- 8% move from auction/reference triggers halt
    circuit_breaker_pct: float = 0.15  # +/- 15% move from session open triggers circuit breaker
    halt_duration_steps: int = 8  # halt duration before reopen auction


@dataclass(slots=True)
class SymbolSessionState:
    """Tracks session phase, reference prices, and halt countdown for one symbol."""

    symbol: str
    phase: MarketSessionState = MarketSessionState.OPENING_AUCTION
    day_open_price: int | None = None
    last_reference_price: int | None = None
    halt_steps_remaining: int = 0
    halt_reason: str | None = None
    circuit_breaker_triggered: bool = False
    auction_buffer: list[AuctionOrder] = field(default_factory=list)


def solve_call_auction(
    *,
    symbol: str,
    orders: list[AuctionOrder],
    reference_price: int,
) -> AuctionClearResult:
    """Solve single equilibrium clearing price maximizing volume, then min imbalance, then ref."""
    if not orders:
        return AuctionClearResult(
            symbol=symbol,
            clearing_price=None,
            matched_volume=0,
            fills=(),
            carryover_orders=(),
        )

    buys = [o for o in orders if o.side is Side.BUY]
    sells = [o for o in orders if o.side is Side.SELL]
    if not buys or not sells:
        carry = tuple(o for o in orders if o.order_type is not OrderType.MARKET)
        return AuctionClearResult(
            symbol=symbol,
            clearing_price=None,
            matched_volume=0,
            fills=(),
            carryover_orders=carry,
        )

    candidate_prices = sorted({o.price for o in orders if o.price is not None} | {reference_price})

    best_score: tuple[int, int, int, int] | None = None
    best_price: int | None = None

    for p in candidate_prices:
        buy_vol = sum(o.qty for o in buys if o.price is None or o.price >= p)
        sell_vol = sum(o.qty for o in sells if o.price is None or o.price <= p)
        matched = min(buy_vol, sell_vol)
        imbalance = abs(buy_vol - sell_vol)
        dist = abs(p - reference_price)
        # Maximize matched, minimize imbalance, minimize distance from reference
        score = (matched, -imbalance, -dist, -p)
        if best_score is None or score > best_score:
            best_score = score
            best_price = p

    if best_price is None or best_score is None or best_score[0] <= 0:
        carry = tuple(o for o in orders if o.order_type is not OrderType.MARKET)
        return AuctionClearResult(
            symbol=symbol,
            clearing_price=None,
            matched_volume=0,
            fills=(),
            carryover_orders=carry,
        )

    # Sort eligible orders by price priority (market first, then aggressive limit), then FIFO seq
    elig_buys = [o for o in buys if o.price is None or o.price >= best_price]
    elig_sells = [o for o in sells if o.price is None or o.price <= best_price]
    elig_buys.sort(key=lambda o: (0 if o.price is None else 1, -(o.price or 0), o.sequence_number))
    elig_sells.sort(key=lambda o: (0 if o.price is None else 1, o.price or 0, o.sequence_number))

    rem_qty: dict[str, int] = {o.order_id: o.qty for o in orders}
    fills: list[AuctionFill] = []
    bi = 0
    si = 0
    total_matched = 0

    while bi < len(elig_buys) and si < len(elig_sells):
        b = elig_buys[bi]
        s = elig_sells[si]
        bq = rem_qty[b.order_id]
        sq = rem_qty[s.order_id]
        fill_q = min(bq, sq)
        if fill_q > 0:
            fills.append(
                AuctionFill(
                    buy_order_id=b.order_id,
                    sell_order_id=s.order_id,
                    buyer_account_id=b.account_id,
                    seller_account_id=s.account_id,
                    price=best_price,
                    qty=fill_q,
                )
            )
            rem_qty[b.order_id] -= fill_q
            rem_qty[s.order_id] -= fill_q
            total_matched += fill_q
        if rem_qty[b.order_id] == 0:
            bi += 1
        if rem_qty[s.order_id] == 0:
            si += 1

    carryover: list[AuctionOrder] = []
    for o in orders:
        r = rem_qty[o.order_id]
        if (
            r > 0
            and o.order_type is not OrderType.MARKET
            and o.tif
            in (
                TimeInForce.GTC,
                TimeInForce.DAY,
            )
        ):
            carryover.append(
                AuctionOrder(
                    order_id=o.order_id,
                    account_id=o.account_id,
                    participant_id=o.participant_id,
                    symbol=o.symbol,
                    side=o.side,
                    order_type=o.order_type,
                    qty=r,
                    price=o.price,
                    tif=o.tif,
                    sequence_number=o.sequence_number,
                )
            )

    return AuctionClearResult(
        symbol=symbol,
        clearing_price=best_price,
        matched_volume=total_matched,
        fills=tuple(fills),
        carryover_orders=tuple(carryover),
    )


class ExchangeSessionController:
    """Manages opening/closing auctions, volatility halts, circuit breakers, and reopenings."""

    def __init__(self, symbols: list[str], rules: HaltRuleConfig | None = None) -> None:
        self.rules = rules or HaltRuleConfig()
        self.sessions: dict[str, SymbolSessionState] = {
            sym: SymbolSessionState(symbol=sym) for sym in symbols
        }

    def set_initial_reference(self, symbol: str, ref_price: int) -> None:
        """Set initial reference/day-open price before opening auction."""
        st = self.sessions[symbol]
        st.last_reference_price = ref_price
        if st.day_open_price is None:
            st.day_open_price = ref_price

    def buffer_auction_order(self, order: AuctionOrder) -> None:
        """Buffer an order into the symbol's current auction phase."""
        self.sessions[order.symbol].auction_buffer.append(order)

    def clear_auction(
        self,
        symbol: str,
        *,
        target_next_phase: MarketSessionState,
    ) -> AuctionClearResult:
        """Clear buffered orders at equilibrium price and transition phase."""
        st = self.sessions[symbol]
        ref = st.last_reference_price or st.day_open_price or 100
        res = solve_call_auction(symbol=symbol, orders=st.auction_buffer, reference_price=ref)
        st.auction_buffer.clear()
        if res.clearing_price is not None:
            st.last_reference_price = res.clearing_price
            if st.phase is MarketSessionState.OPENING_AUCTION:
                st.day_open_price = res.clearing_price
        st.phase = target_next_phase
        st.halt_reason = None
        return res

    def check_trade_price(self, symbol: str, trade_price: int) -> str | None:
        """Evaluate whether a continuous trade triggers a volatility halt or circuit breaker."""
        st = self.sessions[symbol]
        if st.phase is not MarketSessionState.CONTINUOUS:
            return None

        if st.day_open_price and st.day_open_price > 0:
            cb_move = abs(trade_price - st.day_open_price) / st.day_open_price
            if cb_move >= self.rules.circuit_breaker_pct and not st.circuit_breaker_triggered:
                st.circuit_breaker_triggered = True
                st.phase = MarketSessionState.HALTED
                st.halt_steps_remaining = self.rules.halt_duration_steps
                st.halt_reason = f"CIRCUIT_BREAKER_{cb_move:.2%}"
                return st.halt_reason

        if st.last_reference_price and st.last_reference_price > 0:
            vh_move = abs(trade_price - st.last_reference_price) / st.last_reference_price
            if vh_move >= self.rules.volatility_halt_pct:
                st.phase = MarketSessionState.HALTED
                st.halt_steps_remaining = self.rules.halt_duration_steps
                st.halt_reason = f"VOLATILITY_HALT_{vh_move:.2%}"
                return st.halt_reason

        return None

    def advance_halt_timers(self) -> list[str]:
        """Decrement halt timers; transition elapsed halts to REOPEN_AUCTION."""
        ready_reopen: list[str] = []
        for sym, st in self.sessions.items():
            if st.phase is MarketSessionState.HALTED:
                st.halt_steps_remaining -= 1
                if st.halt_steps_remaining <= 0:
                    st.phase = MarketSessionState.REOPEN_AUCTION
                    ready_reopen.append(sym)
        return ready_reopen
