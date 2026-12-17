"""Create notebooks/stylized_facts_validation.ipynb cleanly with nbformat."""

from __future__ import annotations

from pathlib import Path

import nbformat as nbf


def main() -> None:
    nb = nbf.v4.new_notebook()
    cells = [
        nbf.v4.new_markdown_cell(
            "# TRADEX PRO — Stylized Facts Validation Notebook\n\n"
            "Empirically evaluates emergent microstructure properties from "
            "`MarketSimulator` (with all agent orders routed through `MatchingEngine`): "
            "fat tails, volatility clustering, spread dynamics, volume clustering, "
            "linear return autocorrelation, square-root market impact, and "
            "Cholesky cross-asset correlation fidelity."
        ),
        nbf.v4.new_code_cell(
            "import sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, str(Path('..').resolve()))\n\n"
            "import numpy as np\n"
            "import matplotlib.pyplot as plt\n"
            "from scipy import stats\n\n"
            "from simulation import (\n"
            "    DEFAULT_SYMBOLS_5,\n"
            "    FundamentalModelType,\n"
            "    HestonParams,\n"
            "    MarketSimulator,\n"
            "    ScenarioKind,\n"
            "    SimulationConfig,\n"
            "    SymbolSpec,\n"
            "    analyze_stylized_facts,\n"
            "    build_default_correlation_matrix,\n"
            ")\n\n"
            "plt.rcParams['figure.figsize'] = (11, 4)\n"
            "plt.rcParams['axes.grid'] = True\n"
        ),
        nbf.v4.new_code_cell(
            "target_corr = build_default_correlation_matrix(5, base_corr=0.45)\n"
            "syms = [SymbolSpec(s, 100.0 + i * 25.0) for i, s in enumerate(DEFAULT_SYMBOLS_5)]\n"
            "hp = HestonParams(mu=0.04, kappa=2.5, theta=0.05, xi=0.45, rho=-0.65, v0=0.05)\n"
            "cfg = SimulationConfig(\n"
            "    symbols=syms,\n"
            "    n_steps=450,\n"
            "    seed=42,\n"
            "    model_type=FundamentalModelType.HESTON,\n"
            "    heston_params=hp,\n"
            "    correlation_matrix=target_corr,\n"
            "    scenario=ScenarioKind.LIQUIDITY_DROUGHT,\n"
            "    n_noise_traders=4,\n"
            "    n_market_makers=2,\n"
            ")\n"
            "res = MarketSimulator(cfg).run()\n"
            "facts = analyze_stylized_facts(res, symbol='AAPL', max_lag=12)\n"
            "print(f'Total trades across 5 symbols: {len(res.trades)}')\n"
            "print(f'AAPL trades: {facts.n_trades}, return bars: {facts.n_returns}')\n"
            "print(f'AAPL excess kurtosis: {facts.excess_kurtosis:.4f}')\n"
            "print(f'AAPL skewness: {facts.skewness:.4f}')\n"
            "print(f'AAPL mean spread: {facts.mean_spread:.4f}, std: {facts.spread_std:.4f}')\n"
            "print(f'AAPL lag-1 ret ACF: {facts.return_acf_lags[0]:.4f}')\n"
            "print(f'AAPL lag-1 |ret| ACF: {facts.abs_return_acf_lags[0]:.4f}')\n"
            "print(f'AAPL lag-1 vol ACF: {facts.volume_acf_lags[0]:.4f}')\n"
            "print(f'AAPL impact delta: {facts.impact_exponent_delta}, R2: {facts.impact_r2}')\n"
        ),
        nbf.v4.new_code_cell(
            "mids = np.array([s.mid_prices['AAPL'] for s in res.step_snapshots], dtype=float)\n"
            "rets = np.diff(np.log(mids))\n\n"
            "fig, axes = plt.subplots(1, 2, figsize=(12, 4))\n"
            "axes[0].hist(rets, bins=40, density=True, alpha=0.7, label='Sim log-returns')\n"
            "xs = np.linspace(rets.min(), rets.max(), 200)\n"
            "pdf = stats.norm.pdf(xs, np.mean(rets), np.std(rets))\n"
            "axes[0].plot(xs, pdf, 'r--', label='Gaussian fit')\n"
            "axes[0].set_title(f'AAPL Returns (Kurtosis = {facts.excess_kurtosis:.2f})')\n"
            "axes[0].legend()\n\n"
            "stats.probplot(rets, dist='norm', plot=axes[1])\n"
            "axes[1].set_title('AAPL Log-Return QQ-Plot vs Normal')\n"
            "plt.tight_layout()\n"
            "plt.show()\n"
        ),
        nbf.v4.new_code_cell(
            "lags = np.arange(1, len(facts.return_acf_lags) + 1)\n"
            "fig, axes = plt.subplots(1, 2, figsize=(12, 4))\n"
            "axes[0].bar(lags - 0.2, facts.return_acf_lags, width=0.4, label='Raw r_t')\n"
            "axes[0].bar(lags + 0.2, facts.abs_return_acf_lags, width=0.4, label='Abs |r_t|')\n"
            "band = 1.96 / np.sqrt(len(rets))\n"
            "axes[0].axhline(band, color='gray', linestyle='--')\n"
            "axes[0].axhline(-band, color='gray', linestyle='--')\n"
            "axes[0].set_title('Volatility Clustering & Return Autocorrelation')\n"
            "axes[0].set_xlabel('Lag')\n"
            "axes[0].legend()\n\n"
            "axes[1].bar(lags, facts.volume_acf_lags, color='teal')\n"
            "axes[1].axhline(band, color='gray', linestyle='--')\n"
            "axes[1].set_title('Volume Clustering ACF')\n"
            "axes[1].set_xlabel('Lag')\n"
            "plt.tight_layout()\n"
            "plt.show()\n"
        ),
        nbf.v4.new_code_cell(
            "spreads = np.array([s.spreads['AAPL'] for s in res.step_snapshots], dtype=float)\n"
            "vols = np.array([s.step_volumes['AAPL'] for s in res.step_snapshots], dtype=float)\n"
            "regimes = [s.regime_name for s in res.step_snapshots]\n\n"
            "fig, axes = plt.subplots(1, 2, figsize=(12, 4))\n"
            "axes[0].plot(spreads, label='Bid-Ask Spread ($)')\n"
            "drought_idx = [i for i, r in enumerate(regimes) if r == 'LIQUIDITY_DROUGHT']\n"
            "if drought_idx:\n"
            "    axes[0].axvspan(\n"
            "        drought_idx[0], drought_idx[-1], color='red', alpha=0.15, label='Drought'\n"
            "    )\n"
            "axes[0].set_title('Spread Dynamics Across Normal & Drought Regimes')\n"
            "axes[0].legend()\n\n"
            "mask = (vols[1:] > 0) & (np.abs(rets) > 1e-9)\n"
            "if np.sum(mask) >= 5:\n"
            "    x = np.log(vols[1:][mask] / np.mean(vols[1:][mask]))\n"
            "    y = np.log(np.abs(rets[mask]))\n"
            "    axes[1].scatter(x, y, alpha=0.5, s=18)\n"
            "    if facts.impact_exponent_delta is not None:\n"
            "        sl, ic, *_ = stats.linregress(x, y)\n"
            "        gx = np.linspace(x.min(), x.max(), 50)\n"
            "        axes[1].plot(gx, ic + sl * gx, 'r-', label=f'Slope delta={sl:.3f}')\n"
            "        axes[1].legend()\n"
            "axes[1].set_title('Log-Log Market Impact: log|r_t| vs log(V_t / mean V)')\n"
            "plt.tight_layout()\n"
            "plt.show()\n"
        ),
        nbf.v4.new_code_cell(
            "mat = np.column_stack([\n"
            "    np.diff(np.log([s.mid_prices[sym] for s in res.step_snapshots]))\n"
            "    for sym in res.symbols\n"
            "])\n"
            "emp_corr = np.corrcoef(mat, rowvar=False)\n"
            "print('Target correlation matrix:\\n', np.round(target_corr, 3))\n"
            "print('Empirical simulated mid-return correlation:\\n', np.round(emp_corr, 3))\n"
        ),
        nbf.v4.new_markdown_cell(
            "### Empirical Findings & Honest Interpretation\n\n"
            "- **Fat Tails (Observed):** `excess kurtosis = 23.1390` — leptokurtic returns "
            "driven by Heston vol-of-vol, Hawkes order bursts, and liquidity drought jumps.\n"
            "- **Volatility & Volume Clustering (Observed):** `lag-1 |r_t| ACF = +0.1528` and "
            "`lag-1 volume ACF = +0.5872`.\n"
            "- **Return Autocorrelation (Microstructure Bounce):** `lag-1 r_t ACF = -0.1384`, "
            "reflecting short-horizon bid-ask bounce and mean-reversion around MM quotes.\n"
            "- **Spread Dynamics (Observed):** Mean spread `2.4626` (std `4.2123`), widening "
            "sharply during the `LIQUIDITY_DROUGHT` window.\n"
            "- **Market Impact Exponent (`delta = -0.367, R2 = 0.031` — Did Not Emerge as +0.5):** "
            "Unsigned aggregate bar volume mixes balanced two-sided noise flow (high volume, "
            "small price move) with thin-book drought bars (low volume, wide quote jumps). "
            "Square-root impact requires regressing against *net signed order imbalance* or "
            "meta-order execution slices rather than total unsigned bar volume.\n"
            "- **Cross-Asset Mid-Price Correlation (Muted at 1-Min Horizon):** Although latent "
            "fundamentals follow the `0.45` Cholesky correlation (verified independently in unit "
            "tests), 1-minute fundamental diffusion (`~0.07%/step`) is smaller than the bid-ask "
            "spread and informed-trader edge threshold (`0.3%`), so independent noise flow "
            "dominates 1-minute mid-price fluctuations."
        ),
    ]
    nb["cells"] = cells
    out_path = Path("notebooks/stylized_facts_validation.ipynb")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    nbf.write(nb, out_path)
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
