"""Market simulation package: stochastic models, arrivals, latency, scenarios, auctions, runner."""

from simulation.arrivals import HawkesArrivalProcess, PoissonArrivalProcess
from simulation.auctions import (
    AuctionClearResult,
    AuctionFill,
    AuctionOrder,
    ExchangeSessionController,
    HaltRuleConfig,
    MarketSessionState,
    solve_call_auction,
)
from simulation.latency import DelayedOrderScheduler, LatencyProfile
from simulation.models import (
    CorrelatedFundamentalEngine,
    FundamentalModelType,
    GBMParams,
    HestonParams,
    MertonParams,
    build_default_correlation_matrix,
    validate_and_cholesky,
)
from simulation.runner import (
    DEFAULT_SYMBOLS_5,
    DEFAULT_SYMBOLS_10,
    MarketSimulator,
    SimulationConfig,
    SimulationEventRecord,
    SimulationResult,
    StepSnapshot,
    SymbolSpec,
    TradeRecord,
)
from simulation.scenarios import (
    MarketRegimeState,
    ScenarioController,
    ScenarioKind,
    ScheduledShock,
)
from simulation.stylized_facts import StylizedFactsReport, analyze_stylized_facts

__all__ = [
    "DEFAULT_SYMBOLS_5",
    "DEFAULT_SYMBOLS_10",
    "AuctionClearResult",
    "AuctionFill",
    "AuctionOrder",
    "CorrelatedFundamentalEngine",
    "DelayedOrderScheduler",
    "ExchangeSessionController",
    "FundamentalModelType",
    "GBMParams",
    "HaltRuleConfig",
    "HawkesArrivalProcess",
    "HestonParams",
    "LatencyProfile",
    "MarketRegimeState",
    "MarketSessionState",
    "MarketSimulator",
    "MertonParams",
    "PoissonArrivalProcess",
    "ScenarioController",
    "ScenarioKind",
    "ScheduledShock",
    "SimulationConfig",
    "SimulationEventRecord",
    "SimulationResult",
    "StepSnapshot",
    "StylizedFactsReport",
    "SymbolSpec",
    "TradeRecord",
    "analyze_stylized_facts",
    "build_default_correlation_matrix",
    "solve_call_auction",
    "validate_and_cholesky",
]
