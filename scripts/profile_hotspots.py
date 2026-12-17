"""cProfile performance profiling report for MatchingEngine and MarketSimulator."""

from __future__ import annotations

import cProfile
import io
import pstats

from engine import MatchingEngine, OrderRequest, OrderType, Side, TimeInForce
from simulation import DEFAULT_SYMBOLS_5, MarketSimulator, SimulationConfig, SymbolSpec


def profile_matching_engine(n_orders: int = 20_000) -> str:
    eng = MatchingEngine(deterministic=True)
    eng.register_symbol("AAPL", tick_size=1, lot_size=1)
    pr = cProfile.Profile()
    pr.enable()
    for i in range(n_orders):
        side = Side.BUY if i % 2 == 0 else Side.SELL
        px = 1000 + (i % 15) - 7
        eng.submit_order(
            OrderRequest(
                order_id=f"prof-{i}",
                symbol="AAPL",
                participant_id=f"p{i % 5}",
                side=side,
                order_type=OrderType.LIMIT,
                qty=10,
                price=px,
                tif=TimeInForce.GTC,
            )
        )
    pr.disable()
    buf = io.StringIO()
    pstats.Stats(pr, stream=buf).sort_stats("cumtime").print_stats(12)
    return buf.getvalue()


def profile_simulation(n_steps: int = 80) -> str:
    specs = [
        SymbolSpec(symbol=s, initial_price=100.0 + i * 20)
        for i, s in enumerate(DEFAULT_SYMBOLS_5)
    ]
    sim = MarketSimulator(SimulationConfig(symbols=specs, n_steps=n_steps, seed=42))
    pr = cProfile.Profile()
    pr.enable()
    sim.run()
    pr.disable()
    buf = io.StringIO()
    pstats.Stats(pr, stream=buf).sort_stats("cumtime").print_stats(12)
    return buf.getvalue()


if __name__ == "__main__":
    print("=== MatchingEngine (20,000 mixed orders) Top Cumulative Hotspots ===")
    print(profile_matching_engine())
    print("=== MarketSimulator (5 symbols x 80 steps) Top Cumulative Hotspots ===")
    print(profile_simulation())
