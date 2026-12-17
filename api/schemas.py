"""Pydantic v2 request and response schemas for /api/v1."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from engine.types import OrderType, Side, STPPolicy, TimeInForce

T = TypeVar("T")


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorBody


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class RegisterRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    username_or_email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=10)


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    username: str
    role: str
    is_active: bool
    participant_id: str | None = None


class AuthTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


class MarketResponse(BaseModel):
    id: str
    code: str
    name: str
    currency: str
    timezone: str


class InstrumentResponse(BaseModel):
    id: str
    symbol: str
    exchange_code: str
    market_code: str
    currency: str
    tick_size: str
    lot_size: str
    price_band_pct: str
    is_halted: bool
    data_source_label: str


class BookLevelOut(BaseModel):
    price: str
    qty: str
    order_count: int


class L2BookResponse(BaseModel):
    symbol: str
    data_source: str = "SIMULATED"
    bids: list[BookLevelOut]
    asks: list[BookLevelOut]
    last_trade_price: str | None
    sequence_number: int
    timestamp_ns: int


class L3OrderOut(BaseModel):
    order_id: str
    participant_id: str
    price: str
    visible_qty: str
    sequence_number: int


class L3BookResponse(BaseModel):
    symbol: str
    data_source: str = "SIMULATED"
    bids: list[L3OrderOut]
    asks: list[L3OrderOut]
    last_trade_price: str | None
    sequence_number: int
    timestamp_ns: int


class TradeOut(BaseModel):
    id: str
    symbol: str
    price: str
    qty: str
    side: str | None = None
    maker_order_id: str
    taker_order_id: str
    sequence_number: int
    executed_at: datetime
    data_source: str = "SIMULATED"


class CandleOut(BaseModel):
    timestamp: datetime
    open: str
    high: str
    low: str
    close: str
    volume: str
    data_source: str = "SIMULATED"


class OrderCreateRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    account_id: str | None = None
    side: Side
    order_type: OrderType
    qty: Decimal = Field(gt=Decimal("0"))
    price: Decimal | None = Field(default=None, gt=Decimal("0"))
    stop_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    display_qty: Decimal | None = Field(default=None, gt=Decimal("0"))
    tif: TimeInForce = TimeInForce.GTC
    stp_policy: STPPolicy | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)

    @field_validator("qty", "price", "stop_price", "display_qty", mode="before")
    @classmethod
    def _reject_float(cls, v: Any) -> Any:
        if isinstance(v, float):
            raise ValueError(
                "Floating-point money/quantity is forbidden; pass decimal string or int"
            )
        return v


class OrderAmendRequest(BaseModel):
    new_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    new_qty: Decimal | None = Field(default=None, gt=Decimal("0"))

    @field_validator("new_price", "new_qty", mode="before")
    @classmethod
    def _reject_float(cls, v: Any) -> Any:
        if isinstance(v, float):
            raise ValueError(
                "Floating-point money/quantity is forbidden; pass decimal string or int"
            )
        return v


class OrderResponse(BaseModel):
    id: str
    symbol: str
    account_id: str
    participant_id: str
    side: str
    order_type: str
    tif: str
    status: str
    price: str | None
    stop_price: str | None
    qty: str
    filled_qty: str
    sequence_number: int
    is_duplicate: bool = False
    reject_reason: str | None = None
    created_at: datetime


class AccountResponse(BaseModel):
    id: str
    participant_id: str
    market_code: str
    currency: str
    cash_balance: str
    reserved_cash: str
    buying_power: str
    equity: str
    total_realized_pnl: str
    total_unrealized_pnl: str
    total_fees: str
    is_margin_enabled: bool


class PositionResponse(BaseModel):
    symbol: str
    currency: str
    qty: str
    reserved_qty: str
    avg_cost: str
    mark_price: str
    unrealized_pnl: str
    realized_pnl: str


class LedgerEntryResponse(BaseModel):
    id: str
    tx_group_id: str
    account_id: str
    entry_type: str
    ledger_account: str
    debit: str
    credit: str
    currency: str
    reference_id: str
    created_at: datetime


class RiskLimitsUpdateRequest(BaseModel):
    account_id: str
    max_order_qty: Decimal = Field(gt=Decimal("0"))
    max_order_notional: Decimal = Field(gt=Decimal("0"))
    max_position_qty: Decimal = Field(gt=Decimal("0"))
    max_gross_exposure: Decimal = Field(gt=Decimal("0"))
    price_band_pct: Decimal = Field(gt=Decimal("0"), le=Decimal("0.50"))
    max_orders_per_window: int = Field(gt=0, le=10000)

    @field_validator(
        "max_order_qty",
        "max_order_notional",
        "max_position_qty",
        "max_gross_exposure",
        "price_band_pct",
        mode="before",
    )
    @classmethod
    def _reject_float(cls, v: Any) -> Any:
        if isinstance(v, float):
            raise ValueError("Floating-point money/limit is forbidden; pass decimal string or int")
        return v


class SimulationStatusResponse(BaseModel):
    running: bool
    speed_multiplier: float
    step_count: int
    seed: int
    scenario: str
    regime: str
    data_source: str = "SIMULATED"


class SimulationControlRequest(BaseModel):
    action: str = Field(pattern=r"^(play|pause|step|set_speed|reset)$")
    speed_multiplier: float | None = Field(default=None, ge=0.25, le=20.0)
    seed: int | None = Field(default=None, ge=1)
    scenario: str | None = None
    steps: int = Field(default=1, ge=1, le=50)
