"""Order entry, amend, cancel, order listing, and executions with strict ownership checks."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from api.deps import (
    get_current_user,
    get_db_session,
    get_runtime,
    get_user_participant_id,
    rate_limit_api,
)
from api.runtime import TradingRuntime
from api.schemas import (
    OrderAmendRequest,
    OrderCreateRequest,
    OrderResponse,
    PaginatedResponse,
    TradeOut,
)
from api.security import client_ip
from storage.models import InstrumentModel, OrderModel, ParticipantModel, TradeModel, UserModel

router = APIRouter(tags=["Orders"], dependencies=[Depends(rate_limit_api)])


def _order_to_response(
    o: OrderModel,
    symbol: str,
    *,
    is_duplicate: bool = False,
    reject_reason: str | None = None,
) -> OrderResponse:
    return OrderResponse(
        id=o.id,
        symbol=symbol,
        account_id=o.account_id,
        participant_id=o.participant_id,
        side=o.side,
        order_type=o.order_type,
        tif=o.tif,
        status=o.status,
        price=str(o.price) if o.price is not None else None,
        stop_price=str(o.stop_price) if o.stop_price is not None else None,
        qty=str(o.qty),
        filled_qty=str(o.filled_qty),
        sequence_number=o.sequence_number,
        is_duplicate=is_duplicate,
        reject_reason=reject_reason,
        created_at=o.created_at,
    )


@router.post("/orders", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def create_order(
    body: OrderCreateRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> OrderResponse:
    """Submit a new order through pre-trade risk, matching engine, and atomic persistence."""
    part_id = get_user_participant_id(user, session)
    eff_idem = idempotency_key or body.idempotency_key
    ord_row, gw_res = runtime.submit_user_order(
        user=user,
        participant_id=part_id,
        symbol=body.symbol.upper(),
        account_id=body.account_id,
        side=body.side,
        order_type=body.order_type,
        qty=body.qty,
        price=body.price,
        stop_price=body.stop_price,
        display_qty=body.display_qty,
        tif=body.tif,
        stp_policy=body.stp_policy,
        idempotency_key=eff_idem,
        ip_address=client_ip(request),
    )
    # Broadcast live market book + private order update
    await runtime.ws_hub.broadcast_market(
        body.symbol.upper(), runtime.build_l2_payload(body.symbol.upper())
    )
    await runtime.ws_hub.send_private(
        user.id,
        {
            "type": "order_update",
            "order_id": ord_row.id,
            "symbol": body.symbol.upper(),
            "status": ord_row.status,
            "filled_qty": str(ord_row.filled_qty),
        },
    )
    is_dup = gw_res.command_result.is_duplicate if gw_res.command_result else False
    rej = gw_res.command_result.reject_reason if gw_res.command_result else None
    return _order_to_response(ord_row, body.symbol.upper(), is_duplicate=is_dup, reject_reason=rej)


@router.get("/orders", response_model=PaginatedResponse[OrderResponse])
def list_orders(
    symbol: str | None = Query(default=None),
    order_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> PaginatedResponse[OrderResponse]:
    """List orders owned by the current user (strict ownership isolation)."""
    inst_map = {i.id: i.symbol for i in session.scalars(select(InstrumentModel)).all()}
    part_id = get_user_participant_id(user, session)

    stmt = select(OrderModel).where(OrderModel.participant_id == part_id)
    count_stmt = select(func.count(OrderModel.id)).where(OrderModel.participant_id == part_id)

    if symbol:
        inst_ids = [iid for iid, s in inst_map.items() if s == symbol.upper()]
        if not inst_ids:
            return PaginatedResponse(items=[], total=0, limit=limit, offset=offset)
        stmt = stmt.where(OrderModel.instrument_id.in_(inst_ids))
        count_stmt = count_stmt.where(OrderModel.instrument_id.in_(inst_ids))
    if order_status:
        stmt = stmt.where(OrderModel.status == order_status.upper())
        count_stmt = count_stmt.where(OrderModel.status == order_status.upper())

    total = session.scalar(count_stmt) or 0
    rows = session.scalars(
        stmt.order_by(desc(OrderModel.created_at)).limit(limit).offset(offset)
    ).all()
    return PaginatedResponse(
        items=[_order_to_response(o, inst_map[o.instrument_id]) for o in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/orders/{order_id}", response_model=OrderResponse)
def get_order(
    order_id: str,
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> OrderResponse:
    """Get a single order (enforces ownership unless ADMIN)."""
    ord_row = session.get(OrderModel, order_id)
    if ord_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ORDER_NOT_FOUND", "message": "Order not found"},
        )
    owner_part = session.get(ParticipantModel, ord_row.participant_id)
    if user.role != "ADMIN" and (owner_part is None or owner_part.user_id != user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN", "message": "Not authorized to access this order"},
        )
    inst = session.get(InstrumentModel, ord_row.instrument_id)
    return _order_to_response(ord_row, inst.symbol if inst else "")


@router.patch("/orders/{order_id}", response_model=OrderResponse)
async def amend_order(
    order_id: str,
    body: OrderAmendRequest,
    request: Request,
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> OrderResponse:
    """Amend price/quantity on an active order."""
    ord_row = runtime.amend_user_order(
        user=user,
        order_id=order_id,
        new_price=body.new_price,
        new_qty=body.new_qty,
        ip_address=client_ip(request),
    )
    inst = session.get(InstrumentModel, ord_row.instrument_id)
    sym = inst.symbol if inst else ""
    if sym:
        await runtime.ws_hub.broadcast_market(sym, runtime.build_l2_payload(sym))
    return _order_to_response(ord_row, sym)


@router.delete("/orders/{order_id}", response_model=OrderResponse)
async def cancel_order(
    order_id: str,
    request: Request,
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> OrderResponse:
    """Cancel an active order and release reserved funds/holdings."""
    ord_row = runtime.cancel_user_order(
        user=user,
        order_id=order_id,
        ip_address=client_ip(request),
    )
    inst = session.get(InstrumentModel, ord_row.instrument_id)
    sym = inst.symbol if inst else ""
    if sym:
        await runtime.ws_hub.broadcast_market(sym, runtime.build_l2_payload(sym))
    await runtime.ws_hub.send_private(
        user.id,
        {
            "type": "order_update",
            "order_id": ord_row.id,
            "symbol": sym,
            "status": ord_row.status,
            "filled_qty": str(ord_row.filled_qty),
        },
    )
    return _order_to_response(ord_row, sym)


@router.get("/executions", response_model=PaginatedResponse[TradeOut])
def list_user_executions(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> PaginatedResponse[TradeOut]:
    """List trades involving the current user's participant ID only."""
    part_id = get_user_participant_id(user, session)
    inst_map = {i.id: i.symbol for i in session.scalars(select(InstrumentModel)).all()}
    cond = (TradeModel.buyer_participant_id == part_id) | (
        TradeModel.seller_participant_id == part_id
    )
    total = session.scalar(select(func.count(TradeModel.id)).where(cond)) or 0
    rows = session.scalars(
        select(TradeModel)
        .where(cond)
        .order_by(desc(TradeModel.sequence_number))
        .limit(limit)
        .offset(offset)
    ).all()
    return PaginatedResponse(
        items=[
            TradeOut(
                id=t.id,
                symbol=inst_map[t.instrument_id],
                price=str(t.price),
                qty=str(t.qty),
                side="BUY" if t.buyer_participant_id == part_id else "SELL",
                maker_order_id=t.maker_order_id,
                taker_order_id=t.taker_order_id,
                sequence_number=t.sequence_number,
                executed_at=t.executed_at,
                data_source="SIMULATED",
            )
            for t in rows
        ],
        total=int(total),
        limit=limit,
        offset=offset,
    )
