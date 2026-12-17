"""Market data loaders, free-tier providers, news adapter, multi-market profiles & FX guard."""

from market_data.bars import (
    VALID_DATA_SOURCES,
    BarData,
    generate_synthetic_bars,
    load_bars_csv,
    load_bars_parquet,
    save_bars_csv,
    save_bars_parquet,
)
from market_data.news import NewsFeedResult, NewsHeadline, PublicNewsFeedAdapter
from market_data.profiles import (
    INDIA_MARKET_PROFILE,
    US_MARKET_PROFILE,
    CombinedValuationResult,
    FXRateSnapshot,
    MarketProfile,
    TradingSession,
    combine_currency_balances_with_fx,
)
from market_data.providers import (
    BundledSampleCSVProvider,
    ExternalQuote,
    MarketDataProvider,
    ProviderHealthStatus,
    ResilientFreeDataAdapter,
)

__all__ = [
    "INDIA_MARKET_PROFILE",
    "US_MARKET_PROFILE",
    "VALID_DATA_SOURCES",
    "BarData",
    "BundledSampleCSVProvider",
    "CombinedValuationResult",
    "ExternalQuote",
    "FXRateSnapshot",
    "MarketDataProvider",
    "MarketProfile",
    "NewsFeedResult",
    "NewsHeadline",
    "ProviderHealthStatus",
    "PublicNewsFeedAdapter",
    "ResilientFreeDataAdapter",
    "TradingSession",
    "combine_currency_balances_with_fx",
    "generate_synthetic_bars",
    "load_bars_csv",
    "load_bars_parquet",
    "save_bars_csv",
    "save_bars_parquet",
]
