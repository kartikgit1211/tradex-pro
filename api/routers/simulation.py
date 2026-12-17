"""Simulation control endpoints and admin audit-log access."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from api.deps import (
    get_current_user,
    get_db_session,
    get_runtime,
    rate_limit_api,
    require_admin,
)
from api.runtime import TradingRuntime
from api.schemas import SimulationControlRequest, SimulationStatusResponse
from api.security import client_ip, write_audit_log
from simulation.scenarios import ScenarioKind
from storage.db import transaction_scope
from storage.models import AuditLogModel, UserModel

router = APIRouter(tags=["Simulation & Admin"], dependencies=[Depends(rate_limit_api)])


def _status_out(runtime: TradingRuntime) -> SimulationStatusResponse:
    return SimulationStatusResponse(
        running=runtime.sim_running,
        speed_multiplier=runtime.sim_speed,
        step_count=runtime.sim_step_count,
        seed=runtime.sim_seed,
        scenario=runtime.sim_scenario.value,
        regime=runtime._scenario_ctrl.current_regime.regime_name,
        data_source="SIMULATED",
    )


@router.get("/simulation/status", response_model=SimulationStatusResponse)
def get_simulation_status(
    _user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> SimulationStatusResponse:
    """Return live simulation running state, speed, seed, and regime."""
    return _status_out(runtime)


@router.get("/simulation/scenarios")
def list_scenarios(_user: UserModel = Depends(get_current_user)) -> list[dict[str, str]]:
    """List selectable market scenarios."""
    return [{"code": s.value, "name": s.value.replace("_", " ").title()} for s in ScenarioKind]


@router.post("/simulation/control", response_model=SimulationStatusResponse)
async def control_simulation(
    body: SimulationControlRequest,
    request: Request,
    user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> SimulationStatusResponse:
    """Play, pause, step, adjust speed, or reset the simulated exchange."""
    if body.action == "play":
        runtime.sim_running = True
    elif body.action == "pause":
        runtime.sim_running = False
    elif body.action == "set_speed":
        if body.speed_multiplier is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "MISSING_SPEED", "message": "speed_multiplier is required"},
            )
        runtime.sim_speed = body.speed_multiplier
    elif body.action == "step":
        for _ in range(body.steps):
            broadcasts = runtime.step_simulation_once()
            await runtime.broadcast_updates(broadcasts)
    elif body.action == "reset":
        if body.seed is not None:
            runtime.sim_seed = body.seed
        if body.scenario is not None:
            try:
                runtime.sim_scenario = ScenarioKind(body.scenario.upper())
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "code": "INVALID_SCENARIO",
                        "message": f"Unknown scenario {body.scenario}",
                    },
                ) from exc
        runtime.reset_demo_data()

    with transaction_scope(runtime.session_factory) as session:
        write_audit_log(
            session=session,
            actor_user_id=user.id,
            action=f"SIM_{body.action.upper()}",
            resource_type="simulation",
            resource_id=runtime.sim_run_id,
            outcome="SUCCESS",
            ip_address=client_ip(request),
            metadata={"seed": runtime.sim_seed, "scenario": runtime.sim_scenario.value},
        )

    out = _status_out(runtime)
    await runtime.ws_hub.broadcast_market_all({"type": "sim_status", **out.model_dump()})
    return out


@router.get("/admin/audit-logs")
def get_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    _admin: UserModel = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """Admin-only immutable security & operational audit log viewer."""
    rows = session.scalars(
        select(AuditLogModel).order_by(desc(AuditLogModel.created_at)).limit(limit)
    ).all()
    return [
        {
            "id": r.id,
            "actor_user_id": r.actor_user_id,
            "action": r.action,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "ip_address": r.ip_address,
            "outcome": r.outcome,
            "metadata": r.metadata_json,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
