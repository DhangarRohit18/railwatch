"""DORA 4-key metrics calculation engine backed by persisted rollout and incident records."""

from __future__ import annotations

import statistics
from datetime import timedelta

from sqlalchemy.orm import Session

from app.database import now_utc
from app.models import Incident, Rollout, Service
from app.schemas import DORAMetricsResponse


def _band_deployment_frequency(per_day: float) -> str:
    if per_day >= 1.0:
        return "ELITE"
    if per_day >= 1.0 / 7.0:
        return "HIGH"
    if per_day >= 1.0 / 30.0:
        return "MEDIUM"
    return "LOW"


def _band_duration_minutes(minutes: float) -> str:
    if minutes <= 60.0:
        return "ELITE"
    if minutes <= 1440.0:
        return "HIGH"
    if minutes <= 10080.0:
        return "MEDIUM"
    return "LOW"


def _band_cfr(cfr_pct: float) -> str:
    if cfr_pct <= 5.0:
        return "ELITE"
    if cfr_pct <= 10.0:
        return "HIGH"
    if cfr_pct <= 15.0:
        return "MEDIUM"
    return "LOW"


def compute_dora_metrics(
    db: Session,
    environment: str = "all",
    lookback_days: int = 30,
) -> DORAMetricsResponse:
    """Compute Deployment Frequency, Lead Time, Change Failure Rate, and MTTR dynamically."""
    cutoff = now_utc() - timedelta(days=lookback_days)

    rollout_query = db.query(Rollout).join(Service).filter(Rollout.started_at >= cutoff)
    incident_query = db.query(Incident).join(Service).filter(Incident.detected_at >= cutoff)

    if environment != "all":
        rollout_query = rollout_query.filter(Service.environment == environment)
        incident_query = incident_query.filter(Service.environment == environment)

    rollouts = rollout_query.all()
    incidents = incident_query.all()

    total_deployments = len(rollouts)
    promoted = [r for r in rollouts if r.status == "PROMOTED"]
    rolled_back = [r for r in rollouts if r.status == "ROLLED_BACK"]

    promoted_count = len(promoted)
    rolled_back_count = len(rolled_back)

    freq_per_day = round(promoted_count / max(lookback_days, 1), 2)
    freq_per_week = round(freq_per_day * 7.0, 2)

    lead_times = [
        max(0.0, (r.completed_at - r.commit_timestamp).total_seconds() / 60.0)
        for r in promoted
        if r.completed_at is not None
    ]
    lead_time_avg = round(sum(lead_times) / len(lead_times), 2) if lead_times else 0.0
    lead_time_p50 = round(statistics.median(lead_times), 2) if lead_times else 0.0

    terminal_count = promoted_count + rolled_back_count
    cfr_pct = round((rolled_back_count / terminal_count) * 100.0, 2) if terminal_count > 0 else 0.0

    resolved_incidents = [i for i in incidents if i.status == "RESOLVED" and i.resolved_at is not None]
    open_incidents = [i for i in incidents if i.status == "OPEN"]

    recovery_durations = [
        max(0.0, (inc.resolved_at - inc.detected_at).total_seconds() / 60.0)
        for inc in resolved_incidents
        if inc.resolved_at is not None
    ]
    mttr_avg = round(sum(recovery_durations) / len(recovery_durations), 2) if recovery_durations else 0.0

    return DORAMetricsResponse(
        lookback_days=lookback_days,
        environment=environment,
        total_deployments=total_deployments,
        promoted_deployments=promoted_count,
        rolled_back_deployments=rolled_back_count,
        deployment_frequency_per_day=freq_per_day,
        deployment_frequency_per_week=freq_per_week,
        deployment_frequency_band=_band_deployment_frequency(freq_per_day),  # type: ignore[arg-type]
        lead_time_minutes_avg=lead_time_avg,
        lead_time_minutes_p50=lead_time_p50,
        lead_time_band=_band_duration_minutes(lead_time_avg) if lead_times else "ELITE",  # type: ignore[arg-type]
        change_failure_rate_pct=cfr_pct,
        change_failure_band=_band_cfr(cfr_pct),  # type: ignore[arg-type]
        mttr_minutes_avg=mttr_avg,
        mttr_band=_band_duration_minutes(mttr_avg) if recovery_durations else "ELITE",  # type: ignore[arg-type]
        open_incidents=len(open_incidents),
        resolved_incidents=len(resolved_incidents),
    )
