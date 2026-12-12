"""Pydantic v2 API request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


EnvironmentType = Literal["production", "staging"]
FreezeEnvironmentType = Literal["production", "staging", "all"]
RolloutStatus = Literal[
    "PENDING",
    "CANARY_10",
    "CANARY_25",
    "CANARY_50",
    "PROMOTED",
    "ROLLED_BACK",
    "PAUSED",
]


class ServiceCreate(BaseModel):
    """Payload to register a new managed service with SLO targets."""

    name: str = Field(..., min_length=2, max_length=120)
    environment: EnvironmentType = "production"
    owner_team: str = Field(default="platform-sre", min_length=2, max_length=120)
    repo_url: str = Field(default="https://github.com/railwatch/services")
    current_version: str = Field(default="v1.0.0", min_length=1, max_length=64)
    availability_target_pct: float = Field(default=99.9, gt=90.0, lt=100.0)
    p99_latency_budget_ms: float = Field(default=250.0, gt=1.0)
    error_budget_window_hours: int = Field(default=720, ge=1, le=8760)
    fast_burn_threshold: float = Field(default=14.4, gt=0.1)
    slow_burn_threshold: float = Field(default=6.0, gt=0.1)


class SLOSummary(BaseModel):
    """Computed real-time multi-window SLO burn-rate & error budget status."""

    allowed_error_rate: float
    burn_rate_1h: float
    burn_rate_6h: float
    effective_burn_rate: float
    error_budget_remaining_pct: float
    latest_error_rate: float
    latest_p99_latency_ms: float
    latest_rps: float
    latest_saturation_pct: float
    status: Literal["HEALTHY", "WARN_SLOW_BURN", "CRITICAL_FAST_BURN"]
    sample_count_1h: int
    sample_count_6h: int


class ServiceResponse(BaseModel):
    """Service representation enriched with live SLO summary and active rollout."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    environment: str
    owner_team: str
    repo_url: str
    current_version: str
    availability_target_pct: float
    p99_latency_budget_ms: float
    error_budget_window_hours: int
    fast_burn_threshold: float
    slow_burn_threshold: float
    created_at: datetime
    slo: SLOSummary
    active_rollout_id: int | None = None
    active_rollout_status: str | None = None
    active_canary_weight: int = 0


class RolloutCreate(BaseModel):
    """Payload to trigger a new progressive canary rollout."""

    service_id: int
    target_version: str = Field(..., min_length=1, max_length=64)
    commit_sha: str = Field(default="a1b2c3d4", min_length=4, max_length=64)
    commit_timestamp: datetime | None = None
    triggered_by: str = Field(default="release-engineer", min_length=1, max_length=120)
    synthetic_check_passed: bool = True
    auto_promote: bool = False
    auto_start: bool = True


class RolloutActionRequest(BaseModel):
    """Optional payload for manual rollout actions."""

    actor: str = Field(default="sre-operator", min_length=1, max_length=120)
    reason: str | None = None


class RolloutResponse(BaseModel):
    """Progressive canary rollout details."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    service_id: int
    service_name: str
    environment: str
    previous_version: str
    target_version: str
    commit_sha: str
    commit_timestamp: datetime
    status: str
    paused_from_status: str | None
    canary_weight: int
    auto_promote: bool
    healthy_ticks_in_stage: int
    synthetic_check_passed: bool
    triggered_by: str
    rollback_reason: str | None
    started_at: datetime
    stage_updated_at: datetime
    completed_at: datetime | None


class TelemetryIngestRequest(BaseModel):
    """Telemetry snapshot submitted from metrics collector or simulator."""

    service_id: int
    rollout_id: int | None = None
    error_rate: float = Field(..., ge=0.0, le=1.0)
    p99_latency_ms: float = Field(..., ge=0.0)
    rps: float = Field(default=450.0, ge=0.0)
    saturation_pct: float = Field(default=42.0, ge=0.0, le=100.0)
    source: str = Field(default="telemetry-ingest", max_length=64)
    timestamp: datetime | None = None


class TelemetryPointResponse(BaseModel):
    """Persisted telemetry time-series point."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    service_id: int
    rollout_id: int | None
    timestamp: datetime
    error_rate: float
    p99_latency_ms: float
    rps: float
    saturation_pct: float
    source: str


class TelemetryIngestResponse(BaseModel):
    """Result of telemetry ingestion plus automated SLO & canary gate evaluation."""

    point: TelemetryPointResponse
    slo: SLOSummary
    gate_action: Literal["NONE", "AUTO_PROMOTED", "AUTO_ROLLED_BACK", "SLOW_BURN_PAUSED"]
    gate_message: str
    rollout: RolloutResponse | None = None


class FreezeWindowCreate(BaseModel):
    """Payload to create a deployment freeze window."""

    name: str = Field(..., min_length=2, max_length=120)
    environment: FreezeEnvironmentType = "production"
    reason: str = Field(..., min_length=3, max_length=500)
    active: bool = True
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    created_by: str = Field(default="sre-oncall", min_length=1, max_length=120)


class FreezeWindowResponse(BaseModel):
    """Persisted deployment freeze window."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    environment: str
    reason: str
    active: bool
    starts_at: datetime | None
    ends_at: datetime | None
    created_by: str
    created_at: datetime


class IncidentResponse(BaseModel):
    """Persisted deployment incident."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    service_id: int
    service_name: str
    rollout_id: int | None
    title: str
    severity: str
    status: str
    detected_at: datetime
    resolved_at: datetime | None
    resolution_note: str | None


class IncidentResolveRequest(BaseModel):
    """Payload to resolve an open incident."""

    resolution_note: str = Field(default="Service recovered and canary validated")


class PolicyAuditEventResponse(BaseModel):
    """Persisted policy/rollout audit event."""

    id: int
    service_id: int | None
    service_name: str | None
    rollout_id: int | None
    event_type: str
    actor: str
    message: str
    metadata: dict[str, Any]
    created_at: datetime


class DORAMetricsResponse(BaseModel):
    """DORA 4-key metrics computed from persisted rollouts & incidents."""

    lookback_days: int
    environment: str
    total_deployments: int
    promoted_deployments: int
    rolled_back_deployments: int
    deployment_frequency_per_day: float
    deployment_frequency_per_week: float
    deployment_frequency_band: Literal["ELITE", "HIGH", "MEDIUM", "LOW"]
    lead_time_minutes_avg: float
    lead_time_minutes_p50: float
    lead_time_band: Literal["ELITE", "HIGH", "MEDIUM", "LOW"]
    change_failure_rate_pct: float
    change_failure_band: Literal["ELITE", "HIGH", "MEDIUM", "LOW"]
    mttr_minutes_avg: float
    mttr_band: Literal["ELITE", "HIGH", "MEDIUM", "LOW"]
    open_incidents: int
    resolved_incidents: int


class GitOpsManifestResponse(BaseModel):
    """Rendered Kubernetes & Helm YAML manifests and unified diff for a rollout."""

    rollout_id: int
    service_name: str
    environment: str
    previous_version: str
    target_version: str
    canary_weight: int
    helm_values_yaml: str
    kubernetes_yaml: str
    previous_kubernetes_yaml: str
    unified_diff: str
