"""REST API and SSE streaming endpoints for Railwatch."""

from __future__ import annotations

import asyncio
import json
from typing import AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import now_utc, to_naive_utc
from app.events import EventBus
from app.metrics import RailwatchMetrics
from app.models import FreezeWindow, Incident, PolicyAuditEvent, Rollout, Service, TelemetryPoint
from app.schemas import (
    DORAMetricsResponse,
    FreezeWindowCreate,
    FreezeWindowResponse,
    GitOpsManifestResponse,
    IncidentResolveRequest,
    IncidentResponse,
    PolicyAuditEventResponse,
    RolloutActionRequest,
    RolloutCreate,
    RolloutResponse,
    ServiceCreate,
    ServiceResponse,
    TelemetryIngestRequest,
    TelemetryIngestResponse,
    TelemetryPointResponse,
)
from app.services.dora_engine import compute_dora_metrics
from app.services.gitops_generator import generate_gitops_manifest
from app.services.rollout_engine import (
    ACTIVE_ROLLOUT_STATUSES,
    advance_rollout,
    ingest_telemetry_and_evaluate,
    pause_rollout,
    record_audit_event,
    resume_rollout,
    rollback_rollout,
    serialize_rollout,
    trigger_rollout,
)
from app.services.slo_engine import compute_slo_summary

router = APIRouter(prefix="/api/v1", tags=["railwatch"])


def get_db(request: Request) -> Session:  # pragma: no cover - resolved via dependency factory in main.py
    raise RuntimeError("Database dependency not configured")


def get_metrics(request: Request) -> RailwatchMetrics:
    return request.app.state.metrics


def get_bus(request: Request) -> EventBus:
    return request.app.state.bus


def _serialize_service(db: Session, svc: Service) -> ServiceResponse:
    active_rollout = (
        db.query(Rollout)
        .filter(Rollout.service_id == svc.id, Rollout.status.in_(ACTIVE_ROLLOUT_STATUSES))
        .order_by(Rollout.started_at.desc())
        .first()
    )
    slo = compute_slo_summary(db, svc, active_rollout=active_rollout)
    return ServiceResponse(
        id=svc.id,
        name=svc.name,
        environment=svc.environment,
        owner_team=svc.owner_team,
        repo_url=svc.repo_url,
        current_version=svc.current_version,
        availability_target_pct=svc.availability_target_pct,
        p99_latency_budget_ms=svc.p99_latency_budget_ms,
        error_budget_window_hours=svc.error_budget_window_hours,
        fast_burn_threshold=svc.fast_burn_threshold,
        slow_burn_threshold=svc.slow_burn_threshold,
        created_at=svc.created_at,
        slo=slo,
        active_rollout_id=active_rollout.id if active_rollout else None,
        active_rollout_status=active_rollout.status if active_rollout else None,
        active_canary_weight=active_rollout.canary_weight if active_rollout else 0,
    )


@router.get("/services", response_model=list[ServiceResponse])
def list_services(
    environment: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[ServiceResponse]:
    """List all managed services with live SLO burn rates and active canary state."""
    query = db.query(Service).order_by(Service.id.asc())
    if environment and environment != "all":
        query = query.filter(Service.environment == environment)
    return [_serialize_service(db, svc) for svc in query.all()]


@router.post("/services", response_model=ServiceResponse, status_code=201)
def create_service(
    payload: ServiceCreate,
    db: Session = Depends(get_db),
    metrics: RailwatchMetrics = Depends(get_metrics),
) -> ServiceResponse:
    """Register a new microservice with explicit SLO targets."""
    existing = db.query(Service).filter(Service.name == payload.name).first()
    if existing:
        raise HTTPException(
            status_code=409,
            detail={"code": "SERVICE_EXISTS", "message": f"Service '{payload.name}' already exists"},
        )
    svc = Service(**payload.model_dump(), created_at=now_utc())
    db.add(svc)
    db.commit()
    db.refresh(svc)
    metrics.sync_gauges(db)
    return _serialize_service(db, svc)


@router.get("/services/{service_id}/telemetry", response_model=list[TelemetryPointResponse])
def list_service_telemetry(
    service_id: int,
    limit: int = Query(default=40, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[TelemetryPointResponse]:
    """Fetch recent chronological telemetry snapshots for sparklines & SLO charts."""
    service = db.query(Service).filter(Service.id == service_id).first()
    if not service:
        raise HTTPException(status_code=404, detail={"code": "SERVICE_NOT_FOUND", "message": "Service not found"})
    rows = (
        db.query(TelemetryPoint)
        .filter(TelemetryPoint.service_id == service_id)
        .order_by(TelemetryPoint.timestamp.desc(), TelemetryPoint.id.desc())
        .limit(limit)
        .all()
    )
    rows.reverse()
    return [TelemetryPointResponse.model_validate(r) for r in rows]


@router.get("/rollouts", response_model=list[RolloutResponse])
def list_rollouts(
    service_id: int | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> list[RolloutResponse]:
    """List progressive canary rollouts ordered newest first."""
    query = db.query(Rollout).order_by(Rollout.started_at.desc(), Rollout.id.desc())
    if service_id is not None:
        query = query.filter(Rollout.service_id == service_id)
    if status_filter:
        query = query.filter(Rollout.status == status_filter)
    return [serialize_rollout(r) for r in query.all()]


@router.post("/rollouts", response_model=RolloutResponse, status_code=201)
def create_rollout(
    payload: RolloutCreate,
    db: Session = Depends(get_db),
    metrics: RailwatchMetrics = Depends(get_metrics),
    bus: EventBus = Depends(get_bus),
) -> RolloutResponse:
    """Trigger a new progressive canary rollout after policy & freeze gates."""
    return trigger_rollout(db, payload, metrics=metrics, bus=bus)


@router.post("/rollouts/{rollout_id}/advance", response_model=RolloutResponse)
def advance_rollout_endpoint(
    rollout_id: int,
    payload: RolloutActionRequest | None = None,
    db: Session = Depends(get_db),
    metrics: RailwatchMetrics = Depends(get_metrics),
    bus: EventBus = Depends(get_bus),
) -> RolloutResponse:
    """Advance canary rollout to the next traffic stage (10 -> 25 -> 50 -> 100%)."""
    actor = payload.actor if payload else "sre-operator"
    return advance_rollout(db, rollout_id=rollout_id, actor=actor, metrics=metrics, bus=bus, is_auto=False)


@router.post("/rollouts/{rollout_id}/pause", response_model=RolloutResponse)
def pause_rollout_endpoint(
    rollout_id: int,
    payload: RolloutActionRequest | None = None,
    db: Session = Depends(get_db),
    metrics: RailwatchMetrics = Depends(get_metrics),
    bus: EventBus = Depends(get_bus),
) -> RolloutResponse:
    """Pause an active canary rollout."""
    actor = payload.actor if payload else "sre-operator"
    reason = (payload.reason if payload and payload.reason else "Paused manually by operator")
    return pause_rollout(db, rollout_id=rollout_id, actor=actor, reason=reason, metrics=metrics, bus=bus)


@router.post("/rollouts/{rollout_id}/resume", response_model=RolloutResponse)
def resume_rollout_endpoint(
    rollout_id: int,
    payload: RolloutActionRequest | None = None,
    db: Session = Depends(get_db),
    metrics: RailwatchMetrics = Depends(get_metrics),
    bus: EventBus = Depends(get_bus),
) -> RolloutResponse:
    """Resume a paused canary rollout."""
    actor = payload.actor if payload else "sre-operator"
    return resume_rollout(db, rollout_id=rollout_id, actor=actor, metrics=metrics, bus=bus)


@router.post("/rollouts/{rollout_id}/rollback", response_model=RolloutResponse)
def rollback_rollout_endpoint(
    rollout_id: int,
    payload: RolloutActionRequest | None = None,
    db: Session = Depends(get_db),
    metrics: RailwatchMetrics = Depends(get_metrics),
    bus: EventBus = Depends(get_bus),
) -> RolloutResponse:
    """Manually roll back a canary rollout to stable baseline."""
    actor = payload.actor if payload else "sre-operator"
    reason = (payload.reason if payload and payload.reason else "Manual operator rollback")
    return rollback_rollout(
        db,
        rollout_id=rollout_id,
        reason=reason,
        actor=actor,
        metrics=metrics,
        bus=bus,
        is_auto=False,
    )


@router.get("/rollouts/{rollout_id}/manifest", response_model=GitOpsManifestResponse)
def get_rollout_gitops_manifest(
    rollout_id: int,
    db: Session = Depends(get_db),
) -> GitOpsManifestResponse:
    """Generate Helm values, Kubernetes YAML, and unified diff for a rollout."""
    rollout = db.query(Rollout).filter(Rollout.id == rollout_id).first()
    if not rollout:
        raise HTTPException(status_code=404, detail={"code": "ROLLOUT_NOT_FOUND", "message": "Rollout not found"})
    return generate_gitops_manifest(rollout, rollout.service)


@router.post("/telemetry", response_model=TelemetryIngestResponse, status_code=201)
def ingest_telemetry(
    payload: TelemetryIngestRequest,
    db: Session = Depends(get_db),
    metrics: RailwatchMetrics = Depends(get_metrics),
    bus: EventBus = Depends(get_bus),
) -> TelemetryIngestResponse:
    """Ingest telemetry metrics and trigger multi-window SLO burn-rate canary evaluation."""
    return ingest_telemetry_and_evaluate(db, payload=payload, metrics=metrics, bus=bus)


@router.get("/dora", response_model=DORAMetricsResponse)
def get_dora_metrics(
    environment: str = Query(default="all"),
    lookback_days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
) -> DORAMetricsResponse:
    """Compute real-time DORA 4-key engineering metrics from persisted records."""
    return compute_dora_metrics(db, environment=environment, lookback_days=lookback_days)


@router.get("/freeze-windows", response_model=list[FreezeWindowResponse])
def list_freeze_windows(db: Session = Depends(get_db)) -> list[FreezeWindowResponse]:
    """List all configured deployment freeze windows."""
    windows = db.query(FreezeWindow).order_by(FreezeWindow.created_at.desc(), FreezeWindow.id.desc()).all()
    return [FreezeWindowResponse.model_validate(w) for w in windows]


@router.post("/freeze-windows", response_model=FreezeWindowResponse, status_code=201)
def create_freeze_window(
    payload: FreezeWindowCreate,
    db: Session = Depends(get_db),
    bus: EventBus = Depends(get_bus),
) -> FreezeWindowResponse:
    """Create a deployment freeze policy window."""
    window = FreezeWindow(
        name=payload.name,
        environment=payload.environment,
        reason=payload.reason,
        active=payload.active,
        starts_at=to_naive_utc(payload.starts_at) if payload.starts_at else None,
        ends_at=to_naive_utc(payload.ends_at) if payload.ends_at else None,
        created_by=payload.created_by,
        created_at=now_utc(),
    )
    db.add(window)
    db.flush()
    record_audit_event(
        db,
        event_type="FREEZE_CREATED",
        actor=payload.created_by,
        message=f"Created freeze window '{window.name}' ({window.environment}, active={window.active})",
        metadata={"freeze_window_id": window.id, "environment": window.environment, "active": window.active},
    )
    db.commit()
    db.refresh(window)
    resp = FreezeWindowResponse.model_validate(window)
    bus.publish_sync("policy", {"action": "freeze_created", **resp.model_dump(mode="json")})
    return resp


@router.post("/freeze-windows/{freeze_id}/toggle", response_model=FreezeWindowResponse)
def toggle_freeze_window(
    freeze_id: int,
    db: Session = Depends(get_db),
    bus: EventBus = Depends(get_bus),
) -> FreezeWindowResponse:
    """Toggle a deployment freeze window active/inactive."""
    window = db.query(FreezeWindow).filter(FreezeWindow.id == freeze_id).first()
    if not window:
        raise HTTPException(status_code=404, detail={"code": "FREEZE_NOT_FOUND", "message": "Freeze window not found"})

    window.active = not window.active
    record_audit_event(
        db,
        event_type="FREEZE_TOGGLED",
        actor="sre-operator",
        message=f"Toggled freeze window '{window.name}' ({window.environment}) -> active={window.active}",
        metadata={"freeze_window_id": window.id, "environment": window.environment, "active": window.active},
    )
    db.commit()
    db.refresh(window)
    resp = FreezeWindowResponse.model_validate(window)
    bus.publish_sync("policy", {"action": "freeze_toggled", **resp.model_dump(mode="json")})
    return resp


@router.get("/incidents", response_model=list[IncidentResponse])
def list_incidents(db: Session = Depends(get_db)) -> list[IncidentResponse]:
    """List deployment incidents sorted newest first."""
    rows = db.query(Incident).order_by(Incident.detected_at.desc(), Incident.id.desc()).all()
    return [
        IncidentResponse(
            id=row.id,
            service_id=row.service_id,
            service_name=row.service.name,
            rollout_id=row.rollout_id,
            title=row.title,
            severity=row.severity,
            status=row.status,
            detected_at=row.detected_at,
            resolved_at=row.resolved_at,
            resolution_note=row.resolution_note,
        )
        for row in rows
    ]


@router.post("/incidents/{incident_id}/resolve", response_model=IncidentResponse)
def resolve_incident(
    incident_id: int,
    payload: IncidentResolveRequest | None = None,
    db: Session = Depends(get_db),
    bus: EventBus = Depends(get_bus),
) -> IncidentResponse:
    """Resolve an open deployment incident, updating MTTR calculations."""
    row = db.query(Incident).filter(Incident.id == incident_id).first()
    if not row:
        raise HTTPException(status_code=404, detail={"code": "INCIDENT_NOT_FOUND", "message": "Incident not found"})
    if row.status != "RESOLVED":
        row.status = "RESOLVED"
        row.resolved_at = now_utc()
        row.resolution_note = payload.resolution_note if payload else "Resolved by SRE operator"
        record_audit_event(
            db,
            event_type="INCIDENT_RESOLVED",
            actor="sre-operator",
            message=f"Resolved incident #{row.id} ({row.service.name}): {row.resolution_note}",
            service_id=row.service_id,
            rollout_id=row.rollout_id,
            metadata={"incident_id": row.id},
        )
        db.commit()
        db.refresh(row)
        bus.publish_sync("incident", {"incident_id": row.id, "status": "RESOLVED", "service_name": row.service.name})
    return IncidentResponse(
        id=row.id,
        service_id=row.service_id,
        service_name=row.service.name,
        rollout_id=row.rollout_id,
        title=row.title,
        severity=row.severity,
        status=row.status,
        detected_at=row.detected_at,
        resolved_at=row.resolved_at,
        resolution_note=row.resolution_note,
    )


@router.get("/audit-events", response_model=list[PolicyAuditEventResponse])
def list_audit_events(
    limit: int = Query(default=60, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[PolicyAuditEventResponse]:
    """List immutable deployment policy & gate audit events."""
    rows = (
        db.query(PolicyAuditEvent)
        .order_by(PolicyAuditEvent.created_at.desc(), PolicyAuditEvent.id.desc())
        .limit(limit)
        .all()
    )
    services = {s.id: s.name for s in db.query(Service).all()}
    result: list[PolicyAuditEventResponse] = []
    for row in rows:
        try:
            metadata = json.loads(row.metadata_json)
        except json.JSONDecodeError:
            metadata = {}
        result.append(
            PolicyAuditEventResponse(
                id=row.id,
                service_id=row.service_id,
                service_name=services.get(row.service_id) if row.service_id else None,
                rollout_id=row.rollout_id,
                event_type=row.event_type,
                actor=row.actor,
                message=row.message,
                metadata=metadata,
                created_at=row.created_at,
            )
        )
    return result


@router.get("/stream")
async def stream_events(
    request: Request,
    once: bool = Query(default=False),
) -> StreamingResponse:
    """Server-Sent Events stream broadcasting real-time rollout, SLO, and policy events."""
    bus: EventBus = request.app.state.bus
    queue = bus.subscribe()

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            connected_payload = json.dumps(
                {
                    "id": 0,
                    "event_type": "connected",
                    "timestamp": now_utc().isoformat() + "Z",
                    "payload": {"status": "stream_ready", "recent_count": len(bus.recent_events())},
                }
            )
            yield f"id: 0\ndata: {connected_payload}\n\n"

            for recent in bus.recent_events(limit=8):
                yield recent.format_sse()

            if once:
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield event.format_sse()
                except asyncio.TimeoutError:
                    heartbeat = json.dumps(
                        {
                            "id": 0,
                            "event_type": "heartbeat",
                            "timestamp": now_utc().isoformat() + "Z",
                            "payload": {"alive": True},
                        }
                    )
                    yield f"data: {heartbeat}\n\n"
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
