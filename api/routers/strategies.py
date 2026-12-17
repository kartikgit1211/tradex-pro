"""Strategy configuration, live sandbox control, backtest execution, and report endpoints."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from api.deps import get_current_user, get_db_session, get_runtime, rate_limit_api
from api.runtime import TradingRuntime
from api.security import client_ip, write_audit_log
from backtest import BacktestConfig, generate_html_report, run_backtest
from market_data import generate_synthetic_bars
from storage.db import transaction_scope
from storage.models import (
    BacktestRunModel,
    BacktestTradeModel,
    StrategyConfigurationModel,
    UserModel,
)
from strategies import (
    BUILTIN_STRATEGY_REGISTRY,
    SandboxedStrategyRunner,
    SandboxExecutionError,
    SandboxSecurityError,
    StrategyContext,
    TickEvent,
    validate_strategy_ast,
)

router = APIRouter(tags=["Strategies & Backtests"], dependencies=[Depends(rate_limit_api)])

_ACTIVE_SANDBOX_RUNS: dict[str, dict[str, Any]] = {}


class StrategyCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    strategy_type: str = Field(pattern=r"^(BUILTIN|SANDBOXED_USER)$")
    code_or_module: str = Field(min_length=1, max_length=50_000)
    params: dict[str, Any] = Field(default_factory=dict)


class BacktestCreateRequest(BaseModel):
    strategy_id: str | None = None
    builtin_name: str | None = None
    symbols: list[str] = Field(default_factory=lambda: ["AAPL"], min_length=1, max_length=5)
    n_bars: int = Field(default=120, ge=30, le=1000)
    seed: int = Field(default=42, ge=1)
    initial_capital: Decimal = Field(default=Decimal("100000"), gt=Decimal("0"))
    params: dict[str, Any] = Field(default_factory=dict)


@router.get("/strategies")
def list_strategies(
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """List built-in strategy catalog and user's saved strategies."""
    rows = session.scalars(
        select(StrategyConfigurationModel)
        .where(StrategyConfigurationModel.user_id == user.id)
        .order_by(desc(StrategyConfigurationModel.created_at))
    ).all()
    return {
        "builtins": sorted(BUILTIN_STRATEGY_REGISTRY.keys()),
        "user_strategies": [
            {
                "id": r.id,
                "name": r.name,
                "strategy_type": r.strategy_type,
                "code_or_module": r.code_or_module,
                "params": json.loads(r.params_json),
                "running": r.id in _ACTIVE_SANDBOX_RUNS,
                "symbol": _ACTIVE_SANDBOX_RUNS.get(r.id, {}).get("symbol"),
                "live_pnl": _ACTIVE_SANDBOX_RUNS.get(r.id, {}).get("live_pnl", "0.00"),
                "equity": _ACTIVE_SANDBOX_RUNS.get(r.id, {}).get("equity", "25000.00"),
                "position_qty": _ACTIVE_SANDBOX_RUNS.get(r.id, {}).get("position_qty", "0"),
                "trades_count": _ACTIVE_SANDBOX_RUNS.get(r.id, {}).get("trades_count", 0),
                "logs": _ACTIVE_SANDBOX_RUNS.get(r.id, {}).get("logs", []),
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


@router.post("/strategies", status_code=status.HTTP_201_CREATED)
def create_strategy(
    body: StrategyCreateRequest,
    request: Request,
    user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Save a built-in or AST-validated user strategy configuration."""
    if body.strategy_type == "BUILTIN":
        if body.code_or_module not in BUILTIN_STRATEGY_REGISTRY:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": "UNKNOWN_BUILTIN_STRATEGY",
                    "message": f"Unknown built-in strategy {body.code_or_module}",
                },
            )
    else:
        try:
            validate_strategy_ast(body.code_or_module)
        except SandboxSecurityError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "SANDBOX_SECURITY_VIOLATION", "message": str(exc)},
            ) from exc

    sid = f"strat-{uuid.uuid4().hex[:12]}"
    with transaction_scope(runtime.session_factory) as session:
        row = StrategyConfigurationModel(
            id=sid,
            user_id=user.id,
            name=body.name,
            strategy_type=body.strategy_type,
            code_or_module=body.code_or_module,
            params_json=json.dumps(body.params),
        )
        session.add(row)
        write_audit_log(
            session=session,
            actor_user_id=user.id,
            action="STRATEGY_CREATE",
            resource_type="strategy",
            resource_id=sid,
            outcome="SUCCESS",
            ip_address=client_ip(request),
        )
    return {
        "id": sid,
        "name": body.name,
        "strategy_type": body.strategy_type,
        "code_or_module": body.code_or_module,
        "params": body.params,
    }


def _evaluate_strategy_cycle(
    *,
    row: StrategyConfigurationModel,
    symbol: str,
    runtime: TradingRuntime,
    state: dict[str, Any],
) -> dict[str, Any]:
    sym = symbol.upper()
    marks = runtime.current_mark_prices()
    px = marks.get(sym, Decimal("100"))
    tick = TickEvent(
        symbol=sym,
        timestamp_iso=datetime.now(UTC).isoformat(),
        open=str(px),
        high=str(px),
        low=str(px),
        close=str(px),
        volume="100",
        bid=str(px),
        ask=str(px),
        data_source="SIMULATED",
    )
    cash_dec: Decimal = state["cash"]
    pos_dec: Decimal = state["position_qty"]
    avg_dec: Decimal = state["avg_cost"]
    realized_dec: Decimal = state["realized_pnl"]

    ctx = StrategyContext(
        cash=str(cash_dec),
        positions={sym: str(pos_dec)} if pos_dec != Decimal("0") else {},
    )
    if row.strategy_type == "SANDBOXED_USER":
        try:
            with SandboxedStrategyRunner(
                source_code=row.code_or_module,
                params=json.loads(row.params_json),
            ) as runner:
                runner.on_tick(ctx, tick)
        except (SandboxSecurityError, SandboxExecutionError) as exc:
            raise HTTPException(
                status_code=400,
                detail={"code": "SANDBOX_ERROR", "message": str(exc)},
            ) from exc
    else:
        cls = BUILTIN_STRATEGY_REGISTRY[row.code_or_module]
        strat = cls(params=json.loads(row.params_json))
        strat.on_tick(ctx, tick)

    orders, _, logs = ctx.pop_actions()
    trades_count: int = state["trades_count"]
    for intent in orders:
        qty_dec = Decimal(intent.qty)
        if qty_dec <= Decimal("0"):
            continue
        notional = qty_dec * px
        fee = (notional * Decimal("0.0003")).quantize(Decimal("0.01"))
        if intent.side == "BUY" and cash_dec >= notional + fee:
            new_pos = pos_dec + qty_dec
            if new_pos > Decimal("0"):
                avg_dec = (pos_dec * avg_dec + notional) / new_pos
            pos_dec = new_pos
            cash_dec -= notional + fee
            trades_count += 1
        elif intent.side == "SELL" and pos_dec >= qty_dec:
            realized_dec += (px - avg_dec) * qty_dec - fee
            pos_dec -= qty_dec
            if pos_dec == Decimal("0"):
                avg_dec = Decimal("0")
            cash_dec += notional - fee
            trades_count += 1

    unrealized = (px - avg_dec) * pos_dec if pos_dec > Decimal("0") else Decimal("0")
    equity = (cash_dec + pos_dec * px).quantize(Decimal("0.01"))
    live_pnl = (equity - Decimal("25000.00")).quantize(Decimal("0.01"))
    log_entry = f"Evaluated {sym} @ {px}: {len(orders)} intent(s), Eq={equity}"
    all_logs = [*state["logs"], *logs, log_entry]
    state.update(
        {
            "symbol": sym,
            "cash": cash_dec,
            "position_qty": pos_dec,
            "avg_cost": avg_dec,
            "realized_pnl": realized_dec,
            "trades_count": trades_count,
            "live_pnl": str(live_pnl),
            "equity": str(equity),
            "logs": all_logs[-40:],
        }
    )
    return {
        "strategy_id": row.id,
        "running": True,
        "symbol": sym,
        "live_pnl": str(live_pnl),
        "equity": str(equity),
        "position_qty": str(pos_dec),
        "trades_count": trades_count,
        "unrealized_pnl": str(unrealized.quantize(Decimal("0.01"))),
        "logs": state["logs"],
    }


@router.post("/strategies/{strategy_id}/start")
def start_strategy_sandbox(
    strategy_id: str,
    symbol: str = Query(default="AAPL"),
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Start a sandboxed strategy console session and run its initial evaluation cycle."""
    row = session.get(StrategyConfigurationModel, strategy_id)
    if row is None:
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": "Strategy not found"}
        )
    if user.role != "ADMIN" and row.user_id != user.id:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "Forbidden"})

    state: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(),
        "symbol": symbol.upper(),
        "cash": Decimal("25000.00"),
        "position_qty": Decimal("0"),
        "avg_cost": Decimal("0"),
        "realized_pnl": Decimal("0"),
        "trades_count": 0,
        "live_pnl": "0.00",
        "equity": "25000.00",
        "logs": [],
    }
    res = _evaluate_strategy_cycle(row=row, symbol=symbol, runtime=runtime, state=state)
    _ACTIVE_SANDBOX_RUNS[strategy_id] = state
    return res


@router.post("/strategies/{strategy_id}/step")
def step_strategy_sandbox(
    strategy_id: str,
    symbol: str | None = Query(default=None),
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Advance an active strategy console session by one live market evaluation tick."""
    row = session.get(StrategyConfigurationModel, strategy_id)
    if row is None:
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": "Strategy not found"}
        )
    if user.role != "ADMIN" and row.user_id != user.id:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "Forbidden"})
    state = _ACTIVE_SANDBOX_RUNS.get(strategy_id)
    if state is None:
        raise HTTPException(
            status_code=400, detail={"code": "NOT_RUNNING", "message": "Strategy is not running"}
        )
    eff_sym = (symbol or str(state["symbol"])).upper()
    return _evaluate_strategy_cycle(row=row, symbol=eff_sym, runtime=runtime, state=state)


@router.post("/strategies/{strategy_id}/stop")
def stop_strategy_sandbox(
    strategy_id: str,
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Stop a running strategy console session."""
    row = session.get(StrategyConfigurationModel, strategy_id)
    if row is None:
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": "Strategy not found"}
        )
    if user.role != "ADMIN" and row.user_id != user.id:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "Forbidden"})
    _ACTIVE_SANDBOX_RUNS.pop(strategy_id, None)
    return {"strategy_id": strategy_id, "running": False}


@router.post("/backtests", status_code=status.HTTP_201_CREATED)
def run_and_persist_backtest(
    body: BacktestCreateRequest,
    request: Request,
    user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Run a causal backtest (built-in or sandboxed), persist metrics, and render HTML."""
    strategy_id = body.strategy_id
    strategy_name: str | None = body.builtin_name
    source_code: str | None = None
    eff_params = dict(body.params)

    with transaction_scope(runtime.session_factory) as session:
        if strategy_id is not None:
            strat_row = session.get(StrategyConfigurationModel, strategy_id)
            if strat_row is None:
                raise HTTPException(
                    status_code=404,
                    detail={"code": "STRATEGY_NOT_FOUND", "message": "Strategy not found"},
                )
            if user.role != "ADMIN" and strat_row.user_id != user.id:
                raise HTTPException(
                    status_code=403, detail={"code": "FORBIDDEN", "message": "Forbidden"}
                )
            if strat_row.strategy_type == "BUILTIN":
                strategy_name = strat_row.code_or_module
            else:
                source_code = strat_row.code_or_module
            if not eff_params:
                eff_params = json.loads(strat_row.params_json)
        elif strategy_name is not None:
            if strategy_name not in BUILTIN_STRATEGY_REGISTRY:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "code": "UNKNOWN_BUILTIN",
                        "message": f"Unknown built-in {strategy_name}",
                    },
                )
            # Auto-create a StrategyConfiguration row so FK backtest_runs.strategy_id is satisfied
            strategy_id = f"strat-bt-{uuid.uuid4().hex[:10]}"
            session.add(
                StrategyConfigurationModel(
                    id=strategy_id,
                    user_id=user.id,
                    name=strategy_name,
                    strategy_type="BUILTIN",
                    code_or_module=strategy_name,
                    params_json=json.dumps(eff_params),
                )
            )
            session.flush()
        else:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "MISSING_STRATEGY",
                    "message": "Provide strategy_id or builtin_name",
                },
            )

    bars = generate_synthetic_bars(
        symbols=[s.upper() for s in body.symbols], n_bars=body.n_bars, seed=body.seed
    )
    try:
        res = run_backtest(
            bars_by_symbol=bars,
            strategy_name=strategy_name,
            source_code=source_code,
            params=eff_params,
            config=BacktestConfig(initial_capital=body.initial_capital),
        )
    except (SandboxSecurityError, SandboxExecutionError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail={"code": "BACKTEST_FAILED", "message": str(exc)}
        ) from exc

    run_id = f"bt-{uuid.uuid4().hex[:12]}"
    report_path = Path("storage/reports") / f"{run_id}.html"
    generate_html_report(res, out_path=report_path)

    with transaction_scope(runtime.session_factory) as session:
        assert strategy_id is not None
        session.add(
            BacktestRunModel(
                id=run_id,
                strategy_id=strategy_id,
                user_id=user.id,
                status="COMPLETED",
                data_source_label=res.data_source,
                seed=body.seed,
                start_ts=res.start_ts,
                end_ts=res.end_ts,
                config_json=json.dumps({"symbols": list(res.symbols), "params": res.params}),
                metrics_json=json.dumps(res.metrics.to_dict()),
                report_path=str(report_path),
            )
        )
        session.flush()
        for t in res.trades:
            session.add(
                BacktestTradeModel(
                    id=f"{run_id}-{t.trade_id}",
                    backtest_run_id=run_id,
                    symbol=t.symbol,
                    side=t.side,
                    qty=t.qty,
                    price=t.price,
                    slippage=t.slippage,
                    fee=t.fee,
                    pnl=t.realized_pnl,
                    executed_at=t.timestamp,
                )
            )
        write_audit_log(
            session=session,
            actor_user_id=user.id,
            action="BACKTEST_RUN",
            resource_type="backtest",
            resource_id=run_id,
            outcome="COMPLETED",
            ip_address=client_ip(request),
        )

    return {
        "id": run_id,
        "strategy_name": res.strategy_name,
        "data_source": res.data_source,
        "symbols": list(res.symbols),
        "metrics": res.metrics.to_dict(),
        "equity_curve": [
            {
                "timestamp": pt.timestamp.isoformat(),
                "equity": str(pt.equity),
                "drawdown_pct": round(pt.drawdown_pct, 4),
            }
            for pt in res.equity_curve
        ],
        "n_trades": len(res.trades),
        "assumptions": res.assumptions,
    }


@router.get("/backtests")
def list_backtests(
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """List backtest runs owned by the authenticated user."""
    rows = session.scalars(
        select(BacktestRunModel)
        .where(BacktestRunModel.user_id == user.id)
        .order_by(desc(BacktestRunModel.created_at))
        .limit(50)
    ).all()
    return [
        {
            "id": r.id,
            "strategy_id": r.strategy_id,
            "status": r.status,
            "data_source": r.data_source_label,
            "seed": r.seed,
            "metrics": json.loads(r.metrics_json),
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/backtests/{backtest_id}")
def get_backtest(
    backtest_id: str,
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Get backtest metrics and blotter (ownership enforced)."""
    run = session.get(BacktestRunModel, backtest_id)
    if run is None:
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": "Backtest not found"}
        )
    if user.role != "ADMIN" and run.user_id != user.id:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "Forbidden"})
    trades = session.scalars(
        select(BacktestTradeModel).where(BacktestTradeModel.backtest_run_id == backtest_id)
    ).all()
    return {
        "id": run.id,
        "status": run.status,
        "data_source": run.data_source_label,
        "config": json.loads(run.config_json),
        "metrics": json.loads(run.metrics_json),
        "trades": [
            {
                "id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "qty": str(t.qty),
                "price": str(t.price),
                "slippage": str(t.slippage),
                "fee": str(t.fee),
                "pnl": str(t.pnl),
                "executed_at": t.executed_at.isoformat(),
            }
            for t in trades
        ],
    }


@router.get("/backtests/{backtest_id}/report")
def get_backtest_report(
    backtest_id: str,
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> Response:
    """Download the generated HTML backtest report."""
    run = session.get(BacktestRunModel, backtest_id)
    if run is None or not run.report_path:
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": "Report not found"}
        )
    if user.role != "ADMIN" and run.user_id != user.id:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "Forbidden"})
    p = Path(run.report_path)
    if not p.exists():
        raise HTTPException(
            status_code=404, detail={"code": "REPORT_MISSING", "message": "Report file missing"}
        )
    return Response(content=p.read_text(encoding="utf-8"), media_type="text/html")
