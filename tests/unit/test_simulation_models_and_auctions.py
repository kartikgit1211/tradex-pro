"""Unit tests for stochastic models, Cholesky correlation, Hawkes, latency, auctions, and agents."""

from decimal import Decimal

import numpy as np
import pytest

from agents import (
    AvellanedaStoikovMarketMaker,
    ExecutionAlgoKind,
    InformedTraderAgent,
    InstitutionalExecutionAgent,
    MarketObservation,
    MeanReversionTraderAgent,
    MomentumTraderAgent,
    NoiseTraderAgent,
    compute_almgren_chriss_schedule,
)
from engine.events import L1Quote
from engine.types import OrderType, Side, TimeInForce
from simulation import (
    AuctionOrder,
    CorrelatedFundamentalEngine,
    DelayedOrderScheduler,
    ExchangeSessionController,
    FundamentalModelType,
    GBMParams,
    HaltRuleConfig,
    HawkesArrivalProcess,
    HestonParams,
    LatencyProfile,
    MarketRegimeState,
    MarketSessionState,
    MertonParams,
    PoissonArrivalProcess,
    build_default_correlation_matrix,
    solve_call_auction,
    validate_and_cholesky,
)


def test_cholesky_validation_and_empirical_correlation() -> None:
    # Invalid matrices must raise
    with pytest.raises(ValueError, match="symmetric"):
        validate_and_cholesky(np.array([[1.0, 0.5], [0.2, 1.0]]))
    with pytest.raises(ValueError, match="diagonal"):
        validate_and_cholesky(np.array([[0.9, 0.1], [0.1, 1.0]]))
    with pytest.raises(ValueError, match="positive definite"):
        validate_and_cholesky(np.array([[1.0, 0.99, 0.99], [0.99, 1.0, -0.99], [0.99, -0.99, 1.0]]))

    # Validate empirical correlation structure over 4,000 GBM steps for 5 symbols
    syms = ["S1", "S2", "S3", "S4", "S5"]
    target = np.array(
        [
            [1.0, 0.70, 0.40, 0.10, -0.20],
            [0.70, 1.0, 0.50, 0.15, -0.15],
            [0.40, 0.50, 1.0, 0.25, 0.00],
            [0.10, 0.15, 0.25, 1.0, 0.30],
            [-0.20, -0.15, 0.00, 0.30, 1.0],
        ],
        dtype=np.float64,
    )
    gen = CorrelatedFundamentalEngine(
        symbols=syms,
        initial_values={s: 100.0 for s in syms},
        model_type=FundamentalModelType.GBM,
        correlation_matrix=target,
        gbm_params=GBMParams(mu=0.0, sigma=0.20),
        seed=7,
    )
    paths = np.zeros((4001, 5), dtype=np.float64)
    paths[0] = gen.values.copy()
    for t in range(1, 4001):
        gen.step(1.0 / (252.0 * 390.0))
        paths[t] = gen.values.copy()
    log_rets = np.diff(np.log(paths), axis=0)
    emp_corr = np.corrcoef(log_rets, rowvar=False)
    max_err = float(np.max(np.abs(emp_corr - target)))
    assert max_err < 0.06


def test_heston_and_merton_models() -> None:
    hp = HestonParams(kappa=3.0, theta=0.04, xi=0.30, rho=-0.65, v0=0.04)
    assert hp.feller_satisfied
    syms = ["A", "B", "C", "D", "E"]
    corr = build_default_correlation_matrix(5, 0.3)

    h_gen = CorrelatedFundamentalEngine(
        symbols=syms,
        initial_values={s: 100.0 for s in syms},
        model_type=FundamentalModelType.HESTON,
        correlation_matrix=corr,
        heston_params=hp,
        seed=12,
    )
    for _ in range(50):
        vals = h_gen.step(1.0 / 252.0)
    assert all(v > 0.0 for v in vals.values())
    assert np.all(h_gen.variances >= 0.0)

    m_gen = CorrelatedFundamentalEngine(
        symbols=syms,
        initial_values={s: 100.0 for s in syms},
        model_type=FundamentalModelType.MERTON,
        correlation_matrix=corr,
        merton_params=MertonParams(jump_intensity=50.0, jump_mean=-0.03, jump_std=0.05),
        seed=13,
    )
    for _ in range(50):
        m_vals = m_gen.step(1.0 / 252.0)
    assert all(v > 0.0 for v in m_vals.values())


def test_poisson_hawkes_and_latency_queue() -> None:
    with pytest.raises(ValueError, match="unstable"):
        HawkesArrivalProcess(mu0=1.0, alpha=2.0, beta=1.5)

    p = PoissonArrivalProcess(rate_per_sec=3.0, seed=5)
    assert p.sample_count(1.0) >= 0

    h = HawkesArrivalProcess(mu0=2.0, alpha=1.2, beta=2.5, seed=5)
    assert h.branching_ratio < 1.0
    ts = h.sample_events_in_window(0.0, 10.0)
    assert ts == sorted(ts)
    assert len(ts) > 0

    sched: DelayedOrderScheduler[str] = DelayedOrderScheduler(seed=9)
    prof = LatencyProfile(
        participant_delay_ns=100, network_delay_ns=500, exchange_delay_ns=50, jitter_ns=20
    )
    d1 = sched.schedule(submit_ns=1_000, profile=prof, payload="ord-a")
    d2 = sched.schedule(submit_ns=1_000, profile=prof, payload="ord-b")
    assert d1 >= 1_650 and d2 >= 1_650
    assert sched.pop_ready(1_600) == []
    popped = sched.pop_ready(2_000)
    assert {x[1] for x in popped} == {"ord-a", "ord-b"}


def test_call_auction_and_halts() -> None:
    orders = [
        AuctionOrder(
            "b1", "ab1", "p1", "AAPL", Side.BUY, OrderType.LIMIT, 40, 102, TimeInForce.GTC, 1
        ),
        AuctionOrder(
            "b2", "ab2", "p2", "AAPL", Side.BUY, OrderType.LIMIT, 30, 100, TimeInForce.GTC, 2
        ),
        AuctionOrder(
            "s1", "as1", "p3", "AAPL", Side.SELL, OrderType.LIMIT, 50, 100, TimeInForce.GTC, 3
        ),
        AuctionOrder(
            "s2", "as2", "p4", "AAPL", Side.SELL, OrderType.LIMIT, 20, 103, TimeInForce.GTC, 4
        ),
    ]
    res = solve_call_auction(symbol="AAPL", orders=orders, reference_price=101)
    assert res.clearing_price == 100
    assert res.matched_volume == 50
    # s2 (20@103) and unfilled part of b2 (20@100) carry over
    assert sum(co.qty for co in res.carryover_orders) == 40

    ctrl = ExchangeSessionController(
        ["AAPL"],
        rules=HaltRuleConfig(
            volatility_halt_pct=0.05, circuit_breaker_pct=0.12, halt_duration_steps=3
        ),
    )
    ctrl.set_initial_reference("AAPL", 1000)
    ctrl.sessions["AAPL"].phase = MarketSessionState.CONTINUOUS
    assert ctrl.check_trade_price("AAPL", 1020) is None
    halt = ctrl.check_trade_price("AAPL", 1060)
    assert halt is not None and "VOLATILITY_HALT" in halt
    assert ctrl.sessions["AAPL"].phase is MarketSessionState.HALTED
    assert ctrl.advance_halt_timers() == []
    assert ctrl.advance_halt_timers() == []
    assert ctrl.advance_halt_timers() == ["AAPL"]
    assert ctrl.sessions["AAPL"].phase.value == MarketSessionState.REOPEN_AUCTION.value


def test_almgren_chriss_and_all_agent_classes() -> None:
    sched = compute_almgren_chriss_schedule(total_qty=100, n_slices=10, kappa=0.35)
    assert sum(sched) == 100
    assert sched[0] > sched[-1]  # front-loaded execution trajectory

    syms = ["AAPL"]
    q_map = {
        "AAPL": L1Quote(
            symbol="AAPL",
            best_bid_price=1999,
            best_bid_qty=50,
            best_ask_price=2001,
            best_ask_qty=50,
            last_trade_price=2000,
            last_trade_qty=10,
            sequence_number=1,
            timestamp_ns=1,
        )
    }
    obs = MarketObservation(
        step_idx=5,
        total_steps=50,
        sim_time_ns=5_000,
        dt_years=1e-4,
        quotes=q_map,
        tick_sizes={"AAPL": Decimal("0.05")},
        positions={"AAPL": Decimal("10")},
        active_order_ids={"AAPL": ("old-1",)},
        regime=MarketRegimeState("NORMAL"),
        fundamentals={"AAPL": 103.0},
    )

    mm = AvellanedaStoikovMarketMaker(agent_id="mm", account_id="a1", symbols=syms)
    mm_orders, mm_cancels = mm.on_step(obs)
    assert len(mm_cancels) == 1 and len(mm_orders) == 2

    noise = NoiseTraderAgent(agent_id="n", account_id="a2", symbols=syms, base_rate=10.0)
    mom = MomentumTraderAgent(agent_id="m", account_id="a3", symbols=syms)
    mr = MeanReversionTraderAgent(agent_id="mr", account_id="a4", symbols=syms)
    inf = InformedTraderAgent(agent_id="inf", account_id="a5", symbols=syms)
    inst = InstitutionalExecutionAgent(
        agent_id="inst",
        account_id="a6",
        symbol="AAPL",
        side=Side.BUY,
        total_qty=50,
        start_step=0,
        end_step=10,
        algo=ExecutionAlgoKind.VWAP,
    )

    for ag in (noise, mom, mr, inf):
        ag.on_step(obs)
    inst_orders, _ = inst.on_step(obs)
    assert len(inst_orders) == 1 and inst_orders[0].qty > Decimal("0")
