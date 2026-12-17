"""Unit tests for CSV/Parquet loaders, all 13 built-in strategies, and zero look-ahead bias."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from backtest import BacktestConfig, run_backtest
from market_data import (
    BarData,
    generate_synthetic_bars,
    load_bars_csv,
    load_bars_parquet,
    save_bars_csv,
    save_bars_parquet,
)
from strategies import BUILTIN_STRATEGY_REGISTRY


def test_csv_and_parquet_round_trip(tmp_path: Path) -> None:
    data = generate_synthetic_bars(symbols=["AAPL"], n_bars=40, seed=7)
    bars = data["AAPL"]

    csv_path = tmp_path / "aapl.csv"
    pq_path = tmp_path / "aapl.parquet"
    save_bars_csv(bars, csv_path)
    save_bars_parquet(bars, pq_path)

    loaded_csv = load_bars_csv(csv_path, symbol="AAPL", data_source="HISTORICAL")
    loaded_pq = load_bars_parquet(pq_path, symbol="AAPL", data_source="HISTORICAL")
    assert len(loaded_csv) == 40 and len(loaded_pq) == 40
    assert loaded_csv[0].close == bars[0].close
    assert loaded_pq[-1].close == bars[-1].close
    assert loaded_pq[0].data_source == "SYNTHETIC"


@pytest.mark.parametrize("strategy_name", sorted(BUILTIN_STRATEGY_REGISTRY.keys()))
def test_all_builtin_strategies_execute_backtest(strategy_name: str) -> None:
    syms = ["AAPL", "MSFT"] if strategy_name == "pairs_trading" else ["AAPL"]
    bars = generate_synthetic_bars(symbols=syms, n_bars=100, seed=42, annual_vol=0.35)
    res = run_backtest(
        bars_by_symbol=bars,
        strategy_name=strategy_name,
        config=BacktestConfig(initial_capital=Decimal("100000")),
    )
    assert len(res.equity_curve) == 100
    assert res.data_source == "SYNTHETIC"
    assert res.metrics.final_equity > Decimal("0")


def test_no_look_ahead_bias_future_mutation_does_not_alter_past() -> None:
    bars_orig = generate_synthetic_bars(symbols=["AAPL"], n_bars=120, seed=99)
    split_k = 60

    # Construct future-mutated bars (massive 5x spike strictly after index 60)
    mutated_list: list[BarData] = []
    for idx, b in enumerate(bars_orig["AAPL"]):
        if idx <= split_k:
            mutated_list.append(b)
        else:
            mutated_list.append(
                BarData(
                    symbol=b.symbol,
                    timestamp=b.timestamp,
                    open=b.open * Decimal("5"),
                    high=b.high * Decimal("5"),
                    low=b.low * Decimal("5"),
                    close=b.close * Decimal("5"),
                    volume=b.volume * Decimal("10"),
                    bid=b.bid * Decimal("5"),
                    ask=b.ask * Decimal("5"),
                    data_source=b.data_source,
                )
            )
    bars_mutated = {"AAPL": mutated_list}

    res1 = run_backtest(bars_by_symbol=bars_orig, strategy_name="sma_crossover")
    res2 = run_backtest(bars_by_symbol=bars_mutated, strategy_name="sma_crossover")

    # Every equity point & trade up to split_k must be bit-for-bit identical!
    assert res1.equity_curve[: split_k + 1] == res2.equity_curve[: split_k + 1]
    cutoff_ts = bars_orig["AAPL"][split_k].timestamp
    trades1 = [t for t in res1.trades if t.timestamp <= cutoff_ts]
    trades2 = [t for t in res2.trades if t.timestamp <= cutoff_ts]
    assert trades1 == trades2
