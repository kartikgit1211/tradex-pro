"""pytest-benchmark suite and standalone benchmark runner for MatchingEngine."""

from __future__ import annotations

import random
from typing import Any

from engine import MatchingEngine, OrderRequest, OrderType, Side, TimeInForce


def _generate_workload(n_orders: int, seed: int = 42) -> list[OrderRequest]:
    rng = random.Random(seed)
    requests: list[OrderRequest] = []
    for i in range(n_orders):
        side = Side.BUY if i % 2 == 0 else Side.SELL
        # Concentrated near mid=1000 so matching & resting both exercise hot paths
        if i % 5 == 0:
            otype = OrderType.MARKET
            tif = TimeInForce.IOC
            price = None
            qty = rng.randint(1, 20)
        else:
            otype = OrderType.LIMIT
            tif = TimeInForce.GTC
            offset = rng.randint(-5, 5)
            price = 1000 + offset
            qty = rng.randint(5, 50)
        requests.append(
            OrderRequest(
                order_id=f"b-{i}",
                symbol="BENCH",
                participant_id=f"p-{i % 16}",
                side=side,
                order_type=otype,
                qty=qty,
                price=price,
                tif=tif,
            )
        )
    return requests


def _run_batch(requests: list[OrderRequest], *, record_events: bool = False) -> MatchingEngine:
    eng = MatchingEngine(deterministic=True)
    eng._record_events = record_events
    eng.register_symbol("BENCH", tick_size=1, lot_size=1)
    for req in requests:
        eng.submit_order(req)
    return eng


def test_benchmark_10k_orders(benchmark: Any) -> None:
    workload = _generate_workload(10_000, seed=101)
    res = benchmark.pedantic(_run_batch, args=(workload,), rounds=3, iterations=1)
    assert res.get_book("BENCH").last_sequence > 0


def test_benchmark_100k_orders(benchmark: Any) -> None:
    workload = _generate_workload(100_000, seed=202)
    res = benchmark.pedantic(_run_batch, args=(workload,), rounds=1, iterations=1)
    assert res.get_book("BENCH").last_sequence > 0
