"""Normalized SQLAlchemy ORM models covering all 19 core/extended entities + refresh tokens."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from storage.db import Base, ExactDecimal


def _utcnow() -> datetime:
    return datetime.now(UTC)


class UserModel(Base):
    """Registered user identity and RBAC role."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="USER")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class RefreshTokenModel(Base):
    """Rotating refresh token family tracking for replay/reuse detection."""

    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    family_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    replaced_by_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ParticipantModel(Base):
    """Human or algorithmic trading participant."""

    __tablename__ = "participants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    participant_type: Mapped[str] = mapped_column(String(16), nullable=False)  # HUMAN | AGENT
    agent_kind: Mapped[str | None] = mapped_column(String(64), nullable=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    stp_policy: Mapped[str] = mapped_column(String(32), nullable=False, default="CANCEL_NEWEST")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class MarketModel(Base):
    """Market profile (India, US, or Simulation) with currency and calendar."""

    __tablename__ = "markets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    calendar_config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class ExchangeModel(Base):
    """Exchange venue and fee schedule."""

    __tablename__ = "exchanges"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    market_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("markets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    maker_fee_bps: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    taker_fee_bps: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    session_rules_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class InstrumentModel(Base):
    """Tradeable symbol configuration and tick/lot rules."""

    __tablename__ = "instruments"
    __table_args__ = (UniqueConstraint("exchange_id", "symbol", name="uq_instruments_exch_sym"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    exchange_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exchanges.id", ondelete="CASCADE"), nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    tick_size: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    lot_size: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    price_band_pct: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    is_halted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    data_source_label: Mapped[str] = mapped_column(String(16), nullable=False, default="SIMULATED")


class AccountModel(Base):
    """Currency-segregated participant account."""

    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint(
            "participant_id", "market_id", "currency", name="uq_accounts_part_mkt_curr"
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    participant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    market_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("markets.id", ondelete="CASCADE"), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    cash_balance: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    reserved_cash: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    margin_used: Mapped[Decimal] = mapped_column(
        ExactDecimal(), nullable=False, default=Decimal("0")
    )
    is_margin_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class PositionModel(Base):
    """Per-account symbol holdings and cost basis."""

    __tablename__ = "positions"
    __table_args__ = (
        UniqueConstraint("account_id", "instrument_id", name="uq_positions_acct_inst"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    instrument_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("instruments.id", ondelete="CASCADE"), nullable=False
    )
    qty: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    reserved_qty: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    avg_cost: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    realized_pnl: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class OrderModel(Base):
    """Persistent order state and lifecycle."""

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("participant_id", "idempotency_key", name="uq_orders_part_idem"),
        Index("ix_orders_acct_status", "account_id", "status"),
        Index("ix_orders_inst_seq", "instrument_id", "sequence_number"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    participant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    instrument_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("instruments.id", ondelete="CASCADE"), nullable=False
    )
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    order_type: Mapped[str] = mapped_column(String(16), nullable=False)
    tif: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    price: Mapped[Decimal | None] = mapped_column(ExactDecimal(), nullable=True)
    stop_price: Mapped[Decimal | None] = mapped_column(ExactDecimal(), nullable=True)
    qty: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    display_qty: Mapped[Decimal | None] = mapped_column(ExactDecimal(), nullable=True)
    filled_qty: Mapped[Decimal] = mapped_column(
        ExactDecimal(), nullable=False, default=Decimal("0")
    )
    sequence_number: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class TradeModel(Base):
    """Executed trade tape."""

    __tablename__ = "trades"
    __table_args__ = (
        Index("ix_trades_inst_seq", "instrument_id", "sequence_number"),
        Index("ix_trades_executed_at", "executed_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("instruments.id", ondelete="CASCADE"), nullable=False
    )
    maker_order_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False
    )
    taker_order_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False
    )
    buyer_participant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("participants.id", ondelete="RESTRICT"), nullable=False
    )
    seller_participant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("participants.id", ondelete="RESTRICT"), nullable=False
    )
    price: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    qty: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    maker_fee: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    taker_fee: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    sequence_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class OrderBookEventModel(Base):
    """Immutable event-sourced matching engine log."""

    __tablename__ = "order_book_events"
    __table_args__ = (
        UniqueConstraint("stream_id", "sequence_number", name="uq_obe_stream_seq"),
        Index("ix_obe_inst_seq", "instrument_id", "sequence_number"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    stream_id: Mapped[str] = mapped_column(String(64), nullable=False)
    sequence_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    instrument_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("instruments.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    related_order_ids_json: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    timestamp_ns: Mapped[int] = mapped_column(BigInteger, nullable=False)


class LedgerEntryModel(Base):
    """Immutable double-entry ledger lines."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        Index("ix_ledger_tx_group", "tx_group_id"),
        Index("ix_ledger_acct_created", "account_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tx_group_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    entry_type: Mapped[str] = mapped_column(String(24), nullable=False)
    ledger_account: Mapped[str] = mapped_column(String(24), nullable=False)
    debit: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    credit: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    reference_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class RiskEventModel(Base):
    """Pre-trade blocks, margin calls, and limit breach alerts."""

    __tablename__ = "risk_events"
    __table_args__ = (Index("ix_risk_acct_created", "account_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    instrument_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("instruments.id", ondelete="SET NULL"), nullable=True
    )
    rule_name: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    action_taken: Mapped[str] = mapped_column(String(32), nullable=False)
    details_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class StrategyConfigurationModel(Base):
    """User or built-in strategy definition."""

    __tablename__ = "strategy_configurations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    strategy_type: Mapped[str] = mapped_column(String(24), nullable=False)
    code_or_module: Mapped[str] = mapped_column(Text, nullable=False)
    params_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    resource_limits_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class BacktestRunModel(Base):
    """Backtest job metadata and summary metrics."""

    __tablename__ = "backtest_runs"
    __table_args__ = (Index("ix_bt_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    strategy_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("strategy_configurations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    data_source_label: Mapped[str] = mapped_column(String(16), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    start_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    report_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class BacktestTradeModel(Base):
    """Trade blotter lines produced by a backtest run."""

    __tablename__ = "backtest_trades"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    backtest_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    qty: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    price: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    slippage: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    fee: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    pnl: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class MarketDataModel(Base):
    """OHLCV / bar market data tagged explicitly with data_source."""

    __tablename__ = "market_data"
    __table_args__ = (
        UniqueConstraint("instrument_id", "timeframe", "timestamp", name="uq_md_inst_tf_ts"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("instruments.id", ondelete="CASCADE"), nullable=False
    )
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    high: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    low: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    close: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    volume: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    data_source: Mapped[str] = mapped_column(String(16), nullable=False)


class SimulationEventModel(Base):
    """Simulation clock, shocks, halts, and seed metadata."""

    __tablename__ = "simulation_events"
    __table_args__ = (UniqueConstraint("sim_run_id", "sequence_number", name="uq_sim_run_seq"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sim_run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    sequence_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SurveillanceAlertModel(Base):
    """Market surveillance alerts (Phase 8 detectors & investigation history)."""

    __tablename__ = "surveillance_alerts"
    __table_args__ = (Index("ix_surv_status_sev", "status", "severity"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    participant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("participants.id", ondelete="CASCADE"), nullable=False
    )
    instrument_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("instruments.id", ondelete="CASCADE"), nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    alert_type: Mapped[str] = mapped_column(String(32), nullable=False)
    rule_name: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OPEN")
    evidence_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    investigation_history_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PriceAlertModel(Base):
    """User-configured symbol price alerts & triggered notifications."""

    __tablename__ = "price_alerts"
    __table_args__ = (Index("ix_price_alert_user_status", "user_id", "status"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    condition: Mapped[str] = mapped_column(String(16), nullable=False)  # ABOVE | BELOW
    target_price: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    triggered_price: Mapped[Decimal | None] = mapped_column(ExactDecimal(), nullable=True)
    triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AuditLogModel(Base):
    """Immutable security & administrative audit log."""

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_actor_created", "actor_user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
