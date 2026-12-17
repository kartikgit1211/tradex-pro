"""Margin evaluation, margin call generation, and deterministic forced liquidation."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from accounts.account import Account
from accounts.types import ZERO, ExchangeRules, quantize_money, to_decimal
from engine.types import Side
from risk.limits import RiskEngine, RiskEvent, RiskSeverity


@dataclass(frozen=True, slots=True)
class MarginEvaluation:
    """Snapshot of an account's margin health against current mark prices."""

    account_id: str
    equity: Decimal
    gross_market_value: Decimal
    initial_margin_required: Decimal
    maintenance_margin_required: Decimal
    excess_margin: Decimal
    is_margin_call: bool
    margin_ratio: Decimal | None  # equity / gross_market_value


@dataclass(frozen=True, slots=True)
class LiquidationIntent:
    """Deterministic forced liquidation order instruction."""

    account_id: str
    symbol: str
    side: Side
    qty: Decimal


def evaluate_margin(
    account: Account,
    mark_prices: dict[str, Decimal],
) -> MarginEvaluation:
    """Compute margin requirements and whether the account is in a margin call."""
    eq = account.equity(mark_prices)
    gross_mv = account.gross_market_value(mark_prices)
    init_req = quantize_money(gross_mv * account.initial_margin_ratio)
    maint_req = quantize_money(gross_mv * account.maintenance_margin_ratio)
    excess = quantize_money(eq - maint_req)
    ratio = quantize_money(eq / gross_mv) if gross_mv > ZERO else None
    is_call = account.is_margin_enabled and gross_mv > ZERO and eq < maint_req
    return MarginEvaluation(
        account_id=account.account_id,
        equity=eq,
        gross_market_value=gross_mv,
        initial_margin_required=init_req,
        maintenance_margin_required=maint_req,
        excess_margin=excess,
        is_margin_call=is_call,
        margin_ratio=ratio,
    )


def plan_forced_liquidation(
    *,
    account: Account,
    mark_prices: dict[str, Decimal],
    rules_by_symbol: dict[str, ExchangeRules],
    risk_engine: RiskEngine | None = None,
    timestamp_ns: int = 0,
) -> tuple[MarginEvaluation, tuple[LiquidationIntent, ...], RiskEvent | None]:
    """Evaluate margin and generate deterministic liquidation orders if breached."""
    ev_res = evaluate_margin(account, mark_prices)
    if not ev_res.is_margin_call:
        return ev_res, (), None

    risk_event: RiskEvent | None = None
    if risk_engine is not None:
        risk_event = risk_engine.record_event(
            account_id=account.account_id,
            participant_id=account.participant_id,
            symbol=None,
            rule_name="MAINTENANCE_MARGIN_BREACH",
            severity=RiskSeverity.CRITICAL,
            action_taken="MARGIN_CALL_LIQUIDATION",
            message=(
                f"Equity {ev_res.equity} below maintenance margin "
                f"{ev_res.maintenance_margin_required}"
            ),
            timestamp_ns=timestamp_ns,
        )

    # Sort open positions deterministically by largest gross market value descending, then symbol
    open_positions = []
    for sym, pos in account.positions.items():
        if pos.qty != ZERO:
            mp = to_decimal(mark_prices.get(sym, pos.avg_cost))
            mv = abs(pos.qty) * mp
            open_positions.append((mv, sym, pos.qty, mp))
    open_positions.sort(key=lambda x: (-x[0], x[1]))

    # Target bringing equity >= initial_margin_required (or closing positions if equity <= 0)
    gross_mv = ev_res.gross_market_value
    eq = ev_res.equity
    intents: list[LiquidationIntent] = []

    for mv, sym, qty, mp in open_positions:
        req_init = quantize_money(gross_mv * account.initial_margin_ratio)
        if eq >= req_init and gross_mv > ZERO:
            break
        rules = rules_by_symbol.get(sym, ExchangeRules())
        lot = rules.lot_size
        close_side = Side.SELL if qty > ZERO else Side.BUY

        if eq <= ZERO:
            close_qty = abs(qty)
        else:
            # Need to reduce gross_mv so gross_mv_new * initial_margin_ratio <= eq
            max_allowed_gross = eq / account.initial_margin_ratio
            excess_mv = max(ZERO, gross_mv - max_allowed_gross)
            target_reduce_mv = min(mv, excess_mv)
            raw_lots = int((target_reduce_mv / mp) // lot)
            # Round up by 1 lot if needed so margin is restored
            if Decimal(raw_lots) * lot * mp < target_reduce_mv:
                raw_lots += 1
            close_qty = min(abs(qty), Decimal(raw_lots) * lot)

        if close_qty > ZERO:
            intents.append(
                LiquidationIntent(
                    account_id=account.account_id,
                    symbol=sym,
                    side=close_side,
                    qty=close_qty,
                )
            )
            gross_mv -= close_qty * mp

    return ev_res, tuple(intents), risk_event
