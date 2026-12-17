"""Basic Admin Panel API: users, risk limit overrides, halts, fees, and system health."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from accounts.types import ExchangeRules
from api.deps import get_db_session, get_runtime, rate_limit_api, require_admin
from api.runtime import TradingRuntime
from api.schemas import RiskLimitsUpdateRequest
from api.security import client_ip, write_audit_log
from risk import RiskLimits
from storage.db import transaction_scope
from storage.models import (
    ExchangeModel,
    InstrumentModel,
    OrderModel,
    SurveillanceAlertModel,
    TradeModel,
    UserModel,
)

router = APIRouter(
    prefix="/admin",
    tags=["Admin Panel (Extended)"],
    dependencies=[Depends(rate_limit_api), Depends(require_admin)],
)


class AdminUserPatchRequest(BaseModel):
    is_active: bool | None = None
    role: str | None = Field(default=None, pattern=r"^(USER|ADMIN)$")


class HaltToggleRequest(BaseModel):
    is_halted: bool


class ExchangeFeeUpdateRequest(BaseModel):
    maker_fee_bps: Decimal = Field(ge=Decimal("-50"), le=Decimal("200"))
    taker_fee_bps: Decimal = Field(ge=Decimal("0"), le=Decimal("200"))


@router.get("/users")
def list_users_admin(session: Session = Depends(get_db_session)) -> list[dict[str, Any]]:
    """List registered platform users and roles."""
    rows = session.scalars(select(UserModel).order_by(UserModel.created_at)).all()
    return [
        {
            "id": u.id,
            "email": u.email,
            "username": u.username,
            "role": u.role,
            "is_active": u.is_active,
            "created_at": u.created_at.isoformat(),
        }
        for u in rows
    ]


@router.patch("/users/{user_id}")
def update_user_admin(
    user_id: str,
    body: AdminUserPatchRequest,
    request: Request,
    admin: UserModel = Depends(require_admin),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Activate/deactivate user or change role (admin only)."""
    with transaction_scope(runtime.session_factory) as session:
        user_row = session.get(UserModel, user_id)
        if user_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "USER_NOT_FOUND", "message": "User not found"},
            )
        if body.is_active is not None:
            user_row.is_active = body.is_active
        if body.role is not None:
            user_row.role = body.role
        write_audit_log(
            session=session,
            actor_user_id=admin.id,
            action="ADMIN_USER_UPDATE",
            resource_type="user",
            resource_id=user_id,
            outcome="SUCCESS",
            ip_address=client_ip(request),
            metadata={"is_active": user_row.is_active, "role": user_row.role},
        )
        return {
            "id": user_row.id,
            "username": user_row.username,
            "role": user_row.role,
            "is_active": user_row.is_active,
        }


@router.post("/instruments/{symbol}/halt")
def toggle_instrument_halt(
    symbol: str,
    body: HaltToggleRequest,
    request: Request,
    admin: UserModel = Depends(require_admin),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Halt or resume trading on a specific symbol."""
    sym = symbol.upper()
    with transaction_scope(runtime.session_factory) as session:
        inst = session.scalars(select(InstrumentModel).where(InstrumentModel.symbol == sym)).first()
        if inst is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "UNKNOWN_SYMBOL", "message": f"Unknown symbol {sym}"},
            )
        inst.is_halted = body.is_halted
        if sym in runtime.instrument_meta:
            runtime.instrument_meta[sym]["is_halted"] = body.is_halted
        write_audit_log(
            session=session,
            actor_user_id=admin.id,
            action="ADMIN_HALT_TOGGLE",
            resource_type="instrument",
            resource_id=sym,
            outcome="SUCCESS",
            ip_address=client_ip(request),
            metadata={"is_halted": body.is_halted},
        )
        return {"symbol": sym, "is_halted": inst.is_halted}


@router.put("/exchanges/{code}/fees")
def update_exchange_fees(
    code: str,
    body: ExchangeFeeUpdateRequest,
    request: Request,
    admin: UserModel = Depends(require_admin),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Configure maker/taker fee basis points for NSE or NASDAQ and update live rules."""
    ex_code = code.upper()
    with transaction_scope(runtime.session_factory) as session:
        exch = session.scalars(select(ExchangeModel).where(ExchangeModel.code == ex_code)).first()
        if exch is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "EXCHANGE_NOT_FOUND", "message": f"Unknown exchange {ex_code}"},
            )
        exch.maker_fee_bps = body.maker_fee_bps
        exch.taker_fee_bps = body.taker_fee_bps
        for sym, old_rules in list(runtime.rules_by_symbol.items()):
            if old_rules.exchange_code == ex_code:
                new_rules = ExchangeRules(
                    exchange_code=old_rules.exchange_code,
                    tick_size=old_rules.tick_size,
                    lot_size=old_rules.lot_size,
                    maker_fee_bps=body.maker_fee_bps,
                    taker_fee_bps=body.taker_fee_bps,
                )
                runtime.rules_by_symbol[sym] = new_rules
                runtime.gateway.rules_by_symbol[sym] = new_rules
        write_audit_log(
            session=session,
            actor_user_id=admin.id,
            action="ADMIN_FEE_UPDATE",
            resource_type="exchange",
            resource_id=ex_code,
            outcome="SUCCESS",
            ip_address=client_ip(request),
            metadata={
                "maker_fee_bps": str(body.maker_fee_bps),
                "taker_fee_bps": str(body.taker_fee_bps),
            },
        )
        return {
            "exchange_code": ex_code,
            "maker_fee_bps": str(body.maker_fee_bps),
            "taker_fee_bps": str(body.taker_fee_bps),
        }


@router.put("/risk/limits")
def admin_override_account_limits(
    body: RiskLimitsUpdateRequest,
    request: Request,
    admin: UserModel = Depends(require_admin),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Admin override for an account's risk limits (updating admin ceiling if exceeded)."""
    new_lim = RiskLimits(
        max_order_qty=body.max_order_qty,
        max_order_notional=body.max_order_notional,
        max_position_qty=body.max_position_qty,
        max_gross_exposure=body.max_gross_exposure,
        price_band_pct=body.price_band_pct,
        max_orders_per_window=body.max_orders_per_window,
    )
    runtime.risk_engine.admin_max_limits = new_lim
    runtime.risk_engine.set_admin_limits(body.account_id, new_lim)
    with transaction_scope(runtime.session_factory) as session:
        write_audit_log(
            session=session,
            actor_user_id=admin.id,
            action="ADMIN_RISK_LIMIT_OVERRIDE",
            resource_type="account",
            resource_id=body.account_id,
            outcome="SUCCESS",
            ip_address=client_ip(request),
        )
    return {
        "account_id": body.account_id,
        "max_order_qty": str(new_lim.max_order_qty),
        "max_order_notional": str(new_lim.max_order_notional),
        "max_position_qty": str(new_lim.max_position_qty),
        "max_gross_exposure": str(new_lim.max_gross_exposure),
    }


@router.get("/health")
def get_admin_system_health(
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Return operational system health metrics for Admin console."""
    session.execute(text("SELECT 1"))
    open_alerts = (
        session.scalar(
            select(func.count(SurveillanceAlertModel.id)).where(
                SurveillanceAlertModel.status == "OPEN"
            )
        )
        or 0
    )
    total_orders = session.scalar(select(func.count(OrderModel.id))) or 0
    total_trades = session.scalar(select(func.count(TradeModel.id))) or 0
    exchanges = [
        {
            "code": e.code,
            "maker_fee_bps": str(e.maker_fee_bps),
            "taker_fee_bps": str(e.taker_fee_bps),
        }
        for e in session.scalars(select(ExchangeModel)).all()
    ]
    return {
        "status": "HEALTHY",
        "database": "connected",
        "sim_running": runtime.sim_running,
        "sim_step_count": runtime.sim_step_count,
        "sim_scenario": runtime.sim_scenario.value,
        "matching_events_count": len(runtime.matching_engine.event_log),
        "total_orders": int(total_orders),
        "total_trades": int(total_trades),
        "open_surveillance_alerts": int(open_alerts),
        "exchanges": exchanges,
        "data_source": "SIMULATED",
    }
