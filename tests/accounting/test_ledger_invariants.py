"""Hypothesis financial invariants & double-entry reconciliation property tests."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from accounts import AccountManager, ExchangeRules, reconcile_all
from engine import MatchingEngine, OrderType, Side, TimeInForce
from risk import OrderRiskGateway, RiskEngine, RiskLimits


@dataclass(frozen=True, slots=True)
class FlowCmd:
    acct: str
    side: Side
    qty: int
    price: int
    cancel_prev: bool


_flow_seq = st.lists(
    st.builds(
        FlowCmd,
        acct=st.sampled_from(["a1", "a2", "a3"]),
        side=st.sampled_from([Side.BUY, Side.SELL]),
        qty=st.integers(min_value=1, max_value=10),
        price=st.integers(min_value=95, max_value=105),
        cancel_prev=st.booleans(),
    ),
    min_size=5,
    max_size=40,
)


@settings(max_examples=50, deadline=None)
@given(cmds=_flow_seq)
def test_random_trading_always_reconciles_with_ledger(cmds: list[FlowCmd]) -> None:
    eng = MatchingEngine(deterministic=True)
    acct_mgr = AccountManager()
    risk_eng = RiskEngine(
        admin_max_limits=RiskLimits(
            max_order_qty=Decimal("100"),
            max_order_notional=Decimal("100000"),
            max_position_qty=Decimal("1000"),
            max_gross_exposure=Decimal("500000"),
            price_band_pct=Decimal("0.20"),
            max_orders_per_window=1000,
            allow_short=False,
        )
    )
    rules = ExchangeRules(
        tick_size=Decimal("1"),
        lot_size=Decimal("1"),
        maker_fee_bps=Decimal("1"),
        taker_fee_bps=Decimal("5"),
        maker_rebate_bps=Decimal("0"),
    )
    gw = OrderRiskGateway(
        matching_engine=eng,
        account_manager=acct_mgr,
        risk_engine=risk_eng,
        rules_by_symbol={"SYM": rules},
    )
    gw.register_symbol("SYM", rules)

    for aid in ("a1", "a2", "a3"):
        acct = acct_mgr.create_account(
            account_id=aid,
            participant_id=aid,
            currency="USD",
            initial_cash=Decimal("10000"),
        )
        # Seed initial inventory via trades from a treasury margin account so sells can happen
        acct_mgr.settle_fill(
            account_id=aid,
            trade_id=f"seed-{aid}",
            order_id=f"seed-ord-{aid}",
            symbol="SYM",
            side=Side.BUY,
            fill_qty=Decimal("20"),
            fill_price=Decimal("100"),
            is_maker=True,
            rules=ExchangeRules(maker_fee_bps=Decimal("0"), taker_fee_bps=Decimal("0")),
            order_completed=True,
        )
        assert acct.cash_balance == Decimal("8000")

    submitted: list[tuple[str, str]] = []
    marks = {"SYM": Decimal("100")}

    for idx, cmd in enumerate(cmds):
        oid = f"ord-{idx}"
        gw.submit_order(
            order_id=oid,
            account_id=cmd.acct,
            symbol="SYM",
            side=cmd.side,
            order_type=OrderType.LIMIT,
            qty=Decimal(cmd.qty),
            limit_price=Decimal(cmd.price),
            tif=TimeInForce.GTC,
            mark_prices=marks,
            timestamp_ns=idx + 1,
        )
        submitted.append((cmd.acct, oid))
        if cmd.cancel_prev and len(submitted) > 1:
            c_acct, c_oid = submitted[idx % len(submitted)]
            gw.cancel_order(
                account_id=c_acct,
                symbol="SYM",
                order_id=c_oid,
                timestamp_ns=idx + 1000,
            )

        results = reconcile_all(acct_mgr, mark_prices=marks)
        assert all(r.passed for r in results)
