"""Reproducible synthetic dataset generator (CSV & Parquet) for backtesting."""

from __future__ import annotations

import argparse
from pathlib import Path

from market_data import generate_synthetic_bars, save_bars_csv, save_bars_parquet


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate reproducible SYNTHETIC market bars.")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--bars", type=int, default=250)
    parser.add_argument("--out-dir", default="storage/datasets")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    data = generate_synthetic_bars(
        symbols=["AAPL", "MSFT", "RELIANCE", "TCS"],
        n_bars=args.bars,
        seed=args.seed,
    )
    for sym, bars in data.items():
        save_bars_csv(bars, out_dir / f"{sym}_synthetic.csv")
        save_bars_parquet(bars, out_dir / f"{sym}_synthetic.parquet")
    print(f"Generated {args.bars} SYNTHETIC bars per symbol (seed={args.seed}) in {out_dir}")


if __name__ == "__main__":
    main()
