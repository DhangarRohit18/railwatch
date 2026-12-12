import type {
  DORAMetrics,
  FreezeWindowItem,
  GitOpsManifest,
  IncidentItem,
  PolicyAuditEvent,
  RolloutItem,
  ServiceItem,
  TelemetryIngestResponse,
  TelemetryPoint,
} from "./types";

const API_BASE = "/api/v1";

export class ApiError extends Error {
  status: number;
  code: string;
  detail: Record<string, unknown>;

  constructor(status: number, message: string, code = "API_ERROR", detail: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!response.ok) {
    let payload: Record<string, unknown> = {};
    try {
      payload = (await response.json()) as Record<string, unknown>;
    } catch {
      payload = { message: response.statusText };
    }
    const detail =
      typeof payload.detail === "object" && payload.detail !== null
        ? (payload.detail as Record<string, unknown>)
        : payload;
    const message =
      typeof detail.message === "string"
        ? detail.message
        : typeof payload.detail === "string"
          ? payload.detail
          : `HTTP ${response.status}`;
    const code = typeof detail.code === "string" ? detail.code : "API_ERROR";
    throw new ApiError(response.status, message, code, detail);
  }

  return (await response.json()) as T;
}

export const railwatchApi = {
  getServices: (environment = "all") =>
    requestJson<ServiceItem[]>(`/services?environment=${encodeURIComponent(environment)}`),

  getServiceTelemetry: (serviceId: number, limit = 36) =>
    requestJson<TelemetryPoint[]>(`/services/${serviceId}/telemetry?limit=${limit}`),

  getRollouts: (serviceId?: number) =>
    requestJson<RolloutItem[]>(serviceId ? `/rollouts?service_id=${serviceId}` : "/rollouts"),

  triggerRollout: (body: {
    service_id: number;
    target_version: string;
    commit_sha: string;
    triggered_by: string;
    synthetic_check_passed: boolean;
    auto_promote: boolean;
    auto_start?: boolean;
  }) =>
    requestJson<RolloutItem>("/rollouts", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  advanceRollout: (rolloutId: number, actor = "sre-operator") =>
    requestJson<RolloutItem>(`/rollouts/${rolloutId}/advance`, {
      method: "POST",
      body: JSON.stringify({ actor }),
    }),

  pauseRollout: (rolloutId: number, reason = "Paused by mission control operator") =>
    requestJson<RolloutItem>(`/rollouts/${rolloutId}/pause`, {
      method: "POST",
      body: JSON.stringify({ actor: "sre-operator", reason }),
    }),

  resumeRollout: (rolloutId: number) =>
    requestJson<RolloutItem>(`/rollouts/${rolloutId}/resume`, {
      method: "POST",
      body: JSON.stringify({ actor: "sre-operator" }),
    }),

  rollbackRollout: (rolloutId: number, reason = "Manual operator rollback") =>
    requestJson<RolloutItem>(`/rollouts/${rolloutId}/rollback`, {
      method: "POST",
      body: JSON.stringify({ actor: "sre-operator", reason }),
    }),

  getRolloutManifest: (rolloutId: number) =>
    requestJson<GitOpsManifest>(`/rollouts/${rolloutId}/manifest`),

  ingestTelemetry: (body: {
    service_id: number;
    rollout_id?: number | null;
    error_rate: number;
    p99_latency_ms: number;
    rps: number;
    saturation_pct: number;
    source: string;
  }) =>
    requestJson<TelemetryIngestResponse>("/telemetry", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getDoraMetrics: (environment = "all", lookbackDays = 30) =>
    requestJson<DORAMetrics>(
      `/dora?environment=${encodeURIComponent(environment)}&lookback_days=${lookbackDays}`,
    ),

  getFreezeWindows: () => requestJson<FreezeWindowItem[]>("/freeze-windows"),

  createFreezeWindow: (body: {
    name: string;
    environment: "production" | "staging" | "all";
    reason: string;
    active: boolean;
    created_by: string;
  }) =>
    requestJson<FreezeWindowItem>("/freeze-windows", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  toggleFreezeWindow: (freezeId: number) =>
    requestJson<FreezeWindowItem>(`/freeze-windows/${freezeId}/toggle`, {
      method: "POST",
    }),

  getIncidents: () => requestJson<IncidentItem[]>("/incidents"),

  resolveIncident: (incidentId: number, resolutionNote = "Service recovered and verified") =>
    requestJson<IncidentItem>(`/incidents/${incidentId}/resolve`, {
      method: "POST",
      body: JSON.stringify({ resolution_note: resolutionNote }),
    }),

  getAuditEvents: (limit = 60) => requestJson<PolicyAuditEvent[]>(`/audit-events?limit=${limit}`),
};
