"""Quantitative backtest performance and execution quality metrics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from accounts.types import ZERO, quantize_money


@dataclass(frozen=True, slots=True)
class BacktestMetrics:
    """Comprehensive performance, risk-adjusted, and execution quality metrics."""

    initial_capital: Decimal
    final_equity: Decimal
    total_return_pct: float
    annualized_return_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    calmar_ratio: float
    max_drawdown_pct: float
    win_rate_pct: float
    profit_factor: float
    turnover_ratio: float
    total_slippage_cost: Decimal
    implementation_shortfall_bps: float
    avg_holding_bars: float
    total_fees: Decimal
    n_trades: int

    def to_dict(self) -> dict[str, str | float | int]:
        """Serialize metrics cleanly for JSON storage and API responses."""
        return {
            "initial_capital": str(self.initial_capital),
            "final_equity": str(self.final_equity),
            "total_return_pct": round(self.total_return_pct, 4),
            "annualized_return_pct": round(self.annualized_return_pct, 4),
            "sharpe_ratio": round(self.sharpe_ratio, 4),
            "sortino_ratio": round(self.sortino_ratio, 4),
            "calmar_ratio": round(self.calmar_ratio, 4),
            "max_drawdown_pct": round(self.max_drawdown_pct, 4),
            "win_rate_pct": round(self.win_rate_pct, 4),
            "profit_factor": round(self.profit_factor, 4),
            "turnover_ratio": round(self.turnover_ratio, 4),
            "total_slippage_cost": str(self.total_slippage_cost),
            "implementation_shortfall_bps": round(self.implementation_shortfall_bps, 4),
            "avg_holding_bars": round(self.avg_holding_bars, 2),
            "total_fees": str(self.total_fees),
            "n_trades": self.n_trades,
        }


def compute_backtest_metrics(
    *,
    initial_capital: Decimal,
    equity_series: list[Decimal],
    trade_pnls: list[Decimal],
    trade_notionals: list[Decimal],
    trade_slippages: list[Decimal],
    holding_bars: list[int],
    total_fees: Decimal,
    periods_per_year: int = 252,
) -> BacktestMetrics:
    """Compute leak-free performance metrics from backtest equity curve & trade blotter."""
    final_eq = equity_series[-1] if equity_series else initial_capital
    init_f = max(1e-9, float(initial_capital))
    final_f = float(final_eq)
    total_ret = (final_f - init_f) / init_f
    n_periods = max(1, len(equity_series) - 1)
    ann_ret = ((final_f / init_f) ** (periods_per_year / n_periods) - 1.0) if final_f > 0 else -1.0

    # Equity bar returns
    eq_f = [float(e) for e in equity_series]
    rets = [(eq_f[i] - eq_f[i - 1]) / eq_f[i - 1] for i in range(1, len(eq_f)) if eq_f[i - 1] > 0.0]

    if len(rets) >= 2:
        mean_r = sum(rets) / len(rets)
        std_r = math.sqrt(sum((r - mean_r) ** 2 for r in rets) / (len(rets) - 1))
        sharpe = (mean_r / std_r) * math.sqrt(periods_per_year) if std_r > 1e-12 else 0.0
        downside = [min(0.0, r) for r in rets]
        down_dev = math.sqrt(sum(d * d for d in downside) / len(downside))
        sortino = (mean_r / down_dev) * math.sqrt(periods_per_year) if down_dev > 1e-12 else 0.0
    else:
        sharpe = 0.0
        sortino = 0.0

    # Max drawdown
    peak = eq_f[0] if eq_f else init_f
    max_dd = 0.0
    for val in eq_f:
        if val > peak:
            peak = val
        if peak > 0.0:
            dd = (peak - val) / peak
            if dd > max_dd:
                max_dd = dd

    calmar = (ann_ret / max_dd) if max_dd > 1e-9 else 0.0

    # Trade stats (win rate & profit factor computed over closing/realized trades)
    closing_pnls = [float(p) for p in trade_pnls if p != ZERO]
    wins = [p for p in closing_pnls if p > 0.0]
    losses = [abs(p) for p in closing_pnls if p < 0.0]
    win_rate = (len(wins) / len(closing_pnls) * 100.0) if closing_pnls else 0.0
    if losses:
        profit_factor = sum(wins) / sum(losses)
    elif wins:
        profit_factor = 999.0
    else:
        profit_factor = 0.0

    total_notional = sum(trade_notionals, ZERO)
    avg_eq = Decimal(str(max(1e-9, sum(eq_f) / max(1, len(eq_f)))))
    turnover = float(total_notional / avg_eq) if avg_eq > ZERO else 0.0
    total_slip = quantize_money(sum(trade_slippages, ZERO))
    is_bps = (
        float((total_slip + total_fees) / total_notional * Decimal("10000"))
        if total_notional > ZERO
        else 0.0
    )
    avg_hold = (sum(holding_bars) / len(holding_bars)) if holding_bars else 0.0

    return BacktestMetrics(
        initial_capital=initial_capital,
        final_equity=quantize_money(final_eq),
        total_return_pct=total_ret * 100.0,
        annualized_return_pct=ann_ret * 100.0,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        calmar_ratio=calmar,
        max_drawdown_pct=max_dd * 100.0,
        win_rate_pct=win_rate,
        profit_factor=profit_factor,
        turnover_ratio=turnover,
        total_slippage_cost=total_slip,
        implementation_shortfall_bps=is_bps,
        avg_holding_bars=avg_hold,
        total_fees=quantize_money(total_fees),
        n_trades=len(trade_notionals),
    )
