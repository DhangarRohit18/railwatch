"""Prometheus metrics collector registry and DB state synchronization."""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, generate_latest
from sqlalchemy.orm import Session


class RailwatchMetrics:
    """Encapsulated Prometheus metrics for Railwatch."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.deployments_total = Counter(
            "railwatch_deployments_total",
            "Total deployments recorded by service, environment, and status",
            labelnames=("service", "environment", "status"),
            registry=self.registry,
        )
        self.rollbacks_total = Counter(
            "railwatch_rollbacks_total",
            "Total canary rollbacks triggered by service, environment, and reason category",
            labelnames=("service", "environment", "reason"),
            registry=self.registry,
        )
        self.canary_weight_percent = Gauge(
            "railwatch_canary_weight_percent",
            "Current canary traffic weight percentage",
            labelnames=("service", "environment", "version"),
            registry=self.registry,
        )
        self.service_p99_latency_ms = Gauge(
            "railwatch_service_p99_latency_ms",
            "Latest observed P99 latency in milliseconds",
            labelnames=("service", "environment"),
            registry=self.registry,
        )
        self.slo_burn_rate_1h = Gauge(
            "railwatch_slo_burn_rate_1h",
            "1-hour window SLO error budget burn rate",
            labelnames=("service", "environment"),
            registry=self.registry,
        )
        self.slo_burn_rate_6h = Gauge(
            "railwatch_slo_burn_rate_6h",
            "6-hour window SLO error budget burn rate",
            labelnames=("service", "environment"),
            registry=self.registry,
        )
        self.error_budget_remaining_pct = Gauge(
            "railwatch_error_budget_remaining_pct",
            "Remaining SLO error budget percentage",
            labelnames=("service", "environment"),
            registry=self.registry,
        )

    def inc_deployment(self, service: str, environment: str, status: str) -> None:
        """Increment deployment counter for a rollout transition/outcome."""
        self.deployments_total.labels(
            service=service,
            environment=environment,
            status=status,
        ).inc()

    def inc_rollback(self, service: str, environment: str, reason: str) -> None:
        """Increment rollback counter normalized to short reason label."""
        normalized = "slo_burn_breach" if "burn" in reason.lower() or "slo" in reason.lower() else "manual_or_policy"
        self.rollbacks_total.labels(
            service=service,
            environment=environment,
            reason=normalized,
        ).inc()

    def sync_initial_counters(self, db: Session) -> None:
        """Populate Prometheus deployment/rollback counters from existing persisted rollouts on boot."""
        from app.models import Rollout, Service

        rollouts = db.query(Rollout).all()
        services = {svc.id: svc for svc in db.query(Service).all()}
        for rollout in rollouts:
            svc = services.get(rollout.service_id)
            if not svc:
                continue
            self.inc_deployment(svc.name, svc.environment, rollout.status)
            if rollout.status == "ROLLED_BACK":
                self.inc_rollback(
                    svc.name,
                    svc.environment,
                    rollout.rollback_reason or "manual_or_policy",
                )

    def sync_gauges(self, db: Session) -> None:
        """Refresh all gauge metrics from live database telemetry and rollout weights."""
        from app.models import Rollout, Service
        from app.services.slo_engine import compute_slo_summary

        self.canary_weight_percent._metrics.clear()
        services = db.query(Service).all()

        for svc in services:
            slo = compute_slo_summary(db, svc)
            self.service_p99_latency_ms.labels(service=svc.name, environment=svc.environment).set(
                slo.latest_p99_latency_ms
            )
            self.slo_burn_rate_1h.labels(service=svc.name, environment=svc.environment).set(
                slo.burn_rate_1h
            )
            self.slo_burn_rate_6h.labels(service=svc.name, environment=svc.environment).set(
                slo.burn_rate_6h
            )
            self.error_budget_remaining_pct.labels(service=svc.name, environment=svc.environment).set(
                slo.error_budget_remaining_pct
            )

            active_rollout = (
                db.query(Rollout)
                .filter(
                    Rollout.service_id == svc.id,
                    Rollout.status.in_(["PENDING", "CANARY_10", "CANARY_25", "CANARY_50", "PAUSED"]),
                )
                .order_by(Rollout.started_at.desc())
                .first()
            )
            if active_rollout:
                self.canary_weight_percent.labels(
                    service=svc.name,
                    environment=svc.environment,
                    version=active_rollout.target_version,
                ).set(float(active_rollout.canary_weight))
            else:
                self.canary_weight_percent.labels(
                    service=svc.name,
                    environment=svc.environment,
                    version=svc.current_version,
                ).set(0.0)

    def render_latest(self, db: Session) -> tuple[bytes, str]:
        """Synchronize live gauges and return Prometheus text exposition bytes + content-type."""
        self.sync_gauges(db)
        return generate_latest(self.registry), CONTENT_TYPE_LATEST
