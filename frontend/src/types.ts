export type EnvironmentType = "production" | "staging";

export interface SLOSummary {
  allowed_error_rate: number;
  burn_rate_1h: number;
  burn_rate_6h: number;
  effective_burn_rate: number;
  error_budget_remaining_pct: number;
  latest_error_rate: number;
  latest_p99_latency_ms: number;
  latest_rps: number;
  latest_saturation_pct: number;
  status: "HEALTHY" | "WARN_SLOW_BURN" | "CRITICAL_FAST_BURN";
  sample_count_1h: number;
  sample_count_6h: number;
}

export interface ServiceItem {
  id: number;
  name: string;
  environment: EnvironmentType;
  owner_team: string;
  repo_url: string;
  current_version: string;
  availability_target_pct: number;
  p99_latency_budget_ms: number;
  error_budget_window_hours: number;
  fast_burn_threshold: number;
  slow_burn_threshold: number;
  created_at: string;
  slo: SLOSummary;
  active_rollout_id: number | null;
  active_rollout_status: string | null;
  active_canary_weight: number;
}

export interface RolloutItem {
  id: number;
  service_id: number;
  service_name: string;
  environment: string;
  previous_version: string;
  target_version: string;
  commit_sha: string;
  commit_timestamp: string;
  status:
    | "PENDING"
    | "CANARY_10"
    | "CANARY_25"
    | "CANARY_50"
    | "PROMOTED"
    | "ROLLED_BACK"
    | "PAUSED";
  paused_from_status: string | null;
  canary_weight: number;
  auto_promote: boolean;
  healthy_ticks_in_stage: number;
  synthetic_check_passed: boolean;
  triggered_by: string;
  rollback_reason: string | null;
  started_at: string;
  stage_updated_at: string;
  completed_at: string | null;
}

export interface TelemetryPoint {
  id: number;
  service_id: number;
  rollout_id: number | null;
  timestamp: string;
  error_rate: number;
  p99_latency_ms: number;
  rps: number;
  saturation_pct: number;
  source: string;
}

export interface TelemetryIngestResponse {
  point: TelemetryPoint;
  slo: SLOSummary;
  gate_action: "NONE" | "AUTO_PROMOTED" | "AUTO_ROLLED_BACK" | "SLOW_BURN_PAUSED";
  gate_message: string;
  rollout: RolloutItem | null;
}

export interface DORAMetrics {
  lookback_days: number;
  environment: string;
  total_deployments: number;
  promoted_deployments: number;
  rolled_back_deployments: number;
  deployment_frequency_per_day: number;
  deployment_frequency_per_week: number;
  deployment_frequency_band: "ELITE" | "HIGH" | "MEDIUM" | "LOW";
  lead_time_minutes_avg: number;
  lead_time_minutes_p50: number;
  lead_time_band: "ELITE" | "HIGH" | "MEDIUM" | "LOW";
  change_failure_rate_pct: number;
  change_failure_band: "ELITE" | "HIGH" | "MEDIUM" | "LOW";
  mttr_minutes_avg: number;
  mttr_band: "ELITE" | "HIGH" | "MEDIUM" | "LOW";
  open_incidents: number;
  resolved_incidents: number;
}

export interface FreezeWindowItem {
  id: number;
  name: string;
  environment: "production" | "staging" | "all";
  reason: string;
  active: boolean;
  starts_at: string | null;
  ends_at: string | null;
  created_by: string;
  created_at: string;
}

export interface IncidentItem {
  id: number;
  service_id: number;
  service_name: string;
  rollout_id: number | null;
  title: string;
  severity: string;
  status: "OPEN" | "RESOLVED";
  detected_at: string;
  resolved_at: string | null;
  resolution_note: string | null;
}

export interface PolicyAuditEvent {
  id: number;
  service_id: number | null;
  service_name: string | null;
  rollout_id: number | null;
  event_type: string;
  actor: string;
  message: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface GitOpsManifest {
  rollout_id: number;
  service_name: string;
  environment: string;
  previous_version: string;
  target_version: string;
  canary_weight: number;
  helm_values_yaml: string;
  kubernetes_yaml: string;
  previous_kubernetes_yaml: string;
  unified_diff: string;
}

export interface SSEEventEnvelope {
  id: number;
  event_type: string;
  timestamp: string;
  payload: Record<string, unknown>;
}
