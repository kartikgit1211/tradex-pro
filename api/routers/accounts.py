"""Accounts, positions, double-entry ledger, CSV export, and risk limits endpoints."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from accounts import export_holdings_csv, export_ledger_csv, export_trades_csv
from api.deps import (
    get_current_user,
    get_db_session,
    get_runtime,
    get_user_participant_id,
    rate_limit_api,
)
from api.runtime import TradingRuntime
from api.schemas import (
    AccountResponse,
    LedgerEntryResponse,
    PaginatedResponse,
    PositionResponse,
    RiskLimitsUpdateRequest,
)
from api.security import client_ip, write_audit_log
from risk import RiskLimits, compute_portfolio_risk_metrics
from storage.db import transaction_scope
from storage.models import (
    AccountModel,
    LedgerEntryModel,
    MarketModel,
    ParticipantModel,
    RiskEventModel,
    UserModel,
)

router = APIRouter(tags=["Accounts & Risk"], dependencies=[Depends(rate_limit_api)])


def _assert_account_access(
    *,
    account_id: str,
    user: UserModel,
    session: Session,
) -> AccountModel:
    acct_row = session.get(AccountModel, account_id)
    if acct_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ACCOUNT_NOT_FOUND", "message": "Account not found"},
        )
    part = session.get(ParticipantModel, acct_row.participant_id)
    if user.role != "ADMIN" and (part is None or part.user_id != user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN", "message": "Not authorized to access this account"},
        )
    return acct_row


@router.get("/accounts", response_model=list[AccountResponse])
def list_accounts(
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> list[AccountResponse]:
    """List user's currency-segregated accounts with live equity and buying power."""
    part_id = get_user_participant_id(user, session)
    rows = session.scalars(
        select(AccountModel)
        .where(AccountModel.participant_id == part_id)
        .order_by(AccountModel.currency)
    ).all()
    mkts = {m.id: m.code for m in session.scalars(select(MarketModel)).all()}
    marks = runtime.current_mark_prices()

    out: list[AccountResponse] = []
    for row in rows:
        mem = runtime.account_manager.get_account(row.id)
        out.append(
            AccountResponse(
                id=row.id,
                participant_id=row.participant_id,
                market_code=mkts.get(row.market_id, ""),
                currency=row.currency,
                cash_balance=str(mem.cash_balance),
                reserved_cash=str(mem.reserved_cash),
                buying_power=str(mem.buying_power(marks)),
                equity=str(mem.equity(marks)),
                total_realized_pnl=str(mem.total_realized_pnl()),
                total_unrealized_pnl=str(mem.total_unrealized_pnl(marks)),
                total_fees=str(mem.total_fees),
                is_margin_enabled=mem.is_margin_enabled,
            )
        )
    return out


@router.get("/accounts/{account_id}/positions", response_model=list[PositionResponse])
def list_positions(
    account_id: str,
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> list[PositionResponse]:
    """List open/historical positions for an owned account."""
    acct_row = _assert_account_access(account_id=account_id, user=user, session=session)
    mem = runtime.account_manager.get_account(acct_row.id)
    marks = runtime.current_mark_prices()
    out: list[PositionResponse] = []
    for sym in sorted(mem.positions.keys()):
        pos = mem.positions[sym]
        if (
            pos.qty == Decimal("0")
            and pos.realized_pnl == Decimal("0")
            and pos.reserved_qty == Decimal("0")
        ):
            continue
        mp = marks.get(sym, pos.avg_cost)
        out.append(
            PositionResponse(
                symbol=sym,
                currency=mem.currency,
                qty=str(pos.qty),
                reserved_qty=str(pos.reserved_qty),
                avg_cost=str(pos.avg_cost),
                mark_price=str(mp),
                unrealized_pnl=str(pos.unrealized_pnl(mp)),
                realized_pnl=str(pos.realized_pnl),
            )
        )
    return out


@router.get("/accounts/{account_id}/ledger", response_model=PaginatedResponse[LedgerEntryResponse])
def list_ledger_entries(
    account_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> PaginatedResponse[LedgerEntryResponse]:
    """Return paginated double-entry ledger lines for an owned account."""
    _assert_account_access(account_id=account_id, user=user, session=session)
    total = (
        session.scalar(
            select(func.count(LedgerEntryModel.id)).where(LedgerEntryModel.account_id == account_id)
        )
        or 0
    )
    rows = session.scalars(
        select(LedgerEntryModel)
        .where(LedgerEntryModel.account_id == account_id)
        .order_by(desc(LedgerEntryModel.created_at), desc(LedgerEntryModel.id))
        .limit(limit)
        .offset(offset)
    ).all()
    return PaginatedResponse(
        items=[
            LedgerEntryResponse(
                id=r.id,
                tx_group_id=r.tx_group_id,
                account_id=r.account_id,
                entry_type=r.entry_type,
                ledger_account=r.ledger_account,
                debit=str(r.debit),
                credit=str(r.credit),
                currency=r.currency,
                reference_id=r.reference_id,
                created_at=r.created_at,
            )
            for r in rows
        ],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/accounts/{account_id}/export")
def export_account_csv(
    account_id: str,
    export_type: str = Query(
        default="trades", alias="type", pattern=r"^(trades|holdings|transactions)$"
    ),
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> Response:
    """Export trades, holdings, or ledger transactions as CSV."""
    _assert_account_access(account_id=account_id, user=user, session=session)
    if export_type == "trades":
        csv_text = export_trades_csv(runtime.account_manager, account_id=account_id)
    elif export_type == "holdings":
        csv_text = export_holdings_csv(
            runtime.account_manager, account_id, mark_prices=runtime.current_mark_prices()
        )
    else:
        csv_text = export_ledger_csv(runtime.account_manager, account_id=account_id)

    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{account_id}_{export_type}.csv"'},
    )


@router.get("/risk/summary")
def risk_summary(
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Return portfolio risk analytics & recent risk events for the user's accounts."""
    part_id = get_user_participant_id(user, session)
    accts = session.scalars(
        select(AccountModel).where(AccountModel.participant_id == part_id)
    ).all()
    marks = runtime.current_mark_prices()
    summaries = []
    for a in accts:
        mem = runtime.account_manager.get_account(a.id)
        m = compute_portfolio_risk_metrics(account=mem, mark_prices=marks)
        lim = runtime.risk_engine.get_limits(a.id)
        summaries.append(
            {
                "account_id": a.id,
                "currency": a.currency,
                "equity": str(m.equity),
                "gross_exposure": str(m.gross_exposure),
                "net_exposure": str(m.net_exposure),
                "leverage": str(m.leverage),
                "max_single_symbol_weight": str(m.max_single_symbol_weight),
                "concentration_hhi": str(m.concentration_hhi),
                "limits": {
                    "max_order_qty": str(lim.max_order_qty),
                    "max_order_notional": str(lim.max_order_notional),
                    "max_position_qty": str(lim.max_position_qty),
                    "max_gross_exposure": str(lim.max_gross_exposure),
                    "price_band_pct": str(lim.price_band_pct),
                    "max_orders_per_window": lim.max_orders_per_window,
                },
            }
        )
    events = session.scalars(
        select(RiskEventModel)
        .where(RiskEventModel.participant_id == part_id)
        .order_by(desc(RiskEventModel.created_at))
        .limit(30)
    ).all()
    return {
        "accounts": summaries,
        "recent_risk_events": [
            {
                "id": e.id,
                "account_id": e.account_id,
                "rule_name": e.rule_name,
                "severity": e.severity,
                "action_taken": e.action_taken,
                "details": e.details_json,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ],
    }


@router.put("/risk/limits")
def update_user_risk_limits(
    body: RiskLimitsUpdateRequest,
    request: Request,
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Update user-configurable risk limits (bounded by admin max limits)."""
    _assert_account_access(account_id=body.account_id, user=user, session=session)
    bounded = runtime.risk_engine.set_user_limits(
        body.account_id,
        RiskLimits(
            max_order_qty=body.max_order_qty,
            max_order_notional=body.max_order_notional,
            max_position_qty=body.max_position_qty,
            max_gross_exposure=body.max_gross_exposure,
            price_band_pct=body.price_band_pct,
            max_orders_per_window=body.max_orders_per_window,
        ),
    )
    with transaction_scope(runtime.session_factory) as tx_sess:
        write_audit_log(
            session=tx_sess,
            actor_user_id=user.id,
            action="RISK_LIMITS_UPDATE",
            resource_type="account",
            resource_id=body.account_id,
            outcome="SUCCESS",
            ip_address=client_ip(request),
        )
    return {
        "account_id": body.account_id,
        "max_order_qty": str(bounded.max_order_qty),
        "max_order_notional": str(bounded.max_order_notional),
        "max_position_qty": str(bounded.max_position_qty),
        "max_gross_exposure": str(bounded.max_gross_exposure),
        "price_band_pct": str(bounded.price_band_pct),
        "max_orders_per_window": bounded.max_orders_per_window,
    }
