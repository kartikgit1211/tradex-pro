"""Market scenario engine: regimes, news shocks, liquidity droughts, and flash crashes."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ScenarioKind(StrEnum):
    """Built-in simulation scenarios."""

    NORMAL = "NORMAL"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    FLASH_CRASH = "FLASH_CRASH"
    LIQUIDITY_DROUGHT = "LIQUIDITY_DROUGHT"
    NEWS_SHOCK = "NEWS_SHOCK"


@dataclass(frozen=True, slots=True)
class MarketRegimeState:
    """Active microstructure parameters modulated by scenario regimes."""

    regime_name: str
    vol_multiplier: float = 1.0
    spread_multiplier: float = 1.0
    arrival_multiplier: float = 1.0
    mm_participation: float = 1.0  # 1.0=normal, 0.2=liquidity drought


@dataclass(frozen=True, slots=True)
class ScheduledShock:
    """Discrete fundamental or regime shock occurring at a deterministic step."""

    step: int
    shock_type: str  # NEWS_SHOCK | FLASH_CRASH_DROP | FLASH_CRASH_RECOVERY | DROUGHT | VOL_REGIME
    symbol: str | None = None  # None = market-wide
    fundamental_jump: float = 0.0
    regime: MarketRegimeState | None = None


class ScenarioController:
    """Drives deterministic regime transitions and discrete market shocks."""

    def __init__(self, scenario: ScenarioKind, *, total_steps: int = 1000) -> None:
        self.scenario = scenario
        self.total_steps = total_steps
        self.current_regime = MarketRegimeState(regime_name=scenario.value)
        self._shocks: dict[int, list[ScheduledShock]] = {}
        self._build_default_schedule()

    def _build_default_schedule(self) -> None:
        s_mid = max(5, self.total_steps // 3)
        s_rec = max(s_mid + 5, int(self.total_steps * 0.55))
        s_end = max(s_rec + 5, int(self.total_steps * 0.75))

        if self.scenario is ScenarioKind.NORMAL:
            self.current_regime = MarketRegimeState("NORMAL", 1.0, 1.0, 1.0, 1.0)
        elif self.scenario is ScenarioKind.HIGH_VOLATILITY:
            self.current_regime = MarketRegimeState("HIGH_VOLATILITY", 2.4, 1.8, 1.8, 0.8)
        elif self.scenario is ScenarioKind.LIQUIDITY_DROUGHT:
            self.current_regime = MarketRegimeState("NORMAL", 1.0, 1.0, 1.0, 1.0)
            self.add_shock(
                ScheduledShock(
                    step=s_mid,
                    shock_type="DROUGHT",
                    regime=MarketRegimeState("LIQUIDITY_DROUGHT", 1.5, 3.5, 0.7, 0.2),
                )
            )
            self.add_shock(
                ScheduledShock(
                    step=s_end,
                    shock_type="RECOVERY",
                    regime=MarketRegimeState("NORMAL", 1.0, 1.0, 1.0, 1.0),
                )
            )
        elif self.scenario is ScenarioKind.NEWS_SHOCK:
            self.current_regime = MarketRegimeState("NORMAL", 1.0, 1.0, 1.0, 1.0)
            self.add_shock(
                ScheduledShock(
                    step=s_mid,
                    shock_type="NEWS_SHOCK",
                    fundamental_jump=0.06,
                    regime=MarketRegimeState("POST_NEWS_HIGH_VOL", 2.2, 1.6, 2.5, 0.8),
                )
            )
            self.add_shock(
                ScheduledShock(
                    step=s_end,
                    shock_type="NORMALIZE",
                    regime=MarketRegimeState("NORMAL", 1.1, 1.0, 1.1, 1.0),
                )
            )
        elif self.scenario is ScenarioKind.FLASH_CRASH:
            self.current_regime = MarketRegimeState("NORMAL", 1.0, 1.0, 1.0, 1.0)
            self.add_shock(
                ScheduledShock(
                    step=s_mid,
                    shock_type="FLASH_CRASH_DROP",
                    fundamental_jump=-0.12,
                    regime=MarketRegimeState("FLASH_CRASH", 3.5, 4.0, 3.0, 0.15),
                )
            )
            self.add_shock(
                ScheduledShock(
                    step=s_rec,
                    shock_type="FLASH_CRASH_RECOVERY",
                    fundamental_jump=0.10,
                    regime=MarketRegimeState("POST_CRASH_RECOVERY", 1.8, 1.8, 1.6, 0.7),
                )
            )
            self.add_shock(
                ScheduledShock(
                    step=s_end,
                    shock_type="NORMALIZE",
                    regime=MarketRegimeState("NORMAL", 1.0, 1.0, 1.0, 1.0),
                )
            )

    def add_shock(self, shock: ScheduledShock) -> None:
        """Schedule an explicit shock event at a given simulation step."""
        self._shocks.setdefault(shock.step, []).append(shock)

    def step(self, step_idx: int) -> list[ScheduledShock]:
        """Advance scenario state to step_idx and return any shocks triggered on this step."""
        triggered = self._shocks.get(step_idx, [])
        for sh in triggered:
            if sh.regime is not None:
                self.current_regime = sh.regime
        return triggered
