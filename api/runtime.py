"""TradingRuntime: binds MatchingEngine, AccountManager, RiskEngine, Simulation, and SQLAlchemy."""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.account import AccountManager
from accounts.types import ExchangeRules, quantize_money
from agents.base import MarketObservation
from agents.traders import AvellanedaStoikovMarketMaker, NoiseTraderAgent
from api.config import Settings
from api.security import SlidingWindowRateLimiter, hash_password, write_audit_log
from api.ws import WebSocketHub
from engine.events import EventType
from engine.matching import MatchingEngine
from engine.types import OrderStatus, OrderType, Side, STPPolicy, TimeInForce
from market_data.news import PublicNewsFeedAdapter
from market_data.profiles import INDIA_MARKET_PROFILE, US_MARKET_PROFILE, MarketProfile
from market_data.providers import ResilientFreeDataAdapter
from risk.gateway import GatewayOrderResult, OrderRiskGateway
from risk.limits import RiskEngine, RiskLimits
from simulation.models import CorrelatedFundamentalEngine, FundamentalModelType, HestonParams
from simulation.scenarios import ScenarioController, ScenarioKind
from storage.db import Base, build_engine, create_session_factory, transaction_scope
from storage.models import (
    AccountModel,
    ExchangeModel,
    InstrumentModel,
    LedgerEntryModel,
    MarketDataModel,
    MarketModel,
    OrderBookEventModel,
    OrderModel,
    ParticipantModel,
    PositionModel,
    RiskEventModel,
    SimulationEventModel,
    TradeModel,
    UserModel,
)
from surveillance.detectors import SurveillanceRulesConfig

DEMO_INSTRUMENTS: tuple[dict[str, Any], ...] = (
    {
        "symbol": "RELIANCE",
        "market": "IN",
        "exchange": "NSE",
        "currency": "INR",
        "tick": "0.05",
        "price": 2500.0,
    },
    {
        "symbol": "TCS",
        "market": "IN",
        "exchange": "NSE",
        "currency": "INR",
        "tick": "0.05",
        "price": 3900.0,
    },
    {
        "symbol": "INFY",
        "market": "IN",
        "exchange": "NSE",
        "currency": "INR",
        "tick": "0.05",
        "price": 1650.0,
    },
    {
        "symbol": "HDFCBANK",
        "market": "IN",
        "exchange": "NSE",
        "currency": "INR",
        "tick": "0.05",
        "price": 1700.0,
    },
    {
        "symbol": "SBIN",
        "market": "IN",
        "exchange": "NSE",
        "currency": "INR",
        "tick": "0.05",
        "price": 820.0,
    },
    {
        "symbol": "AAPL",
        "market": "US",
        "exchange": "NASDAQ",
        "currency": "USD",
        "tick": "0.01",
        "price": 225.0,
    },
    {
        "symbol": "MSFT",
        "market": "US",
        "exchange": "NASDAQ",
        "currency": "USD",
        "tick": "0.01",
        "price": 430.0,
    },
    {
        "symbol": "NVDA",
        "market": "US",
        "exchange": "NASDAQ",
        "currency": "USD",
        "tick": "0.01",
        "price": 135.0,
    },
    {
        "symbol": "TSLA",
        "market": "US",
        "exchange": "NASDAQ",
        "currency": "USD",
        "tick": "0.01",
        "price": 260.0,
    },
    {
        "symbol": "JPM",
        "market": "US",
        "exchange": "NASDAQ",
        "currency": "USD",
        "tick": "0.01",
        "price": 215.0,
    },
)


class TradingRuntime:
    """Thread-safe application runtime coordinating persistence, matching, risk, and live sim."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db_engine = build_engine(settings.database_url)
        self.session_factory = create_session_factory(self.db_engine)
        Base.metadata.create_all(self.db_engine)

        self.ws_hub = WebSocketHub()
        self.rate_limiter = SlidingWindowRateLimiter()
        self._lock = threading.RLock()

        self.matching_engine = MatchingEngine(
            default_stp_policy=STPPolicy.CANCEL_NEWEST,
            deterministic=True,
        )
        self.account_manager = AccountManager()
        self.risk_engine = RiskEngine(
            admin_max_limits=RiskLimits(
                max_order_qty=Decimal("50000"),
                max_order_notional=Decimal("50000000"),
                max_position_qty=Decimal("100000"),
                max_gross_exposure=Decimal("200000000"),
                price_band_pct=Decimal("0.25"),
                max_orders_per_window=500,
                allow_short=True,
            )
        )
        self.rules_by_symbol: dict[str, ExchangeRules] = {}
        self.instrument_meta: dict[str, dict[str, Any]] = {}
        self.gateway = OrderRiskGateway(
            matching_engine=self.matching_engine,
            account_manager=self.account_manager,
            risk_engine=self.risk_engine,
            rules_by_symbol={},
        )

        # Live background simulation state
        self.sim_running = False
        self.sim_speed = 1.0
        self.sim_step_count = 0
        self.sim_seed = settings.default_sim_seed
        self.sim_scenario = ScenarioKind.NORMAL
        self.sim_run_id = uuid.uuid4().hex
        self._sim_event_seq = 0
        self._sim_order_seq = 0
        self._fundamentals: CorrelatedFundamentalEngine | None = None
        self._scenario_ctrl = ScenarioController(self.sim_scenario, total_steps=5000)
        self._sim_agents: list[Any] = []
        self._sim_active_orders: dict[str, dict[str, list[str]]] = {}
        self._sim_task: asyncio.Task[None] | None = None
        self.surveillance_rules = SurveillanceRulesConfig()
        self.market_profiles: dict[str, MarketProfile] = {
            "IN": INDIA_MARKET_PROFILE,
            "US": US_MARKET_PROFILE,
        }
        self.data_provider = ResilientFreeDataAdapter(allow_live_http=False)
        self.news_provider = PublicNewsFeedAdapter(allow_live_http=False)

        self._bootstrap_database_and_state()

    def _bootstrap_database_and_state(self) -> None:
        """Ensure markets, instruments, demo users, and initial liquidity exist."""
        with transaction_scope(self.session_factory) as session:
            existing_markets = session.scalars(select(MarketModel)).all()
            if not existing_markets:
                self._seed_in_session(session)
            else:
                self._load_state_from_session(session)

    def reset_demo_data(self) -> None:
        """Drop and recreate all tables, reset engines, and re-seed fresh demo data."""
        with self._lock:
            self.sim_running = False
            self.sim_step_count = 0
            self.sim_run_id = uuid.uuid4().hex
            self._sim_event_seq = 0
            self._sim_order_seq = 0
            Base.metadata.drop_all(self.db_engine)
            Base.metadata.create_all(self.db_engine)

            self.matching_engine = MatchingEngine(
                default_stp_policy=STPPolicy.CANCEL_NEWEST,
                deterministic=True,
            )
            self.account_manager = AccountManager()
            self.gateway = OrderRiskGateway(
                matching_engine=self.matching_engine,
                account_manager=self.account_manager,
                risk_engine=self.risk_engine,
                rules_by_symbol={},
            )
            self.rules_by_symbol.clear()
            self.instrument_meta.clear()
            with transaction_scope(self.session_factory) as session:
                self._seed_in_session(session)

    def _seed_in_session(self, session: Session) -> None:
        """Populate default India/US markets, 10 instruments, demo/admin users, and MM quotes."""
        in_mkt = MarketModel(
            id="mkt-in",
            code="IN",
            name="India Equities (Simulated)",
            currency="INR",
            timezone="Asia/Kolkata",
            calendar_config_json='{"open":"09:15","close":"15:30"}',
        )
        us_mkt = MarketModel(
            id="mkt-us",
            code="US",
            name="US Equities (Simulated)",
            currency="USD",
            timezone="America/New_York",
            calendar_config_json='{"open":"09:30","close":"16:00"}',
        )
        session.add_all([in_mkt, us_mkt])
        session.flush()

        nse = ExchangeModel(
            id="exch-nse",
            market_id="mkt-in",
            code="NSE",
            maker_fee_bps=Decimal("1.0"),
            taker_fee_bps=Decimal("3.0"),
        )
        nasdaq = ExchangeModel(
            id="exch-nasdaq",
            market_id="mkt-us",
            code="NASDAQ",
            maker_fee_bps=Decimal("1.0"),
            taker_fee_bps=Decimal("3.0"),
        )
        session.add_all([nse, nasdaq])
        session.flush()

        for item in DEMO_INSTRUMENTS:
            exch_id = "exch-nse" if item["exchange"] == "NSE" else "exch-nasdaq"
            inst_id = f"inst-{item['symbol'].lower()}"
            tick_dec = Decimal(item["tick"])
            inst = InstrumentModel(
                id=inst_id,
                exchange_id=exch_id,
                symbol=item["symbol"],
                currency=item["currency"],
                tick_size=tick_dec,
                lot_size=Decimal("1"),
                price_band_pct=Decimal("0.20"),
                is_halted=False,
                data_source_label="SYNTHETIC",
            )
            session.add(inst)
            rules = ExchangeRules(
                exchange_code=item["exchange"],
                tick_size=tick_dec,
                lot_size=Decimal("1"),
                maker_fee_bps=Decimal("1.0"),
                taker_fee_bps=Decimal("3.0"),
            )
            self.rules_by_symbol[item["symbol"]] = rules
            self.instrument_meta[item["symbol"]] = {
                "instrument_id": inst_id,
                "market_id": "mkt-in" if item["market"] == "IN" else "mkt-us",
                "market_code": item["market"],
                "exchange_code": item["exchange"],
                "currency": item["currency"],
                "initial_price": Decimal(str(item["price"])),
                "data_source_label": "SYNTHETIC",
            }
            self.gateway.register_symbol(item["symbol"], rules)

        # Demo USER & ADMIN accounts
        self._create_user_with_accounts(
            session=session,
            user_id="usr-demo",
            email="demo@tradex.local",
            username="demo",
            password_hash=hash_password("DemoPass123!"),
            role="USER",
            participant_id="part-demo",
        )
        self._create_user_with_accounts(
            session=session,
            user_id="usr-admin",
            email="admin@tradex.local",
            username="admin",
            password_hash=hash_password("AdminPass123!"),
            role="ADMIN",
            participant_id="part-admin",
        )

        # Simulated Market Maker liquidity provider participant
        mm_part = ParticipantModel(
            id="part-mm-sim",
            user_id=None,
            participant_type="AGENT",
            agent_kind="AvellanedaStoikovMarketMaker",
            display_name="Simulated Liquidity Provider",
        )
        session.add(mm_part)
        session.flush()
        for mkt_id, curr, cash in (
            ("mkt-in", "INR", Decimal("100000000")),
            ("mkt-us", "USD", Decimal("10000000")),
        ):
            acct_id = f"acct-mm-{curr.lower()}"
            session.add(
                AccountModel(
                    id=acct_id,
                    participant_id="part-mm-sim",
                    market_id=mkt_id,
                    currency=curr,
                    cash_balance=cash,
                    reserved_cash=Decimal("0"),
                    margin_used=Decimal("0"),
                    is_margin_enabled=True,
                )
            )
            self.account_manager.create_account(
                account_id=acct_id,
                participant_id="part-mm-sim",
                currency=curr,
                initial_cash=cash,
                is_margin_enabled=True,
            )

        session.flush()
        self._init_sim_engine_and_seed_book(session)

    def _create_user_with_accounts(
        self,
        *,
        session: Session,
        user_id: str,
        email: str,
        username: str,
        password_hash: str,
        role: str,
        participant_id: str,
    ) -> UserModel:
        user = UserModel(
            id=user_id,
            email=email.lower(),
            username=username,
            password_hash=password_hash,
            role=role,
            is_active=True,
        )
        session.add(user)
        session.flush()
        part = ParticipantModel(
            id=participant_id,
            user_id=user_id,
            participant_type="HUMAN",
            display_name=username,
        )
        session.add(part)
        session.flush()

        for mkt_id, curr, init_cash in (
            ("mkt-in", "INR", Decimal("1000000")),
            ("mkt-us", "USD", Decimal("25000")),
        ):
            acct_id = f"acct-{user_id}-{curr.lower()}"
            acct = self.account_manager.create_account(
                account_id=acct_id,
                participant_id=participant_id,
                currency=curr,
                initial_cash=init_cash,
                is_margin_enabled=False,
            )
            session.add(
                AccountModel(
                    id=acct_id,
                    participant_id=participant_id,
                    market_id=mkt_id,
                    currency=curr,
                    cash_balance=acct.cash_balance,
                    reserved_cash=acct.reserved_cash,
                    margin_used=Decimal("0"),
                    is_margin_enabled=False,
                )
            )
            session.flush()
            # Persist initial deposit ledger entries
            for le in self.account_manager.ledger.entries_for_account(acct_id):
                session.add(
                    LedgerEntryModel(
                        id=le.entry_id,
                        tx_group_id=le.tx_group_id,
                        account_id=le.account_id,
                        entry_type=le.entry_type.value,
                        ledger_account=le.ledger_account.value,
                        debit=le.debit,
                        credit=le.credit,
                        currency=le.currency,
                        reference_id=le.reference_id,
                    )
                )
        return user

    def register_user(
        self,
        *,
        email: str,
        username: str,
        password: str,
        ip_address: str,
    ) -> tuple[UserModel, str]:
        """Register a new USER, create Participant + INR/USD demo accounts, and audit log."""
        with self._lock, transaction_scope(self.session_factory, immediate_lock=True) as session:
            existing = session.scalars(
                select(UserModel).where(
                    (UserModel.email == email.lower()) | (UserModel.username == username)
                )
            ).first()
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "USER_EXISTS",
                        "message": "Email or username already registered",
                    },
                )
            uid = f"usr-{uuid.uuid4().hex[:12]}"
            pid = f"part-{uuid.uuid4().hex[:12]}"
            user = self._create_user_with_accounts(
                session=session,
                user_id=uid,
                email=email,
                username=username,
                password_hash=hash_password(password),
                role="USER",
                participant_id=pid,
            )
            write_audit_log(
                session=session,
                actor_user_id=uid,
                action="USER_REGISTER",
                resource_type="user",
                resource_id=uid,
                outcome="SUCCESS",
                ip_address=ip_address,
            )
            return user, pid

    def _load_state_from_session(self, session: Session) -> None:
        """Hydrate in-memory runtime metadata and accounts from an existing database."""
        mkts = {m.id: m for m in session.scalars(select(MarketModel)).all()}
        exchs = {e.id: e for e in session.scalars(select(ExchangeModel)).all()}
        insts = session.scalars(select(InstrumentModel)).all()
        inst_by_id = {i.id: i for i in insts}

        for inst in insts:
            exch = exchs[inst.exchange_id]
            mkt = mkts[exch.market_id]
            rules = ExchangeRules(
                exchange_code=exch.code,
                tick_size=inst.tick_size,
                lot_size=inst.lot_size,
                maker_fee_bps=exch.maker_fee_bps,
                taker_fee_bps=exch.taker_fee_bps,
            )
            self.rules_by_symbol[inst.symbol] = rules
            self.instrument_meta[inst.symbol] = {
                "instrument_id": inst.id,
                "market_id": mkt.id,
                "market_code": mkt.code,
                "exchange_code": exch.code,
                "currency": inst.currency,
                "initial_price": Decimal("100"),
                "data_source_label": inst.data_source_label,
            }
            self.gateway.register_symbol(inst.symbol, rules)

        for acct_row in session.scalars(select(AccountModel)).all():
            acct = self.account_manager.create_account(
                account_id=acct_row.id,
                participant_id=acct_row.participant_id,
                currency=acct_row.currency,
                initial_cash=Decimal("0"),
                is_margin_enabled=acct_row.is_margin_enabled,
            )
            acct.cash_balance = acct_row.cash_balance
            acct.reserved_cash = acct_row.reserved_cash

        for pos_row in session.scalars(select(PositionModel)).all():
            acct = self.account_manager.get_account(pos_row.account_id)
            sym = inst_by_id[pos_row.instrument_id].symbol
            p = acct.get_position(sym)
            p.qty = pos_row.qty
            p.reserved_qty = pos_row.reserved_qty
            p.avg_cost = pos_row.avg_cost
            p.cost_basis = quantize_money(pos_row.qty * pos_row.avg_cost)
            p.realized_pnl = pos_row.realized_pnl

        self._init_sim_engine_and_seed_book(session, seed_candles=False)

    def _init_sim_engine_and_seed_book(
        self, session: Session, *, seed_candles: bool = True
    ) -> None:
        syms = [item["symbol"] for item in DEMO_INSTRUMENTS]
        init_vals = {item["symbol"]: float(item["price"]) for item in DEMO_INSTRUMENTS}
        self._fundamentals = CorrelatedFundamentalEngine(
            symbols=syms,
            initial_values=init_vals,
            model_type=FundamentalModelType.HESTON,
            heston_params=HestonParams(),
            seed=self.sim_seed,
        )
        self._scenario_ctrl = ScenarioController(self.sim_scenario, total_steps=5000)

        # Configure simulated agents using the seeded MM accounts
        self._sim_agents = [
            AvellanedaStoikovMarketMaker(
                agent_id="mm-in",
                account_id="acct-mm-inr",
                symbols=[s["symbol"] for s in DEMO_INSTRUMENTS if s["currency"] == "INR"],
                seed=self.sim_seed + 10,
            ),
            AvellanedaStoikovMarketMaker(
                agent_id="mm-us",
                account_id="acct-mm-usd",
                symbols=[s["symbol"] for s in DEMO_INSTRUMENTS if s["currency"] == "USD"],
                seed=self.sim_seed + 11,
            ),
            NoiseTraderAgent(
                agent_id="noise-in",
                account_id="acct-mm-inr",
                symbols=[s["symbol"] for s in DEMO_INSTRUMENTS if s["currency"] == "INR"],
                base_rate=1.2,
                seed=self.sim_seed + 20,
            ),
            NoiseTraderAgent(
                agent_id="noise-us",
                account_id="acct-mm-usd",
                symbols=[s["symbol"] for s in DEMO_INSTRUMENTS if s["currency"] == "USD"],
                base_rate=1.2,
                seed=self.sim_seed + 21,
            ),
        ]
        self._sim_active_orders = {
            "acct-mm-inr": {s["symbol"]: [] for s in DEMO_INSTRUMENTS if s["currency"] == "INR"},
            "acct-mm-usd": {s["symbol"]: [] for s in DEMO_INSTRUMENTS if s["currency"] == "USD"},
        }

        now = datetime.now(UTC).replace(second=0, microsecond=0)
        for item in DEMO_INSTRUMENTS:
            sym = item["symbol"]
            rules = self.rules_by_symbol[sym]
            px_dec = Decimal(str(item["price"])).quantize(rules.tick_size)
            mm_acct = "acct-mm-inr" if item["currency"] == "INR" else "acct-mm-usd"

            # Seed initial resting bids & asks in MatchingEngine
            for lvl in range(1, 4):
                bid_px = px_dec - Decimal(lvl) * rules.tick_size
                ask_px = px_dec + Decimal(lvl) * rules.tick_size
                for side, lpx in ((Side.BUY, bid_px), (Side.SELL, ask_px)):
                    self._sim_order_seq += 1
                    oid = f"seed-book-{sym}-{lvl}-{side.value}-{self._sim_order_seq}"
                    self.gateway.submit_order(
                        order_id=oid,
                        account_id=mm_acct,
                        symbol=sym,
                        side=side,
                        order_type=OrderType.LIMIT,
                        qty=Decimal("25"),
                        limit_price=lpx,
                        tif=TimeInForce.GTC,
                        mark_prices={sym: px_dec},
                    )
                    self._sim_active_orders[mm_acct][sym].append(oid)

            # Seed initial synthetic 1m historical candle strip so charts render immediately
            if seed_candles:
                inst_id = self.instrument_meta[sym]["instrument_id"]
                cur_px = px_dec
                for k in range(30, 0, -1):
                    ts = now - timedelta(minutes=k)
                    delta = Decimal(str((k % 5) - 2)) * rules.tick_size
                    o_px = cur_px
                    c_px = max(rules.tick_size, cur_px + delta)
                    h_px = max(o_px, c_px) + rules.tick_size
                    l_px = max(rules.tick_size, min(o_px, c_px) - rules.tick_size)
                    session.add(
                        MarketDataModel(
                            id=f"md-{sym}-{k}",
                            instrument_id=inst_id,
                            timeframe="1m",
                            timestamp=ts,
                            open=o_px,
                            high=h_px,
                            low=l_px,
                            close=c_px,
                            volume=Decimal(50 + k * 3),
                            data_source="SYNTHETIC",
                        )
                    )
                    cur_px = c_px

    def current_mark_prices(self) -> dict[str, Decimal]:
        """Compute current mid or initial mark price per symbol."""
        marks: dict[str, Decimal] = {}
        for sym, rules in self.rules_by_symbol.items():
            l1 = self.matching_engine.get_l1(sym)
            if l1.best_bid_price is not None and l1.best_ask_price is not None:
                marks[sym] = (
                    Decimal(l1.best_bid_price + l1.best_ask_price) / Decimal("2")
                ) * rules.tick_size
            elif l1.last_trade_price is not None:
                marks[sym] = rules.ticks_to_price(l1.last_trade_price)
            else:
                marks[sym] = Decimal(str(self.instrument_meta[sym]["initial_price"]))
        return marks

    def submit_user_order(
        self,
        *,
        user: UserModel,
        participant_id: str,
        symbol: str,
        account_id: str | None,
        side: Side,
        order_type: OrderType,
        qty: Decimal,
        price: Decimal | None,
        stop_price: Decimal | None,
        display_qty: Decimal | None,
        tif: TimeInForce,
        stp_policy: STPPolicy | None,
        idempotency_key: str | None,
        ip_address: str,
    ) -> tuple[OrderModel, GatewayOrderResult]:
        """Validate ownership, execute order through Risk+Matching, and persist atomically."""
        if symbol not in self.instrument_meta:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "UNKNOWN_SYMBOL", "message": f"Unknown instrument {symbol}"},
            )
        meta = self.instrument_meta[symbol]
        expected_curr = meta["currency"]

        with self._lock, transaction_scope(self.session_factory, immediate_lock=True) as session:
            inst_row = session.get(InstrumentModel, meta["instrument_id"])
            if inst_row is not None and inst_row.is_halted:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "code": "INSTRUMENT_HALTED",
                        "message": f"Trading in {symbol} is currently halted by admin",
                    },
                )
            # Resolve & enforce ownership on account
            if account_id is not None:
                acct_row = session.get(AccountModel, account_id)
            else:
                acct_row = session.scalars(
                    select(AccountModel).where(
                        AccountModel.participant_id == participant_id,
                        AccountModel.currency == expected_curr,
                    )
                ).first()
            if acct_row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"code": "ACCOUNT_NOT_FOUND", "message": "Matching account not found"},
                )
            owner_part = session.get(ParticipantModel, acct_row.participant_id)
            if user.role != "ADMIN" and (owner_part is None or owner_part.user_id != user.id):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "FORBIDDEN", "message": "Account ownership check failed"},
                )
            if acct_row.currency != expected_curr:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "code": "CURRENCY_MISMATCH",
                        "message": f"{symbol} requires a {expected_curr} account",
                    },
                )

            # Check DB-level idempotency first
            if idempotency_key is not None:
                dup = session.scalars(
                    select(OrderModel).where(
                        OrderModel.participant_id == acct_row.participant_id,
                        OrderModel.idempotency_key == idempotency_key,
                    )
                ).first()
                if dup is not None:
                    return dup, GatewayOrderResult(
                        accepted=dup.status != OrderStatus.REJECTED.value,
                        order_id=dup.id,
                        risk_check=self.risk_engine.check_pre_trade(
                            account=self.account_manager.get_account(acct_row.id),
                            symbol=symbol,
                            side=side,
                            order_type=order_type,
                            qty=Decimal("1"),
                            limit_price=price or self.current_mark_prices()[symbol],
                            reference_price=self.current_mark_prices()[symbol],
                            mark_prices=self.current_mark_prices(),
                            rules=self.rules_by_symbol[symbol],
                            timestamp_ns=0,
                        ),
                    )

            order_id = f"ord-{uuid.uuid4().hex[:14]}"
            marks = self.current_mark_prices()
            ts_ns = int(datetime.now(UTC).timestamp() * 1_000_000_000)

            gw_res = self.gateway.submit_order(
                order_id=order_id,
                account_id=acct_row.id,
                symbol=symbol,
                side=side,
                order_type=order_type,
                qty=qty,
                limit_price=price,
                stop_price=stop_price,
                display_qty=display_qty,
                tif=tif,
                stp_policy=stp_policy,
                idempotency_key=idempotency_key,
                mark_prices=marks,
                timestamp_ns=ts_ns,
            )

            if not gw_res.accepted and gw_res.command_result is None:
                # Blocked by pre-trade risk engine
                r_ev = gw_res.risk_check.risk_event
                if r_ev is not None:
                    session.add(
                        RiskEventModel(
                            id=r_ev.event_id,
                            account_id=acct_row.id,
                            participant_id=acct_row.participant_id,
                            instrument_id=meta["instrument_id"],
                            rule_name=r_ev.rule_name,
                            severity=r_ev.severity.value,
                            action_taken=r_ev.action_taken,
                            details_json=json.dumps({"message": r_ev.message}),
                        )
                    )
                write_audit_log(
                    session=session,
                    actor_user_id=user.id,
                    action="ORDER_BLOCKED_RISK",
                    resource_type="order",
                    resource_id=order_id,
                    outcome="BLOCKED",
                    ip_address=ip_address,
                    metadata={"rule": gw_res.risk_check.rule_name},
                )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "code": f"RISK_{gw_res.risk_check.rule_name}",
                        "message": gw_res.risk_check.reason or "Blocked by pre-trade risk",
                    },
                )

            assert gw_res.command_result is not None
            eng_order = self.matching_engine.get_order(order_id)
            rules = self.rules_by_symbol[symbol]
            filled_dec = rules.lots_to_qty(eng_order.filled_qty) if eng_order else Decimal("0")
            seq_num = eng_order.sequence_number if eng_order else 0

            ord_row = OrderModel(
                id=order_id,
                idempotency_key=idempotency_key,
                participant_id=acct_row.participant_id,
                account_id=acct_row.id,
                instrument_id=meta["instrument_id"],
                side=side.value,
                order_type=order_type.value,
                tif=tif.value,
                status=gw_res.command_result.status,
                price=price,
                stop_price=stop_price,
                qty=qty,
                display_qty=display_qty,
                filled_qty=filled_dec,
                sequence_number=seq_num,
            )
            session.add(ord_row)
            session.flush()

            self._persist_command_effects(
                session=session,
                symbol=symbol,
                instrument_id=meta["instrument_id"],
                gw_res=gw_res,
            )
            write_audit_log(
                session=session,
                actor_user_id=user.id,
                action="ORDER_SUBMIT",
                resource_type="order",
                resource_id=order_id,
                outcome=gw_res.command_result.status,
                ip_address=ip_address,
                metadata={"symbol": symbol, "side": side.value, "qty": str(qty)},
            )
            return ord_row, gw_res

    def _persist_command_effects(
        self,
        *,
        session: Session,
        symbol: str,
        instrument_id: str,
        gw_res: GatewayOrderResult,
    ) -> None:
        """Persist engine events, trades, orders, accounts, positions, and ledger entries."""
        assert gw_res.command_result is not None
        rules = self.rules_by_symbol[symbol]

        # Ensure any participating maker/taker orders exist in DB and sync their statuses
        touched_accounts: set[str] = set()
        for ev in gw_res.command_result.events:
            session.add(
                OrderBookEventModel(
                    id=ev.event_id,
                    stream_id=symbol,
                    sequence_number=ev.sequence_number,
                    instrument_id=instrument_id,
                    event_type=ev.event_type.value,
                    entity_id=ev.related_order_ids[0] if ev.related_order_ids else symbol,
                    related_order_ids_json=json.dumps(list(ev.related_order_ids)),
                    payload_json=json.dumps(ev.payload),
                    timestamp_ns=ev.timestamp_ns,
                )
            )
            if ev.event_type is EventType.TRADE:
                maker_oid = str(ev.payload["maker_order_id"])
                taker_oid = str(ev.payload["taker_order_id"])
                for oid in (maker_oid, taker_oid):
                    eng_o = self.matching_engine.get_order(oid)
                    if eng_o is not None:
                        db_o = session.get(OrderModel, oid)
                        if db_o is None:
                            # Resting simulated agent order not yet in DB
                            acct_id = self.gateway._order_accounts.get(oid, "acct-mm-usd")
                            db_o = OrderModel(
                                id=oid,
                                participant_id=eng_o.participant_id,
                                account_id=acct_id,
                                instrument_id=instrument_id,
                                side=eng_o.side.value,
                                order_type=eng_o.order_type.value,
                                tif=eng_o.tif.value,
                                status=eng_o.status.value,
                                price=(
                                    rules.ticks_to_price(eng_o.price)
                                    if eng_o.price is not None
                                    else None
                                ),
                                stop_price=None,
                                qty=rules.lots_to_qty(eng_o.original_qty),
                                filled_qty=rules.lots_to_qty(eng_o.filled_qty),
                                sequence_number=eng_o.sequence_number,
                            )
                            session.add(db_o)
                        else:
                            db_o.status = eng_o.status.value
                            db_o.filled_qty = rules.lots_to_qty(eng_o.filled_qty)
                session.flush()
                t_px = rules.ticks_to_price(int(ev.payload["price"]))
                t_qty = rules.lots_to_qty(int(ev.payload["qty"]))
                maker_fee, _ = rules.compute_fee_and_rebate(t_px * t_qty, is_maker=True)
                taker_fee, _ = rules.compute_fee_and_rebate(t_px * t_qty, is_maker=False)
                session.add(
                    TradeModel(
                        id=str(ev.payload["trade_id"]),
                        instrument_id=instrument_id,
                        maker_order_id=maker_oid,
                        taker_order_id=taker_oid,
                        buyer_participant_id=str(ev.payload["buyer_participant_id"]),
                        seller_participant_id=str(ev.payload["seller_participant_id"]),
                        price=t_px,
                        qty=t_qty,
                        maker_fee=maker_fee,
                        taker_fee=taker_fee,
                        sequence_number=ev.sequence_number,
                    )
                )

        # Sync touched accounts, positions, and new ledger entries
        for rec in gw_res.settled_trades:
            touched_accounts.add(rec.account_id)
        if gw_res.order_id in self.gateway._order_accounts:
            touched_accounts.add(self.gateway._order_accounts[gw_res.order_id])

        for acct_id in touched_accounts:
            acct = self.account_manager.get_account(acct_id)
            db_acct = session.get(AccountModel, acct_id)
            if db_acct is not None:
                db_acct.cash_balance = acct.cash_balance
                db_acct.reserved_cash = acct.reserved_cash
            pos = acct.get_position(symbol)
            db_pos = session.scalars(
                select(PositionModel).where(
                    PositionModel.account_id == acct_id,
                    PositionModel.instrument_id == instrument_id,
                )
            ).first()
            if db_pos is None:
                session.add(
                    PositionModel(
                        id=f"pos-{uuid.uuid4().hex[:12]}",
                        account_id=acct_id,
                        instrument_id=instrument_id,
                        qty=pos.qty,
                        reserved_qty=pos.reserved_qty,
                        avg_cost=pos.avg_cost,
                        realized_pnl=pos.realized_pnl,
                    )
                )
            else:
                db_pos.qty = pos.qty
                db_pos.reserved_qty = pos.reserved_qty
                db_pos.avg_cost = pos.avg_cost
                db_pos.realized_pnl = pos.realized_pnl

            existing_ids = set(
                session.scalars(
                    select(LedgerEntryModel.id).where(LedgerEntryModel.account_id == acct_id)
                ).all()
            )
            for le in self.account_manager.ledger.entries_for_account(acct_id):
                if le.entry_id not in existing_ids:
                    session.add(
                        LedgerEntryModel(
                            id=le.entry_id,
                            tx_group_id=le.tx_group_id,
                            account_id=le.account_id,
                            entry_type=le.entry_type.value,
                            ledger_account=le.ledger_account.value,
                            debit=le.debit,
                            credit=le.credit,
                            currency=le.currency,
                            reference_id=le.reference_id,
                        )
                    )

    def cancel_user_order(
        self,
        *,
        user: UserModel,
        order_id: str,
        ip_address: str,
    ) -> OrderModel:
        """Cancel an active order (with strict ownership enforcement) and release reserves."""
        with self._lock, transaction_scope(self.session_factory, immediate_lock=True) as session:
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
                    detail={"code": "FORBIDDEN", "message": "Not authorized to cancel this order"},
                )
            inst = session.get(InstrumentModel, ord_row.instrument_id)
            assert inst is not None
            cmd_res = self.gateway.cancel_order(
                account_id=ord_row.account_id,
                symbol=inst.symbol,
                order_id=order_id,
            )
            if cmd_res.reject_reason:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"code": "CANCEL_REJECTED", "message": cmd_res.reject_reason},
                )
            ord_row.status = cmd_res.status

            # Sync account cash/reserved cash and ledger release
            acct = self.account_manager.get_account(ord_row.account_id)
            db_acct = session.get(AccountModel, ord_row.account_id)
            if db_acct is not None:
                db_acct.cash_balance = acct.cash_balance
                db_acct.reserved_cash = acct.reserved_cash
            existing_ids = set(
                session.scalars(
                    select(LedgerEntryModel.id).where(
                        LedgerEntryModel.account_id == ord_row.account_id
                    )
                ).all()
            )
            for le in self.account_manager.ledger.entries_for_account(ord_row.account_id):
                if le.entry_id not in existing_ids:
                    session.add(
                        LedgerEntryModel(
                            id=le.entry_id,
                            tx_group_id=le.tx_group_id,
                            account_id=le.account_id,
                            entry_type=le.entry_type.value,
                            ledger_account=le.ledger_account.value,
                            debit=le.debit,
                            credit=le.credit,
                            currency=le.currency,
                            reference_id=le.reference_id,
                        )
                    )
            write_audit_log(
                session=session,
                actor_user_id=user.id,
                action="ORDER_CANCEL",
                resource_type="order",
                resource_id=order_id,
                outcome=ord_row.status,
                ip_address=ip_address,
            )
            return ord_row

    def amend_user_order(
        self,
        *,
        user: UserModel,
        order_id: str,
        new_price: Decimal | None,
        new_qty: Decimal | None,
        ip_address: str,
    ) -> OrderModel:
        """Amend an active order with strict ownership check."""
        with self._lock, transaction_scope(self.session_factory, immediate_lock=True) as session:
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
                    detail={"code": "FORBIDDEN", "message": "Not authorized to amend this order"},
                )
            inst = session.get(InstrumentModel, ord_row.instrument_id)
            assert inst is not None
            rules = self.rules_by_symbol[inst.symbol]
            ticks = rules.price_to_ticks(new_price) if new_price is not None else None
            lots = rules.qty_to_lots(new_qty) if new_qty is not None else None
            cmd_res = self.matching_engine.amend_order(
                symbol=inst.symbol,
                order_id=order_id,
                new_price=ticks,
                new_qty=lots,
                participant_id=ord_row.participant_id,
            )
            if cmd_res.reject_reason:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"code": "AMEND_REJECTED", "message": cmd_res.reject_reason},
                )
            if new_price is not None:
                ord_row.price = new_price
            if new_qty is not None:
                ord_row.qty = new_qty
            ord_row.status = cmd_res.status
            write_audit_log(
                session=session,
                actor_user_id=user.id,
                action="ORDER_AMEND",
                resource_type="order",
                resource_id=order_id,
                outcome=ord_row.status,
                ip_address=ip_address,
            )
            return ord_row

    def step_simulation_once(self) -> list[dict[str, Any]]:
        """Advance live market simulation by 1 step and return broadcast payloads."""
        broadcasts: list[dict[str, Any]] = []
        with self._lock, transaction_scope(self.session_factory) as session:
            assert self._fundamentals is not None
            shocks = self._scenario_ctrl.step(self.sim_step_count)
            regime = self._scenario_ctrl.current_regime
            for sh in shocks:
                if sh.fundamental_jump != 0.0:
                    for sym in self.instrument_meta:
                        self._fundamentals.apply_shock(sym, sh.fundamental_jump)
            fund_vals = self._fundamentals.step(
                1.0 / (252.0 * 390.0), vol_multiplier=regime.vol_multiplier
            )
            self.sim_step_count += 1
            sim_ns = int(datetime.now(UTC).timestamp() * 1_000_000_000)

            quotes = {s: self.matching_engine.get_l1(s) for s in self.instrument_meta}
            marks = self.current_mark_prices()

            for agent in self._sim_agents:
                acct = self.account_manager.get_account(agent.account_id)
                acct_syms = list(self._sim_active_orders[agent.account_id].keys())
                positions = {s: acct.get_position(s).qty for s in acct_syms}
                active_map = self._sim_active_orders[agent.account_id]
                for s in acct_syms:
                    active_map[s] = [
                        oid
                        for oid in active_map[s]
                        if (o := self.matching_engine.get_order(oid)) is not None and o.is_active
                    ]
                obs = MarketObservation(
                    step_idx=self.sim_step_count,
                    total_steps=5000,
                    sim_time_ns=sim_ns,
                    dt_years=1.0 / (252.0 * 390.0),
                    quotes={s: quotes[s] for s in acct_syms},
                    tick_sizes={s: self.rules_by_symbol[s].tick_size for s in acct_syms},
                    positions=positions,
                    active_order_ids={s: tuple(active_map[s]) for s in acct_syms},
                    regime=regime,
                    fundamentals=fund_vals,
                )
                order_intents, cancel_intents = agent.on_step(obs)
                for ci in cancel_intents:
                    o = self.matching_engine.get_order(ci.order_id)
                    if o is not None and o.is_active:
                        self.gateway.cancel_order(
                            account_id=agent.account_id,
                            symbol=ci.symbol,
                            order_id=ci.order_id,
                            timestamp_ns=sim_ns,
                        )
                for oi in order_intents:
                    self._sim_order_seq += 1
                    oid = f"sim-{self.sim_run_id[:6]}-{self._sim_order_seq}"
                    res = self.gateway.submit_order(
                        order_id=oid,
                        account_id=agent.account_id,
                        symbol=oi.symbol,
                        side=oi.side,
                        order_type=oi.order_type,
                        qty=oi.qty,
                        limit_price=oi.limit_price,
                        tif=oi.tif,
                        mark_prices=marks,
                        timestamp_ns=sim_ns,
                    )
                    if res.accepted and res.command_result is not None:
                        eng_o = self.matching_engine.get_order(oid)
                        if eng_o is not None and eng_o.is_active:
                            active_map[oi.symbol].append(oid)
                        if res.settled_trades:
                            self._persist_command_effects(
                                session=session,
                                symbol=oi.symbol,
                                instrument_id=self.instrument_meta[oi.symbol]["instrument_id"],
                                gw_res=res,
                            )

            self._sim_event_seq += 1
            session.add(
                SimulationEventModel(
                    id=f"sevt-{self.sim_run_id[:8]}-{self._sim_event_seq}",
                    sim_run_id=self.sim_run_id,
                    sequence_number=self._sim_event_seq,
                    event_type="SIM_STEP",
                    seed=self.sim_seed,
                    payload_json=json.dumps(
                        {"step": self.sim_step_count, "regime": regime.regime_name}
                    ),
                )
            )

            # Prepare L2 & L1 WebSocket snapshots for changed/all symbols
            for sym in self.instrument_meta:
                broadcasts.append({"symbol": sym, "book": self.build_l2_payload(sym)})
        return broadcasts

    def build_l2_payload(self, symbol: str, depth: int = 20) -> dict[str, Any]:
        """Build JSON-serializable L2 book payload for REST and WebSockets."""
        rules = self.rules_by_symbol[symbol]
        l2 = self.matching_engine.get_l2(symbol, depth=depth)
        l1 = self.matching_engine.get_l1(symbol)
        return {
            "type": "book_l2",
            "symbol": symbol,
            "data_source": "SIMULATED",
            "bids": [
                {
                    "price": str(rules.ticks_to_price(lvl.price)),
                    "qty": str(rules.lots_to_qty(lvl.qty)),
                    "order_count": lvl.order_count,
                }
                for lvl in l2.bids
            ],
            "asks": [
                {
                    "price": str(rules.ticks_to_price(lvl.price)),
                    "qty": str(rules.lots_to_qty(lvl.qty)),
                    "order_count": lvl.order_count,
                }
                for lvl in l2.asks
            ],
            "last_trade_price": (
                str(rules.ticks_to_price(l1.last_trade_price))
                if l1.last_trade_price is not None
                else None
            ),
            "sequence_number": l2.sequence_number,
            "timestamp_ns": l2.timestamp_ns,
        }

    def build_l3_payload(self, symbol: str, depth: int = 50) -> dict[str, Any]:
        """Build JSON-serializable L3 order-by-order queue snapshot."""
        rules = self.rules_by_symbol[symbol]
        l3 = self.matching_engine.get_l3(symbol, depth=depth)
        l1 = self.matching_engine.get_l1(symbol)
        return {
            "type": "book_l3",
            "symbol": symbol,
            "data_source": "SIMULATED",
            "bids": [
                {
                    "order_id": o.order_id,
                    "participant_id": o.participant_id,
                    "price": str(rules.ticks_to_price(o.price)),
                    "visible_qty": str(rules.lots_to_qty(o.visible_qty)),
                    "sequence_number": o.sequence_number,
                }
                for o in l3.bids
            ],
            "asks": [
                {
                    "order_id": o.order_id,
                    "participant_id": o.participant_id,
                    "price": str(rules.ticks_to_price(o.price)),
                    "visible_qty": str(rules.lots_to_qty(o.visible_qty)),
                    "sequence_number": o.sequence_number,
                }
                for o in l3.asks
            ],
            "last_trade_price": (
                str(rules.ticks_to_price(l1.last_trade_price))
                if l1.last_trade_price is not None
                else None
            ),
            "sequence_number": l3.sequence_number,
            "timestamp_ns": l3.timestamp_ns,
        }

    async def broadcast_updates(self, broadcasts: list[dict[str, Any]]) -> None:
        """Push market snapshots over WebSocketHub."""
        for item in broadcasts:
            await self.ws_hub.broadcast_market(item["symbol"], item["book"])

    async def background_sim_loop(self) -> None:
        """Async background loop advancing simulation when sim_running is True."""
        try:
            while True:
                if self.sim_running:
                    broadcasts = self.step_simulation_once()
                    await self.broadcast_updates(broadcasts)
                    await asyncio.sleep(max(0.08, 1.0 / max(0.25, self.sim_speed)))
                else:
                    await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            return
