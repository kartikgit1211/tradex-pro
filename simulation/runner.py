"""Deterministic multi-asset agent-based market simulator."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import numpy as np
from numpy.typing import NDArray

from accounts.account import AccountManager
from accounts.types import ExchangeRules
from agents.base import AgentCancelIntent, AgentOrderIntent, BaseAgent, MarketObservation
from agents.traders import (
    AvellanedaStoikovMarketMaker,
    ExecutionAlgoKind,
    InformedTraderAgent,
    InstitutionalExecutionAgent,
    MeanReversionTraderAgent,
    MomentumTraderAgent,
    NoiseTraderAgent,
)
from engine.events import EventType
from engine.matching import MatchingEngine
from engine.types import OrderStatus, OrderType, Side, STPPolicy, TimeInForce
from risk.gateway import OrderRiskGateway
from risk.limits import RiskEngine, RiskLimits
from simulation.auctions import (
    AuctionOrder,
    ExchangeSessionController,
    HaltRuleConfig,
    MarketSessionState,
)
from simulation.latency import DelayedOrderScheduler, LatencyProfile
from simulation.models import (
    CorrelatedFundamentalEngine,
    FundamentalModelType,
    GBMParams,
    HestonParams,
    MertonParams,
)
from simulation.scenarios import ScenarioController, ScenarioKind

DEFAULT_SYMBOLS_5 = ["AAPL", "MSFT", "NVDA", "TSLA", "JPM"]
DEFAULT_SYMBOLS_10 = [
    "RELIANCE",
    "TCS",
    "INFY",
    "HDFCBANK",
    "SBIN",
    "AAPL",
    "MSFT",
    "NVDA",
    "TSLA",
    "JPM",
]


@dataclass(frozen=True, slots=True)
class SymbolSpec:
    """Configuration for one simulated symbol."""

    symbol: str
    initial_price: float = 100.0
    tick_size: Decimal = Decimal("0.05")
    lot_size: Decimal = Decimal("1")


@dataclass(slots=True)
class SimulationConfig:
    """Full reproducible configuration for a market simulation run."""

    symbols: list[SymbolSpec] = field(
        default_factory=lambda: [
            SymbolSpec(s, 100.0 + i * 20.0) for i, s in enumerate(DEFAULT_SYMBOLS_5)
        ]
    )
    n_steps: int = 200
    dt_years: float = 1.0 / (252.0 * 390.0)  # 1-minute steps
    step_ns: int = 60_000_000_000  # 60s logical step
    seed: int = 42
    model_type: FundamentalModelType = FundamentalModelType.HESTON
    correlation_matrix: NDArray[np.float64] | None = None
    gbm_params: GBMParams = field(default_factory=GBMParams)
    heston_params: HestonParams = field(default_factory=HestonParams)
    merton_params: MertonParams = field(default_factory=MertonParams)
    scenario: ScenarioKind = ScenarioKind.NORMAL
    latency_profile: LatencyProfile = field(
        default_factory=lambda: LatencyProfile(
            participant_delay_ns=200_000,
            network_delay_ns=1_000_000,
            exchange_delay_ns=100_000,
            jitter_ns=100_000,
        )
    )
    halt_rules: HaltRuleConfig = field(default_factory=HaltRuleConfig)
    enable_auctions: bool = True
    n_noise_traders: int = 3
    n_market_makers: int = 2
    n_momentum_traders: int = 1
    n_mean_rev_traders: int = 1
    n_informed_traders: int = 1
    include_institutional_algo: bool = True
    institutional_algo: ExecutionAlgoKind = ExecutionAlgoKind.IMPLEMENTATION_SHORTFALL

    def __post_init__(self) -> None:
        if not (5 <= len(self.symbols) <= 20):
            raise ValueError(
                f"Simulation supports 5 to 20 configurable symbols; got {len(self.symbols)}"
            )
        if self.n_steps < 10:
            raise ValueError("n_steps must be at least 10")


@dataclass(frozen=True, slots=True)
class StepSnapshot:
    """Recorded per-step market microstructure state for analytics and stylized facts."""

    step_idx: int
    sim_time_ns: int
    regime_name: str
    fundamentals: dict[str, float]
    mid_prices: dict[str, float]
    spreads: dict[str, float]
    step_volumes: dict[str, int]
    session_phases: dict[str, str]


@dataclass(frozen=True, slots=True)
class TradeRecord:
    """Executed trade captured from MatchingEngine or call auction."""

    step_idx: int
    symbol: str
    price: float
    qty: int
    buyer_id: str
    seller_id: str
    source: str  # CONTINUOUS | OPENING_AUCTION | REOPEN_AUCTION | CLOSING_AUCTION


@dataclass(frozen=True, slots=True)
class SimulationEventRecord:
    """Lifecycle, shock, halt, or auction event emitted during simulation."""

    sequence_number: int
    step_idx: int
    timestamp_ns: int
    event_type: str
    symbol: str | None
    payload: dict[str, Any]


@dataclass(slots=True)
class SimulationResult:
    """Complete deterministic output of a MarketSimulator run."""

    seed: int
    symbols: tuple[str, ...]
    step_snapshots: tuple[StepSnapshot, ...]
    trades: tuple[TradeRecord, ...]
    simulation_events: tuple[SimulationEventRecord, ...]
    matching_engine: MatchingEngine
    account_manager: AccountManager
    replay_hash: str
    data_source_label: str = "SIMULATED"


@dataclass(frozen=True, slots=True)
class _ScheduledIntent:
    account_id: str
    participant_id: str
    intent: AgentOrderIntent


class MarketSimulator:
    """Orchestrates correlated fundamentals, agents, latency, auctions, halts, and matching."""

    def __init__(self, config: SimulationConfig) -> None:
        self.config = config
        self.symbol_names = [s.symbol for s in config.symbols]
        self.rules_by_symbol: dict[str, ExchangeRules] = {
            s.symbol: ExchangeRules(
                exchange_code="SIMX",
                tick_size=s.tick_size,
                lot_size=s.lot_size,
                maker_fee_bps=Decimal("0"),
                taker_fee_bps=Decimal("2"),
                maker_rebate_bps=Decimal("0"),
            )
            for s in config.symbols
        }
        self.tick_sizes: dict[str, Decimal] = {s.symbol: s.tick_size for s in config.symbols}
        self.matching_engine = MatchingEngine(
            default_stp_policy=STPPolicy.CANCEL_NEWEST,
            deterministic=True,
        )
        self.account_manager = AccountManager()
        self.risk_engine = RiskEngine(
            admin_max_limits=RiskLimits(
                max_order_qty=Decimal("10000"),
                max_order_notional=Decimal("10000000"),
                max_position_qty=Decimal("100000"),
                max_gross_exposure=Decimal("100000000"),
                price_band_pct=Decimal("0.40"),
                max_orders_per_window=10000,
                allow_short=True,
            )
        )
        self.gateway = OrderRiskGateway(
            matching_engine=self.matching_engine,
            account_manager=self.account_manager,
            risk_engine=self.risk_engine,
            rules_by_symbol=self.rules_by_symbol,
        )
        for spec in config.symbols:
            self.gateway.register_symbol(spec.symbol, self.rules_by_symbol[spec.symbol])

        self.fundamentals = CorrelatedFundamentalEngine(
            symbols=self.symbol_names,
            initial_values={s.symbol: s.initial_price for s in config.symbols},
            model_type=config.model_type,
            correlation_matrix=config.correlation_matrix,
            gbm_params=config.gbm_params,
            heston_params=config.heston_params,
            merton_params=config.merton_params,
            seed=config.seed,
        )
        self.scenario_ctrl = ScenarioController(config.scenario, total_steps=config.n_steps)
        self.session_ctrl = ExchangeSessionController(self.symbol_names, rules=config.halt_rules)
        self.scheduler: DelayedOrderScheduler[_ScheduledIntent] = DelayedOrderScheduler(
            seed=config.seed + 7
        )

        self.agents: list[BaseAgent] = []
        self._agent_active_orders: dict[str, dict[str, list[str]]] = {}
        self._order_seq = 0
        self._sim_events: list[SimulationEventRecord] = []
        self._sim_event_seq = 0
        self._trades: list[TradeRecord] = []
        self._init_agents_and_accounts()

    def _init_agents_and_accounts(self) -> None:
        seed_base = self.config.seed * 100

        def _make_acct(agent_id: str) -> str:
            acct_id = f"acct-{agent_id}"
            self.account_manager.create_account(
                account_id=acct_id,
                participant_id=agent_id,
                currency="USD",
                initial_cash=Decimal("10000000"),
                is_margin_enabled=True,
                initial_margin_ratio=Decimal("0.20"),
                maintenance_margin_ratio=Decimal("0.10"),
            )
            self._agent_active_orders[acct_id] = {s: [] for s in self.symbol_names}
            return acct_id

        for i in range(self.config.n_market_makers):
            aid = f"mm-{i}"
            self.agents.append(
                AvellanedaStoikovMarketMaker(
                    agent_id=aid,
                    account_id=_make_acct(aid),
                    symbols=self.symbol_names,
                    seed=seed_base + 10 + i,
                )
            )
        for i in range(self.config.n_noise_traders):
            aid = f"noise-{i}"
            self.agents.append(
                NoiseTraderAgent(
                    agent_id=aid,
                    account_id=_make_acct(aid),
                    symbols=self.symbol_names,
                    arrival_mode="HAWKES" if i % 2 == 0 else "POISSON",
                    seed=seed_base + 30 + i,
                )
            )
        for i in range(self.config.n_momentum_traders):
            aid = f"mom-{i}"
            self.agents.append(
                MomentumTraderAgent(
                    agent_id=aid,
                    account_id=_make_acct(aid),
                    symbols=self.symbol_names,
                    seed=seed_base + 50 + i,
                )
            )
        for i in range(self.config.n_mean_rev_traders):
            aid = f"mr-{i}"
            self.agents.append(
                MeanReversionTraderAgent(
                    agent_id=aid,
                    account_id=_make_acct(aid),
                    symbols=self.symbol_names,
                    seed=seed_base + 70 + i,
                )
            )
        for i in range(self.config.n_informed_traders):
            aid = f"inf-{i}"
            self.agents.append(
                InformedTraderAgent(
                    agent_id=aid,
                    account_id=_make_acct(aid),
                    symbols=self.symbol_names,
                    seed=seed_base + 90 + i,
                )
            )
        if self.config.include_institutional_algo:
            aid = "inst-0"
            self.agents.append(
                InstitutionalExecutionAgent(
                    agent_id=aid,
                    account_id=_make_acct(aid),
                    symbol=self.symbol_names[0],
                    side=Side.BUY,
                    total_qty=120,
                    start_step=max(5, self.config.n_steps // 4),
                    end_step=max(10, int(self.config.n_steps * 0.75)),
                    algo=self.config.institutional_algo,
                    seed=seed_base + 110,
                )
            )

    def _emit_sim_event(
        self, step_idx: int, ts_ns: int, etype: str, symbol: str | None, payload: dict[str, Any]
    ) -> None:
        self._sim_event_seq += 1
        self._sim_events.append(
            SimulationEventRecord(
                sequence_number=self._sim_event_seq,
                step_idx=step_idx,
                timestamp_ns=ts_ns,
                event_type=etype,
                symbol=symbol,
                payload=payload,
            )
        )

    def _seed_initial_liquidity_via_engine(self, ts_ns: int) -> None:
        """Seed initial two-sided quotes via MatchingEngine & optional Opening Auction."""
        init_acct = "acct-seed-lp"
        self.account_manager.create_account(
            account_id=init_acct,
            participant_id="seed-lp",
            currency="USD",
            initial_cash=Decimal("50000000"),
            is_margin_enabled=True,
            initial_margin_ratio=Decimal("0.20"),
            maintenance_margin_ratio=Decimal("0.10"),
        )
        for spec in self.config.symbols:
            rules = self.rules_by_symbol[spec.symbol]
            ref_dec = Decimal(str(spec.initial_price)).quantize(rules.tick_size)
            ref_ticks = rules.price_to_ticks(ref_dec)
            self.session_ctrl.set_initial_reference(spec.symbol, ref_ticks)

            if self.config.enable_auctions:
                # Opening auction crossing orders + resting depth
                self._order_seq += 1
                self.session_ctrl.buffer_auction_order(
                    AuctionOrder(
                        order_id=f"auc-b-{self._order_seq}",
                        account_id=init_acct,
                        participant_id="seed-lp",
                        symbol=spec.symbol,
                        side=Side.BUY,
                        order_type=OrderType.LIMIT,
                        qty=20,
                        price=ref_ticks,
                        tif=TimeInForce.GTC,
                        sequence_number=self._order_seq,
                    )
                )
                self._order_seq += 1
                self.session_ctrl.buffer_auction_order(
                    AuctionOrder(
                        order_id=f"auc-s-{self._order_seq}",
                        account_id="acct-mm-0",
                        participant_id="mm-0",
                        symbol=spec.symbol,
                        side=Side.SELL,
                        order_type=OrderType.LIMIT,
                        qty=20,
                        price=ref_ticks,
                        tif=TimeInForce.GTC,
                        sequence_number=self._order_seq,
                    )
                )
                res = self.session_ctrl.clear_auction(
                    spec.symbol, target_next_phase=MarketSessionState.CONTINUOUS
                )
                self._settle_auction_clear(res, step_idx=0, ts_ns=ts_ns, phase="OPENING_AUCTION")
            else:
                self.session_ctrl.sessions[spec.symbol].phase = MarketSessionState.CONTINUOUS

            # Submit resting multi-level book quotes strictly through MatchingEngine
            for lvl in range(1, 4):
                bid_px = ref_dec - Decimal(lvl) * rules.tick_size
                ask_px = ref_dec + Decimal(lvl) * rules.tick_size
                for side, px in ((Side.BUY, bid_px), (Side.SELL, ask_px)):
                    if px <= Decimal("0"):
                        continue
                    self._order_seq += 1
                    self.gateway.submit_order(
                        order_id=f"seed-{self._order_seq}",
                        account_id=init_acct,
                        symbol=spec.symbol,
                        side=side,
                        order_type=OrderType.LIMIT,
                        qty=Decimal("25"),
                        limit_price=px,
                        tif=TimeInForce.GTC,
                        mark_prices={spec.symbol: ref_dec},
                        timestamp_ns=ts_ns,
                    )

    def _settle_auction_clear(
        self,
        res: Any,
        *,
        step_idx: int,
        ts_ns: int,
        phase: str,
    ) -> None:
        rules = self.rules_by_symbol[res.symbol]
        if res.clearing_price is not None:
            px_dec = rules.ticks_to_price(res.clearing_price)
            for idx, fill in enumerate(res.fills):
                q_dec = rules.lots_to_qty(fill.qty)
                tid = f"auc-{step_idx}-{res.symbol}-{idx}"
                self.account_manager.settle_fill(
                    account_id=fill.buyer_account_id,
                    trade_id=tid,
                    order_id=fill.buy_order_id,
                    symbol=res.symbol,
                    side=Side.BUY,
                    fill_qty=q_dec,
                    fill_price=px_dec,
                    is_maker=True,
                    rules=rules,
                    order_completed=True,
                    timestamp_ns=ts_ns,
                )
                self.account_manager.settle_fill(
                    account_id=fill.seller_account_id,
                    trade_id=tid,
                    order_id=fill.sell_order_id,
                    symbol=res.symbol,
                    side=Side.SELL,
                    fill_qty=q_dec,
                    fill_price=px_dec,
                    is_maker=True,
                    rules=rules,
                    order_completed=True,
                    timestamp_ns=ts_ns,
                )
                self._trades.append(
                    TradeRecord(
                        step_idx=step_idx,
                        symbol=res.symbol,
                        price=float(px_dec),
                        qty=fill.qty,
                        buyer_id=fill.buyer_account_id,
                        seller_id=fill.seller_account_id,
                        source=phase,
                    )
                )
            self._emit_sim_event(
                step_idx,
                ts_ns,
                "AUCTION_CLEARED",
                res.symbol,
                {
                    "phase": phase,
                    "clearing_price": str(px_dec),
                    "matched_volume": res.matched_volume,
                },
            )
        # Transfer unexecuted carryover limit orders into MatchingEngine
        for co in res.carryover_orders:
            if co.price is None:
                continue
            self._order_seq += 1
            self.gateway.submit_order(
                order_id=f"carry-{self._order_seq}",
                account_id=co.account_id,
                symbol=co.symbol,
                side=co.side,
                order_type=co.order_type,
                qty=rules.lots_to_qty(co.qty),
                limit_price=rules.ticks_to_price(co.price),
                tif=co.tif,
                timestamp_ns=ts_ns,
            )

    def run(self) -> SimulationResult:
        """Execute the configured simulation deterministically and return full results."""
        base_ts = 1_700_000_000_000_000_000
        self._seed_initial_liquidity_via_engine(base_ts)

        snapshots: list[StepSnapshot] = []
        for step_idx in range(self.config.n_steps):
            sim_ns = base_ts + (step_idx + 1) * self.config.step_ns
            shocks = self.scenario_ctrl.step(step_idx)
            regime = self.scenario_ctrl.current_regime

            for sh in shocks:
                if sh.fundamental_jump != 0.0:
                    targets = [sh.symbol] if sh.symbol else self.symbol_names
                    for sym in targets:
                        self.fundamentals.apply_shock(sym, sh.fundamental_jump)
                self._emit_sim_event(
                    step_idx,
                    sim_ns,
                    "SCENARIO_SHOCK",
                    sh.symbol,
                    {"shock_type": sh.shock_type, "jump": sh.fundamental_jump},
                )

            fund_vals = self.fundamentals.step(
                self.config.dt_years, vol_multiplier=regime.vol_multiplier
            )

            # Advance halt timers -> REOPEN_AUCTION -> clear back to CONTINUOUS
            for sym in self.session_ctrl.advance_halt_timers():
                res = self.session_ctrl.clear_auction(
                    sym, target_next_phase=MarketSessionState.CONTINUOUS
                )
                self._settle_auction_clear(
                    res, step_idx=step_idx, ts_ns=sim_ns, phase="REOPEN_AUCTION"
                )

            # Build observations & collect agent intents
            quotes = {s: self.matching_engine.get_l1(s) for s in self.symbol_names}
            mark_prices: dict[str, Decimal] = {}
            for s in self.symbol_names:
                q = quotes[s]
                ts = self.tick_sizes[s]
                if q.best_bid_price is not None and q.best_ask_price is not None:
                    mark_prices[s] = (
                        Decimal(q.best_bid_price + q.best_ask_price) / Decimal("2")
                    ) * ts
                elif q.last_trade_price is not None:
                    mark_prices[s] = Decimal(q.last_trade_price) * ts
                else:
                    mark_prices[s] = Decimal(str(round(fund_vals[s], 4)))

            for agent in self.agents:
                acct = self.account_manager.get_account(agent.account_id)
                positions = {s: acct.get_position(s).qty for s in self.symbol_names}
                # Prune completed/cancelled order IDs
                active_map = self._agent_active_orders[agent.account_id]
                for s in self.symbol_names:
                    active_map[s] = [
                        oid
                        for oid in active_map[s]
                        if (o := self.matching_engine.get_order(oid)) is not None and o.is_active
                    ]
                obs = MarketObservation(
                    step_idx=step_idx,
                    total_steps=self.config.n_steps,
                    sim_time_ns=sim_ns,
                    dt_years=self.config.dt_years,
                    quotes=quotes,
                    tick_sizes=self.tick_sizes,
                    positions=positions,
                    active_order_ids={s: tuple(active_map[s]) for s in self.symbol_names},
                    regime=regime,
                    fundamentals=fund_vals if isinstance(agent, InformedTraderAgent) else {},
                )
                order_intents, cancel_intents = agent.on_step(obs)
                for ci in cancel_intents:
                    self._handle_cancel(agent.account_id, ci, sim_ns)
                for oi in order_intents:
                    self.scheduler.schedule(
                        submit_ns=sim_ns,
                        profile=self.config.latency_profile,
                        payload=_ScheduledIntent(
                            account_id=agent.account_id,
                            participant_id=agent.agent_id,
                            intent=oi,
                        ),
                    )

            # Deliver ready latency-delayed orders up to end of this step
            step_vols: dict[str, int] = {s: 0 for s in self.symbol_names}
            ready = self.scheduler.pop_ready(sim_ns + self.config.step_ns - 1)
            for delivery_ns, env in ready:
                oi = env.intent
                sym_state = self.session_ctrl.sessions[oi.symbol]
                if sym_state.phase is not MarketSessionState.CONTINUOUS:
                    # Buffer limit/market into auction if in REOPEN/CLOSING/OPENING; skip if HALTED
                    if sym_state.phase in (
                        MarketSessionState.OPENING_AUCTION,
                        MarketSessionState.REOPEN_AUCTION,
                        MarketSessionState.CLOSING_AUCTION,
                    ):
                        self._order_seq += 1
                        rules = self.rules_by_symbol[oi.symbol]
                        px_ticks = (
                            rules.price_to_ticks(oi.limit_price)
                            if oi.limit_price is not None
                            else None
                        )
                        self.session_ctrl.buffer_auction_order(
                            AuctionOrder(
                                order_id=f"auc-{self._order_seq}",
                                account_id=env.account_id,
                                participant_id=env.participant_id,
                                symbol=oi.symbol,
                                side=oi.side,
                                order_type=oi.order_type,
                                qty=rules.qty_to_lots(oi.qty),
                                price=px_ticks,
                                tif=oi.tif,
                                sequence_number=self._order_seq,
                            )
                        )
                    continue

                self._order_seq += 1
                oid = f"sim-{self._order_seq}"
                gw_res = self.gateway.submit_order(
                    order_id=oid,
                    account_id=env.account_id,
                    symbol=oi.symbol,
                    side=oi.side,
                    order_type=oi.order_type,
                    qty=oi.qty,
                    limit_price=oi.limit_price,
                    tif=oi.tif,
                    mark_prices=mark_prices,
                    timestamp_ns=delivery_ns,
                )
                if gw_res.accepted and gw_res.command_result is not None:
                    ord_obj = self.matching_engine.get_order(oid)
                    if ord_obj is not None and ord_obj.is_active:
                        self._agent_active_orders[env.account_id][oi.symbol].append(oid)
                    for ev in gw_res.command_result.events:
                        if ev.event_type is EventType.TRADE:
                            rules = self.rules_by_symbol[oi.symbol]
                            t_ticks = int(ev.payload["price"])
                            t_qty = int(ev.payload["qty"])
                            t_px = float(rules.ticks_to_price(t_ticks))
                            step_vols[oi.symbol] += t_qty
                            self._trades.append(
                                TradeRecord(
                                    step_idx=step_idx,
                                    symbol=oi.symbol,
                                    price=t_px,
                                    qty=t_qty,
                                    buyer_id=str(ev.payload["buyer_participant_id"]),
                                    seller_id=str(ev.payload["seller_participant_id"]),
                                    source="CONTINUOUS",
                                )
                            )
                            halt_reason = self.session_ctrl.check_trade_price(oi.symbol, t_ticks)
                            if halt_reason is not None:
                                self._emit_sim_event(
                                    step_idx,
                                    delivery_ns,
                                    "TRADING_HALT",
                                    oi.symbol,
                                    {"reason": halt_reason, "trigger_price": t_px},
                                )

            # Record end-of-step market state
            mids: dict[str, float] = {}
            spreads: dict[str, float] = {}
            phases: dict[str, str] = {}
            for s in self.symbol_names:
                q = self.matching_engine.get_l1(s)
                ts_f = float(self.tick_sizes[s])
                if q.best_bid_price is not None and q.best_ask_price is not None:
                    mids[s] = 0.5 * (q.best_bid_price + q.best_ask_price) * ts_f
                    spreads[s] = (q.best_ask_price - q.best_bid_price) * ts_f
                elif q.last_trade_price is not None:
                    mids[s] = q.last_trade_price * ts_f
                    spreads[s] = float("nan")
                else:
                    mids[s] = fund_vals[s]
                    spreads[s] = float("nan")
                phases[s] = self.session_ctrl.sessions[s].phase.value

            snapshots.append(
                StepSnapshot(
                    step_idx=step_idx,
                    sim_time_ns=sim_ns,
                    regime_name=regime.regime_name,
                    fundamentals=dict(fund_vals),
                    mid_prices=mids,
                    spreads=spreads,
                    step_volumes=step_vols,
                    session_phases=phases,
                )
            )

        # Closing auction & DAY order expiration
        end_ns = base_ts + (self.config.n_steps + 1) * self.config.step_ns
        if self.config.enable_auctions:
            for s in self.symbol_names:
                self.session_ctrl.sessions[s].phase = MarketSessionState.CLOSING_AUCTION
                res = self.session_ctrl.clear_auction(
                    s, target_next_phase=MarketSessionState.CLOSED
                )
                self._settle_auction_clear(
                    res, step_idx=self.config.n_steps, ts_ns=end_ns, phase="CLOSING_AUCTION"
                )
                self.matching_engine.expire_day_orders(s)

        replay_hash = self._compute_replay_hash()
        return SimulationResult(
            seed=self.config.seed,
            symbols=tuple(self.symbol_names),
            step_snapshots=tuple(snapshots),
            trades=tuple(self._trades),
            simulation_events=tuple(self._sim_events),
            matching_engine=self.matching_engine,
            account_manager=self.account_manager,
            replay_hash=replay_hash,
        )

    def _handle_cancel(self, account_id: str, ci: AgentCancelIntent, ts_ns: int) -> None:
        ord_obj = self.matching_engine.get_order(ci.order_id)
        if ord_obj is not None and ord_obj.is_active:
            res = self.gateway.cancel_order(
                account_id=account_id,
                symbol=ci.symbol,
                order_id=ci.order_id,
                timestamp_ns=ts_ns,
            )
            if res.status == OrderStatus.CANCELLED.value:
                lst = self._agent_active_orders[account_id][ci.symbol]
                if ci.order_id in lst:
                    lst.remove(ci.order_id)

    def _compute_replay_hash(self) -> str:
        hasher = hashlib.sha256()
        for t in self._trades:
            hasher.update(
                json.dumps(
                    [t.step_idx, t.symbol, t.price, t.qty, t.buyer_id, t.seller_id, t.source],
                    separators=(",", ":"),
                ).encode("utf-8")
            )
        for ev in self.matching_engine.event_log:
            hasher.update(ev.to_json().encode("utf-8"))
        return hasher.hexdigest()
