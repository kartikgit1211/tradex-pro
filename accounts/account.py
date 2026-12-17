"""Participant accounts, positions, average cost, P&L, reserves, and trade settlement."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from accounts.ledger import DoubleEntryLedger, PostingLine
from accounts.types import (
    ZERO,
    AccountingError,
    ExchangeRules,
    InsufficientFundsError,
    LedgerAccount,
    LedgerEntryType,
    quantize_money,
    to_decimal,
)
from engine.types import Side


@dataclass(slots=True)
class Position:
    """Tracks position quantity, reserved sell qty, exact cost basis, avg cost, and realized P&L."""

    symbol: str
    qty: Decimal = ZERO  # positive=long, negative=short
    reserved_qty: Decimal = ZERO  # locked by resting sell orders (long-only mode)
    cost_basis: Decimal = ZERO  # signed exact cost basis matching ledger POSITION_COST
    avg_cost: Decimal = ZERO
    realized_pnl: Decimal = ZERO

    @property
    def available_qty(self) -> Decimal:
        """Quantity available to sell without shorting."""
        return self.qty - self.reserved_qty

    def unrealized_pnl(self, mark_price: Decimal) -> Decimal:
        """Compute mark-to-market unrealized P&L for this position."""
        mp = to_decimal(mark_price)
        if self.qty == ZERO:
            return ZERO
        return quantize_money(self.qty * mp - self.cost_basis)


@dataclass(frozen=True, slots=True)
class OrderReserve:
    """Tracks active cash or quantity reserve held for an open order."""

    order_id: str
    account_id: str
    symbol: str
    side: Side
    reserved_cash: Decimal = ZERO
    reserved_qty: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class SettledTradeRecord:
    """Structured trade execution record for account reporting and CSV export."""

    trade_id: str
    order_id: str
    account_id: str
    symbol: str
    side: Side
    qty: Decimal
    price: Decimal
    notional: Decimal
    fee: Decimal
    rebate: Decimal
    realized_pnl: Decimal
    is_maker: bool
    timestamp_ns: int


@dataclass(slots=True)
class Account:
    """Currency-segregated participant trading account."""

    account_id: str
    participant_id: str
    currency: str
    cash_balance: Decimal = ZERO
    reserved_cash: Decimal = ZERO
    is_margin_enabled: bool = False
    initial_margin_ratio: Decimal = Decimal("0.50")
    maintenance_margin_ratio: Decimal = Decimal("0.25")
    total_fees: Decimal = ZERO
    total_rebates: Decimal = ZERO
    positions: dict[str, Position] = field(default_factory=dict)

    @property
    def total_cash(self) -> Decimal:
        """Total cash on deposit (free + reserved)."""
        return self.cash_balance + self.reserved_cash

    def get_position(self, symbol: str) -> Position:
        """Return Position for symbol, creating a zero position if absent."""
        pos = self.positions.get(symbol)
        if pos is None:
            pos = Position(symbol=symbol)
            self.positions[symbol] = pos
        return pos

    def gross_market_value(self, mark_prices: dict[str, Decimal]) -> Decimal:
        """Sum of abs(qty) * mark_price across all open positions."""
        total = ZERO
        for sym, pos in self.positions.items():
            if pos.qty != ZERO:
                mp = to_decimal(mark_prices.get(sym, pos.avg_cost))
                total += abs(pos.qty) * mp
        return quantize_money(total)

    def net_market_value(self, mark_prices: dict[str, Decimal]) -> Decimal:
        """Signed market value across all positions."""
        total = ZERO
        for sym, pos in self.positions.items():
            if pos.qty != ZERO:
                mp = to_decimal(mark_prices.get(sym, pos.avg_cost))
                total += pos.qty * mp
        return quantize_money(total)

    def total_unrealized_pnl(self, mark_prices: dict[str, Decimal]) -> Decimal:
        """Aggregate unrealized P&L across all positions."""
        total = ZERO
        for sym, pos in self.positions.items():
            if pos.qty != ZERO:
                mp = to_decimal(mark_prices.get(sym, pos.avg_cost))
                total += pos.unrealized_pnl(mp)
        return quantize_money(total)

    def total_realized_pnl(self) -> Decimal:
        """Aggregate gross realized P&L across all positions."""
        return quantize_money(sum((p.realized_pnl for p in self.positions.values()), ZERO))

    def equity(self, mark_prices: dict[str, Decimal]) -> Decimal:
        """Net liquidation value = total_cash + signed position market value."""
        return quantize_money(self.total_cash + self.net_market_value(mark_prices))

    def buying_power(self, mark_prices: dict[str, Decimal]) -> Decimal:
        """Available buying power in account currency."""
        if not self.is_margin_enabled:
            return max(ZERO, self.cash_balance)
        eq = self.equity(mark_prices)
        gross_mv = self.gross_market_value(mark_prices)
        # Reserved cash already reflects open buy commitments; remaining margin excess / ratio
        req_margin = quantize_money(gross_mv * self.initial_margin_ratio) + self.reserved_cash
        excess_equity = eq - req_margin
        if excess_equity <= ZERO:
            return ZERO
        return quantize_money(excess_equity / self.initial_margin_ratio)


class AccountManager:
    """Manages accounts, double-entry ledger postings, reserves, and trade settlement."""

    def __init__(self, ledger: DoubleEntryLedger | None = None) -> None:
        self.ledger = ledger if ledger is not None else DoubleEntryLedger()
        self._accounts: dict[str, Account] = {}
        self._reserves: dict[str, OrderReserve] = {}
        self._trades: list[SettledTradeRecord] = []

    @property
    def trades(self) -> tuple[SettledTradeRecord, ...]:
        """Return immutable tuple of all settled trade records."""
        return tuple(self._trades)

    def create_account(
        self,
        *,
        account_id: str,
        participant_id: str,
        currency: str,
        initial_cash: Decimal | int | str = ZERO,
        is_margin_enabled: bool = False,
        initial_margin_ratio: Decimal = Decimal("0.50"),
        maintenance_margin_ratio: Decimal = Decimal("0.25"),
        timestamp_ns: int = 0,
    ) -> Account:
        """Create a currency-segregated account and deposit optional starting capital."""
        if account_id in self._accounts:
            raise AccountingError(f"Duplicate account_id: {account_id}")
        acct = Account(
            account_id=account_id,
            participant_id=participant_id,
            currency=currency,
            is_margin_enabled=is_margin_enabled,
            initial_margin_ratio=to_decimal(initial_margin_ratio),
            maintenance_margin_ratio=to_decimal(maintenance_margin_ratio),
        )
        self._accounts[account_id] = acct
        init_amt = to_decimal(initial_cash)
        if init_amt < ZERO:
            raise AccountingError("Initial cash cannot be negative")
        if init_amt > ZERO:
            self.deposit(
                account_id=account_id,
                amount=init_amt,
                reference_id=f"init-{account_id}",
                timestamp_ns=timestamp_ns,
            )
        return acct

    def get_account(self, account_id: str) -> Account:
        """Fetch account by ID or raise AccountingError."""
        acct = self._accounts.get(account_id)
        if acct is None:
            raise AccountingError(f"Unknown account_id: {account_id}")
        return acct

    def list_accounts(self) -> tuple[Account, ...]:
        """Return all managed accounts."""
        return tuple(self._accounts.values())

    def deposit(
        self,
        *,
        account_id: str,
        amount: Decimal | int | str,
        reference_id: str,
        timestamp_ns: int = 0,
    ) -> str:
        """Deposit cash into an account with balanced CASH/CAPITAL ledger entries."""
        amt = quantize_money(to_decimal(amount))
        if amt <= ZERO:
            raise AccountingError("Deposit amount must be positive")
        acct = self.get_account(account_id)
        tx_id = self.ledger.post(
            account_id=acct.account_id,
            currency=acct.currency,
            entry_type=LedgerEntryType.DEPOSIT,
            reference_id=reference_id,
            timestamp_ns=timestamp_ns,
            lines=[
                PostingLine(LedgerAccount.CASH, debit=amt, description="Cash deposit"),
                PostingLine(LedgerAccount.CAPITAL, credit=amt, description="Capital funding"),
            ],
        )
        acct.cash_balance += amt
        return tx_id

    def withdraw(
        self,
        *,
        account_id: str,
        amount: Decimal | int | str,
        reference_id: str,
        timestamp_ns: int = 0,
    ) -> str:
        """Withdraw available cash from an account."""
        amt = quantize_money(to_decimal(amount))
        if amt <= ZERO:
            raise AccountingError("Withdrawal amount must be positive")
        acct = self.get_account(account_id)
        if acct.cash_balance < amt:
            raise InsufficientFundsError(
                f"Cannot withdraw {amt}: available cash is {acct.cash_balance}"
            )
        tx_id = self.ledger.post(
            account_id=acct.account_id,
            currency=acct.currency,
            entry_type=LedgerEntryType.WITHDRAWAL,
            reference_id=reference_id,
            timestamp_ns=timestamp_ns,
            lines=[
                PostingLine(LedgerAccount.CAPITAL, debit=amt, description="Capital withdrawal"),
                PostingLine(LedgerAccount.CASH, credit=amt, description="Cash withdrawal"),
            ],
        )
        acct.cash_balance -= amt
        return tx_id

    def adjust_cash(
        self,
        *,
        account_id: str,
        delta: Decimal | int | str,
        reference_id: str,
        description: str = "Manual adjustment",
        timestamp_ns: int = 0,
    ) -> str:
        """Post an explicit administrative credit or debit adjustment."""
        amt = quantize_money(to_decimal(delta))
        if amt == ZERO:
            raise AccountingError("Adjustment delta cannot be zero")
        acct = self.get_account(account_id)
        if amt > ZERO:
            lines = [
                PostingLine(LedgerAccount.CASH, debit=amt, description=description),
                PostingLine(LedgerAccount.CAPITAL, credit=amt, description=description),
            ]
        else:
            abs_amt = abs(amt)
            if not acct.is_margin_enabled and acct.cash_balance < abs_amt:
                raise InsufficientFundsError("Adjustment would drive non-margin cash negative")
            lines = [
                PostingLine(LedgerAccount.CAPITAL, debit=abs_amt, description=description),
                PostingLine(LedgerAccount.CASH, credit=abs_amt, description=description),
            ]
        tx_id = self.ledger.post(
            account_id=acct.account_id,
            currency=acct.currency,
            entry_type=LedgerEntryType.ADJUSTMENT,
            reference_id=reference_id,
            timestamp_ns=timestamp_ns,
            lines=lines,
        )
        acct.cash_balance += amt
        return tx_id

    def reserve_for_order(
        self,
        *,
        account_id: str,
        order_id: str,
        symbol: str,
        side: Side,
        qty: Decimal,
        reserve_price: Decimal,
        rules: ExchangeRules,
        allow_short: bool = False,
        timestamp_ns: int = 0,
    ) -> OrderReserve:
        """Lock buying power (BUY) or holdings (SELL, non-short) before order matching."""
        if order_id in self._reserves:
            raise AccountingError(f"Reserve already exists for order {order_id}")
        acct = self.get_account(account_id)
        q = to_decimal(qty)
        p = to_decimal(reserve_price)

        if side is Side.BUY:
            notional = quantize_money(q * p)
            max_fee = rules.max_taker_fee(notional)
            needed = notional + max_fee
            if not acct.is_margin_enabled and acct.cash_balance < needed:
                raise InsufficientFundsError(
                    f"Insufficient cash: available={acct.cash_balance}, required={needed}"
                )
            # In margin mode, reserve up to available cash (or exact needed if covered by cash)
            cash_to_lock = min(acct.cash_balance, needed) if acct.is_margin_enabled else needed
            if cash_to_lock > ZERO:
                self.ledger.post(
                    account_id=acct.account_id,
                    currency=acct.currency,
                    entry_type=LedgerEntryType.RESERVE,
                    reference_id=order_id,
                    timestamp_ns=timestamp_ns,
                    lines=[
                        PostingLine(
                            LedgerAccount.RESERVED_CASH,
                            debit=cash_to_lock,
                            description=f"Reserve for BUY {symbol}",
                        ),
                        PostingLine(
                            LedgerAccount.CASH,
                            credit=cash_to_lock,
                            description=f"Lock cash for BUY {symbol}",
                        ),
                    ],
                )
                acct.cash_balance -= cash_to_lock
                acct.reserved_cash += cash_to_lock
            res = OrderReserve(
                order_id=order_id,
                account_id=account_id,
                symbol=symbol,
                side=side,
                reserved_cash=cash_to_lock,
            )
            self._reserves[order_id] = res
            return res

        # SELL side
        pos = acct.get_position(symbol)
        if not allow_short and not acct.is_margin_enabled:
            if pos.available_qty < q:
                raise InsufficientFundsError(
                    f"Insufficient {symbol} holdings: available={pos.available_qty}, required={q}"
                )
            pos.reserved_qty += q
            res = OrderReserve(
                order_id=order_id,
                account_id=account_id,
                symbol=symbol,
                side=side,
                reserved_qty=q,
            )
            self._reserves[order_id] = res
            return res

        # Margin / short-enabled sell: lock any positive long holdings up to q, rest is short
        lock_qty = min(max(ZERO, pos.available_qty), q)
        pos.reserved_qty += lock_qty
        res = OrderReserve(
            order_id=order_id,
            account_id=account_id,
            symbol=symbol,
            side=side,
            reserved_qty=lock_qty,
        )
        self._reserves[order_id] = res
        return res

    def release_order_reserve(
        self,
        *,
        order_id: str,
        timestamp_ns: int = 0,
    ) -> None:
        """Release any remaining cash or position reserve when an order cancels/expires."""
        res = self._reserves.pop(order_id, None)
        if res is None:
            return
        acct = self.get_account(res.account_id)
        if res.reserved_cash > ZERO:
            release_amt = min(acct.reserved_cash, res.reserved_cash)
            if release_amt > ZERO:
                self.ledger.post(
                    account_id=acct.account_id,
                    currency=acct.currency,
                    entry_type=LedgerEntryType.RELEASE,
                    reference_id=order_id,
                    timestamp_ns=timestamp_ns,
                    lines=[
                        PostingLine(
                            LedgerAccount.CASH,
                            debit=release_amt,
                            description=f"Release unused reserve {order_id}",
                        ),
                        PostingLine(
                            LedgerAccount.RESERVED_CASH,
                            credit=release_amt,
                            description=f"Unreserve cash {order_id}",
                        ),
                    ],
                )
                acct.reserved_cash -= release_amt
                acct.cash_balance += release_amt
        if res.reserved_qty > ZERO:
            pos = acct.get_position(res.symbol)
            pos.reserved_qty = max(ZERO, pos.reserved_qty - res.reserved_qty)

    def settle_fill(
        self,
        *,
        account_id: str,
        trade_id: str,
        order_id: str,
        symbol: str,
        side: Side,
        fill_qty: Decimal,
        fill_price: Decimal,
        is_maker: bool,
        rules: ExchangeRules,
        order_completed: bool = False,
        timestamp_ns: int = 0,
    ) -> SettledTradeRecord:
        """Settle a fill against account cash, positions, avg cost, P&L, fees, and ledger."""
        acct = self.get_account(account_id)
        q = to_decimal(fill_qty)
        p = to_decimal(fill_price)
        if q <= ZERO or p <= ZERO:
            raise AccountingError("Fill qty and price must be positive")

        notional = quantize_money(q * p)
        fee, rebate = rules.compute_fee_and_rebate(notional, is_maker=is_maker)

        # Release matching portion (or full available) of order reserve first
        res = self._reserves.get(order_id)
        if res is not None:
            if res.reserved_cash > ZERO:
                to_unreserve = min(res.reserved_cash, notional + fee)
                if order_completed:
                    to_unreserve = res.reserved_cash
                if to_unreserve > ZERO:
                    self.ledger.post(
                        account_id=acct.account_id,
                        currency=acct.currency,
                        entry_type=LedgerEntryType.RELEASE,
                        reference_id=trade_id,
                        timestamp_ns=timestamp_ns,
                        lines=[
                            PostingLine(
                                LedgerAccount.CASH,
                                debit=to_unreserve,
                                description=f"Unreserve for fill {trade_id}",
                            ),
                            PostingLine(
                                LedgerAccount.RESERVED_CASH,
                                credit=to_unreserve,
                                description=f"Consume reserve {order_id}",
                            ),
                        ],
                    )
                    acct.reserved_cash -= to_unreserve
                    acct.cash_balance += to_unreserve
                    self._reserves[order_id] = OrderReserve(
                        order_id=res.order_id,
                        account_id=res.account_id,
                        symbol=res.symbol,
                        side=res.side,
                        reserved_cash=res.reserved_cash - to_unreserve,
                        reserved_qty=res.reserved_qty,
                    )
            if res.reserved_qty > ZERO:
                pos_for_res = acct.get_position(symbol)
                qty_release = res.reserved_qty if order_completed else min(res.reserved_qty, q)
                pos_for_res.reserved_qty = max(ZERO, pos_for_res.reserved_qty - qty_release)
                res_after = self._reserves[order_id]
                self._reserves[order_id] = OrderReserve(
                    order_id=res_after.order_id,
                    account_id=res_after.account_id,
                    symbol=res_after.symbol,
                    side=res_after.side,
                    reserved_cash=res_after.reserved_cash,
                    reserved_qty=res_after.reserved_qty - qty_release,
                )
            if order_completed:
                self._reserves.pop(order_id, None)

        # Update position & post exact double-entry trade lines
        pos = acct.get_position(symbol)
        signed_delta = q if side is Side.BUY else -q
        realized = self._apply_position_fill_and_post(
            acct=acct,
            pos=pos,
            signed_delta=signed_delta,
            fill_price=p,
            trade_id=trade_id,
            timestamp_ns=timestamp_ns,
        )

        # Post fee and/or rebate separately for crystal-clear auditability
        if fee > ZERO:
            if not acct.is_margin_enabled and acct.cash_balance < fee:
                raise InsufficientFundsError(
                    f"Insufficient cash for fee {fee}: cash_balance={acct.cash_balance}"
                )
            self.ledger.post(
                account_id=acct.account_id,
                currency=acct.currency,
                entry_type=LedgerEntryType.FEE,
                reference_id=trade_id,
                timestamp_ns=timestamp_ns,
                lines=[
                    PostingLine(LedgerAccount.FEES, debit=fee, description=f"Trade fee {symbol}"),
                    PostingLine(LedgerAccount.CASH, credit=fee, description=f"Pay fee {symbol}"),
                ],
            )
            acct.cash_balance -= fee
            acct.total_fees += fee

        if rebate > ZERO:
            self.ledger.post(
                account_id=acct.account_id,
                currency=acct.currency,
                entry_type=LedgerEntryType.REBATE,
                reference_id=trade_id,
                timestamp_ns=timestamp_ns,
                lines=[
                    PostingLine(
                        LedgerAccount.CASH, credit=ZERO, debit=rebate, description="Maker rebate"
                    ),
                    PostingLine(
                        LedgerAccount.REBATES, credit=rebate, description=f"Maker rebate {symbol}"
                    ),
                ],
            )
            acct.cash_balance += rebate
            acct.total_rebates += rebate

        rec = SettledTradeRecord(
            trade_id=trade_id,
            order_id=order_id,
            account_id=account_id,
            symbol=symbol,
            side=side,
            qty=q,
            price=p,
            notional=notional,
            fee=fee,
            rebate=rebate,
            realized_pnl=realized,
            is_maker=is_maker,
            timestamp_ns=timestamp_ns,
        )
        self._trades.append(rec)
        return rec

    def _apply_position_fill_and_post(
        self,
        *,
        acct: Account,
        pos: Position,
        signed_delta: Decimal,
        fill_price: Decimal,
        trade_id: str,
        timestamp_ns: int,
    ) -> Decimal:
        """Update position avg_cost & realized_pnl and post balanced trade entries."""
        old_qty = pos.qty
        old_cost_basis = pos.cost_basis  # exact qty * avg_cost
        total_realized = ZERO
        lines: list[PostingLine] = []

        # Case 1: Opening or adding in same direction (or flat -> new)
        if (
            old_qty == ZERO
            or (old_qty > ZERO and signed_delta > ZERO)
            or (old_qty < ZERO and signed_delta < ZERO)
        ):
            new_qty = old_qty + signed_delta
            fill_notional = quantize_money(abs(signed_delta) * fill_price)
            if signed_delta > ZERO:
                if not acct.is_margin_enabled and acct.cash_balance < fill_notional:
                    raise InsufficientFundsError(
                        f"Insufficient cash for purchase {fill_notional}: {acct.cash_balance}"
                    )
                lines.append(
                    PostingLine(
                        LedgerAccount.POSITION_COST,
                        debit=fill_notional,
                        description=f"Buy {pos.symbol}",
                    )
                )
                lines.append(
                    PostingLine(
                        LedgerAccount.CASH,
                        credit=fill_notional,
                        description=f"Pay buy {pos.symbol}",
                    )
                )
                acct.cash_balance -= fill_notional
                new_basis = old_cost_basis + fill_notional
            else:
                lines.append(
                    PostingLine(
                        LedgerAccount.CASH,
                        debit=fill_notional,
                        description=f"Short proceeds {pos.symbol}",
                    )
                )
                lines.append(
                    PostingLine(
                        LedgerAccount.POSITION_COST,
                        credit=fill_notional,
                        description=f"Open short {pos.symbol}",
                    )
                )
                acct.cash_balance += fill_notional
                new_basis = old_cost_basis - fill_notional

            pos.qty = new_qty
            pos.cost_basis = new_basis
            pos.avg_cost = quantize_money(abs(new_basis) / abs(new_qty))
        else:
            # Case 2: Closing (partially/fully) or flipping position direction
            close_qty = min(abs(old_qty), abs(signed_delta))
            open_qty = abs(signed_delta) - close_qty
            # Exact closed cost basis so remaining cost_basis matches ledger POSITION_COST
            if close_qty == abs(old_qty):
                closed_basis = abs(old_cost_basis)
            else:
                closed_basis = quantize_money(abs(old_cost_basis) * close_qty / abs(old_qty))
            close_notional = quantize_money(close_qty * fill_price)

            if old_qty > ZERO:
                # Closing long via SELL
                pnl = close_notional - closed_basis
                lines.append(
                    PostingLine(
                        LedgerAccount.CASH,
                        debit=close_notional,
                        description=f"Sell proceeds {pos.symbol}",
                    )
                )
                lines.append(
                    PostingLine(
                        LedgerAccount.POSITION_COST,
                        credit=closed_basis,
                        description=f"Relieve cost {pos.symbol}",
                    )
                )
                if pnl > ZERO:
                    lines.append(
                        PostingLine(
                            LedgerAccount.REALIZED_PNL,
                            credit=pnl,
                            description=f"Realized gain {pos.symbol}",
                        )
                    )
                elif pnl < ZERO:
                    lines.append(
                        PostingLine(
                            LedgerAccount.REALIZED_PNL,
                            debit=abs(pnl),
                            description=f"Realized loss {pos.symbol}",
                        )
                    )
                acct.cash_balance += close_notional
            else:
                # Closing short via BUY cover
                pnl = closed_basis - close_notional
                if not acct.is_margin_enabled and acct.cash_balance < close_notional:
                    raise InsufficientFundsError("Insufficient cash to cover short")
                lines.append(
                    PostingLine(
                        LedgerAccount.POSITION_COST,
                        debit=closed_basis,
                        description=f"Relieve short basis {pos.symbol}",
                    )
                )
                lines.append(
                    PostingLine(
                        LedgerAccount.CASH,
                        credit=close_notional,
                        description=f"Cover short {pos.symbol}",
                    )
                )
                if pnl > ZERO:
                    lines.append(
                        PostingLine(
                            LedgerAccount.REALIZED_PNL,
                            credit=pnl,
                            description=f"Short realized gain {pos.symbol}",
                        )
                    )
                elif pnl < ZERO:
                    lines.append(
                        PostingLine(
                            LedgerAccount.REALIZED_PNL,
                            debit=abs(pnl),
                            description=f"Short realized loss {pos.symbol}",
                        )
                    )
                acct.cash_balance -= close_notional

            pos.realized_pnl += pnl
            total_realized = pnl

            if open_qty == ZERO:
                pos.qty = old_qty + signed_delta
                if pos.qty == ZERO:
                    pos.cost_basis = ZERO
                    pos.avg_cost = ZERO
                else:
                    rem_basis = abs(old_cost_basis) - closed_basis
                    pos.cost_basis = rem_basis if pos.qty > ZERO else -rem_basis
                    pos.avg_cost = quantize_money(rem_basis / abs(pos.qty))
            else:
                # Flipped side: open remainder at fill_price
                open_notional = quantize_money(open_qty * fill_price)
                if signed_delta > ZERO:
                    lines.append(
                        PostingLine(
                            LedgerAccount.POSITION_COST,
                            debit=open_notional,
                            description=f"Open flipped long {pos.symbol}",
                        )
                    )
                    lines.append(
                        PostingLine(
                            LedgerAccount.CASH,
                            credit=open_notional,
                            description=f"Pay flipped long {pos.symbol}",
                        )
                    )
                    acct.cash_balance -= open_notional
                    pos.qty = open_qty
                    pos.cost_basis = open_notional
                else:
                    lines.append(
                        PostingLine(
                            LedgerAccount.CASH,
                            debit=open_notional,
                            description=f"Short flip proceeds {pos.symbol}",
                        )
                    )
                    lines.append(
                        PostingLine(
                            LedgerAccount.POSITION_COST,
                            credit=open_notional,
                            description=f"Open flipped short {pos.symbol}",
                        )
                    )
                    acct.cash_balance += open_notional
                    pos.qty = -open_qty
                    pos.cost_basis = -open_notional
                pos.avg_cost = fill_price

        self.ledger.post(
            account_id=acct.account_id,
            currency=acct.currency,
            entry_type=LedgerEntryType.TRADE,
            reference_id=trade_id,
            timestamp_ns=timestamp_ns,
            lines=lines,
        )
        return total_realized
