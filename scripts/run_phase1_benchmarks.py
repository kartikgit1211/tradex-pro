"""Measure MatchingEngine throughput, latency percentiles, and memory at 10k, 100k, 1M."""

from __future__ import annotations

import os
import platform
import random
import statistics
import sys
import time
import tracemalloc
from typing import ClassVar

from engine import MatchingEngine, OrderRequest, OrderType, Side, TimeInForce


def build_requests(n_orders: int, seed: int = 42) -> list[OrderRequest]:
    rng = random.Random(seed)
    reqs: list[OrderRequest] = []
    for i in range(n_orders):
        side = Side.BUY if i % 2 == 0 else Side.SELL
        if i % 5 == 0:
            reqs.append(
                OrderRequest(
                    order_id=f"ord-{i}",
                    symbol="BENCH",
                    participant_id=f"p-{i % 16}",
                    side=side,
                    order_type=OrderType.MARKET,
                    qty=rng.randint(1, 20),
                    price=None,
                    tif=TimeInForce.IOC,
                )
            )
        else:
            reqs.append(
                OrderRequest(
                    order_id=f"ord-{i}",
                    symbol="BENCH",
                    participant_id=f"p-{i % 16}",
                    side=side,
                    order_type=OrderType.LIMIT,
                    qty=rng.randint(5, 50),
                    price=1000 + rng.randint(-5, 5),
                    tif=TimeInForce.GTC,
                )
            )
    return reqs


def measure_throughput_and_latency(n_orders: int) -> None:
    reqs = build_requests(n_orders, seed=n_orders)
    eng = MatchingEngine(deterministic=True)
    eng._record_events = False
    eng.register_symbol("BENCH", tick_size=1, lot_size=1)

    latencies_ns: list[int] = [0] * n_orders
    t0 = time.perf_counter_ns()
    for idx, req in enumerate(reqs):
        s = time.perf_counter_ns()
        eng.submit_order(req)
        latencies_ns[idx] = time.perf_counter_ns() - s
    elapsed_ns = time.perf_counter_ns() - t0

    elapsed_s = elapsed_ns / 1e9
    ops_per_sec = n_orders / elapsed_s

    lat_sorted = sorted(latencies_ns)
    n = len(lat_sorted)
    mean_us = statistics.fmean(lat_sorted) / 1_000.0
    p50_us = lat_sorted[int(0.50 * (n - 1))] / 1_000.0
    p95_us = lat_sorted[int(0.95 * (n - 1))] / 1_000.0
    p99_us = lat_sorted[int(0.99 * (n - 1))] / 1_000.0

    # Measure memory separately for 10k and 100k (tracemalloc adds overhead if inside latency loop)
    mem_str = ""
    if n_orders <= 100_000:
        tracemalloc.start()
        m_eng = MatchingEngine(deterministic=True)
        m_eng._record_events = False
        m_eng.register_symbol("BENCH", tick_size=1, lot_size=1)
        for req in reqs:
            m_eng.submit_order(req)
        current_mem, peak_mem = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        mem_str = (
            f" | peak_py_mem={peak_mem / (1024 * 1024):.2f} MB"
            f" | live_py_mem={current_mem / (1024 * 1024):.2f} MB"
        )
    else:
        # Use OS process working set (GetProcessMemoryInfo) for 1M without tracemalloc slowdown
        rss_mb = _windows_working_set_mb()
        if rss_mb is not None:
            mem_str = f" | proc_rss={rss_mb:.2f} MB"

    print(
        f"[{n_orders:,} orders] elapsed={elapsed_s:.3f}s | "
        f"throughput={ops_per_sec:,.1f} orders/sec | "
        f"mean={mean_us:.2f} us | P50={p50_us:.2f} us | "
        f"P95={p95_us:.2f} us | P99={p99_us:.2f} us{mem_str}",
        flush=True,
    )


def _windows_working_set_mb() -> float | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, type[ctypes._SimpleCData[int]]]]] = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.windll.psapi
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    handle = kernel32.GetCurrentProcess()
    if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return counters.PeakWorkingSetSize / (1024 * 1024)
    return None


def main() -> None:
    print(
        f"Hardware/Env: OS={platform.platform()}, Python={sys.version.split()[0]}, "
        f"CPUs={os.cpu_count()}",
        flush=True,
    )
    for scale in (10_000, 100_000, 1_000_000):
        measure_throughput_and_latency(scale)


if __name__ == "__main__":
    main()
