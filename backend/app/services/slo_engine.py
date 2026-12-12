"""Multi-window SLO burn-rate evaluator and error budget engine."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from app.database import now_utc
from app.models import Rollout, Service, TelemetryPoint
from app.schemas import SLOSummary


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def compute_slo_summary(
    db: Session,
    service: Service,
    active_rollout: Rollout | None = None,
) -> SLOSummary:
    """Compute 1h/6h/canary burn rates and remaining monthly error budget from telemetry points."""
    now = now_utc()
    cutoff_1h = now - timedelta(hours=1)
    cutoff_6h = now - timedelta(hours=6)
    cutoff_5m = now - timedelta(minutes=5)
    cutoff_window = now - timedelta(hours=service.error_budget_window_hours)

    allowed_error_rate = max((100.0 - service.availability_target_pct) / 100.0, 1e-6)

    points_window = (
        db.query(TelemetryPoint)
        .filter(TelemetryPoint.service_id == service.id, TelemetryPoint.timestamp >= cutoff_window)
        .order_by(TelemetryPoint.timestamp.asc())
        .all()
    )

    points_6h = [p for p in points_window if p.timestamp >= cutoff_6h]
    points_1h = [p for p in points_6h if p.timestamp >= cutoff_1h]
    points_5m = [p for p in points_1h if p.timestamp >= cutoff_5m]

    if active_rollout is None:
        active_rollout = (
            db.query(Rollout)
            .filter(
                Rollout.service_id == service.id,
                Rollout.status.in_(["CANARY_10", "CANARY_25", "CANARY_50", "PAUSED"]),
            )
            .order_by(Rollout.started_at.desc())
            .first()
        )

    canary_points: list[TelemetryPoint] = []
    if active_rollout is not None:
        canary_points = [p for p in points_1h if p.rollout_id == active_rollout.id]

    avg_err_1h = _mean([p.error_rate for p in points_1h])
    avg_err_6h = _mean([p.error_rate for p in points_6h])
    avg_err_5m = _mean([p.error_rate for p in points_5m])
    avg_err_canary = _mean([p.error_rate for p in canary_points[-3:]]) if canary_points else 0.0

    burn_rate_1h = round(avg_err_1h / allowed_error_rate, 2)
    burn_rate_6h = round(avg_err_6h / allowed_error_rate, 2)
    burn_rate_5m = round(avg_err_5m / allowed_error_rate, 2)
    canary_burn_rate = round(avg_err_canary / allowed_error_rate, 2)

    effective_burn_rate = round(max(burn_rate_1h, burn_rate_5m, canary_burn_rate), 2)

    # Error budget math: each sample represents ~0.25h (15m) of observation within the budget window.
    sample_hours = 0.25
    consumed_pct = sum(
        (p.error_rate / allowed_error_rate) * (sample_hours / max(service.error_budget_window_hours, 1)) * 100.0
        for p in points_window
    )
    error_budget_remaining_pct = round(max(0.0, min(100.0, 100.0 - consumed_pct)), 2)

    latest = points_window[-1] if points_window else None
    latest_error_rate = round(latest.error_rate, 6) if latest else 0.0
    latest_p99 = round(latest.p99_latency_ms, 2) if latest else 0.0
    latest_rps = round(latest.rps, 2) if latest else 0.0
    latest_saturation = round(latest.saturation_pct, 2) if latest else 0.0

    if (
        effective_burn_rate >= service.fast_burn_threshold
        or latest_p99 >= service.p99_latency_budget_ms * 2.0
    ):
        status = "CRITICAL_FAST_BURN"
    elif (
        burn_rate_6h >= service.slow_burn_threshold
        or effective_burn_rate >= service.slow_burn_threshold
        or latest_p99 > service.p99_latency_budget_ms * 1.25
    ):
        status = "WARN_SLOW_BURN"
    else:
        status = "HEALTHY"

    return SLOSummary(
        allowed_error_rate=round(allowed_error_rate, 6),
        burn_rate_1h=burn_rate_1h,
        burn_rate_6h=burn_rate_6h,
        effective_burn_rate=effective_burn_rate,
        error_budget_remaining_pct=error_budget_remaining_pct,
        latest_error_rate=latest_error_rate,
        latest_p99_latency_ms=latest_p99,
        latest_rps=latest_rps,
        latest_saturation_pct=latest_saturation,
        status=status,
        sample_count_1h=len(points_1h),
        sample_count_6h=len(points_6h),
    )
