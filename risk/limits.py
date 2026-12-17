"""Pre-trade risk checks, configurable user/admin limits, rate throttling, and risk events."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from accounts.account import Account
from accounts.types import ZERO, ExchangeRules, quantize_money, to_decimal
from engine.types import OrderType, Side


class RiskSeverity(StrEnum):
    """Severity level for emitted risk alerts and blocks."""

    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True, slots=True)
class RiskEvent:
    """Audit record of a pre-trade block, margin call, or limit breach."""

    event_id: str
    account_id: str
    participant_id: str
    symbol: str | None
    rule_name: str
    severity: RiskSeverity
    action_taken: str
    message: str
    timestamp_ns: int


@dataclass(frozen=True, slots=True)
class RiskLimits:
    """Configurable per-account or global risk constraints."""

    max_order_qty: Decimal = Decimal("10000")
    max_order_notional: Decimal = Decimal("1000000")
    max_position_qty: Decimal = Decimal("50000")
    max_gross_exposure: Decimal = Decimal("5000000")
    price_band_pct: Decimal = Decimal("0.10")  # +/- 10% around reference price
    max_orders_per_window: int = 100
    rate_window_ns: int = 1_000_000_000  # 1 second default
    allow_short: bool = False

    def __post_init__(self) -> None:
        to_decimal(self.max_order_qty)
        to_decimal(self.max_order_notional)
        to_decimal(self.max_position_qty)
        to_decimal(self.max_gross_exposure)
        to_decimal(self.price_band_pct)
        if self.max_orders_per_window <= 0 or self.rate_window_ns <= 0:
            raise ValueError("Rate throttle limits must be positive")


@dataclass(frozen=True, slots=True)
class PreTradeCheckResult:
    """Outcome of pre-trade validation."""

    approved: bool
    rule_name: str | None = None
    reason: str | None = None
    risk_event: RiskEvent | None = None


class RiskEngine:
    """Enforces pre-trade limits, admin bounds, fat-finger bands, and order-rate throttles."""

    def __init__(self, admin_max_limits: RiskLimits | None = None) -> None:
        self.admin_max_limits = admin_max_limits if admin_max_limits is not None else RiskLimits()
        self._account_limits: dict[str, RiskLimits] = {}
        self._order_timestamps: dict[str, deque[int]] = defaultdict(deque)
        self._events: list[RiskEvent] = []
        self._event_seq = 0

    @property
    def risk_events(self) -> tuple[RiskEvent, ...]:
        """Return all recorded risk events."""
        return tuple(self._events)

    def get_limits(self, account_id: str) -> RiskLimits:
        """Return effective risk limits for an account."""
        return self._account_limits.get(account_id, self.admin_max_limits)

    def set_user_limits(self, account_id: str, requested: RiskLimits) -> RiskLimits:
        """Update user-configurable limits, strictly bounded by admin maximums."""
        admin = self.admin_max_limits
        bounded = RiskLimits(
            max_order_qty=min(requested.max_order_qty, admin.max_order_qty),
            max_order_notional=min(requested.max_order_notional, admin.max_order_notional),
            max_position_qty=min(requested.max_position_qty, admin.max_position_qty),
            max_gross_exposure=min(requested.max_gross_exposure, admin.max_gross_exposure),
            price_band_pct=min(requested.price_band_pct, admin.price_band_pct),
            max_orders_per_window=min(requested.max_orders_per_window, admin.max_orders_per_window),
            rate_window_ns=max(requested.rate_window_ns, admin.rate_window_ns),
            allow_short=requested.allow_short and admin.allow_short,
        )
        self._account_limits[account_id] = bounded
        return bounded

    def set_admin_limits(self, account_id: str, limits: RiskLimits) -> RiskLimits:
        """Admin override to assign specific limits directly to an account."""
        self._account_limits[account_id] = limits
        return limits

    def record_event(
        self,
        *,
        account_id: str,
        participant_id: str,
        symbol: str | None,
        rule_name: str,
        severity: RiskSeverity,
        action_taken: str,
        message: str,
        timestamp_ns: int,
    ) -> RiskEvent:
        """Append and return a structured RiskEvent."""
        self._event_seq += 1
        ev = RiskEvent(
            event_id=f"rsk-{self._event_seq:012d}",
            account_id=account_id,
            participant_id=participant_id,
            symbol=symbol,
            rule_name=rule_name,
            severity=severity,
            action_taken=action_taken,
            message=message,
            timestamp_ns=timestamp_ns,
        )
        self._events.append(ev)
        return ev

    def check_pre_trade(
        self,
        *,
        account: Account,
        symbol: str,
        side: Side,
        order_type: OrderType,
        qty: Decimal,
        limit_price: Decimal | None,
        reference_price: Decimal | None,
        mark_prices: dict[str, Decimal],
        rules: ExchangeRules,
        timestamp_ns: int,
    ) -> PreTradeCheckResult:
        """Run all pre-trade risk checks before submitting an order to the matching engine."""
        q = to_decimal(qty)
        if q <= ZERO:
            return self._reject(
                account=account,
                symbol=symbol,
                rule_name="INVALID_QTY",
                message="Order quantity must be positive",
                timestamp_ns=timestamp_ns,
            )

        limits = self.get_limits(account.account_id)

        # 1. Order-rate throttle (sliding window)
        win = self._order_timestamps[account.account_id]
        cutoff = timestamp_ns - limits.rate_window_ns
        while win and win[0] <= cutoff:
            win.popleft()
        if len(win) >= limits.max_orders_per_window:
            return self._reject(
                account=account,
                symbol=symbol,
                rule_name="ORDER_RATE_THROTTLE",
                message=(
                    f"Rate limit exceeded: {len(win)} orders within "
                    f"{limits.rate_window_ns} ns window"
                ),
                timestamp_ns=timestamp_ns,
            )

        # 2. Max order size (qty)
        if q > limits.max_order_qty:
            return self._reject(
                account=account,
                symbol=symbol,
                rule_name="MAX_ORDER_QTY",
                message=f"Order qty {q} exceeds max_order_qty {limits.max_order_qty}",
                timestamp_ns=timestamp_ns,
            )

        # Effective valuation price for notional & buying power checks
        eval_price = limit_price if limit_price is not None else reference_price
        if eval_price is None or eval_price <= ZERO:
            if order_type is OrderType.MARKET:
                return self._reject(
                    account=account,
                    symbol=symbol,
                    rule_name="MISSING_REFERENCE_PRICE",
                    message="Market order requires a positive reference price for risk valuation",
                    timestamp_ns=timestamp_ns,
                )
            return self._reject(
                account=account,
                symbol=symbol,
                rule_name="INVALID_PRICE",
                message="Order price must be positive",
                timestamp_ns=timestamp_ns,
            )

        eval_price = to_decimal(eval_price)
        order_notional = quantize_money(q * eval_price)

        # 3. Max order notional
        if order_notional > limits.max_order_notional:
            return self._reject(
                account=account,
                symbol=symbol,
                rule_name="MAX_ORDER_NOTIONAL",
                message=(
                    f"Order notional {order_notional} exceeds "
                    f"max_order_notional {limits.max_order_notional}"
                ),
                timestamp_ns=timestamp_ns,
            )

        # 4. Price bands (fat-finger protection)
        if limit_price is not None and reference_price is not None and reference_price > ZERO:
            lp = to_decimal(limit_price)
            rp = to_decimal(reference_price)
            lower = rp * (Decimal("1") - limits.price_band_pct)
            upper = rp * (Decimal("1") + limits.price_band_pct)
            if lp < lower or lp > upper:
                return self._reject(
                    account=account,
                    symbol=symbol,
                    rule_name="PRICE_BAND_FAT_FINGER",
                    message=(
                        f"Limit price {lp} outside band [{quantize_money(lower)}, "
                        f"{quantize_money(upper)}] around reference {rp}"
                    ),
                    timestamp_ns=timestamp_ns,
                )

        # 5. Holdings / Short-sell & Max Position check
        pos = account.get_position(symbol)
        projected_qty = pos.qty + q if side is Side.BUY else pos.qty - q
        if (
            side is Side.SELL
            and not (limits.allow_short and account.is_margin_enabled)
            and pos.available_qty < q
        ):
            return self._reject(
                account=account,
                symbol=symbol,
                rule_name="INSUFFICIENT_HOLDINGS",
                message=(
                    f"Insufficient {symbol} holdings: available={pos.available_qty}, "
                    f"requested={q}"
                ),
                timestamp_ns=timestamp_ns,
            )
        if abs(projected_qty) > limits.max_position_qty:
            return self._reject(
                account=account,
                symbol=symbol,
                rule_name="MAX_POSITION_QTY",
                message=(
                    f"Projected position {abs(projected_qty)} exceeds "
                    f"max_position_qty {limits.max_position_qty}"
                ),
                timestamp_ns=timestamp_ns,
            )

        # 6. Buying power check
        max_fee = rules.max_taker_fee(order_notional)
        if side is Side.BUY:
            bp = account.buying_power(mark_prices)
            required = order_notional + max_fee
            if bp < required:
                return self._reject(
                    account=account,
                    symbol=symbol,
                    rule_name="INSUFFICIENT_BUYING_POWER",
                    message=f"Buying power {bp} below required {required}",
                    timestamp_ns=timestamp_ns,
                )
        elif account.is_margin_enabled and projected_qty < ZERO:
            # Ensure sufficient margin buying power when opening/expanding a short
            bp = account.buying_power(mark_prices)
            if bp < order_notional + max_fee:
                return self._reject(
                    account=account,
                    symbol=symbol,
                    rule_name="INSUFFICIENT_SHORT_MARGIN",
                    message=f"Margin buying power {bp} insufficient for short {order_notional}",
                    timestamp_ns=timestamp_ns,
                )

        # 7. Max gross exposure check
        current_gross = account.gross_market_value(mark_prices)
        mp = to_decimal(mark_prices.get(symbol, eval_price))
        old_sym_mv = abs(pos.qty) * mp
        new_sym_mv = abs(projected_qty) * mp
        projected_gross = current_gross - old_sym_mv + new_sym_mv
        if projected_gross > limits.max_gross_exposure:
            return self._reject(
                account=account,
                symbol=symbol,
                rule_name="MAX_GROSS_EXPOSURE",
                message=(
                    f"Projected gross exposure {projected_gross} exceeds "
                    f"max_gross_exposure {limits.max_gross_exposure}"
                ),
                timestamp_ns=timestamp_ns,
            )

        # Approved: record timestamp in rate-limit window
        win.append(timestamp_ns)
        return PreTradeCheckResult(approved=True)

    def _reject(
        self,
        *,
        account: Account,
        symbol: str,
        rule_name: str,
        message: str,
        timestamp_ns: int,
    ) -> PreTradeCheckResult:
        ev = self.record_event(
            account_id=account.account_id,
            participant_id=account.participant_id,
            symbol=symbol,
            rule_name=rule_name,
            severity=RiskSeverity.WARNING,
            action_taken="ORDER_BLOCKED",
            message=message,
            timestamp_ns=timestamp_ns,
        )
        return PreTradeCheckResult(
            approved=False,
            rule_name=rule_name,
            reason=message,
            risk_event=ev,
        )
