"""Exact Decimal financial types, exchange fee/tick/lot rules, and accounting errors."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

ZERO = Decimal("0")
BPS_DIVISOR = Decimal("10000")
MONEY_QUANT = Decimal("0.00000001")


class AccountingError(Exception):
    """Base exception for accounting, ledger, and settlement violations."""


class FloatMoneyError(AccountingError, TypeError):
    """Raised whenever a floating-point value is passed for a monetary/quantity field."""


class InsufficientFundsError(AccountingError):
    """Raised when cash or holdings are insufficient for an operation."""


class ReconciliationError(AccountingError):
    """Raised when account state fails double-entry ledger reconciliation."""


def to_decimal(value: Decimal | int | str) -> Decimal:
    """Convert int/str/Decimal to Decimal while strictly forbidding float."""
    if isinstance(value, float):
        raise FloatMoneyError(f"Floating-point money is forbidden: {value!r}")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int | str):
        return Decimal(value)
    raise FloatMoneyError(f"Unsupported monetary type: {type(value).__name__}")


def quantize_money(value: Decimal) -> Decimal:
    """Quantize monetary values to 8 decimal places consistently."""
    return value.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


class LedgerAccount(StrEnum):
    """Chart of accounts for double-entry participant accounting."""

    CASH = "CASH"  # Debit-normal: free cash available
    RESERVED_CASH = "RESERVED_CASH"  # Debit-normal: cash locked by open buy orders
    POSITION_COST = "POSITION_COST"  # Debit-normal: net open position cost basis
    FEES = "FEES"  # Debit-normal: trading fees incurred
    CAPITAL = "CAPITAL"  # Credit-normal: deposits - withdrawals + adjustments
    REALIZED_PNL = "REALIZED_PNL"  # Credit-normal: cumulative gross realized P&L
    REBATES = "REBATES"  # Credit-normal: cumulative maker rebates earned


DEBIT_NORMAL_ACCOUNTS: frozenset[LedgerAccount] = frozenset(
    {
        LedgerAccount.CASH,
        LedgerAccount.RESERVED_CASH,
        LedgerAccount.POSITION_COST,
        LedgerAccount.FEES,
    }
)


class LedgerEntryType(StrEnum):
    """Business event types recorded in the double-entry ledger."""

    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    ADJUSTMENT = "ADJUSTMENT"
    RESERVE = "RESERVE"
    RELEASE = "RELEASE"
    TRADE = "TRADE"
    FEE = "FEE"
    REBATE = "REBATE"
    LIQUIDATION = "LIQUIDATION"


@dataclass(frozen=True, slots=True)
class ExchangeRules:
    """Configurable exchange fee schedule and exact tick/lot quantization rules."""

    exchange_code: str = "SIMX"
    tick_size: Decimal = Decimal("0.01")
    lot_size: Decimal = Decimal("1")
    maker_fee_bps: Decimal = Decimal("1.0")
    taker_fee_bps: Decimal = Decimal("5.0")
    maker_rebate_bps: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        if (
            isinstance(self.tick_size, float)
            or isinstance(self.lot_size, float)
            or isinstance(self.maker_fee_bps, float)
            or isinstance(self.taker_fee_bps, float)
            or isinstance(self.maker_rebate_bps, float)
        ):
            raise FloatMoneyError("ExchangeRules fields must be Decimal, not float")
        if self.tick_size <= ZERO or self.lot_size <= ZERO:
            raise AccountingError("tick_size and lot_size must be positive")
        if self.maker_fee_bps < ZERO or self.taker_fee_bps < ZERO or self.maker_rebate_bps < ZERO:
            raise AccountingError("Fee and rebate bps must be non-negative")

    def price_to_ticks(self, price: Decimal) -> int:
        """Convert an exact Decimal price to integer ticks or raise if off-tick."""
        p = to_decimal(price)
        if p <= ZERO or p % self.tick_size != ZERO:
            raise AccountingError(
                f"Price {p} is not a positive multiple of tick_size {self.tick_size}"
            )
        return int(p // self.tick_size)

    def ticks_to_price(self, ticks: int) -> Decimal:
        """Convert integer engine ticks back to Decimal price."""
        return Decimal(ticks) * self.tick_size

    def qty_to_lots(self, qty: Decimal) -> int:
        """Convert an exact Decimal quantity to integer lots or raise if off-lot."""
        q = to_decimal(qty)
        if q <= ZERO or q % self.lot_size != ZERO:
            raise AccountingError(
                f"Quantity {q} is not a positive multiple of lot_size {self.lot_size}"
            )
        return int(q // self.lot_size)

    def lots_to_qty(self, lots: int) -> Decimal:
        """Convert integer engine lots back to Decimal quantity."""
        return Decimal(lots) * self.lot_size

    def compute_fee_and_rebate(self, notional: Decimal, is_maker: bool) -> tuple[Decimal, Decimal]:
        """Return (fee, rebate) in account currency for a fill notional."""
        if is_maker:
            fee = quantize_money(notional * self.maker_fee_bps / BPS_DIVISOR)
            rebate = quantize_money(notional * self.maker_rebate_bps / BPS_DIVISOR)
            return fee, rebate
        fee = quantize_money(notional * self.taker_fee_bps / BPS_DIVISOR)
        return fee, ZERO

    def max_taker_fee(self, notional: Decimal) -> Decimal:
        """Worst-case fee reserved on order submission."""
        return quantize_money(notional * max(self.taker_fee_bps, self.maker_fee_bps) / BPS_DIVISOR)
