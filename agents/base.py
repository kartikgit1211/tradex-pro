"""Base agent interfaces and market observations for agent-based simulation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

import numpy as np

from engine.events import L1Quote
from engine.types import OrderType, Side, TimeInForce

if TYPE_CHECKING:
    from simulation.scenarios import MarketRegimeState


@dataclass(frozen=True, slots=True)
class AgentOrderIntent:
    """Order submission intent emitted by a trading agent."""

    symbol: str
    side: Side
    order_type: OrderType
    qty: Decimal
    limit_price: Decimal | None = None
    tif: TimeInForce = TimeInForce.GTC


@dataclass(frozen=True, slots=True)
class AgentCancelIntent:
    """Order cancellation intent emitted by a trading agent."""

    symbol: str
    order_id: str


@dataclass(frozen=True, slots=True)
class MarketObservation:
    """Read-only market snapshot passed to agents on each simulation step."""

    step_idx: int
    total_steps: int
    sim_time_ns: int
    dt_years: float
    quotes: dict[str, L1Quote]
    tick_sizes: dict[str, Decimal]
    positions: dict[str, Decimal]
    active_order_ids: dict[str, tuple[str, ...]]
    regime: MarketRegimeState
    fundamentals: dict[str, float] = field(default_factory=dict)


class BaseAgent(ABC):
    """Abstract base class for simulated trading agents."""

    def __init__(self, *, agent_id: str, account_id: str, seed: int = 1) -> None:
        self.agent_id = agent_id
        self.account_id = account_id
        self.rng = np.random.Generator(np.random.PCG64(seed))

    @abstractmethod
    def on_step(
        self, obs: MarketObservation
    ) -> tuple[list[AgentOrderIntent], list[AgentCancelIntent]]:
        """Generate order and cancel intents given current observation."""
