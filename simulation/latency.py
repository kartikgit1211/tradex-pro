"""Deterministic participant, network, and exchange latency queue."""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from typing import Generic, TypeVar

import numpy as np

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class LatencyProfile:
    """Three-stage execution delay parameters in nanoseconds."""

    participant_delay_ns: int = 500_000  # 0.5 ms
    network_delay_ns: int = 2_000_000  # 2.0 ms
    exchange_delay_ns: int = 200_000  # 0.2 ms
    jitter_ns: int = 250_000  # 0..0.25 ms deterministic random jitter

    @property
    def base_total_ns(self) -> int:
        """Deterministic sum of non-random delay stages."""
        return self.participant_delay_ns + self.network_delay_ns + self.exchange_delay_ns


class DelayedOrderScheduler(Generic[T]):
    """Priority-queue scheduler delivering items deterministically after simulated latency."""

    def __init__(self, seed: int = 303) -> None:
        self._rng = np.random.Generator(np.random.PCG64(seed))
        self._heap: list[tuple[int, int, T]] = []
        self._seq = 0

    def __len__(self) -> int:
        return len(self._heap)

    def schedule(self, *, submit_ns: int, profile: LatencyProfile, payload: T) -> int:
        """Schedule a payload for delivery after participant + network + exchange + jitter."""
        jitter = int(self._rng.integers(0, profile.jitter_ns + 1)) if profile.jitter_ns > 0 else 0
        delivery_ns = submit_ns + profile.base_total_ns + jitter
        self._seq += 1
        heapq.heappush(self._heap, (delivery_ns, self._seq, payload))
        return delivery_ns

    def pop_ready(self, current_ns: int) -> list[tuple[int, T]]:
        """Pop all items with delivery_ns <= current_ns in deterministic arrival order."""
        ready: list[tuple[int, T]] = []
        while self._heap and self._heap[0][0] <= current_ns:
            delivery_ns, _, payload = heapq.heappop(self._heap)
            ready.append((delivery_ns, payload))
        return ready
