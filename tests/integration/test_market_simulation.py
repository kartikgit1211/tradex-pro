"""Integration tests for MarketSimulator: replay determinism, scenarios, and reconciliation."""

from decimal import Decimal

import pytest

from accounts import reconcile_all
from simulation import (
    DEFAULT_SYMBOLS_5,
    DEFAULT_SYMBOLS_10,
    FundamentalModelType,
    MarketSimulator,
    ScenarioKind,
    SimulationConfig,
    SymbolSpec,
    analyze_stylized_facts,
)


def test_simulation_requires_5_to_20_symbols() -> None:
    with pytest.raises(ValueError, match="5 to 20"):
        SimulationConfig(symbols=[SymbolSpec("AAPL", 100.0)])


def test_replay_determinism_identical_seed_and_config() -> None:
    cfg1 = SimulationConfig(
        symbols=[SymbolSpec(s, 100.0 + i * 10.0) for i, s in enumerate(DEFAULT_SYMBOLS_5)],
        n_steps=80,
        seed=1234,
        model_type=FundamentalModelType.HESTON,
        scenario=ScenarioKind.NORMAL,
    )
    cfg2 = SimulationConfig(
        symbols=[SymbolSpec(s, 100.0 + i * 10.0) for i, s in enumerate(DEFAULT_SYMBOLS_5)],
        n_steps=80,
        seed=1234,
        model_type=FundamentalModelType.HESTON,
        scenario=ScenarioKind.NORMAL,
    )
    cfg_diff = SimulationConfig(
        symbols=[SymbolSpec(s, 100.0 + i * 10.0) for i, s in enumerate(DEFAULT_SYMBOLS_5)],
        n_steps=80,
        seed=9999,
        model_type=FundamentalModelType.HESTON,
        scenario=ScenarioKind.NORMAL,
    )

    r1 = MarketSimulator(cfg1).run()
    r2 = MarketSimulator(cfg2).run()
    r3 = MarketSimulator(cfg_diff).run()

    assert len(r1.trades) > 0
    assert r1.replay_hash == r2.replay_hash
    assert r1.trades == r2.trades
    assert r1.step_snapshots == r2.step_snapshots
    assert [e.to_json() for e in r1.matching_engine.event_log] == [
        e.to_json() for e in r2.matching_engine.event_log
    ]
    assert r1.replay_hash != r3.replay_hash

    # Verify all participant accounts reconcile against double-entry ledger
    final_marks = {
        s: Decimal(str(round(r1.step_snapshots[-1].mid_prices[s], 2))) for s in r1.symbols
    }
    rec = reconcile_all(r1.account_manager, mark_prices=final_marks)
    assert all(item.passed for item in rec)


def test_10_symbols_scenarios_and_stylized_facts() -> None:
    cfg = SimulationConfig(
        symbols=[SymbolSpec(s, 150.0 + i * 15.0) for i, s in enumerate(DEFAULT_SYMBOLS_10)],
        n_steps=90,
        seed=77,
        model_type=FundamentalModelType.MERTON,
        scenario=ScenarioKind.FLASH_CRASH,
    )
    res = MarketSimulator(cfg).run()
    assert len(res.symbols) == 10
    assert any(ev.event_type == "SCENARIO_SHOCK" for ev in res.simulation_events)
    assert any(ev.event_type == "AUCTION_CLEARED" for ev in res.simulation_events)
    regimes_seen = {snap.regime_name for snap in res.step_snapshots}
    assert "FLASH_CRASH" in regimes_seen
    assert "POST_CRASH_RECOVERY" in regimes_seen

    facts = analyze_stylized_facts(res, symbol="RELIANCE")
    assert facts.n_returns == 89
    assert facts.n_trades >= 0
