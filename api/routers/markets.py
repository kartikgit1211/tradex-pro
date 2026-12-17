"""Markets, instruments, L2 order book, recent trades, and OHLCV candles endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from api.deps import get_current_user, get_db_session, get_runtime, rate_limit_api
from api.runtime import TradingRuntime
from api.schemas import (
    BookLevelOut,
    CandleOut,
    InstrumentResponse,
    L2BookResponse,
    L3BookResponse,
    L3OrderOut,
    MarketResponse,
    PaginatedResponse,
    TradeOut,
)
from storage.models import (
    ExchangeModel,
    InstrumentModel,
    MarketDataModel,
    MarketModel,
    TradeModel,
)

router = APIRouter(tags=["Markets"], dependencies=[Depends(rate_limit_api)])


@router.get("/markets", response_model=list[MarketResponse])
def list_markets(
    _user: object = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> list[MarketResponse]:
    """List configured markets."""
    rows = session.scalars(select(MarketModel).order_by(MarketModel.code)).all()
    return [
        MarketResponse(
            id=m.id,
            code=m.code,
            name=m.name,
            currency=m.currency,
            timezone=m.timezone,
        )
        for m in rows
    ]


@router.get("/instruments", response_model=list[InstrumentResponse])
def list_instruments(
    _user: object = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> list[InstrumentResponse]:
    """List tradeable instruments with tick/lot rules and explicit data source label."""
    exchs = {e.id: e for e in session.scalars(select(ExchangeModel)).all()}
    mkts = {m.id: m for m in session.scalars(select(MarketModel)).all()}
    insts = session.scalars(select(InstrumentModel).order_by(InstrumentModel.symbol)).all()
    out: list[InstrumentResponse] = []
    for i in insts:
        exch = exchs[i.exchange_id]
        mkt = mkts[exch.market_id]
        out.append(
            InstrumentResponse(
                id=i.id,
                symbol=i.symbol,
                exchange_code=exch.code,
                market_code=mkt.code,
                currency=i.currency,
                tick_size=str(i.tick_size),
                lot_size=str(i.lot_size),
                price_band_pct=str(i.price_band_pct),
                is_halted=i.is_halted,
                data_source_label=i.data_source_label,
            )
        )
    return out


@router.get("/instruments/{symbol}/book", response_model=L2BookResponse)
def get_order_book(
    symbol: str,
    depth: int = Query(default=20, ge=1, le=50),
    _user: object = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> L2BookResponse:
    """Return L2 order book snapshot for symbol."""
    if symbol not in runtime.instrument_meta:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "UNKNOWN_SYMBOL", "message": f"Unknown instrument {symbol}"},
        )
    payload = runtime.build_l2_payload(symbol, depth=depth)
    return L2BookResponse(
        symbol=payload["symbol"],
        data_source=payload["data_source"],
        bids=[BookLevelOut(**b) for b in payload["bids"]],
        asks=[BookLevelOut(**a) for a in payload["asks"]],
        last_trade_price=payload["last_trade_price"],
        sequence_number=payload["sequence_number"],
        timestamp_ns=payload["timestamp_ns"],
    )


@router.get("/instruments/{symbol}/book/l3", response_model=L3BookResponse)
def get_order_book_l3(
    symbol: str,
    depth: int = Query(default=30, ge=1, le=100),
    _user: object = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> L3BookResponse:
    """Return L3 order-by-order queue snapshot for symbol."""
    if symbol not in runtime.instrument_meta:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "UNKNOWN_SYMBOL", "message": f"Unknown instrument {symbol}"},
        )
    payload = runtime.build_l3_payload(symbol, depth=depth)
    return L3BookResponse(
        symbol=payload["symbol"],
        data_source=payload["data_source"],
        bids=[L3OrderOut(**b) for b in payload["bids"]],
        asks=[L3OrderOut(**a) for a in payload["asks"]],
        last_trade_price=payload["last_trade_price"],
        sequence_number=payload["sequence_number"],
        timestamp_ns=payload["timestamp_ns"],
    )


@router.get("/instruments/{symbol}/trades", response_model=PaginatedResponse[TradeOut])
def get_symbol_trades(
    symbol: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _user: object = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> PaginatedResponse[TradeOut]:
    """Return paginated public time-and-sales tape for symbol."""
    inst = session.scalars(select(InstrumentModel).where(InstrumentModel.symbol == symbol)).first()
    if inst is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "UNKNOWN_SYMBOL", "message": f"Unknown instrument {symbol}"},
        )
    total = (
        session.scalar(select(func.count(TradeModel.id)).where(TradeModel.instrument_id == inst.id))
        or 0
    )
    rows = session.scalars(
        select(TradeModel)
        .where(TradeModel.instrument_id == inst.id)
        .order_by(desc(TradeModel.sequence_number))
        .limit(limit)
        .offset(offset)
    ).all()
    return PaginatedResponse(
        items=[
            TradeOut(
                id=t.id,
                symbol=symbol,
                price=str(t.price),
                qty=str(t.qty),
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


@router.get("/instruments/{symbol}/candles", response_model=list[CandleOut])
def get_symbol_candles(
    symbol: str,
    timeframe: str = Query(default="1m"),
    limit: int = Query(default=200, ge=1, le=1000),
    _user: object = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> list[CandleOut]:
    """Return OHLCV candles tagged explicitly with data_source."""
    inst = session.scalars(select(InstrumentModel).where(InstrumentModel.symbol == symbol)).first()
    if inst is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "UNKNOWN_SYMBOL", "message": f"Unknown instrument {symbol}"},
        )
    rows = session.scalars(
        select(MarketDataModel)
        .where(
            MarketDataModel.instrument_id == inst.id,
            MarketDataModel.timeframe == timeframe,
        )
        .order_by(MarketDataModel.timestamp.asc())
        .limit(limit)
    ).all()
    return [
        CandleOut(
            timestamp=c.timestamp,
            open=str(c.open),
            high=str(c.high),
            low=str(c.low),
            close=str(c.close),
            volume=str(c.volume),
            data_source=c.data_source,
        )
        for c in rows
    ]
