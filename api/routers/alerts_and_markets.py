"""Price alerts, notifications, multi-market calendar profiles, and FX valuation guard."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from api.deps import get_current_user, get_db_session, get_runtime, rate_limit_api
from api.runtime import TradingRuntime
from market_data.profiles import FXRateSnapshot, combine_currency_balances_with_fx
from storage.db import transaction_scope
from storage.models import AccountModel, ParticipantModel, PriceAlertModel, UserModel

router = APIRouter(
    tags=["Alerts & Multi-Market (Extended)"],
    dependencies=[Depends(rate_limit_api)],
)


class PriceAlertCreateRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    condition: str = Field(pattern=r"^(ABOVE|BELOW)$")
    target_price: Decimal = Field(gt=Decimal("0"))

    @field_validator("target_price", mode="before")
    @classmethod
    def _no_float(cls, v: Any) -> Any:
        if isinstance(v, float):
            raise ValueError("Floating-point target_price is forbidden")
        return v


class HolidaysUpdateRequest(BaseModel):
    holidays: list[date]


class CombinedValuationRequest(BaseModel):
    target_currency: str = Field(pattern=r"^(INR|USD)$")
    fx_base: str = Field(pattern=r"^(INR|USD)$")
    fx_quote: str = Field(pattern=r"^(INR|USD)$")
    fx_rate: Decimal = Field(gt=Decimal("0"))
    fx_timestamp: datetime
    fx_source: str = Field(default="USER_EXPLICIT", min_length=2, max_length=32)

    @field_validator("fx_rate", mode="before")
    @classmethod
    def _no_float(cls, v: Any) -> Any:
        if isinstance(v, float):
            raise ValueError("Floating-point fx_rate is forbidden")
        return v


@router.get("/markets/profiles")
def get_market_profiles(
    as_of: datetime | None = Query(default=None),
    _user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    """Return India (NSE/BSE, INR, Asia/Kolkata) and US (NYSE/NASDAQ, USD, America/New_York)."""
    return [prof.to_dict(as_of) for prof in runtime.market_profiles.values()]


@router.put("/markets/profiles/{market_code}/holidays")
def update_market_holidays(
    market_code: str,
    body: HolidaysUpdateRequest,
    user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Configure custom exchange holiday calendar dates (ADMIN only)."""
    if user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ADMIN_REQUIRED", "message": "Admin role required"},
        )
    code = market_code.upper()
    prof = runtime.market_profiles.get(code)
    if prof is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "MARKET_NOT_FOUND", "message": f"Unknown market profile {code}"},
        )
    updated = prof.with_holidays(body.holidays)
    runtime.market_profiles[code] = updated
    return updated.to_dict()


@router.post("/accounts/combined-valuation")
def compute_fx_combined_valuation(
    body: CombinedValuationRequest,
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Combine user's segregated INR & USD equity ONLY with explicit FX rate and timestamp."""
    if body.fx_timestamp.tzinfo is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "TZ_REQUIRED", "message": "fx_timestamp must include timezone"},
        )
    part = session.scalars(
        select(ParticipantModel).where(ParticipantModel.user_id == user.id)
    ).first()
    if part is None:
        raise HTTPException(
            status_code=404, detail={"code": "NO_PARTICIPANT", "message": "Participant missing"}
        )
    accts = session.scalars(
        select(AccountModel).where(AccountModel.participant_id == part.id)
    ).all()
    marks = runtime.current_mark_prices()
    balances: dict[str, Decimal] = {}
    for a in accts:
        mem = runtime.account_manager.get_account(a.id)
        balances[a.currency] = balances.get(a.currency, Decimal("0")) + mem.equity(marks)

    snap = FXRateSnapshot(
        base_currency=body.fx_base.upper(),
        quote_currency=body.fx_quote.upper(),
        rate=body.fx_rate,
        as_of=body.fx_timestamp,
        source=body.fx_source,
    )
    try:
        combined = combine_currency_balances_with_fx(
            balances=balances,
            target_currency=body.target_currency,
            fx_rates={(snap.base_currency, snap.quote_currency): snap},
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail={"code": "FX_MISSING", "message": str(exc)}
        ) from exc

    return {
        "target_currency": combined.target_currency,
        "native_balances": {k: str(v) for k, v in combined.native_balances.items()},
        "converted_components": {k: str(v) for k, v in combined.converted_components.items()},
        "combined_total": str(combined.combined_total),
        "fx_rates_used": combined.fx_rates_used,
    }


@router.get("/price-alerts")
def list_price_alerts(
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """List user's configured price alerts and triggered notifications."""
    rows = session.scalars(
        select(PriceAlertModel)
        .where(PriceAlertModel.user_id == user.id)
        .order_by(desc(PriceAlertModel.created_at))
    ).all()
    return [
        {
            "id": r.id,
            "symbol": r.symbol,
            "condition": r.condition,
            "target_price": str(r.target_price),
            "status": r.status,
            "triggered_price": str(r.triggered_price) if r.triggered_price is not None else None,
            "triggered_at": r.triggered_at.isoformat() if r.triggered_at is not None else None,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/price-alerts", status_code=status.HTTP_201_CREATED)
def create_price_alert(
    body: PriceAlertCreateRequest,
    user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Create a new price threshold alert (evaluates immediately against current mark)."""
    sym = body.symbol.upper()
    if sym not in runtime.instrument_meta:
        raise HTTPException(
            status_code=404, detail={"code": "UNKNOWN_SYMBOL", "message": f"Unknown symbol {sym}"}
        )
    marks = runtime.current_mark_prices()
    cur_px = marks.get(sym)
    triggered_now = cur_px is not None and (
        (body.condition == "ABOVE" and cur_px >= body.target_price)
        or (body.condition == "BELOW" and cur_px <= body.target_price)
    )
    aid = f"pa-{uuid.uuid4().hex[:12]}"
    now = datetime.now(UTC)
    with transaction_scope(runtime.session_factory) as session:
        row = PriceAlertModel(
            id=aid,
            user_id=user.id,
            symbol=sym,
            condition=body.condition,
            target_price=body.target_price,
            status="TRIGGERED" if triggered_now else "ACTIVE",
            triggered_price=cur_px if triggered_now else None,
            triggered_at=now if triggered_now else None,
        )
        session.add(row)
    return {
        "id": aid,
        "symbol": sym,
        "condition": body.condition,
        "target_price": str(body.target_price),
        "status": "TRIGGERED" if triggered_now else "ACTIVE",
        "triggered_price": str(cur_px) if triggered_now and cur_px is not None else None,
    }


@router.post("/price-alerts/evaluate")
def evaluate_price_alerts(
    user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Evaluate active price alerts for current user against live simulated mark prices."""
    marks = runtime.current_mark_prices()
    triggered_ids: list[str] = []
    now = datetime.now(UTC)
    with transaction_scope(runtime.session_factory) as session:
        active = session.scalars(
            select(PriceAlertModel).where(
                PriceAlertModel.user_id == user.id,
                PriceAlertModel.status == "ACTIVE",
            )
        ).all()
        for row in active:
            cur_px = marks.get(row.symbol)
            if cur_px is None:
                continue
            hit = (row.condition == "ABOVE" and cur_px >= row.target_price) or (
                row.condition == "BELOW" and cur_px <= row.target_price
            )
            if hit:
                row.status = "TRIGGERED"
                row.triggered_price = cur_px
                row.triggered_at = now
                triggered_ids.append(row.id)
    return {"checked_at": now.isoformat(), "triggered_ids": triggered_ids}


@router.delete("/price-alerts/{alert_id}")
def delete_price_alert(
    alert_id: str,
    user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, str]:
    """Delete an owned price alert."""
    with transaction_scope(runtime.session_factory) as session:
        row = session.get(PriceAlertModel, alert_id)
        if row is None:
            raise HTTPException(
                status_code=404, detail={"code": "NOT_FOUND", "message": "Price alert not found"}
            )
        if user.role != "ADMIN" and row.user_id != user.id:
            raise HTTPException(
                status_code=403, detail={"code": "FORBIDDEN", "message": "Forbidden"}
            )
        session.delete(row)
    return {"deleted": alert_id}
