"""Order arrival processes: Poisson and self-exciting Hawkes (exponential kernel)."""

from __future__ import annotations

import math

import numpy as np


class PoissonArrivalProcess:
    """Homogeneous Poisson order arrival process with deterministic seeded generator."""

    def __init__(self, rate_per_sec: float, seed: int = 101) -> None:
        if rate_per_sec < 0.0:
            raise ValueError("rate_per_sec must be non-negative")
        self.rate_per_sec = rate_per_sec
        self.rng = np.random.Generator(np.random.PCG64(seed))

    def sample_count(self, dt_sec: float, *, rate_multiplier: float = 1.0) -> int:
        """Sample integer arrival count over interval dt_sec."""
        lam = max(0.0, self.rate_per_sec * dt_sec * rate_multiplier)
        if lam == 0.0:
            return 0
        return int(self.rng.poisson(lam))


class HawkesArrivalProcess:
    """Self-exciting Hawkes process with exponential kernel lambda(t) = mu + alpha * A(t)."""

    def __init__(self, *, mu0: float, alpha: float, beta: float, seed: int = 202) -> None:
        if mu0 <= 0.0 or alpha < 0.0 or beta <= 0.0:
            raise ValueError("Hawkes requires mu0 > 0, alpha >= 0, beta > 0")
        if alpha >= beta:
            raise ValueError(
                f"Hawkes process unstable: branching ratio alpha/beta={alpha/beta:.3f} >= 1"
            )
        self.mu0 = mu0
        self.alpha = alpha
        self.beta = beta
        self.rng = np.random.Generator(np.random.PCG64(seed))
        self._excitation = 0.0
        self._last_t = 0.0

    @property
    def branching_ratio(self) -> float:
        """Expected offspring per event (must be < 1 for stationarity)."""
        return self.alpha / self.beta

    def current_intensity(self, t: float) -> float:
        """Evaluate decayed intensity at time t >= _last_t."""
        dt = max(0.0, t - self._last_t)
        return self.mu0 + self.alpha * (self._excitation * math.exp(-self.beta * dt))

    def sample_events_in_window(
        self,
        t_start: float,
        t_end: float,
        *,
        intensity_multiplier: float = 1.0,
    ) -> list[float]:
        """Simulate exact event timestamps in [t_start, t_end) using Ogata's thinning."""
        if t_end <= t_start:
            return []
        events: list[float] = []
        t = t_start
        # Decay state from _last_t to t_start
        self._excitation *= math.exp(-self.beta * max(0.0, t_start - self._last_t))
        self._last_t = t_start

        eff_mu = self.mu0 * max(0.01, intensity_multiplier)
        while t < t_end:
            upper_bound = eff_mu + self.alpha * self._excitation
            w = float(self.rng.exponential(1.0 / upper_bound))
            t_cand = t + w
            if t_cand >= t_end:
                self._excitation *= math.exp(-self.beta * (t_end - self._last_t))
                self._last_t = t_end
                break
            # Decay excitation to candidate time
            self._excitation *= math.exp(-self.beta * (t_cand - self._last_t))
            self._last_t = t_cand
            lam_cand = eff_mu + self.alpha * self._excitation
            u = float(self.rng.random())
            if u * upper_bound <= lam_cand:
                events.append(t_cand)
                self._excitation += 1.0
            t = t_cand

        return events
