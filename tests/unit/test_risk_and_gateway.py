"""Unit tests for pre-trade risk engine, margin liquidation, analytics, and OrderRiskGateway."""

from decimal import Decimal

from accounts import AccountManager, ExchangeRules, reconcile_all
from engine import MatchingEngine, OrderType, Side, TimeInForce
from risk import (
    OrderRiskGateway,
    RiskEngine,
    RiskLimits,
    check_limit_breach_alerts,
    compute_portfolio_risk_metrics,
)


def _setup_gateway() -> tuple[MatchingEngine, AccountManager, RiskEngine, OrderRiskGateway]:
    eng = MatchingEngine(deterministic=True)
    acct_mgr = AccountManager()
    risk_eng = RiskEngine(
        admin_max_limits=RiskLimits(
            max_order_qty=Decimal("100"),
            max_order_notional=Decimal("50000"),
            max_position_qty=Decimal("200"),
            max_gross_exposure=Decimal("100000"),
            price_band_pct=Decimal("0.10"),
            max_orders_per_window=5,
            rate_window_ns=1_000_000_000,
            allow_short=True,
        )
    )
    rules = ExchangeRules(
        exchange_code="SIMX",
        tick_size=Decimal("0.50"),
        lot_size=Decimal("1"),
        maker_fee_bps=Decimal("2"),
        taker_fee_bps=Decimal("5"),
    )
    gw = OrderRiskGateway(
        matching_engine=eng,
        account_manager=acct_mgr,
        risk_engine=risk_eng,
        rules_by_symbol={"AAPL": rules},
    )
    gw.register_symbol("AAPL", rules)
    return eng, acct_mgr, risk_eng, gw


def test_pre_trade_risk_blocks_and_user_limit_bounds() -> None:
    _, acct_mgr, risk_eng, gw = _setup_gateway()
    acct_mgr.create_account(
        account_id="a1",
        participant_id="u1",
        currency="USD",
        initial_cash=Decimal("10000"),
    )
    # User cannot raise limits above admin max
    bounded = risk_eng.set_user_limits(
        "a1",
        RiskLimits(
            max_order_qty=Decimal("999999"),
            max_orders_per_window=3,
            price_band_pct=Decimal("0.05"),
        ),
    )
    assert bounded.max_order_qty == Decimal("100")
    assert bounded.max_orders_per_window == 3
    assert bounded.price_band_pct == Decimal("0.05")

    marks = {"AAPL": Decimal("100")}

    # 1. Fat-finger price band block (100 +/- 5% => [95, 105])
    bad_px = gw.submit_order(
        order_id="o-ff",
        account_id="a1",
        symbol="AAPL",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        qty=Decimal("10"),
        limit_price=Decimal("120"),
        mark_prices=marks,
        timestamp_ns=100,
    )
    assert not bad_px.accepted and bad_px.risk_check.rule_name == "PRICE_BAND_FAT_FINGER"

    # 2. Insufficient holdings on non-margin sell
    bad_sell = gw.submit_order(
        order_id="o-short",
        account_id="a1",
        symbol="AAPL",
        side=Side.SELL,
        order_type=OrderType.LIMIT,
        qty=Decimal("10"),
        limit_price=Decimal("100"),
        mark_prices=marks,
        timestamp_ns=200,
    )
    assert not bad_sell.accepted and bad_sell.risk_check.rule_name == "INSUFFICIENT_HOLDINGS"

    # 3. Insufficient buying power (100 * 100 = 10,000 + fee > 10,000)
    bad_bp = gw.submit_order(
        order_id="o-bp",
        account_id="a1",
        symbol="AAPL",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        qty=Decimal("100"),
        limit_price=Decimal("100"),
        mark_prices=marks,
        timestamp_ns=300,
    )
    assert not bad_bp.accepted and bad_bp.risk_check.rule_name == "INSUFFICIENT_BUYING_POWER"

    # 4. Rate throttle (max 3 within 1s window)
    for i in range(3):
        ok = gw.submit_order(
            order_id=f"o-ok-{i}",
            account_id="a1",
            symbol="AAPL",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            qty=Decimal("5"),
            limit_price=Decimal("100"),
            mark_prices=marks,
            timestamp_ns=1_000 + i,
        )
        assert ok.accepted
    throttled = gw.submit_order(
        order_id="o-throt",
        account_id="a1",
        symbol="AAPL",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        qty=Decimal("5"),
        limit_price=Decimal("100"),
        mark_prices=marks,
        timestamp_ns=1_005,
    )
    assert not throttled.accepted and throttled.risk_check.rule_name == "ORDER_RATE_THROTTLE"

    # Cancel one resting order and verify reserve release + reconciliation
    gw.cancel_order(account_id="a1", symbol="AAPL", order_id="o-ok-0", timestamp_ns=2_000)
    reconcile_all(acct_mgr, marks)


def test_gateway_match_margin_call_forced_liquidation_and_analytics() -> None:
    _, acct_mgr, risk_eng, gw = _setup_gateway()
    # Liquidity provider account sells 50 @ 100 and provides resting bid at 50 for liquidation
    lp = acct_mgr.create_account(
        account_id="lp",
        participant_id="lp",
        currency="USD",
        initial_cash=Decimal("100000"),
        is_margin_enabled=True,
    )
    trader = acct_mgr.create_account(
        account_id="trader",
        participant_id="trader",
        currency="USD",
        initial_cash=Decimal("3000"),
        is_margin_enabled=True,
        initial_margin_ratio=Decimal("0.50"),
        maintenance_margin_ratio=Decimal("0.25"),
    )
    risk_eng.set_admin_limits(
        "trader",
        RiskLimits(max_orders_per_window=50, allow_short=True, price_band_pct=Decimal("0.50")),
    )
    risk_eng.set_admin_limits(
        "lp",
        RiskLimits(max_orders_per_window=50, allow_short=True, price_band_pct=Decimal("0.50")),
    )

    # LP posts Ask 50 @ 100 and Bid 100 @ 60 (crash liquidity)
    gw.submit_order(
        order_id="lp-ask",
        account_id="lp",
        symbol="AAPL",
        side=Side.SELL,
        order_type=OrderType.LIMIT,
        qty=Decimal("50"),
        limit_price=Decimal("100"),
        mark_prices={"AAPL": Decimal("100")},
        timestamp_ns=10,
    )
    gw.submit_order(
        order_id="lp-bid",
        account_id="lp",
        symbol="AAPL",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        qty=Decimal("100"),
        limit_price=Decimal("60"),
        mark_prices={"AAPL": Decimal("100")},
        timestamp_ns=11,
    )

    # Trader buys 50 @ 100 (notional 5,000, equity 3,000 -> initial margin 2,500 OK)
    res = gw.submit_order(
        order_id="tr-buy",
        account_id="trader",
        symbol="AAPL",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        qty=Decimal("50"),
        limit_price=Decimal("100"),
        tif=TimeInForce.IOC,
        mark_prices={"AAPL": Decimal("100")},
        timestamp_ns=20,
    )
    assert res.accepted and len(res.settled_trades) == 2
    assert trader.get_position("AAPL").qty == Decimal("50")

    # Price drops to 60 -> equity = 3000 - 2000 - fee (~1000 - 2.5 = 997.5)
    # Gross MV = 50 * 60 = 3000 -> maint req = 750... wait drop to 50 -> equity ~ 500 < 625!
    # Put LP bid at 50 too, evaluate at mark=50 -> triggers margin call & forced liquidation!
    gw.submit_order(
        order_id="lp-bid-50",
        account_id="lp",
        symbol="AAPL",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        qty=Decimal("100"),
        limit_price=Decimal("50"),
        mark_prices={"AAPL": Decimal("50")},
        timestamp_ns=25,
    )
    crash_marks = {"AAPL": Decimal("50")}
    eval_res, liq_orders, risk_ev = gw.enforce_margin(
        account_id="trader",
        mark_prices=crash_marks,
        auto_liquidate=True,
        timestamp_ns=30,
    )
    assert eval_res.is_margin_call
    assert risk_ev is not None and risk_ev.rule_name == "MAINTENANCE_MARGIN_BREACH"
    assert len(liq_orders) == 1 and len(liq_orders[0].settled_trades) > 0
    assert trader.get_position("AAPL").qty < Decimal("50")

    # Portfolio risk analytics & breach alerts
    eq_hist = [Decimal("3000"), Decimal("2800"), Decimal("1500"), Decimal("500")]
    metrics = compute_portfolio_risk_metrics(
        account=trader,
        mark_prices=crash_marks,
        equity_history=eq_hist,
    )
    assert metrics.max_drawdown_pct > Decimal("80")
    assert metrics.annualized_volatility_pct > Decimal("0")
    alerts = check_limit_breach_alerts(
        metrics=metrics,
        risk_engine=risk_eng,
        participant_id=trader.participant_id,
        max_drawdown_alert_pct=Decimal("10"),
        timestamp_ns=31,
    )
    assert any(a.rule_name == "DRAWDOWN_LIMIT_BREACH" for a in alerts)

    assert lp.account_id == "lp"
    reconcile_all(acct_mgr, crash_marks)
