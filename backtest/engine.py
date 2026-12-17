"""Causal event-driven backtest engine supporting built-ins and sandboxed user code."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from accounts import AccountManager, ExchangeRules, reconcile_account
from accounts.types import ZERO, quantize_money
from backtest.fill_model import FillModelConfig, simulate_bar_fill
from backtest.metrics import BacktestMetrics, compute_backtest_metrics
from engine.types import Side
from market_data.bars import BarData
from strategies.builtins import BUILTIN_STRATEGY_REGISTRY
from strategies.sandbox import SandboxedStrategyRunner, SandboxLimits
from strategies.sdk import FillEvent, Strategy, StrategyContext, TickEvent, TimerEvent


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    """Configuration for a causal backtest run."""

    initial_capital: Decimal = Decimal("100000")
    currency: str = "USD"
    rules: ExchangeRules = field(default_factory=ExchangeRules)
    fill_config: FillModelConfig = field(default_factory=FillModelConfig)
    periods_per_year: int = 252
    sandbox_limits: SandboxLimits = field(default_factory=SandboxLimits)


@dataclass(frozen=True, slots=True)
class BacktestTrade:
    """Single executed backtest blotter trade."""

    trade_id: str
    order_id: str
    symbol: str
    side: str
    qty: Decimal
    price: Decimal
    slippage: Decimal
    fee: Decimal
    realized_pnl: Decimal
    timestamp: datetime


@dataclass(frozen=True, slots=True)
class EquityPoint:
    """Point along the backtest equity and drawdown curve."""

    timestamp: datetime
    equity: Decimal
    drawdown_pct: float


@dataclass(frozen=True, slots=True)
class BacktestResult:
    """Complete output of a backtest run."""

    strategy_name: str
    params: dict[str, Any]
    data_source: str
    symbols: tuple[str, ...]
    start_ts: datetime
    end_ts: datetime
    metrics: BacktestMetrics
    equity_curve: tuple[EquityPoint, ...]
    trades: tuple[BacktestTrade, ...]
    logs: tuple[str, ...]
    assumptions: dict[str, str]


@dataclass(slots=True)
class _PendingBacktestOrder:
    order_id: str
    symbol: str
    side: Side
    order_type: str
    remaining_qty: Decimal
    limit_price: Decimal | None
    tif: str
    eligible_bar_idx: int


def run_backtest(
    *,
    bars_by_symbol: dict[str, list[BarData]],
    strategy_name: str | None = None,
    source_code: str | None = None,
    params: dict[str, Any] | None = None,
    config: BacktestConfig | None = None,
) -> BacktestResult:
    """Run a strictly causal backtest (built-in or Rule 9 sandboxed user strategy)."""
    if not bars_by_symbol:
        raise ValueError("bars_by_symbol cannot be empty")
    if strategy_name is None and source_code is None:
        raise ValueError("Provide either strategy_name or source_code")

    cfg = config or BacktestConfig()
    # Merge multi-symbol bars into strict chronological order
    timeline: list[tuple[datetime, str, int, BarData]] = []
    per_sym_idx: dict[str, int] = {}
    for sym in sorted(bars_by_symbol.keys()):
        sym_bars = sorted(bars_by_symbol[sym], key=lambda b: b.timestamp)
        per_sym_idx[sym] = 0
        for idx, b in enumerate(sym_bars):
            timeline.append((b.timestamp, sym, idx, b))
    timeline.sort(key=lambda item: (item[0], item[1]))
    if not timeline:
        raise ValueError("No bars supplied for backtest")

    acct_mgr = AccountManager()
    acct = acct_mgr.create_account(
        account_id="bt-acct",
        participant_id="bt-strat",
        currency=cfg.currency,
        initial_cash=cfg.initial_capital,
        is_margin_enabled=False,
    )

    sandbox_runner: SandboxedStrategyRunner | None = None
    builtin_strat: Strategy | None = None
    eff_name = strategy_name or "custom_sandboxed"

    if source_code is not None:
        sandbox_runner = SandboxedStrategyRunner(
            source_code=source_code,
            params=params,
            limits=cfg.sandbox_limits,
        )
        sandbox_runner.start()
    else:
        assert strategy_name is not None
        cls = BUILTIN_STRATEGY_REGISTRY.get(strategy_name)
        if cls is None:
            raise ValueError(f"Unknown built-in strategy: {strategy_name}")
        builtin_strat = cls(params=params)

    ctx = StrategyContext(cash=str(acct.cash_balance), positions={})
    pending_orders: list[_PendingBacktestOrder] = []
    trades_out: list[BacktestTrade] = []
    trade_pnls: list[Decimal] = []
    trade_notionals: list[Decimal] = []
    trade_slippages: list[Decimal] = []
    holding_bars: list[int] = []
    entry_bar_idx: dict[str, int] = {}
    logs_out: list[str] = []

    latest_marks: dict[str, Decimal] = {}
    equity_curve: list[EquityPoint] = []
    peak_eq = cfg.initial_capital
    order_seq = 0
    trade_seq = 0
    last_timer_ts: datetime | None = None

    try:
        for global_idx, (ts, sym, sym_bar_idx, bar) in enumerate(timeline):
            latest_marks[sym] = bar.close

            # 1. Execute eligible pending orders queued from earlier bars (bar_idx >= eligible)
            next_pending: list[_PendingBacktestOrder] = []
            for po in pending_orders:
                if po.symbol != sym or sym_bar_idx < po.eligible_bar_idx:
                    next_pending.append(po)
                    continue

                outcome = simulate_bar_fill(
                    side=po.side,
                    order_type=po.order_type,
                    qty=po.remaining_qty,
                    limit_price=po.limit_price,
                    bar=bar,
                    rules=cfg.rules,
                    config=cfg.fill_config,
                )
                if outcome is None:
                    if po.tif not in ("IOC", "FOK") and po.order_type != "MARKET":
                        next_pending.append(po)
                    continue

                # Enforce non-margin cash / holdings availability before settling fill
                fill_qty = outcome.filled_qty
                if po.side is Side.BUY:
                    fee_est, _ = cfg.rules.compute_fee_and_rebate(
                        fill_qty * outcome.exec_price, is_maker=outcome.is_maker
                    )
                    max_affordable_lots = int(
                        max(ZERO, acct.cash_balance - fee_est)
                        // (outcome.exec_price * cfg.rules.lot_size)
                    )
                    fill_qty = min(fill_qty, Decimal(max_affordable_lots) * cfg.rules.lot_size)
                else:
                    pos_avail = acct.get_position(sym).available_qty
                    fill_qty = min(fill_qty, max(ZERO, pos_avail))

                if fill_qty <= ZERO:
                    continue

                trade_seq += 1
                tid = f"bt-trd-{trade_seq}"
                prev_qty = acct.get_position(sym).qty
                rec = acct_mgr.settle_fill(
                    account_id=acct.account_id,
                    trade_id=tid,
                    order_id=po.order_id,
                    symbol=sym,
                    side=po.side,
                    fill_qty=fill_qty,
                    fill_price=outcome.exec_price,
                    is_maker=outcome.is_maker,
                    rules=cfg.rules,
                    order_completed=True,
                    timestamp_ns=global_idx + 1,
                )
                new_qty = acct.get_position(sym).qty
                if prev_qty == ZERO and new_qty != ZERO:
                    entry_bar_idx[sym] = sym_bar_idx
                elif prev_qty != ZERO and new_qty == ZERO and sym in entry_bar_idx:
                    holding_bars.append(max(1, sym_bar_idx - entry_bar_idx.pop(sym)))

                scaled_slip = (
                    outcome.slippage_cost * fill_qty / outcome.filled_qty
                    if outcome.filled_qty > ZERO
                    else ZERO
                )
                trades_out.append(
                    BacktestTrade(
                        trade_id=tid,
                        order_id=po.order_id,
                        symbol=sym,
                        side=po.side.value,
                        qty=fill_qty,
                        price=outcome.exec_price,
                        slippage=quantize_money(scaled_slip),
                        fee=rec.fee,
                        realized_pnl=rec.realized_pnl,
                        timestamp=ts,
                    )
                )
                trade_pnls.append(rec.realized_pnl)
                trade_notionals.append(rec.notional)
                trade_slippages.append(quantize_money(scaled_slip))

                # Notify strategy via on_fill
                ctx.cash = str(acct.cash_balance)
                ctx.positions = {s: str(p.qty) for s, p in acct.positions.items() if p.qty != ZERO}
                fill_evt = FillEvent(
                    order_id=po.order_id,
                    symbol=sym,
                    side=po.side.value,
                    qty=str(fill_qty),
                    price=str(outcome.exec_price),
                    fee=str(rec.fee),
                    timestamp_iso=ts.isoformat(),
                )
                if sandbox_runner is not None:
                    sandbox_runner.on_fill(ctx, fill_evt)
                elif builtin_strat is not None:
                    builtin_strat.on_fill(ctx, fill_evt)

                rem_after = po.remaining_qty - fill_qty
                if rem_after > ZERO and po.tif not in ("IOC", "FOK") and po.order_type != "MARKET":
                    po.remaining_qty = rem_after
                    next_pending.append(po)

            pending_orders = next_pending

            # 2. Deliver strictly causal tick to strategy (only current bar visible!)
            ctx.cash = str(acct.cash_balance)
            ctx.positions = {s: str(p.qty) for s, p in acct.positions.items() if p.qty != ZERO}
            tick = TickEvent(
                symbol=sym,
                timestamp_iso=ts.isoformat(),
                open=str(bar.open),
                high=str(bar.high),
                low=str(bar.low),
                close=str(bar.close),
                volume=str(bar.volume),
                bid=str(bar.bid),
                ask=str(bar.ask),
                data_source=bar.data_source,
            )
            if sandbox_runner is not None:
                sandbox_runner.on_tick(ctx, tick)
                if last_timer_ts != ts:
                    sandbox_runner.on_timer(
                        ctx, TimerEvent(timestamp_iso=ts.isoformat(), step_index=global_idx)
                    )
                    last_timer_ts = ts
            elif builtin_strat is not None:
                builtin_strat.on_tick(ctx, tick)
                if last_timer_ts != ts:
                    builtin_strat.on_timer(
                        ctx, TimerEvent(timestamp_iso=ts.isoformat(), step_index=global_idx)
                    )
                    last_timer_ts = ts

            new_orders, cancels, step_logs = ctx.pop_actions()
            logs_out.extend(step_logs)
            if cancels:
                cancel_set = set(cancels)
                pending_orders = [p for p in pending_orders if p.order_id not in cancel_set]

            for intent in new_orders:
                order_seq += 1
                q_dec = Decimal(intent.qty)
                if q_dec <= ZERO:
                    continue
                lim_dec = Decimal(intent.limit_price) if intent.limit_price is not None else None
                pending_orders.append(
                    _PendingBacktestOrder(
                        order_id=f"bt-ord-{order_seq}",
                        symbol=intent.symbol,
                        side=Side(intent.side),
                        order_type=intent.order_type,
                        remaining_qty=q_dec,
                        limit_price=lim_dec,
                        tif=intent.tif,
                        eligible_bar_idx=sym_bar_idx + cfg.fill_config.bar_execution_delay,
                    )
                )

            # 3. Record equity curve at bar timestamps (deduplicated per timestamp)
            eq = acct.equity(latest_marks)
            if eq > peak_eq:
                peak_eq = eq
            dd_pct = float((peak_eq - eq) / peak_eq * Decimal("100")) if peak_eq > ZERO else 0.0
            if equity_curve and equity_curve[-1].timestamp == ts:
                equity_curve[-1] = EquityPoint(timestamp=ts, equity=eq, drawdown_pct=dd_pct)
            else:
                equity_curve.append(EquityPoint(timestamp=ts, equity=eq, drawdown_pct=dd_pct))

        reconcile_account(acct_mgr, acct, mark_prices=latest_marks)
    finally:
        if sandbox_runner is not None:
            sandbox_runner.stop()

    metrics = compute_backtest_metrics(
        initial_capital=cfg.initial_capital,
        equity_series=[pt.equity for pt in equity_curve],
        trade_pnls=trade_pnls,
        trade_notionals=trade_notionals,
        trade_slippages=trade_slippages,
        holding_bars=holding_bars,
        total_fees=acct.total_fees,
        periods_per_year=cfg.periods_per_year,
    )
    return BacktestResult(
        strategy_name=eff_name,
        params=dict(params or {}),
        data_source=timeline[0][3].data_source,
        symbols=tuple(sorted(bars_by_symbol.keys())),
        start_ts=timeline[0][0],
        end_ts=timeline[-1][0],
        metrics=metrics,
        equity_curve=tuple(equity_curve),
        trades=tuple(trades_out),
        logs=tuple(logs_out),
        assumptions=cfg.fill_config.assumptions_summary(),
    )
