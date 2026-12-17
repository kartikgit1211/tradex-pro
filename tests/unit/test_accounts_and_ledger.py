"""Unit tests for Decimal accounts, double-entry ledger, reconciliation, and CSV export."""

from decimal import Decimal

import pytest

from accounts import (
    AccountingError,
    AccountManager,
    DoubleEntryLedger,
    ExchangeRules,
    FloatMoneyError,
    InsufficientFundsError,
    LedgerAccount,
    LedgerEntryType,
    PostingLine,
    ReconciliationError,
    export_holdings_csv,
    export_ledger_csv,
    export_trades_csv,
    reconcile_account,
    reconcile_all,
    to_decimal,
)
from engine.types import Side


def test_float_money_strictly_rejected() -> None:
    with pytest.raises(FloatMoneyError):
        to_decimal(10.5)  # type: ignore[arg-type]
    with pytest.raises(FloatMoneyError):
        ExchangeRules(tick_size=0.01)  # type: ignore[arg-type]


def test_unbalanced_ledger_posting_rejected() -> None:
    ledger = DoubleEntryLedger()
    with pytest.raises(AccountingError, match="Unbalanced"):
        ledger.post(
            account_id="a1",
            currency="USD",
            entry_type=LedgerEntryType.DEPOSIT,
            reference_id="r1",
            timestamp_ns=1,
            lines=[
                PostingLine(LedgerAccount.CASH, debit=Decimal("100")),
                PostingLine(LedgerAccount.CAPITAL, credit=Decimal("99")),
            ],
        )


def test_deposit_withdraw_buy_sell_rebate_and_reconciliation() -> None:
    mgr = AccountManager()
    acct = mgr.create_account(
        account_id="acct-1",
        participant_id="p-1",
        currency="USD",
        initial_cash=Decimal("10000"),
    )
    mgr.deposit(account_id="acct-1", amount=Decimal("5000"), reference_id="dep-2")
    mgr.withdraw(account_id="acct-1", amount=Decimal("1000"), reference_id="wd-1")
    assert acct.cash_balance == Decimal("14000")

    with pytest.raises(InsufficientFundsError):
        mgr.withdraw(account_id="acct-1", amount=Decimal("20000"), reference_id="wd-fail")

    rules = ExchangeRules(
        tick_size=Decimal("0.01"),
        lot_size=Decimal("1"),
        maker_fee_bps=Decimal("0"),
        taker_fee_bps=Decimal("10"),
        maker_rebate_bps=Decimal("2"),
    )

    # Buy 3 @ 100 (taker fee 10bps = 0.30) and Buy 1 @ 101 (maker rebate 2bps = 0.0202)
    mgr.reserve_for_order(
        account_id="acct-1",
        order_id="o1",
        symbol="AAPL",
        side=Side.BUY,
        qty=Decimal("3"),
        reserve_price=Decimal("105"),
        rules=rules,
    )
    mgr.settle_fill(
        account_id="acct-1",
        trade_id="t1",
        order_id="o1",
        symbol="AAPL",
        side=Side.BUY,
        fill_qty=Decimal("3"),
        fill_price=Decimal("100"),
        is_maker=False,
        rules=rules,
        order_completed=True,
    )
    mgr.settle_fill(
        account_id="acct-1",
        trade_id="t2",
        order_id="o2",
        symbol="AAPL",
        side=Side.BUY,
        fill_qty=Decimal("1"),
        fill_price=Decimal("101"),
        is_maker=True,
        rules=rules,
        order_completed=True,
    )

    pos = acct.get_position("AAPL")
    assert pos.qty == Decimal("4")
    assert pos.cost_basis == Decimal("401.00000000")
    assert pos.avg_cost == Decimal("100.25000000")
    assert acct.reserved_cash == Decimal("0")
    assert acct.total_fees == Decimal("0.30000000")
    assert acct.total_rebates == Decimal("0.02020000")

    # Partial sell 1 @ 110 -> realized gain = 110 - 100.25 = 9.75
    mgr.settle_fill(
        account_id="acct-1",
        trade_id="t3",
        order_id="o3",
        symbol="AAPL",
        side=Side.SELL,
        fill_qty=Decimal("1"),
        fill_price=Decimal("110"),
        is_maker=True,
        rules=rules,
        order_completed=True,
    )
    assert pos.qty == Decimal("3")
    assert pos.realized_pnl == Decimal("9.75000000")

    marks = {"AAPL": Decimal("112")}
    res = reconcile_all(mgr, mark_prices=marks)
    assert len(res) == 1 and res[0].passed

    # CSV exports contain exact records
    trades_csv = export_trades_csv(mgr, account_id="acct-1")
    holdings_csv = export_holdings_csv(mgr, "acct-1", mark_prices=marks)
    ledger_csv = export_ledger_csv(mgr, account_id="acct-1")
    assert "t1,o1,acct-1,AAPL,BUY,3,100" in trades_csv
    assert "acct-1,USD,AAPL,3,0,100.25000000" in holdings_csv
    assert "REALIZED_PNL" in ledger_csv


def test_long_to_short_flip_and_tamper_detection() -> None:
    mgr = AccountManager()
    acct = mgr.create_account(
        account_id="margin-1",
        participant_id="p-m",
        currency="INR",
        initial_cash=Decimal("50000"),
        is_margin_enabled=True,
    )
    rules = ExchangeRules(maker_fee_bps=Decimal("0"), taker_fee_bps=Decimal("0"))

    # Long 10 @ 100
    mgr.settle_fill(
        account_id="margin-1",
        trade_id="t1",
        order_id="o1",
        symbol="RELIANCE",
        side=Side.BUY,
        fill_qty=Decimal("10"),
        fill_price=Decimal("100"),
        is_maker=False,
        rules=rules,
        order_completed=True,
    )
    # Sell 15 @ 120 -> closes 10 (+200 realized) and opens short 5 @ 120
    mgr.settle_fill(
        account_id="margin-1",
        trade_id="t2",
        order_id="o2",
        symbol="RELIANCE",
        side=Side.SELL,
        fill_qty=Decimal("15"),
        fill_price=Decimal("120"),
        is_maker=False,
        rules=rules,
        order_completed=True,
    )
    pos = acct.get_position("RELIANCE")
    assert pos.qty == Decimal("-5")
    assert pos.avg_cost == Decimal("120")
    assert pos.realized_pnl == Decimal("200")
    reconcile_account(mgr, acct, {"RELIANCE": Decimal("115")})

    # Tampering cash_balance outside ledger must trigger ReconciliationError
    acct.cash_balance += Decimal("1")
    with pytest.raises(ReconciliationError, match="cash_balance mismatch"):
        reconcile_account(mgr, acct, {"RELIANCE": Decimal("115")})
