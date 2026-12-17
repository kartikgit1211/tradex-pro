"""One-command CLI to seed or reset TRADEX PRO synthetic demo data."""

from __future__ import annotations

import argparse

from api.config import Settings
from api.runtime import TradingRuntime


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed or reset TRADEX PRO demo data.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Drop and recreate tables before seeding fresh synthetic demo data.",
    )
    args = parser.parse_args()

    settings = Settings(enable_background_sim=False)
    runtime = TradingRuntime(settings)
    if args.reset:
        runtime.reset_demo_data()
        print("Reset and seeded fresh SYNTHETIC demo database.")
    else:
        print("Verified/seeded SYNTHETIC demo database.")
    print("Demo USER:  demo / DemoPass123! (INR 1,000,000 + USD 25,000)")
    print("Demo ADMIN: admin / AdminPass123!")
    syms = ", ".join(sorted(runtime.instrument_meta))
    print(f"Seeded {len(runtime.instrument_meta)} symbols: {syms}")


if __name__ == "__main__":
    main()
