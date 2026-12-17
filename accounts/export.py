"""CSV export utilities for trades, holdings (positions), and ledger transactions."""

from __future__ import annotations

import csv
import io
from decimal import Decimal

from accounts.account import AccountManager
from accounts.types import ZERO


def export_trades_csv(manager: AccountManager, *, account_id: str | None = None) -> str:
    """Export settled trades as CSV with exact Decimal string representation."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "trade_id",
            "order_id",
            "account_id",
            "symbol",
            "side",
            "qty",
            "price",
            "notional",
            "fee",
            "rebate",
            "realized_pnl",
            "is_maker",
            "timestamp_ns",
        ]
    )
    for rec in manager.trades:
        if account_id is not None and rec.account_id != account_id:
            continue
        writer.writerow(
            [
                rec.trade_id,
                rec.order_id,
                rec.account_id,
                rec.symbol,
                rec.side.value,
                str(rec.qty),
                str(rec.price),
                str(rec.notional),
                str(rec.fee),
                str(rec.rebate),
                str(rec.realized_pnl),
                str(rec.is_maker).lower(),
                str(rec.timestamp_ns),
            ]
        )
    return buf.getvalue()


def export_holdings_csv(
    manager: AccountManager,
    account_id: str,
    mark_prices: dict[str, Decimal] | None = None,
) -> str:
    """Export current account holdings and P&L as CSV."""
    acct = manager.get_account(account_id)
    prices = mark_prices if mark_prices is not None else {}
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "account_id",
            "currency",
            "symbol",
            "qty",
            "reserved_qty",
            "avg_cost",
            "cost_basis",
            "mark_price",
            "unrealized_pnl",
            "realized_pnl",
        ]
    )
    for sym in sorted(acct.positions.keys()):
        pos = acct.positions[sym]
        if pos.qty == ZERO and pos.realized_pnl == ZERO and pos.reserved_qty == ZERO:
            continue
        mp = prices.get(sym, pos.avg_cost)
        writer.writerow(
            [
                acct.account_id,
                acct.currency,
                sym,
                str(pos.qty),
                str(pos.reserved_qty),
                str(pos.avg_cost),
                str(pos.cost_basis),
                str(mp),
                str(pos.unrealized_pnl(mp)),
                str(pos.realized_pnl),
            ]
        )
    return buf.getvalue()


def export_ledger_csv(manager: AccountManager, *, account_id: str | None = None) -> str:
    """Export immutable double-entry ledger entries as CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "entry_id",
            "tx_group_id",
            "sequence_number",
            "account_id",
            "currency",
            "entry_type",
            "ledger_account",
            "debit",
            "credit",
            "reference_id",
            "timestamp_ns",
            "description",
        ]
    )
    entries = (
        manager.ledger.entries_for_account(account_id)
        if account_id is not None
        else manager.ledger.entries
    )
    for e in entries:
        writer.writerow(
            [
                e.entry_id,
                e.tx_group_id,
                str(e.sequence_number),
                e.account_id,
                e.currency,
                e.entry_type.value,
                e.ledger_account.value,
                str(e.debit),
                str(e.credit),
                e.reference_id,
                str(e.timestamp_ns),
                e.description,
            ]
        )
    return buf.getvalue()
