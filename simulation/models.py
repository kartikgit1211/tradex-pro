"""Stochastic fundamental-value models (GBM, Heston, Merton) and Cholesky correlation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from numpy.typing import NDArray


class FundamentalModelType(StrEnum):
    """Selectable latent fundamental-value dynamics."""

    GBM = "GBM"
    HESTON = "HESTON"
    MERTON = "MERTON"


@dataclass(frozen=True, slots=True)
class GBMParams:
    """Geometric Brownian Motion parameters (annualized)."""

    mu: float = 0.05
    sigma: float = 0.20

    def __post_init__(self) -> None:
        if self.sigma <= 0.0:
            raise ValueError("GBM sigma must be positive")


@dataclass(frozen=True, slots=True)
class HestonParams:
    """Heston stochastic volatility model parameters (annualized)."""

    mu: float = 0.05
    kappa: float = 3.0  # mean-reversion speed
    theta: float = 0.04  # long-run variance (0.20^2)
    xi: float = 0.30  # vol-of-vol
    rho: float = -0.60  # leverage correlation
    v0: float = 0.04  # initial variance

    def __post_init__(self) -> None:
        if self.kappa <= 0.0 or self.theta <= 0.0 or self.xi <= 0.0 or self.v0 <= 0.0:
            raise ValueError("Heston kappa, theta, xi, v0 must be positive")
        if not -1.0 < self.rho < 1.0:
            raise ValueError("Heston rho must lie strictly in (-1, 1)")

    @property
    def feller_satisfied(self) -> bool:
        """Return True when 2 * kappa * theta > xi^2 (strictly positive variance process)."""
        return 2.0 * self.kappa * self.theta > self.xi * self.xi


@dataclass(frozen=True, slots=True)
class MertonParams:
    """Merton jump-diffusion parameters (annualized)."""

    mu: float = 0.05
    sigma: float = 0.16
    jump_intensity: float = 4.0  # expected jumps per year (lambda)
    jump_mean: float = -0.02  # mean of log jump size
    jump_std: float = 0.04  # std dev of log jump size

    def __post_init__(self) -> None:
        if self.sigma <= 0.0 or self.jump_intensity < 0.0 or self.jump_std < 0.0:
            raise ValueError("Invalid Merton jump-diffusion parameters")

    @property
    def compensator(self) -> float:
        """Expected fractional jump size E[J - 1] = exp(mu_J + 0.5 * sigma_J^2) - 1."""
        return math.exp(self.jump_mean + 0.5 * self.jump_std * self.jump_std) - 1.0


def validate_and_cholesky(corr_matrix: NDArray[np.float64]) -> NDArray[np.float64]:
    """Validate correlation matrix (symmetric, unit diag, SPD) and return Cholesky factor L."""
    mat = np.asarray(corr_matrix, dtype=np.float64)
    if mat.ndim != 2 or mat.shape[0] != mat.shape[1]:
        raise ValueError("Correlation matrix must be square 2D")
    n = mat.shape[0]
    if n == 0:
        raise ValueError("Correlation matrix must be non-empty")
    if not np.allclose(mat, mat.T, atol=1e-8):
        raise ValueError("Correlation matrix must be symmetric")
    if not np.allclose(np.diag(mat), np.ones(n), atol=1e-8):
        raise ValueError("Correlation matrix diagonal entries must equal 1.0")
    if np.any(mat < -1.0 - 1e-8) or np.any(mat > 1.0 + 1e-8):
        raise ValueError("Correlation entries must lie in [-1, 1]")
    try:
        return np.linalg.cholesky(mat)
    except np.linalg.LinAlgError as exc:
        raise ValueError("Correlation matrix is not positive definite") from exc


def build_default_correlation_matrix(n_assets: int, base_corr: float = 0.35) -> NDArray[np.float64]:
    """Build a valid equicorrelated SPD matrix for n_assets."""
    if n_assets <= 0:
        raise ValueError("n_assets must be positive")
    if not (-1.0 / max(1, n_assets - 1) < base_corr < 1.0):
        raise ValueError("base_corr out of valid positive-definite range")
    mat = np.full((n_assets, n_assets), base_corr, dtype=np.float64)
    np.fill_diagonal(mat, 1.0)
    return mat


class CorrelatedFundamentalEngine:
    """Evolves correlated latent fundamental values for N symbols via GBM, Heston, or Merton."""

    def __init__(
        self,
        *,
        symbols: list[str],
        initial_values: dict[str, float],
        model_type: FundamentalModelType = FundamentalModelType.HESTON,
        correlation_matrix: NDArray[np.float64] | None = None,
        gbm_params: GBMParams | None = None,
        heston_params: HestonParams | None = None,
        merton_params: MertonParams | None = None,
        seed: int = 42,
    ) -> None:
        if not symbols:
            raise ValueError("At least one symbol is required")
        self.symbols = list(symbols)
        self.n_assets = len(self.symbols)
        self.model_type = model_type
        self.gbm_params = gbm_params or GBMParams()
        self.heston_params = heston_params or HestonParams()
        self.merton_params = merton_params or MertonParams()
        self.rng = np.random.Generator(np.random.PCG64(seed))

        corr = (
            build_default_correlation_matrix(self.n_assets)
            if correlation_matrix is None
            else correlation_matrix
        )
        if corr.shape != (self.n_assets, self.n_assets):
            raise ValueError("Correlation matrix shape does not match number of symbols")
        self.cholesky_l = validate_and_cholesky(corr)
        self.target_correlation = np.asarray(corr, dtype=np.float64)

        self.values = np.array([float(initial_values[s]) for s in self.symbols], dtype=np.float64)
        if np.any(self.values <= 0.0):
            raise ValueError("All initial fundamental values must be positive")
        self.variances = np.full(self.n_assets, self.heston_params.v0, dtype=np.float64)

    def current_values(self) -> dict[str, float]:
        """Return mapping of symbol -> current latent fundamental value."""
        return {sym: float(self.values[i]) for i, sym in enumerate(self.symbols)}

    def apply_shock(self, symbol: str, fractional_jump: float) -> float:
        """Apply an instantaneous fundamental shock (e.g. news shock) to one symbol."""
        idx = self.symbols.index(symbol)
        self.values[idx] = max(1e-6, self.values[idx] * (1.0 + fractional_jump))
        return float(self.values[idx])

    def step(self, dt_years: float, *, vol_multiplier: float = 1.0) -> dict[str, float]:
        """Advance all correlated asset fundamentals by dt_years."""
        if dt_years <= 0.0:
            raise ValueError("dt_years must be positive")
        sqrt_dt = math.sqrt(dt_years)
        z_indep = self.rng.standard_normal(self.n_assets)
        z_corr = self.cholesky_l @ z_indep

        if self.model_type is FundamentalModelType.GBM:
            p = self.gbm_params
            sig = p.sigma * vol_multiplier
            drift = (p.mu - 0.5 * sig * sig) * dt_years
            self.values *= np.exp(drift + sig * sqrt_dt * z_corr)

        elif self.model_type is FundamentalModelType.HESTON:
            h = self.heston_params
            # Correlated volatility shocks using independent draw + leverage rho
            z_vol_indep = self.rng.standard_normal(self.n_assets)
            z_v = h.rho * z_corr + math.sqrt(1.0 - h.rho * h.rho) * z_vol_indep
            v_pos = np.maximum(self.variances, 0.0)
            sqrt_v = np.sqrt(v_pos) * vol_multiplier
            self.values *= np.exp(
                (h.mu - 0.5 * v_pos * (vol_multiplier**2)) * dt_years + sqrt_v * sqrt_dt * z_corr
            )
            self.variances = (
                self.variances
                + h.kappa * (h.theta - v_pos) * dt_years
                + h.xi * np.sqrt(v_pos) * sqrt_dt * z_v
            )
            self.variances = np.maximum(self.variances, 0.0)

        elif self.model_type is FundamentalModelType.MERTON:
            m = self.merton_params
            sig = m.sigma * vol_multiplier
            drift = (m.mu - m.jump_intensity * m.compensator - 0.5 * sig * sig) * dt_years
            jump_counts = self.rng.poisson(m.jump_intensity * dt_years, size=self.n_assets)
            jump_log = np.zeros(self.n_assets, dtype=np.float64)
            for i in range(self.n_assets):
                k = int(jump_counts[i])
                if k > 0:
                    jump_log[i] = float(np.sum(self.rng.normal(m.jump_mean, m.jump_std, size=k)))
            self.values *= np.exp(drift + sig * sqrt_dt * z_corr + jump_log)

        return self.current_values()
