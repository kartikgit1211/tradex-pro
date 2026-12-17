"""Execution bridge connecting RiskEngine, AccountManager, and MatchingEngine."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from accounts.account import AccountManager, SettledTradeRecord
from accounts.types import ExchangeRules
from engine.events import CommandResult, EventType
from engine.matching import MatchingEngine, OrderRequest
from engine.types import OrderStatus, OrderType, Side, STPPolicy, TimeInForce
from risk.limits import PreTradeCheckResult, RiskEngine, RiskEvent
from risk.margin import MarginEvaluation, plan_forced_liquidation


@dataclass(frozen=True, slots=True)
class GatewayOrderResult:
    """End-to-end result of pre-trade risk check, matching, and ledger settlement."""

    accepted: bool
    order_id: str
    risk_check: PreTradeCheckResult
    command_result: CommandResult | None = None
    settled_trades: tuple[SettledTradeRecord, ...] = ()


class OrderRiskGateway:
    """Routes orders through pre-trade risk -> reserve -> MatchingEngine -> settlement."""

    def __init__(
        self,
        *,
        matching_engine: MatchingEngine,
        account_manager: AccountManager,
        risk_engine: RiskEngine,
        rules_by_symbol: dict[str, ExchangeRules],
    ) -> None:
        self.matching_engine = matching_engine
        self.account_manager = account_manager
        self.risk_engine = risk_engine
        self.rules_by_symbol = dict(rules_by_symbol)
        self._order_accounts: dict[str, str] = {}

    def register_symbol(self, symbol: str, rules: ExchangeRules) -> None:
        """Register symbol rules and ensure symbol book exists on matching engine."""
        self.rules_by_symbol[symbol] = rules
        self.matching_engine.register_symbol(symbol, tick_size=1, lot_size=1)

    def submit_order(
        self,
        *,
        order_id: str,
        account_id: str,
        symbol: str,
        side: Side,
        order_type: OrderType,
        qty: Decimal,
        limit_price: Decimal | None = None,
        stop_price: Decimal | None = None,
        display_qty: Decimal | None = None,
        tif: TimeInForce = TimeInForce.GTC,
        stp_policy: STPPolicy | None = None,
        idempotency_key: str | None = None,
        mark_prices: dict[str, Decimal] | None = None,
        timestamp_ns: int = 0,
    ) -> GatewayOrderResult:
        """Validate risk, reserve funds/holdings, match on book, and settle fills."""
        acct = self.account_manager.get_account(account_id)
        rules = self.rules_by_symbol[symbol]
        prices = mark_prices if mark_prices is not None else {}

        l1 = self.matching_engine.get_l1(symbol)
        ref_price: Decimal | None = prices.get(symbol)
        if ref_price is None and l1.last_trade_price is not None:
            ref_price = rules.ticks_to_price(l1.last_trade_price)

        check = self.risk_engine.check_pre_trade(
            account=acct,
            symbol=symbol,
            side=side,
            order_type=order_type,
            qty=qty,
            limit_price=limit_price,
            reference_price=ref_price,
            mark_prices=prices,
            rules=rules,
            timestamp_ns=timestamp_ns,
        )
        if not check.approved:
            return GatewayOrderResult(
                accepted=False,
                order_id=order_id,
                risk_check=check,
            )

        # Quantize exact Decimal quantities/prices to integer engine lots/ticks
        lots = rules.qty_to_lots(qty)
        price_ticks = rules.price_to_ticks(limit_price) if limit_price is not None else None
        stop_ticks = rules.price_to_ticks(stop_price) if stop_price is not None else None
        disp_lots = rules.qty_to_lots(display_qty) if display_qty is not None else None

        reserve_px = limit_price if limit_price is not None else ref_price
        assert reserve_px is not None
        limits = self.risk_engine.get_limits(account_id)

        self.account_manager.reserve_for_order(
            account_id=account_id,
            order_id=order_id,
            symbol=symbol,
            side=side,
            qty=qty,
            reserve_price=reserve_px,
            rules=rules,
            allow_short=limits.allow_short,
            timestamp_ns=timestamp_ns,
        )
        self._order_accounts[order_id] = account_id

        cmd_res = self.matching_engine.submit_order(
            OrderRequest(
                order_id=order_id,
                symbol=symbol,
                participant_id=acct.participant_id,
                side=side,
                order_type=order_type,
                qty=lots,
                price=price_ticks,
                stop_price=stop_ticks,
                display_qty=disp_lots,
                tif=tif,
                stp_policy=stp_policy,
                idempotency_key=idempotency_key,
            )
        )

        settled = self._process_engine_events(cmd_res, rules=rules, timestamp_ns=timestamp_ns)
        return GatewayOrderResult(
            accepted=cmd_res.status != OrderStatus.REJECTED.value,
            order_id=cmd_res.order_id,
            risk_check=check,
            command_result=cmd_res,
            settled_trades=settled,
        )

    def cancel_order(
        self,
        *,
        account_id: str,
        symbol: str,
        order_id: str,
        timestamp_ns: int = 0,
    ) -> CommandResult:
        """Cancel an active order on the matching engine and release any unused reserve."""
        acct = self.account_manager.get_account(account_id)
        rules = self.rules_by_symbol[symbol]
        cmd_res = self.matching_engine.cancel_order(
            symbol=symbol,
            order_id=order_id,
            participant_id=acct.participant_id,
        )
        self._process_engine_events(cmd_res, rules=rules, timestamp_ns=timestamp_ns)
        return cmd_res

    def enforce_margin(
        self,
        *,
        account_id: str,
        mark_prices: dict[str, Decimal],
        auto_liquidate: bool = True,
        timestamp_ns: int = 0,
    ) -> tuple[MarginEvaluation, tuple[GatewayOrderResult, ...], RiskEvent | None]:
        """Evaluate margin and optionally submit forced liquidation orders through matching."""
        acct = self.account_manager.get_account(account_id)
        eval_res, intents, risk_ev = plan_forced_liquidation(
            account=acct,
            mark_prices=mark_prices,
            rules_by_symbol=self.rules_by_symbol,
            risk_engine=self.risk_engine,
            timestamp_ns=timestamp_ns,
        )
        if not auto_liquidate or not intents:
            return eval_res, (), risk_ev

        results: list[GatewayOrderResult] = []
        for idx, intent in enumerate(intents):
            rules = self.rules_by_symbol[intent.symbol]
            liq_oid = f"liq-{account_id}-{timestamp_ns}-{idx}"
            lots = rules.qty_to_lots(intent.qty)
            self._order_accounts[liq_oid] = account_id
            cmd_res = self.matching_engine.submit_order(
                OrderRequest(
                    order_id=liq_oid,
                    symbol=intent.symbol,
                    participant_id=acct.participant_id,
                    side=intent.side,
                    order_type=OrderType.MARKET,
                    qty=lots,
                    tif=TimeInForce.IOC,
                )
            )
            settled = self._process_engine_events(cmd_res, rules=rules, timestamp_ns=timestamp_ns)
            results.append(
                GatewayOrderResult(
                    accepted=cmd_res.status != OrderStatus.REJECTED.value,
                    order_id=liq_oid,
                    risk_check=PreTradeCheckResult(approved=True),
                    command_result=cmd_res,
                    settled_trades=settled,
                )
            )
        return eval_res, tuple(results), risk_ev

    def _process_engine_events(
        self,
        cmd_res: CommandResult,
        *,
        rules: ExchangeRules,
        timestamp_ns: int,
    ) -> tuple[SettledTradeRecord, ...]:
        settled: list[SettledTradeRecord] = []
        for ev in cmd_res.events:
            if ev.event_type is EventType.FILL:
                oid = str(ev.payload["order_id"])
                acct_id = self._order_accounts.get(oid)
                if acct_id is None:
                    continue
                fill_qty = rules.lots_to_qty(int(ev.payload["qty"]))
                fill_price = rules.ticks_to_price(int(ev.payload["price"]))
                is_maker = ev.payload["liquidity_role"] == "MAKER"
                leaves_qty = int(ev.payload["leaves_qty"])
                rec = self.account_manager.settle_fill(
                    account_id=acct_id,
                    trade_id=str(ev.payload["trade_id"]),
                    order_id=oid,
                    symbol=ev.symbol,
                    side=Side(ev.payload["side"]),
                    fill_qty=fill_qty,
                    fill_price=fill_price,
                    is_maker=is_maker,
                    rules=rules,
                    order_completed=(leaves_qty == 0),
                    timestamp_ns=ev.timestamp_ns or timestamp_ns,
                )
                settled.append(rec)
            elif ev.event_type in (
                EventType.ORDER_CANCELLED,
                EventType.ORDER_REJECTED,
                EventType.ORDER_EXPIRED,
            ):
                oid = str(ev.payload["order_id"])
                self.account_manager.release_order_reserve(
                    order_id=oid,
                    timestamp_ns=ev.timestamp_ns or timestamp_ns,
                )
        return tuple(settled)
