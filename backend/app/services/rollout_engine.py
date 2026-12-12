"""Progressive canary rollout state machine, freeze gate, and automated SLO evaluator."""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.database import now_utc, to_naive_utc
from app.events import EventBus
from app.metrics import RailwatchMetrics
from app.models import FreezeWindow, Incident, PolicyAuditEvent, Rollout, Service, TelemetryPoint
from app.schemas import RolloutCreate, RolloutResponse, TelemetryIngestRequest, TelemetryIngestResponse, TelemetryPointResponse
from app.services.slo_engine import compute_slo_summary

STAGE_ORDER = ["PENDING", "CANARY_10", "CANARY_25", "CANARY_50", "PROMOTED"]
STAGE_WEIGHTS = {
    "PENDING": 0,
    "CANARY_10": 10,
    "CANARY_25": 25,
    "CANARY_50": 50,
    "PROMOTED": 100,
    "ROLLED_BACK": 0,
}
ACTIVE_ROLLOUT_STATUSES = ("PENDING", "CANARY_10", "CANARY_25", "CANARY_50", "PAUSED")
TERMINAL_ROLLOUT_STATUSES = ("PROMOTED", "ROLLED_BACK")


def serialize_rollout(rollout: Rollout, service: Service | None = None) -> RolloutResponse:
    """Convert ORM Rollout into API response schema."""
    svc = service or rollout.service
    return RolloutResponse(
        id=rollout.id,
        service_id=rollout.service_id,
        service_name=svc.name,
        environment=svc.environment,
        previous_version=rollout.previous_version,
        target_version=rollout.target_version,
        commit_sha=rollout.commit_sha,
        commit_timestamp=rollout.commit_timestamp,
        status=rollout.status,
        paused_from_status=rollout.paused_from_status,
        canary_weight=rollout.canary_weight,
        auto_promote=rollout.auto_promote,
        healthy_ticks_in_stage=rollout.healthy_ticks_in_stage,
        synthetic_check_passed=rollout.synthetic_check_passed,
        triggered_by=rollout.triggered_by,
        rollback_reason=rollout.rollback_reason,
        started_at=rollout.started_at,
        stage_updated_at=rollout.stage_updated_at,
        completed_at=rollout.completed_at,
    )


def record_audit_event(
    db: Session,
    *,
    event_type: str,
    actor: str,
    message: str,
    service_id: int | None = None,
    rollout_id: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> PolicyAuditEvent:
    """Persist an immutable policy or rollout audit event."""
    audit = PolicyAuditEvent(
        service_id=service_id,
        rollout_id=rollout_id,
        event_type=event_type,
        actor=actor,
        message=message,
        metadata_json=json.dumps(metadata or {}, default=str),
        created_at=now_utc(),
    )
    db.add(audit)
    return audit


def get_active_freeze_window(db: Session, environment: str) -> FreezeWindow | None:
    """Return an active freeze window covering the target environment, if any."""
    now = now_utc()
    candidates = (
        db.query(FreezeWindow)
        .filter(
            FreezeWindow.active.is_(True),
            FreezeWindow.environment.in_([environment, "all"]),
        )
        .order_by(FreezeWindow.created_at.desc())
        .all()
    )
    for window in candidates:
        starts_ok = window.starts_at is None or window.starts_at <= now
        ends_ok = window.ends_at is None or window.ends_at >= now
        if starts_ok and ends_ok:
            return window
    return None


def _enforce_policy_gates(
    db: Session,
    service: Service,
    actor: str,
    synthetic_check_passed: bool,
    bus: EventBus,
    rollout_id: int | None = None,
) -> None:
    """Block rollout creation/promotion when a freeze window is active or synthetic checks fail."""
    freeze = get_active_freeze_window(db, service.environment)
    if freeze is not None:
        detail = {
            "code": "DEPLOYMENT_FREEZE_ACTIVE",
            "message": f"Deployment blocked: freeze window '{freeze.name}' is active for {service.environment}",
            "freeze_window_id": freeze.id,
            "freeze_name": freeze.name,
            "environment": service.environment,
            "reason": freeze.reason,
            "policy": "freeze_window_gate",
        }
        record_audit_event(
            db,
            event_type="GATE_BLOCKED",
            actor=actor,
            message=detail["message"],
            service_id=service.id,
            rollout_id=rollout_id,
            metadata=detail,
        )
        db.commit()
        bus.publish_sync("policy", {"service": service.name, **detail})
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)

    if not synthetic_check_passed:
        detail = {
            "code": "PREFLIGHT_CHECK_FAILED",
            "message": f"Pre-flight synthetic verification failed for {service.name}",
            "environment": service.environment,
            "policy": "synthetic_preflight_gate",
        }
        record_audit_event(
            db,
            event_type="GATE_BLOCKED",
            actor=actor,
            message=detail["message"],
            service_id=service.id,
            rollout_id=rollout_id,
            metadata=detail,
        )
        db.commit()
        bus.publish_sync("policy", {"service": service.name, **detail})
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _resolve_open_incidents(
    db: Session,
    service: Service,
    note: str,
    actor: str,
    rollout_id: int,
) -> None:
    open_incidents = (
        db.query(Incident)
        .filter(Incident.service_id == service.id, Incident.status == "OPEN")
        .all()
    )
    resolved_time = now_utc()
    for incident in open_incidents:
        incident.status = "RESOLVED"
        incident.resolved_at = resolved_time
        incident.resolution_note = note
        record_audit_event(
            db,
            event_type="INCIDENT_RESOLVED",
            actor=actor,
            message=f"Incident #{incident.id} resolved after rollout recovery: {note}",
            service_id=service.id,
            rollout_id=rollout_id,
            metadata={"incident_id": incident.id, "resolution_note": note},
        )


def trigger_rollout(
    db: Session,
    payload: RolloutCreate,
    metrics: RailwatchMetrics,
    bus: EventBus,
) -> RolloutResponse:
    """Create a new canary rollout after enforcing freeze & pre-flight gates."""
    service = db.query(Service).filter(Service.id == payload.service_id).first()
    if service is None:
        raise HTTPException(status_code=404, detail={"code": "SERVICE_NOT_FOUND", "message": "Service not found"})

    existing_active = (
        db.query(Rollout)
        .filter(Rollout.service_id == service.id, Rollout.status.in_(ACTIVE_ROLLOUT_STATUSES))
        .first()
    )
    if existing_active is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "ACTIVE_ROLLOUT_EXISTS",
                "message": f"Service {service.name} already has active rollout #{existing_active.id} ({existing_active.status})",
                "active_rollout_id": existing_active.id,
            },
        )

    _enforce_policy_gates(
        db,
        service=service,
        actor=payload.triggered_by,
        synthetic_check_passed=payload.synthetic_check_passed,
        bus=bus,
    )

    now = now_utc()
    commit_ts = (
        to_naive_utc(payload.commit_timestamp)
        if payload.commit_timestamp is not None
        else now
    )

    rollout = Rollout(
        service_id=service.id,
        previous_version=service.current_version,
        target_version=payload.target_version,
        commit_sha=payload.commit_sha,
        commit_timestamp=commit_ts,
        status="PENDING",
        canary_weight=0,
        auto_promote=payload.auto_promote,
        healthy_ticks_in_stage=0,
        synthetic_check_passed=payload.synthetic_check_passed,
        triggered_by=payload.triggered_by,
        started_at=now,
        stage_updated_at=now,
    )
    db.add(rollout)
    db.flush()

    record_audit_event(
        db,
        event_type="ROLLOUT_STARTED",
        actor=payload.triggered_by,
        message=f"Initialized canary rollout {service.current_version} -> {payload.target_version} on {service.name}",
        service_id=service.id,
        rollout_id=rollout.id,
        metadata={"status": "PENDING", "target_version": payload.target_version, "commit_sha": payload.commit_sha},
    )
    metrics.inc_deployment(service.name, service.environment, "PENDING")

    if payload.auto_start:
        rollout.status = "CANARY_10"
        rollout.canary_weight = STAGE_WEIGHTS["CANARY_10"]
        rollout.stage_updated_at = now_utc()
        record_audit_event(
            db,
            event_type="STAGE_ADVANCED",
            actor=payload.triggered_by,
            message=f"Canary entered CANARY_10 (10% traffic) for {service.name} {payload.target_version}",
            service_id=service.id,
            rollout_id=rollout.id,
            metadata={"from": "PENDING", "to": "CANARY_10", "canary_weight": 10},
        )
        metrics.inc_deployment(service.name, service.environment, "CANARY_10")

    db.commit()
    db.refresh(rollout)
    metrics.sync_gauges(db)

    response = serialize_rollout(rollout, service)
    bus.publish_sync("rollout", response.model_dump(mode="json"))
    return response


def advance_rollout(
    db: Session,
    rollout_id: int,
    actor: str,
    metrics: RailwatchMetrics,
    bus: EventBus,
    is_auto: bool = False,
) -> RolloutResponse:
    """Advance a canary rollout to the next traffic stage after checking gates & SLO burn."""
    rollout = db.query(Rollout).filter(Rollout.id == rollout_id).first()
    if rollout is None:
        raise HTTPException(status_code=404, detail={"code": "ROLLOUT_NOT_FOUND", "message": "Rollout not found"})

    service = rollout.service
    if rollout.status in TERMINAL_ROLLOUT_STATUSES:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "ROLLOUT_TERMINAL",
                "message": f"Rollout #{rollout.id} is already terminal ({rollout.status})",
            },
        )

    if rollout.status == "PAUSED":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "ROLLOUT_PAUSED",
                "message": f"Rollout #{rollout.id} is PAUSED; resume before advancing",
            },
        )

    _enforce_policy_gates(
        db,
        service=service,
        actor=actor,
        synthetic_check_passed=rollout.synthetic_check_passed,
        bus=bus,
        rollout_id=rollout.id,
    )

    slo = compute_slo_summary(db, service, active_rollout=rollout)
    if slo.status == "CRITICAL_FAST_BURN":
        detail = {
            "code": "SLO_BURN_GATE_BLOCKED",
            "message": (
                f"Promotion blocked by SLO gate on {service.name}: "
                f"burn_rate={slo.effective_burn_rate}x, p99={slo.latest_p99_latency_ms}ms"
            ),
            "slo_status": slo.status,
            "effective_burn_rate": slo.effective_burn_rate,
        }
        record_audit_event(
            db,
            event_type="GATE_BLOCKED",
            actor=actor,
            message=detail["message"],
            service_id=service.id,
            rollout_id=rollout.id,
            metadata=detail,
        )
        db.commit()
        bus.publish_sync("policy", {"service": service.name, **detail})
        raise HTTPException(status_code=409, detail=detail)

    current_idx = STAGE_ORDER.index(rollout.status)
    previous_status = rollout.status
    next_status = STAGE_ORDER[current_idx + 1]
    now = now_utc()

    rollout.status = next_status
    rollout.canary_weight = STAGE_WEIGHTS[next_status]
    rollout.healthy_ticks_in_stage = 0
    rollout.stage_updated_at = now

    if next_status == "PROMOTED":
        rollout.completed_at = now
        service.current_version = rollout.target_version
        _resolve_open_incidents(
            db,
            service=service,
            note=f"Recovered and promoted {rollout.target_version}",
            actor=actor,
            rollout_id=rollout.id,
        )

    event_type = "AUTO_PROMOTE" if is_auto else "STAGE_ADVANCED"
    record_audit_event(
        db,
        event_type=event_type,
        actor=actor,
        message=(
            f"Rollout #{rollout.id} ({service.name} {rollout.target_version}) "
            f"transitioned {previous_status} -> {next_status} ({rollout.canary_weight}%)"
        ),
        service_id=service.id,
        rollout_id=rollout.id,
        metadata={
            "from": previous_status,
            "to": next_status,
            "canary_weight": rollout.canary_weight,
            "auto": is_auto,
        },
    )
    metrics.inc_deployment(service.name, service.environment, next_status)

    db.commit()
    db.refresh(rollout)
    metrics.sync_gauges(db)

    response = serialize_rollout(rollout, service)
    bus.publish_sync("rollout", response.model_dump(mode="json"))
    return response


def rollback_rollout(
    db: Session,
    rollout_id: int,
    reason: str,
    actor: str,
    metrics: RailwatchMetrics,
    bus: EventBus,
    is_auto: bool = False,
) -> RolloutResponse:
    """Roll back an active or paused rollout to stable version and open an incident."""
    rollout = db.query(Rollout).filter(Rollout.id == rollout_id).first()
    if rollout is None:
        raise HTTPException(status_code=404, detail={"code": "ROLLOUT_NOT_FOUND", "message": "Rollout not found"})

    if rollout.status in TERMINAL_ROLLOUT_STATUSES:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "ROLLOUT_TERMINAL",
                "message": f"Rollout #{rollout.id} is already terminal ({rollout.status})",
            },
        )

    service = rollout.service
    now = now_utc()
    from_status = rollout.status

    rollout.status = "ROLLED_BACK"
    rollout.paused_from_status = None
    rollout.canary_weight = 0
    rollout.rollback_reason = reason
    rollout.stage_updated_at = now
    rollout.completed_at = now

    incident = Incident(
        service_id=service.id,
        rollout_id=rollout.id,
        title=f"Canary rollback on {service.name} ({rollout.target_version})",
        severity="SEV1" if is_auto else "SEV2",
        status="OPEN",
        detected_at=now,
    )
    db.add(incident)
    db.flush()

    event_type = "AUTO_ROLLBACK" if is_auto else "MANUAL_ROLLBACK"
    record_audit_event(
        db,
        event_type=event_type,
        actor=actor,
        message=f"Rollout #{rollout.id} ({service.name} {rollout.target_version}) rolled back from {from_status}: {reason}",
        service_id=service.id,
        rollout_id=rollout.id,
        metadata={"from": from_status, "reason": reason, "incident_id": incident.id},
    )
    record_audit_event(
        db,
        event_type="INCIDENT_OPENED",
        actor=actor,
        message=f"Opened {incident.severity} incident #{incident.id}: {incident.title}",
        service_id=service.id,
        rollout_id=rollout.id,
        metadata={"incident_id": incident.id, "severity": incident.severity},
    )

    metrics.inc_deployment(service.name, service.environment, "ROLLED_BACK")
    metrics.inc_rollback(service.name, service.environment, reason)

    db.commit()
    db.refresh(rollout)
    metrics.sync_gauges(db)

    response = serialize_rollout(rollout, service)
    bus.publish_sync("rollout", response.model_dump(mode="json"))
    bus.publish_sync(
        "incident",
        {
            "incident_id": incident.id,
            "service_id": service.id,
            "service_name": service.name,
            "severity": incident.severity,
            "title": incident.title,
            "status": incident.status,
        },
    )
    return response


def pause_rollout(
    db: Session,
    rollout_id: int,
    actor: str,
    reason: str,
    metrics: RailwatchMetrics,
    bus: EventBus,
    event_type: str = "ROLLOUT_PAUSED",
) -> RolloutResponse:
    """Pause an active canary rollout while retaining its traffic weight."""
    rollout = db.query(Rollout).filter(Rollout.id == rollout_id).first()
    if rollout is None:
        raise HTTPException(status_code=404, detail={"code": "ROLLOUT_NOT_FOUND", "message": "Rollout not found"})

    if rollout.status in TERMINAL_ROLLOUT_STATUSES or rollout.status == "PAUSED":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "INVALID_PAUSE_STATE",
                "message": f"Cannot pause rollout #{rollout.id} in state {rollout.status}",
            },
        )

    service = rollout.service
    from_status = rollout.status
    rollout.paused_from_status = from_status
    rollout.status = "PAUSED"
    rollout.stage_updated_at = now_utc()

    record_audit_event(
        db,
        event_type=event_type,
        actor=actor,
        message=f"Rollout #{rollout.id} ({service.name}) paused from {from_status}: {reason}",
        service_id=service.id,
        rollout_id=rollout.id,
        metadata={"from": from_status, "reason": reason},
    )

    db.commit()
    db.refresh(rollout)
    metrics.sync_gauges(db)

    response = serialize_rollout(rollout, service)
    bus.publish_sync("rollout", response.model_dump(mode="json"))
    return response


def resume_rollout(
    db: Session,
    rollout_id: int,
    actor: str,
    metrics: RailwatchMetrics,
    bus: EventBus,
) -> RolloutResponse:
    """Resume a paused canary rollout after checking freeze windows."""
    rollout = db.query(Rollout).filter(Rollout.id == rollout_id).first()
    if rollout is None:
        raise HTTPException(status_code=404, detail={"code": "ROLLOUT_NOT_FOUND", "message": "Rollout not found"})

    if rollout.status != "PAUSED":
        raise HTTPException(
            status_code=409,
            detail={"code": "NOT_PAUSED", "message": f"Rollout #{rollout.id} is not PAUSED"},
        )

    service = rollout.service
    _enforce_policy_gates(
        db,
        service=service,
        actor=actor,
        synthetic_check_passed=rollout.synthetic_check_passed,
        bus=bus,
        rollout_id=rollout.id,
    )

    restored_status = rollout.paused_from_status or "CANARY_10"
    rollout.status = restored_status
    rollout.paused_from_status = None
    rollout.stage_updated_at = now_utc()

    record_audit_event(
        db,
        event_type="ROLLOUT_RESUMED",
        actor=actor,
        message=f"Rollout #{rollout.id} ({service.name}) resumed to {restored_status}",
        service_id=service.id,
        rollout_id=rollout.id,
        metadata={"restored_status": restored_status},
    )

    db.commit()
    db.refresh(rollout)
    metrics.sync_gauges(db)

    response = serialize_rollout(rollout, service)
    bus.publish_sync("rollout", response.model_dump(mode="json"))
    return response


def ingest_telemetry_and_evaluate(
    db: Session,
    payload: TelemetryIngestRequest,
    metrics: RailwatchMetrics,
    bus: EventBus,
) -> TelemetryIngestResponse:
    """Persist telemetry snapshot and execute automated SLO burn-rate canary gate."""
    service = db.query(Service).filter(Service.id == payload.service_id).first()
    if service is None:
        raise HTTPException(status_code=404, detail={"code": "SERVICE_NOT_FOUND", "message": "Service not found"})

    active_rollout: Rollout | None = None
    if payload.rollout_id is not None:
        active_rollout = (
            db.query(Rollout)
            .filter(Rollout.id == payload.rollout_id, Rollout.service_id == service.id)
            .first()
        )
    else:
        active_rollout = (
            db.query(Rollout)
            .filter(Rollout.service_id == service.id, Rollout.status.in_(ACTIVE_ROLLOUT_STATUSES))
            .order_by(Rollout.started_at.desc())
            .first()
        )

    ts = to_naive_utc(payload.timestamp) if payload.timestamp is not None else now_utc()
    point = TelemetryPoint(
        service_id=service.id,
        rollout_id=active_rollout.id if active_rollout else None,
        timestamp=ts,
        error_rate=payload.error_rate,
        p99_latency_ms=payload.p99_latency_ms,
        rps=payload.rps,
        saturation_pct=payload.saturation_pct,
        source=payload.source,
    )
    db.add(point)
    db.commit()
    db.refresh(point)

    slo = compute_slo_summary(db, service, active_rollout=active_rollout)
    gate_action: str = "NONE"
    gate_message = f"SLO nominal ({slo.status}) on {service.name}"
    rollout_resp: RolloutResponse | None = (
        serialize_rollout(active_rollout, service) if active_rollout else None
    )

    if active_rollout is not None and active_rollout.status in ("CANARY_10", "CANARY_25", "CANARY_50"):
        # Fast-burn check: rollback immediately on SLO fast-burn or 2x P99 latency breach.
        if slo.effective_burn_rate >= service.fast_burn_threshold:
            reason = (
                f"SLO fast-burn breach ({slo.effective_burn_rate:.2f}x >= "
                f"{service.fast_burn_threshold:.2f}x threshold, error_rate={payload.error_rate * 100:.2f}%)"
            )
            rollout_resp = rollback_rollout(
                db,
                rollout_id=active_rollout.id,
                reason=reason,
                actor="railwatch-slo-gate",
                metrics=metrics,
                bus=bus,
                is_auto=True,
            )
            gate_action = "AUTO_ROLLED_BACK"
            gate_message = reason
        elif payload.p99_latency_ms >= service.p99_latency_budget_ms * 2.0:
            reason = (
                f"SLO P99 latency breach ({payload.p99_latency_ms:.1f}ms >= "
                f"2x budget {service.p99_latency_budget_ms:.1f}ms)"
            )
            rollout_resp = rollback_rollout(
                db,
                rollout_id=active_rollout.id,
                reason=reason,
                actor="railwatch-slo-gate",
                metrics=metrics,
                bus=bus,
                is_auto=True,
            )
            gate_action = "AUTO_ROLLED_BACK"
            gate_message = reason
        elif slo.status == "WARN_SLOW_BURN":
            reason = (
                f"Slow-burn SLO warning (6h burn={slo.burn_rate_6h:.2f}x, "
                f"p99={payload.p99_latency_ms:.1f}ms); holding canary traffic"
            )
            rollout_resp = pause_rollout(
                db,
                rollout_id=active_rollout.id,
                actor="railwatch-slo-gate",
                reason=reason,
                metrics=metrics,
                bus=bus,
                event_type="SLOW_BURN_PAUSE",
            )
            gate_action = "SLOW_BURN_PAUSED"
            gate_message = reason
        elif active_rollout.auto_promote and get_active_freeze_window(db, service.environment) is None:
            active_rollout.healthy_ticks_in_stage += 1
            db.commit()
            rollout_resp = advance_rollout(
                db,
                rollout_id=active_rollout.id,
                actor="railwatch-slo-gate",
                metrics=metrics,
                bus=bus,
                is_auto=True,
            )
            gate_action = "AUTO_PROMOTED"
            gate_message = (
                f"Healthy telemetry verified; auto-promoted {service.name} "
                f"to {rollout_resp.status} ({rollout_resp.canary_weight}%)"
            )

    metrics.sync_gauges(db)
    point_resp = TelemetryPointResponse.model_validate(point)

    bus.publish_sync(
        "telemetry",
        {
            "service_id": service.id,
            "service_name": service.name,
            "environment": service.environment,
            "point": point_resp.model_dump(mode="json"),
            "slo": slo.model_dump(mode="json"),
            "gate_action": gate_action,
            "gate_message": gate_message,
        },
    )

    return TelemetryIngestResponse(
        point=point_resp,
        slo=slo,
        gate_action=gate_action,  # type: ignore[arg-type]
        gate_message=gate_message,
        rollout=rollout_resp,
    )
