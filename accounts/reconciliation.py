"""Double-entry ledger and portfolio reconciliation suite."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from accounts.account import Account, AccountManager
from accounts.types import (
    ZERO,
    LedgerAccount,
    ReconciliationError,
    quantize_money,
)


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    """Result of reconciling an account against the double-entry ledger."""

    account_id: str
    currency: str
    passed: bool
    discrepancies: tuple[str, ...]


def reconcile_account(
    manager: AccountManager,
    account: Account,
    mark_prices: dict[str, Decimal] | None = None,
    *,
    raise_on_error: bool = True,
) -> ReconciliationResult:
    """Verify every accounting and ledger balance invariant for a single account."""
    discrepancies: list[str] = []
    ledger = manager.ledger
    acct_entries = ledger.entries_for_account(account.account_id)

    # 1. Every transaction group must balance strictly (sum(debit) == sum(credit))
    tx_sums: dict[str, tuple[Decimal, Decimal]] = defaultdict(lambda: (ZERO, ZERO))
    for entry in acct_entries:
        if entry.currency != account.currency:
            discrepancies.append(
                f"Currency mismatch in entry {entry.entry_id}: "
                f"{entry.currency} != {account.currency}"
            )
        d, c = tx_sums[entry.tx_group_id]
        tx_sums[entry.tx_group_id] = (d + entry.debit, c + entry.credit)

    for tx_id, (d, c) in tx_sums.items():
        if d != c:
            discrepancies.append(f"Unbalanced tx_group_id {tx_id}: debit={d} != credit={c}")

    # 2. Cash and reserved cash match ledger CASH & RESERVED_CASH
    led_cash = ledger.balance_of(account.account_id, account.currency, LedgerAccount.CASH)
    led_res = ledger.balance_of(account.account_id, account.currency, LedgerAccount.RESERVED_CASH)
    if account.cash_balance != led_cash:
        discrepancies.append(
            f"cash_balance mismatch: account={account.cash_balance} != ledger={led_cash}"
        )
    if account.reserved_cash != led_res:
        discrepancies.append(
            f"reserved_cash mismatch: account={account.reserved_cash} != ledger={led_res}"
        )

    # 3. Non-margin accounts cannot have negative cash or negative holdings
    if not account.is_margin_enabled:
        if account.cash_balance < ZERO or account.reserved_cash < ZERO:
            discrepancies.append(
                f"Negative cash in non-margin account: cash={account.cash_balance}, "
                f"reserved={account.reserved_cash}"
            )
        for sym, pos in account.positions.items():
            if pos.qty < ZERO or pos.reserved_qty < ZERO or pos.reserved_qty > pos.qty:
                discrepancies.append(
                    f"Invalid holdings in non-margin account for {sym}: "
                    f"qty={pos.qty}, reserved={pos.reserved_qty}"
                )

    # 4. Position cost basis & realized P&L match ledger POSITION_COST & REALIZED_PNL
    pos_basis_sum = sum((p.cost_basis for p in account.positions.values()), ZERO)
    led_pos_basis = ledger.balance_of(
        account.account_id, account.currency, LedgerAccount.POSITION_COST
    )
    if pos_basis_sum != led_pos_basis:
        discrepancies.append(
            f"position cost basis mismatch: positions={pos_basis_sum} != ledger={led_pos_basis}"
        )

    pos_realized = account.total_realized_pnl()
    led_realized = ledger.balance_of(
        account.account_id, account.currency, LedgerAccount.REALIZED_PNL
    )
    if pos_realized != led_realized:
        discrepancies.append(
            f"realized P&L mismatch: positions={pos_realized} != ledger={led_realized}"
        )

    # 5. Fees and rebates match ledger FEES & REBATES
    led_fees = ledger.balance_of(account.account_id, account.currency, LedgerAccount.FEES)
    led_rebates = ledger.balance_of(account.account_id, account.currency, LedgerAccount.REBATES)
    if account.total_fees != led_fees:
        discrepancies.append(f"fees mismatch: account={account.total_fees} != ledger={led_fees}")
    if account.total_rebates != led_rebates:
        discrepancies.append(
            f"rebates mismatch: account={account.total_rebates} != ledger={led_rebates}"
        )

    # 6. Accounting identity: Equity == Capital + Realized P&L - Fees + Rebates + Unrealized P&L
    prices = mark_prices if mark_prices is not None else {}
    led_capital = ledger.balance_of(account.account_id, account.currency, LedgerAccount.CAPITAL)
    equity = account.equity(prices)
    unrealized = account.total_unrealized_pnl(prices)
    expected_equity = quantize_money(
        led_capital + led_realized - led_fees + led_rebates + unrealized
    )
    if equity != expected_equity:
        discrepancies.append(
            f"equity accounting identity failed: equity={equity} != expected={expected_equity}"
        )

    passed = len(discrepancies) == 0
    if not passed and raise_on_error:
        raise ReconciliationError(
            f"Reconciliation failed for {account.account_id}: {'; '.join(discrepancies)}"
        )
    return ReconciliationResult(
        account_id=account.account_id,
        currency=account.currency,
        passed=passed,
        discrepancies=tuple(discrepancies),
    )


def reconcile_all(
    manager: AccountManager,
    mark_prices: dict[str, Decimal] | None = None,
    *,
    raise_on_error: bool = True,
) -> tuple[ReconciliationResult, ...]:
    """Reconcile all accounts managed by AccountManager."""
    return tuple(
        reconcile_account(manager, acct, mark_prices=mark_prices, raise_on_error=raise_on_error)
        for acct in manager.list_accounts()
    )
