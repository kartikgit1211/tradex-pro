"""Event-driven backtesting, fill models, metrics, sweeps, walk-forward, and reports."""

from backtest.engine import (
    BacktestConfig,
    BacktestResult,
    BacktestTrade,
    EquityPoint,
    run_backtest,
)
from backtest.fill_model import FillModelConfig, SimulatedFillOutcome, simulate_bar_fill
from backtest.reports import generate_html_report, generate_pdf_report
from backtest.research import (
    SweepEntry,
    WalkForwardFold,
    WalkForwardReport,
    compare_strategies,
    detect_overfitting_warnings,
    run_parameter_sweep,
    run_walk_forward,
)

__all__ = [
    "BacktestConfig",
    "BacktestResult",
    "BacktestTrade",
    "EquityPoint",
    "FillModelConfig",
    "SimulatedFillOutcome",
    "SweepEntry",
    "WalkForwardFold",
    "WalkForwardReport",
    "compare_strategies",
    "detect_overfitting_warnings",
    "generate_html_report",
    "generate_pdf_report",
    "run_backtest",
    "run_parameter_sweep",
    "run_walk_forward",
    "simulate_bar_fill",
]
