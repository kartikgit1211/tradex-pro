"""Immutable double-entry ledger enforcing balanced debits and credits per transaction."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from accounts.types import (
    DEBIT_NORMAL_ACCOUNTS,
    ZERO,
    AccountingError,
    LedgerAccount,
    LedgerEntryType,
    to_decimal,
)


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """Single immutable debit or credit line within a balanced transaction group."""

    entry_id: str
    tx_group_id: str
    sequence_number: int
    account_id: str
    currency: str
    entry_type: LedgerEntryType
    ledger_account: LedgerAccount
    debit: Decimal
    credit: Decimal
    reference_id: str
    timestamp_ns: int
    description: str = ""


@dataclass(frozen=True, slots=True)
class PostingLine:
    """Input line specification prior to ledger posting."""

    ledger_account: LedgerAccount
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    description: str = ""


class DoubleEntryLedger:
    """Double-entry accounting journal with strict balance invariants."""

    def __init__(self, deterministic_ids: bool = True) -> None:
        self._deterministic = deterministic_ids
        self._seq = 0
        self._tx_seq = 0
        self._entries: list[LedgerEntry] = []
        # (account_id, currency, ledger_account) -> (total_debit, total_credit)
        self._totals: dict[tuple[str, str, LedgerAccount], tuple[Decimal, Decimal]] = defaultdict(
            lambda: (ZERO, ZERO)
        )

    @property
    def entries(self) -> tuple[LedgerEntry, ...]:
        """Return immutable tuple of all posted ledger entries."""
        return tuple(self._entries)

    def post(
        self,
        *,
        account_id: str,
        currency: str,
        entry_type: LedgerEntryType,
        lines: list[PostingLine],
        reference_id: str,
        timestamp_ns: int,
    ) -> str:
        """Atomically validate and append a balanced set of debit/credit postings."""
        if not lines:
            raise AccountingError("Cannot post empty ledger transaction")

        total_debit = ZERO
        total_credit = ZERO
        for line in lines:
            d = to_decimal(line.debit)
            c = to_decimal(line.credit)
            if d < ZERO or c < ZERO:
                raise AccountingError("Ledger debit/credit cannot be negative")
            if d == ZERO and c == ZERO:
                raise AccountingError("Ledger line must have non-zero debit or credit")
            if d > ZERO and c > ZERO:
                raise AccountingError("Ledger line cannot have both debit and credit > 0")
            total_debit += d
            total_credit += c

        if total_debit != total_credit:
            raise AccountingError(
                f"Unbalanced ledger transaction for {account_id}/{currency}: "
                f"debit={total_debit} != credit={total_credit}"
            )

        self._tx_seq += 1
        tx_group_id = f"tx-{self._tx_seq:012d}" if self._deterministic else f"tx-{uuid.uuid4().hex}"

        for line in lines:
            self._seq += 1
            entry_id = f"led-{self._seq:012d}" if self._deterministic else f"led-{uuid.uuid4().hex}"
            d = to_decimal(line.debit)
            c = to_decimal(line.credit)
            entry = LedgerEntry(
                entry_id=entry_id,
                tx_group_id=tx_group_id,
                sequence_number=self._seq,
                account_id=account_id,
                currency=currency,
                entry_type=entry_type,
                ledger_account=line.ledger_account,
                debit=d,
                credit=c,
                reference_id=reference_id,
                timestamp_ns=timestamp_ns,
                description=line.description,
            )
            self._entries.append(entry)
            key = (account_id, currency, line.ledger_account)
            prev_d, prev_c = self._totals[key]
            self._totals[key] = (prev_d + d, prev_c + c)

        return tx_group_id

    def balance_of(self, account_id: str, currency: str, ledger_account: LedgerAccount) -> Decimal:
        """Return signed normal balance of a ledger account (positive means normal-side)."""
        d, c = self._totals[(account_id, currency, ledger_account)]
        if ledger_account in DEBIT_NORMAL_ACCOUNTS:
            return d - c
        return c - d

    def entries_for_account(self, account_id: str) -> tuple[LedgerEntry, ...]:
        """Return all ledger entries belonging to a specific account."""
        return tuple(e for e in self._entries if e.account_id == account_id)
