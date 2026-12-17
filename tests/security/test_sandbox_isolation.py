"""Security tests for Rule 9 isolated subprocess strategy sandbox."""

from __future__ import annotations

from decimal import Decimal

import pytest

from backtest import BacktestConfig, run_backtest
from market_data import generate_synthetic_bars
from strategies import (
    SandboxedStrategyRunner,
    SandboxExecutionError,
    SandboxLimits,
    SandboxSecurityError,
    StrategyContext,
    TickEvent,
    validate_strategy_ast,
)


@pytest.mark.parametrize(
    "bad_code",
    [
        "import os\nclass S(Strategy): pass",
        "import socket\nclass S(Strategy): pass",
        "from subprocess import Popen\nclass S(Strategy): pass",
        "class S(Strategy):\n    def on_tick(self, ctx, tick): open('secret.txt', 'w')",
        "class S(Strategy):\n    def on_tick(self, ctx, tick): eval('1+1')",
        "class S(Strategy):\n    def on_tick(self, ctx, tick): x = ().__class__.__subclasses__()",
    ],
)
def test_ast_rejects_prohibited_imports_and_builtins(bad_code: str) -> None:
    with pytest.raises(SandboxSecurityError):
        validate_strategy_ast(bad_code)


def test_sandbox_runtime_timeout_and_import_escape_blocked() -> None:
    # 1. Infinite loop must be terminated by callback timeout without hanging host
    inf_loop_code = """
class InfiniteLoopStrategy(Strategy):
    def on_tick(self, ctx, tick):
        while True:
            pass
"""
    with SandboxedStrategyRunner(
        source_code=inf_loop_code,
        limits=SandboxLimits(callback_timeout_ms=150, init_timeout_ms=1500),
    ) as runner:
        ctx = StrategyContext()
        tick = TickEvent(
            "AAPL",
            "2025-01-01T09:30:00Z",
            "100",
            "101",
            "99",
            "100",
            "10",
            "99.9",
            "100.1",
            "SYNTHETIC",
        )
        with pytest.raises(SandboxExecutionError, match="timed out"):
            runner.on_tick(ctx, tick)

    # 2. Memory bomb must be killed or fail allocation cleanly under strict RSS cap
    mem_bomb_code = """
class MemoryBombStrategy(Strategy):
    def on_tick(self, ctx, tick):
        self.blob = bytearray(180 * 1024 * 1024)
"""
    with SandboxedStrategyRunner(
        source_code=mem_bomb_code,
        limits=SandboxLimits(memory_limit_mb=80, callback_timeout_ms=1500, init_timeout_ms=1500),
    ) as runner:
        ctx = StrategyContext()
        tick = TickEvent(
            "AAPL",
            "2025-01-01T09:30:00Z",
            "100",
            "101",
            "99",
            "100",
            "10",
            "99.9",
            "100.1",
            "SYNTHETIC",
        )
        with pytest.raises(SandboxExecutionError):
            runner.on_tick(ctx, tick)


def test_valid_user_strategy_runs_end_to_end_in_sandboxed_backtest() -> None:
    user_code = """
import math

class SimpleMomentumUser(Strategy):
    def __init__(self, params=None):
        super().__init__(params)
        self.prev = None

    def on_tick(self, ctx, tick):
        px = float(tick.close)
        if self.prev is not None:
            ret = math.log(px / self.prev)
            pos = float(ctx.positions.get(tick.symbol, "0"))
            if ret > 0.005 and pos <= 0:
                ctx.submit_order(symbol=tick.symbol, side="BUY", qty=10, order_type="MARKET")
            elif ret < -0.005 and pos > 0:
                ctx.submit_order(symbol=tick.symbol, side="SELL", qty=int(pos), order_type="MARKET")
        self.prev = px
        ctx.log(f"Processed {tick.symbol} @ {px}")
"""
    bars = generate_synthetic_bars(symbols=["AAPL"], n_bars=40, seed=11, annual_vol=0.35)
    res = run_backtest(
        bars_by_symbol=bars,
        source_code=user_code,
        config=BacktestConfig(initial_capital=Decimal("50000")),
    )
    assert res.strategy_name == "custom_sandboxed"
    assert len(res.equity_curve) == 40
    assert len(res.logs) > 0
