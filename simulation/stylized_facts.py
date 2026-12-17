"""Stylized facts diagnostics computed empirically from MarketSimulator output."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import stats

from simulation.runner import SimulationResult


@dataclass(frozen=True, slots=True)
class StylizedFactsReport:
    """Empirical microstructure diagnostics for a simulation run."""

    symbol: str
    n_returns: int
    n_trades: int
    excess_kurtosis: float
    skewness: float
    return_acf_lags: tuple[float, ...]
    abs_return_acf_lags: tuple[float, ...]
    sq_return_acf_lags: tuple[float, ...]
    volume_acf_lags: tuple[float, ...]
    mean_spread: float
    spread_std: float
    impact_exponent_delta: float | None
    impact_r2: float | None


def _autocorr(x: NDArray[np.float64], max_lag: int = 10) -> tuple[float, ...]:
    if len(x) < max_lag + 2:
        return ()
    xc = x - np.mean(x)
    denom = float(np.dot(xc, xc))
    if denom <= 1e-18:
        return tuple(0.0 for _ in range(1, max_lag + 1))
    vals: list[float] = []
    for lag in range(1, max_lag + 1):
        num = float(np.dot(xc[:-lag], xc[lag:]))
        vals.append(num / denom)
    return tuple(vals)


def analyze_stylized_facts(
    result: SimulationResult,
    *,
    symbol: str | None = None,
    max_lag: int = 10,
) -> StylizedFactsReport:
    """Compute fat tails, vol clustering, spread, volume, return ACF, and market impact."""
    sym = symbol or result.symbols[0]
    mids = np.array([s.mid_prices[sym] for s in result.step_snapshots], dtype=np.float64)
    vols = np.array([s.step_volumes[sym] for s in result.step_snapshots], dtype=np.float64)
    raw_spreads = np.array([s.spreads[sym] for s in result.step_snapshots], dtype=np.float64)
    valid_spreads = raw_spreads[~np.isnan(raw_spreads)]

    valid_mids = mids[mids > 0.0]
    rets = np.diff(np.log(valid_mids)) if len(valid_mids) > 2 else np.array([], dtype=np.float64)

    if len(rets) >= 5 and float(np.std(rets)) > 1e-12:
        kurt = float(stats.kurtosis(rets, fisher=True, bias=False))
        skew = float(stats.skew(rets, bias=False))
    else:
        kurt = 0.0
        skew = 0.0

    ret_acf = _autocorr(rets, max_lag=max_lag)
    abs_acf = _autocorr(np.abs(rets), max_lag=max_lag)
    sq_acf = _autocorr(rets * rets, max_lag=max_lag)
    vol_acf = _autocorr(vols, max_lag=max_lag)

    mean_spread = float(np.mean(valid_spreads)) if len(valid_spreads) > 0 else math.nan
    spread_std = float(np.std(valid_spreads)) if len(valid_spreads) > 0 else math.nan

    # Estimate power-law market impact: |r_t| ~ c * (V_t / mean_V)^delta on active bars
    sym_trades = [t for t in result.trades if t.symbol == sym and t.source == "CONTINUOUS"]
    impact_delta: float | None = None
    impact_r2: float | None = None

    if len(rets) == len(vols) - 1 and len(rets) >= 10:
        active_mask = (vols[1:] > 0) & (np.abs(rets) > 1e-9)
        if int(np.sum(active_mask)) >= 8:
            mean_v = float(np.mean(vols[1:][active_mask]))
            x_log = np.log(vols[1:][active_mask] / max(mean_v, 1e-9))
            y_log = np.log(np.abs(rets[active_mask]))
            if float(np.std(x_log)) > 1e-9:
                slope, _, r_val, _, _ = stats.linregress(x_log, y_log)
                impact_delta = float(slope)
                impact_r2 = float(r_val * r_val)

    return StylizedFactsReport(
        symbol=sym,
        n_returns=len(rets),
        n_trades=len(sym_trades),
        excess_kurtosis=kurt,
        skewness=skew,
        return_acf_lags=ret_acf,
        abs_return_acf_lags=abs_acf,
        sq_return_acf_lags=sq_acf,
        volume_acf_lags=vol_acf,
        mean_spread=mean_spread,
        spread_std=spread_std,
        impact_exponent_delta=impact_delta,
        impact_r2=impact_r2,
    )
