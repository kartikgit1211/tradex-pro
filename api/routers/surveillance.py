"""Surveillance alert dashboard, rules engine config, scanning, and synthetic benchmark API."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from api.deps import get_db_session, get_runtime, rate_limit_api, require_admin
from api.runtime import TradingRuntime
from api.security import client_ip, write_audit_log
from storage.db import transaction_scope
from storage.models import InstrumentModel, ParticipantModel, SurveillanceAlertModel, UserModel
from surveillance import (
    SurveillanceEngine,
    SurveillanceRulesConfig,
    run_surveillance_benchmark,
)

router = APIRouter(
    prefix="/surveillance",
    tags=["Surveillance (Extended)"],
    dependencies=[Depends(rate_limit_api)],
)


class AlertInvestigateRequest(BaseModel):
    status: str = Field(pattern=r"^(OPEN|INVESTIGATING|DISMISSED|ESCALATED)$")
    note: str = Field(min_length=1, max_length=500)


class SurveillanceRulesRequest(BaseModel):
    spoofing_min_qty: int = Field(default=100, ge=1)
    spoofing_cancel_window_ns: int = Field(default=2_000_000_000, ge=1_000_000)
    spoofing_max_fill_ratio: float = Field(default=0.10, ge=0.0, le=1.0)
    layering_min_levels: int = Field(default=3, ge=2, le=20)
    layering_min_total_qty: int = Field(default=60, ge=1)
    layering_window_ns: int = Field(default=5_000_000_000, ge=1_000_000)
    wash_min_qty: int = Field(default=1, ge=1)
    quote_stuffing_min_msgs: int = Field(default=15, ge=3)
    quote_stuffing_window_ns: int = Field(default=1_000_000_000, ge=1_000_000)
    momentum_min_trades: int = Field(default=4, ge=2)
    momentum_window_ns: int = Field(default=5_000_000_000, ge=1_000_000)
    momentum_min_price_move_bps: float = Field(default=50.0, ge=1.0)


@router.get("/alerts")
def list_surveillance_alerts(
    q: str | None = Query(default=None),
    alert_type: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    alert_status: str | None = Query(default=None, alias="status"),
    symbol: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _admin: UserModel = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """List persisted surveillance alerts with search, severity, status, and type filters."""
    stmt = select(SurveillanceAlertModel)
    if alert_type:
        stmt = stmt.where(SurveillanceAlertModel.alert_type == alert_type.upper())
    if severity:
        stmt = stmt.where(SurveillanceAlertModel.severity == severity.upper())
    if alert_status:
        stmt = stmt.where(SurveillanceAlertModel.status == alert_status.upper())
    if symbol:
        stmt = stmt.where(SurveillanceAlertModel.symbol == symbol.upper())

    rows = session.scalars(
        stmt.order_by(desc(SurveillanceAlertModel.detected_at)).limit(limit)
    ).all()
    q_low = q.strip().lower() if q else ""
    out: list[dict[str, Any]] = []
    for r in rows:
        item = {
            "id": r.id,
            "event_id": r.event_id,
            "participant_id": r.participant_id,
            "symbol": r.symbol,
            "alert_type": r.alert_type,
            "rule_name": r.rule_name,
            "severity": r.severity,
            "status": r.status,
            "evidence": json.loads(r.evidence_json),
            "investigation_history": json.loads(r.investigation_history_json),
            "detected_at": r.detected_at.isoformat(),
        }
        if q_low and (
            q_low not in r.participant_id.lower()
            and q_low not in r.symbol.lower()
            and q_low not in r.rule_name.lower()
            and q_low not in r.event_id.lower()
            and q_low not in r.alert_type.lower()
        ):
            continue
        out.append(item)
    return out


@router.post("/scan")
def scan_live_engine_events(
    request: Request,
    admin: UserModel = Depends(require_admin),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Run SurveillanceEngine over live MatchingEngine event log and persist new alerts."""
    detector = SurveillanceEngine(rules=runtime.surveillance_rules)
    detected = detector.analyze_events(runtime.matching_engine.event_log)
    added = 0
    with transaction_scope(runtime.session_factory) as session:
        inst_map = {i.symbol: i.id for i in session.scalars(select(InstrumentModel)).all()}
        part_ids = {p.id for p in session.scalars(select(ParticipantModel)).all()}
        for alrt in detected:
            if session.get(SurveillanceAlertModel, alrt.alert_id) is not None:
                continue
            inst_id = inst_map.get(alrt.symbol)
            if inst_id is None:
                continue
            if alrt.participant_id not in part_ids:
                session.add(
                    ParticipantModel(
                        id=alrt.participant_id,
                        user_id=None,
                        participant_type="AGENT",
                        agent_kind="DetectedExternal",
                        display_name=alrt.participant_id,
                    )
                )
                session.flush()
                part_ids.add(alrt.participant_id)
            session.add(
                SurveillanceAlertModel(
                    id=alrt.alert_id,
                    event_id=alrt.event_id,
                    participant_id=alrt.participant_id,
                    instrument_id=inst_id,
                    symbol=alrt.symbol,
                    alert_type=alrt.alert_type,
                    rule_name=alrt.rule_name,
                    severity=alrt.severity,
                    status=alrt.status,
                    evidence_json=json.dumps(alrt.evidence),
                    investigation_history_json="[]",
                    detected_at=datetime.now(UTC),
                )
            )
            added += 1
        write_audit_log(
            session=session,
            actor_user_id=admin.id,
            action="SURVEILLANCE_SCAN",
            resource_type="surveillance",
            resource_id="engine_log",
            outcome="SUCCESS",
            ip_address=client_ip(request),
            metadata={"scanned_events": len(runtime.matching_engine.event_log), "added": added},
        )
    return {
        "scanned_events": len(runtime.matching_engine.event_log),
        "total_detected": len(detected),
        "newly_persisted": added,
    }


@router.patch("/alerts/{alert_id}")
def investigate_alert(
    alert_id: str,
    body: AlertInvestigateRequest,
    request: Request,
    admin: UserModel = Depends(require_admin),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Update surveillance alert investigation status and append timestamped audit note."""
    with transaction_scope(runtime.session_factory) as session:
        row = session.get(SurveillanceAlertModel, alert_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "ALERT_NOT_FOUND", "message": "Surveillance alert not found"},
            )
        history = json.loads(row.investigation_history_json or "[]")
        history.append(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "actor": admin.username,
                "status": body.status,
                "note": body.note,
            }
        )
        row.status = body.status
        row.investigation_history_json = json.dumps(history)
        write_audit_log(
            session=session,
            actor_user_id=admin.id,
            action="SURVEILLANCE_INVESTIGATE",
            resource_type="surveillance_alert",
            resource_id=alert_id,
            outcome="SUCCESS",
            ip_address=client_ip(request),
            metadata={"status": body.status},
        )
        return {
            "id": row.id,
            "status": row.status,
            "investigation_history": history,
        }


@router.get("/rules")
def get_surveillance_rules(
    _admin: UserModel = Depends(require_admin),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, int | float]:
    """Return active configurable surveillance rules thresholds."""
    return runtime.surveillance_rules.to_dict()


@router.put("/rules")
def update_surveillance_rules(
    body: SurveillanceRulesRequest,
    request: Request,
    admin: UserModel = Depends(require_admin),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, int | float]:
    """Update configurable thresholds for all five surveillance detectors."""
    runtime.surveillance_rules = SurveillanceRulesConfig(**body.model_dump())
    with transaction_scope(runtime.session_factory) as session:
        write_audit_log(
            session=session,
            actor_user_id=admin.id,
            action="SURVEILLANCE_RULES_UPDATE",
            resource_type="surveillance_rules",
            resource_id="default",
            outcome="SUCCESS",
            ip_address=client_ip(request),
        )
    return runtime.surveillance_rules.to_dict()


@router.post("/evaluate")
def evaluate_synthetic_manipulation(
    seed: int = Query(default=42, ge=1),
    persist_alerts: bool = Query(default=True),
    admin: UserModel = Depends(require_admin),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Run synthetic manipulative agents benchmark and report precision, recall, F1, and FPR."""
    report = run_surveillance_benchmark(seed=seed, rules=runtime.surveillance_rules)
    if persist_alerts:
        with transaction_scope(runtime.session_factory) as session:
            inst_map = {i.symbol: i.id for i in session.scalars(select(InstrumentModel)).all()}
            part_ids = {p.id for p in session.scalars(select(ParticipantModel)).all()}
            for alrt in report.alerts_detected:
                if session.get(SurveillanceAlertModel, alrt.alert_id) is not None:
                    continue
                inst_id = inst_map.get(alrt.symbol)
                if inst_id is None:
                    continue
                if alrt.participant_id not in part_ids:
                    session.add(
                        ParticipantModel(
                            id=alrt.participant_id,
                            user_id=None,
                            participant_type="AGENT",
                            agent_kind="SyntheticManipulator",
                            display_name=alrt.participant_id,
                        )
                    )
                    session.flush()
                    part_ids.add(alrt.participant_id)
                session.add(
                    SurveillanceAlertModel(
                        id=alrt.alert_id,
                        event_id=alrt.event_id,
                        participant_id=alrt.participant_id,
                        instrument_id=inst_id,
                        symbol=alrt.symbol,
                        alert_type=alrt.alert_type,
                        rule_name=alrt.rule_name,
                        severity=alrt.severity,
                        status="OPEN",
                        evidence_json=json.dumps({**alrt.evidence, "source": "SYNTHETIC"}),
                        investigation_history_json="[]",
                        detected_at=datetime.now(UTC),
                    )
                )
            write_audit_log(
                session=session,
                actor_user_id=admin.id,
                action="SURVEILLANCE_EVALUATE",
                resource_type="surveillance",
                resource_id=f"seed-{seed}",
                outcome="SUCCESS",
            )
    return {
        "seed": report.seed,
        "data_source": report.data_source,
        "total_events": report.total_events,
        "honest_participants_evaluated": report.honest_participants_evaluated,
        "overall_precision": report.overall_precision,
        "overall_recall": report.overall_recall,
        "overall_f1": report.overall_f1,
        "overall_false_positive_rate": report.overall_false_positive_rate,
        "per_rule": [asdict(r) for r in report.per_rule],
        "disclaimer": report.disclaimer,
    }
