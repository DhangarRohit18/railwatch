"""SQLAlchemy ORM models for Railwatch control plane."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, now_utc


class Service(Base):
    """Managed microservice with explicit SLO and latency budgets."""

    __tablename__ = "services"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="production", index=True)
    owner_team: Mapped[str] = mapped_column(String(120), nullable=False, default="platform-sre")
    repo_url: Mapped[str] = mapped_column(String(255), nullable=False)
    current_version: Mapped[str] = mapped_column(String(64), nullable=False)
    availability_target_pct: Mapped[float] = mapped_column(Float, nullable=False, default=99.9)
    p99_latency_budget_ms: Mapped[float] = mapped_column(Float, nullable=False, default=250.0)
    error_budget_window_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=720)
    fast_burn_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=14.4)
    slow_burn_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=6.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=now_utc)

    rollouts: Mapped[list["Rollout"]] = relationship(
        back_populates="service",
        cascade="all, delete-orphan",
        order_by="Rollout.started_at.desc()",
    )
    telemetry_points: Mapped[list["TelemetryPoint"]] = relationship(
        back_populates="service",
        cascade="all, delete-orphan",
        order_by="TelemetryPoint.timestamp.desc()",
    )
    incidents: Mapped[list["Incident"]] = relationship(
        back_populates="service",
        cascade="all, delete-orphan",
        order_by="Incident.detected_at.desc()",
    )


class Rollout(Base):
    """Progressive canary deployment state machine record."""

    __tablename__ = "rollouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    service_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False, index=True
    )
    previous_version: Mapped[str] = mapped_column(String(64), nullable=False)
    target_version: Mapped[str] = mapped_column(String(64), nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    commit_timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING", index=True)
    paused_from_status: Mapped[str] = mapped_column(String(32), nullable=True)
    canary_weight: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    auto_promote: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    healthy_ticks_in_stage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    synthetic_check_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    triggered_by: Mapped[str] = mapped_column(String(120), nullable=False, default="ci-bot")
    rollback_reason: Mapped[str] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=now_utc, index=True)
    stage_updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=now_utc)
    completed_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)

    service: Mapped["Service"] = relationship(back_populates="rollouts")


class TelemetryPoint(Base):
    """Time-series service & canary telemetry snapshot."""

    __tablename__ = "telemetry_points"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    service_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rollout_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rollouts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=now_utc, index=True)
    error_rate: Mapped[float] = mapped_column(Float, nullable=False)
    p99_latency_ms: Mapped[float] = mapped_column(Float, nullable=False)
    rps: Mapped[float] = mapped_column(Float, nullable=False)
    saturation_pct: Mapped[float] = mapped_column(Float, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="telemetry-ingest")

    service: Mapped["Service"] = relationship(back_populates="telemetry_points")


class Incident(Base):
    """Deployment incident record used for MTTR DORA tracking."""

    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    service_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rollout_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rollouts.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="SEV2")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN", index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=now_utc)
    resolved_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    resolution_note: Mapped[str] = mapped_column(Text, nullable=True)

    service: Mapped["Service"] = relationship(back_populates="incidents")


class FreezeWindow(Base):
    """Deployment freeze policy window blocking rollout starts and promotions."""

    __tablename__ = "freeze_windows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="production", index=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False, default="sre-oncall")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=now_utc)


class PolicyAuditEvent(Base):
    """Immutable audit log of rollout transitions, SLO gates, and freeze blocks."""

    __tablename__ = "policy_audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    service_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("services.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rollout_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rollouts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(120), nullable=False, default="railwatch-gate")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=now_utc, index=True)
