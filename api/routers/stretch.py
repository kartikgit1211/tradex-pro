"""Optional Phase 9 Stretch endpoints: free-tier data health/quotes, time-aware ML & news."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.deps import get_current_user, get_runtime, rate_limit_api
from api.runtime import TradingRuntime
from market_data import generate_synthetic_bars
from ml import SUPPORTED_MODELS, train_and_evaluate_time_aware_model
from storage.models import UserModel

router = APIRouter(
    prefix="/stretch",
    tags=["Stretch Modules (Optional Phase 9)"],
    dependencies=[Depends(rate_limit_api)],
)


class MLEvaluateRequest(BaseModel):
    symbol: str = Field(default="AAPL", min_length=1, max_length=32)
    model_name: str = Field(
        default="logistic_regression",
        pattern=r"^(logistic_regression|random_forest|gradient_boosting)$",
    )
    source: str = Field(default="SAMPLE_CSV", pattern=r"^(SAMPLE_CSV|SYNTHETIC)$")
    n_bars: int = Field(default=120, ge=50, le=500)
    seed: int = Field(default=42, ge=1)
    train_ratio: float = Field(default=0.70, ge=0.50, le=0.85)


@router.get("/providers/health")
def get_provider_health(
    _user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Return freshness, cache, rate-limit, and attribution status for free-tier data provider."""
    primary = asdict(runtime.data_provider.health())
    fallback = asdict(runtime.data_provider.fallback.health())
    return {
        "primary": primary,
        "fallback": fallback,
        "execution_separation_policy": (
            "External quotes supply information only; local MatchingEngine performs all execution."
        ),
    }


@router.get("/providers/quotes")
def get_external_quotes(
    symbols: str = Query(default="AAPL,MSFT,RELIANCE"),
    _user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Fetch info-only delayed external quotes or explicitly tagged SAMPLE CSV fallback."""
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()][:10]
    quotes = runtime.data_provider.get_quotes(sym_list)
    return {
        "quotes": [
            {
                "symbol": q.symbol,
                "price": str(q.price),
                "as_of": q.as_of.isoformat(),
                "data_source": q.data_source,
                "attribution": q.attribution,
                "age_seconds": q.age_seconds,
                "is_stale": q.is_stale,
                "from_cache": q.from_cache,
                "execution_note": q.execution_note,
            }
            for q in quotes
        ],
        "health": asdict(runtime.data_provider.health()),
    }


@router.post("/ml/evaluate")
def evaluate_time_aware_ml(
    body: MLEvaluateRequest,
    _user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Train and evaluate time-aware classifier (zero random splits) with uncertainty."""
    sym = body.symbol.upper()
    if body.model_name not in SUPPORTED_MODELS:
        raise HTTPException(
            status_code=400, detail={"code": "INVALID_MODEL", "message": "Unsupported ML model"}
        )
    if body.source == "SAMPLE_CSV":
        bars = runtime.data_provider.get_historical_bars(sym, limit=body.n_bars)
    else:
        bars = generate_synthetic_bars(symbols=[sym], n_bars=body.n_bars, seed=body.seed)[sym]

    try:
        res = train_and_evaluate_time_aware_model(
            bars=bars,
            model_name=body.model_name,
            train_ratio=body.train_ratio,
            seed=body.seed,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail={"code": "ML_EVAL_ERROR", "message": str(exc)}
        ) from exc

    return asdict(res)


@router.get("/news")
def get_market_news(
    limit: int = Query(default=10, ge=1, le=25),
    _user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Return real attributed external headlines, or an explicit UNAVAILABLE status."""
    res = runtime.news_provider.fetch_headlines(limit=limit)
    return {
        "status": res.status,
        "attribution": res.attribution,
        "fetched_at": res.fetched_at,
        "reason": res.reason,
        "headlines": [asdict(h) for h in res.headlines],
    }
