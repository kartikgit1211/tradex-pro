"""Parameter sweeps, walk-forward validation, OOS testing, comparisons, and overfitting warnings."""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Any

from backtest.engine import BacktestConfig, BacktestResult, run_backtest
from market_data.bars import BarData


@dataclass(frozen=True, slots=True)
class SweepEntry:
    """One grid point from a parameter sweep."""

    params: dict[str, Any]
    sharpe_ratio: float
    total_return_pct: float
    max_drawdown_pct: float
    n_trades: int
    result: BacktestResult


@dataclass(frozen=True, slots=True)
class WalkForwardFold:
    """In-sample vs. out-of-sample performance for a single walk-forward fold."""

    fold_index: int
    best_params: dict[str, Any]
    in_sample_sharpe: float
    in_sample_return_pct: float
    out_of_sample_sharpe: float
    out_of_sample_return_pct: float
    oos_result: BacktestResult


@dataclass(frozen=True, slots=True)
class WalkForwardReport:
    """Aggregated walk-forward validation and overfitting diagnostics."""

    strategy_name: str
    folds: tuple[WalkForwardFold, ...]
    mean_is_sharpe: float
    mean_oos_sharpe: float
    mean_oos_return_pct: float
    overfitting_warnings: tuple[str, ...]


def detect_overfitting_warnings(
    *,
    in_sample_sharpe: float,
    out_of_sample_sharpe: float,
    in_sample_return_pct: float,
    out_of_sample_return_pct: float,
    n_oos_trades: int,
    n_param_trials: int,
) -> tuple[str, ...]:
    """Emit explicit statistical warnings when OOS degradation or multiple-testing risk appears."""
    warnings: list[str] = []
    if n_param_trials >= 12:
        warnings.append(
            f"Multiple-testing risk: searched {n_param_trials} parameter combinations; "
            "apply Deflated Sharpe / Bonferroni correction."
        )
    if n_oos_trades < 30:
        warnings.append(
            f"Low statistical power: only {n_oos_trades} out-of-sample trade(s) (< 30)."
        )
    if in_sample_sharpe > 0.5 and out_of_sample_sharpe < 0.5 * in_sample_sharpe:
        warnings.append(
            f"Severe OOS Sharpe decay: IS Sharpe {in_sample_sharpe:.2f} dropped to "
            f"OOS {out_of_sample_sharpe:.2f}."
        )
    if in_sample_return_pct > 2.0 and out_of_sample_return_pct < 0.0:
        warnings.append(
            f"Sign flip out-of-sample: IS return {in_sample_return_pct:.2f}% vs "
            f"OOS {out_of_sample_return_pct:.2f}%."
        )
    return tuple(warnings)


def run_parameter_sweep(
    *,
    bars_by_symbol: dict[str, list[BarData]],
    strategy_name: str,
    param_grid: dict[str, list[Any]],
    config: BacktestConfig | None = None,
) -> tuple[list[SweepEntry], tuple[str, ...]]:
    """Run grid search over param_grid and rank by Sharpe ratio."""
    keys = sorted(param_grid.keys())
    combos = list(itertools.product(*(param_grid[k] for k in keys)))
    entries: list[SweepEntry] = []

    for vals in combos:
        p = dict(zip(keys, vals, strict=True))
        res = run_backtest(
            bars_by_symbol=bars_by_symbol,
            strategy_name=strategy_name,
            params=p,
            config=config,
        )
        entries.append(
            SweepEntry(
                params=p,
                sharpe_ratio=res.metrics.sharpe_ratio,
                total_return_pct=res.metrics.total_return_pct,
                max_drawdown_pct=res.metrics.max_drawdown_pct,
                n_trades=res.metrics.n_trades,
                result=res,
            )
        )

    entries.sort(key=lambda e: (e.sharpe_ratio, e.total_return_pct), reverse=True)
    warnings: list[str] = []
    if len(combos) >= 12:
        warnings.append(
            f"Parameter sweep evaluated {len(combos)} combinations; high multiple-testing risk."
        )
    if entries and entries[0].n_trades < 30:
        warnings.append(f"Top candidate executed only {entries[0].n_trades} trade(s) (< 30).")
    return entries, tuple(warnings)


def _slice_bars(
    bars_by_symbol: dict[str, list[BarData]], start_idx: int, end_idx: int
) -> dict[str, list[BarData]]:
    return {
        sym: bars[start_idx:end_idx]
        for sym, bars in bars_by_symbol.items()
        if bars[start_idx:end_idx]
    }


def run_walk_forward(
    *,
    bars_by_symbol: dict[str, list[BarData]],
    strategy_name: str,
    param_grid: dict[str, list[Any]],
    n_folds: int = 3,
    train_ratio: float = 0.65,
    config: BacktestConfig | None = None,
) -> WalkForwardReport:
    """Perform anchored/rolling walk-forward optimization and out-of-sample evaluation."""
    min_len = min(len(b) for b in bars_by_symbol.values())
    if min_len < 30 or n_folds < 1:
        raise ValueError("Walk-forward requires >= 30 bars per symbol and n_folds >= 1")

    fold_size = min_len // (n_folds + 1)
    if fold_size < 10:
        raise ValueError("Insufficient bars per fold for walk-forward validation")

    folds: list[WalkForwardFold] = []
    n_trials = 1
    for vals in param_grid.values():
        n_trials *= max(1, len(vals))

    total_oos_trades = 0
    for f_idx in range(n_folds):
        window_end = min(min_len, (f_idx + 2) * fold_size)
        window_start = 0  # anchored expanding training window
        split_idx = max(
            window_start + 10,
            min(window_end - 8, int(window_end * train_ratio)),
        )
        train_bars = _slice_bars(bars_by_symbol, window_start, split_idx)
        test_bars = _slice_bars(bars_by_symbol, split_idx, window_end)

        sweep, _ = run_parameter_sweep(
            bars_by_symbol=train_bars,
            strategy_name=strategy_name,
            param_grid=param_grid,
            config=config,
        )
        best = sweep[0]
        oos_res = run_backtest(
            bars_by_symbol=test_bars,
            strategy_name=strategy_name,
            params=best.params,
            config=config,
        )
        total_oos_trades += oos_res.metrics.n_trades
        folds.append(
            WalkForwardFold(
                fold_index=f_idx,
                best_params=best.params,
                in_sample_sharpe=best.sharpe_ratio,
                in_sample_return_pct=best.total_return_pct,
                out_of_sample_sharpe=oos_res.metrics.sharpe_ratio,
                out_of_sample_return_pct=oos_res.metrics.total_return_pct,
                oos_result=oos_res,
            )
        )

    mean_is = sum(f.in_sample_sharpe for f in folds) / len(folds)
    mean_oos = sum(f.out_of_sample_sharpe for f in folds) / len(folds)
    mean_is_ret = sum(f.in_sample_return_pct for f in folds) / len(folds)
    mean_oos_ret = sum(f.out_of_sample_return_pct for f in folds) / len(folds)

    warnings = detect_overfitting_warnings(
        in_sample_sharpe=mean_is,
        out_of_sample_sharpe=mean_oos,
        in_sample_return_pct=mean_is_ret,
        out_of_sample_return_pct=mean_oos_ret,
        n_oos_trades=total_oos_trades,
        n_param_trials=n_trials,
    )
    return WalkForwardReport(
        strategy_name=strategy_name,
        folds=tuple(folds),
        mean_is_sharpe=mean_is,
        mean_oos_sharpe=mean_oos,
        mean_oos_return_pct=mean_oos_ret,
        overfitting_warnings=warnings,
    )


def compare_strategies(
    *,
    bars_by_symbol: dict[str, list[BarData]],
    strategies: list[tuple[str, dict[str, Any]]],
    include_benchmark: bool = True,
    config: BacktestConfig | None = None,
) -> list[BacktestResult]:
    """Run multiple strategies plus Buy-and-Hold benchmark over identical bars."""
    specs = list(strategies)
    if include_benchmark and all(name != "buy_and_hold" for name, _ in specs):
        specs.append(("buy_and_hold", {"qty": "50"}))
    results = [
        run_backtest(
            bars_by_symbol=bars_by_symbol,
            strategy_name=name,
            params=params,
            config=config,
        )
        for name, params in specs
    ]
    results.sort(key=lambda r: r.metrics.sharpe_ratio, reverse=True)
    return results
