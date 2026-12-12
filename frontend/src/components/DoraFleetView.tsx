import { Activity, AlertTriangle, CheckCircle2, Flame, Play, Radio, ShieldAlert, Timer } from "lucide-react";
import type { DORAMetrics, IncidentItem, SSEEventEnvelope, ServiceItem } from "../types";

interface DoraFleetViewProps {
  dora: DORAMetrics | null;
  services: ServiceItem[];
  incidents: IncidentItem[];
  events: SSEEventEnvelope[];
  envFilter: string;
  onEnvFilterChange: (env: string) => void;
  onInspectService: (serviceId: number) => void;
  onTriggerCanaryForService: (serviceId: number) => void;
  onResolveIncident: (incidentId: number) => Promise<void>;
}

function bandBadgeClass(band: string): string {
  switch (band) {
    case "ELITE":
      return "badge badge-emerald";
    case "HIGH":
      return "badge badge-sky";
    case "MEDIUM":
      return "badge badge-amber";
    default:
      return "badge badge-crimson";
  }
}

function sloBadge(status: ServiceItem["slo"]["status"]) {
  if (status === "CRITICAL_FAST_BURN") {
    return <span className="badge badge-crimson">FAST BURN</span>;
  }
  if (status === "WARN_SLOW_BURN") {
    return <span className="badge badge-amber">SLOW BURN</span>;
  }
  return <span className="badge badge-emerald">NOMINAL</span>;
}

function formatTime(iso: string): string {
  const date = new Date(iso.endsWith("Z") ? iso : `${iso}Z`);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function describeEvent(ev: SSEEventEnvelope): { badgeClass: string; summary: string } {
  const p = ev.payload;
  if (ev.event_type === "rollout") {
    const svc = String(p.service_name ?? "service");
    const ver = String(p.target_version ?? "");
    const status = String(p.status ?? "");
    const weight = p.canary_weight !== undefined ? `${p.canary_weight}%` : "";
    const cls =
      status === "ROLLED_BACK"
        ? "badge-crimson"
        : status === "PROMOTED"
          ? "badge-emerald"
          : "badge-amber";
    return {
      badgeClass: cls,
      summary: `${svc} ${ver} -> ${status} (${weight})`,
    };
  }
  if (ev.event_type === "telemetry") {
    const svc = String(p.service_name ?? "service");
    const action = String(p.gate_action ?? "NONE");
    const msg = String(p.gate_message ?? "Telemetry ingested");
    const cls =
      action === "AUTO_ROLLED_BACK"
        ? "badge-crimson"
        : action === "AUTO_PROMOTED"
          ? "badge-emerald"
          : action === "SLOW_BURN_PAUSED"
            ? "badge-amber"
            : "badge-sky";
    return {
      badgeClass: cls,
      summary: `[${svc}] ${msg}`,
    };
  }
  if (ev.event_type === "policy") {
    return {
      badgeClass: "badge-crimson",
      summary: String(p.message ?? `Policy gate event (${String(p.action ?? "updated")})`),
    };
  }
  if (ev.event_type === "incident") {
    return {
      badgeClass: p.status === "RESOLVED" ? "badge-emerald" : "badge-crimson",
      summary: String(p.title ?? `Incident #${String(p.incident_id ?? "")} ${String(p.status ?? "")}`),
    };
  }
  return {
    badgeClass: "badge-sky",
    summary: `SSE stream connected (${String(p.recent_count ?? 0)} buffered events)`,
  };
}

export function DoraFleetView({
  dora,
  services,
  incidents,
  events,
  envFilter,
  onEnvFilterChange,
  onInspectService,
  onTriggerCanaryForService,
  onResolveIncident,
}: DoraFleetViewProps) {
  const openIncidents = incidents.filter((inc) => inc.status === "OPEN");

  return (
    <>
      {/* DORA 4-Key Metrics Strip */}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 16, fontWeight: 700, letterSpacing: "-0.01em" }}>
            DORA &amp; Fleet Command
          </h2>
          <p style={{ margin: "2px 0 0", fontSize: 12, color: "var(--text-muted)" }}>
            Live delivery performance computed from persisted rollouts, SLO burn-rate gates, and incident MTTR records.
          </p>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          {["all", "production", "staging"].map((env) => (
            <button
              key={env}
              type="button"
              className={`btn ${envFilter === env ? "btn-amber" : ""}`}
              onClick={() => onEnvFilterChange(env)}
            >
              {env.toUpperCase()}
            </button>
          ))}
        </div>
      </div>

      <div className="dora-grid">
        <div className="metric-card">
          <div className="metric-card-top">
            <span className="metric-label">Deployment Frequency</span>
            <span className={bandBadgeClass(dora?.deployment_frequency_band ?? "HIGH")}>
              {dora?.deployment_frequency_band ?? "--"}
            </span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{dora ? dora.deployment_frequency_per_week.toFixed(2) : "--"}</span>
            <span className="metric-unit">/ week</span>
          </div>
          <div className="metric-foot mono">
            <span>{dora ? `${dora.deployment_frequency_per_day.toFixed(2)}/day` : "--"}</span>
            <span>{dora ? `${dora.promoted_deployments} promoted (${dora.lookback_days}d)` : ""}</span>
          </div>
        </div>

        <div className="metric-card">
          <div className="metric-card-top">
            <span className="metric-label">Lead Time for Changes</span>
            <span className={bandBadgeClass(dora?.lead_time_band ?? "ELITE")}>
              {dora?.lead_time_band ?? "--"}
            </span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{dora ? dora.lead_time_minutes_avg.toFixed(1) : "--"}</span>
            <span className="metric-unit">min avg</span>
          </div>
          <div className="metric-foot mono">
            <span>{dora ? `P50: ${dora.lead_time_minutes_p50.toFixed(1)}m` : "--"}</span>
            <span>Commit to 100%</span>
          </div>
        </div>

        <div className="metric-card">
          <div className="metric-card-top">
            <span className="metric-label">Change Failure Rate</span>
            <span className={bandBadgeClass(dora?.change_failure_band ?? "HIGH")}>
              {dora?.change_failure_band ?? "--"}
            </span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{dora ? dora.change_failure_rate_pct.toFixed(1) : "--"}</span>
            <span className="metric-unit">%</span>
          </div>
          <div className="metric-foot mono">
            <span>
              {dora ? `${dora.rolled_back_deployments} rollbacks / ${dora.promoted_deployments + dora.rolled_back_deployments} terminal` : "--"}
            </span>
            <span>SLO-gated</span>
          </div>
        </div>

        <div className="metric-card">
          <div className="metric-card-top">
            <span className="metric-label">Mean Time to Recovery</span>
            <span className={bandBadgeClass(dora?.mttr_band ?? "ELITE")}>
              {dora?.mttr_band ?? "--"}
            </span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{dora ? dora.mttr_minutes_avg.toFixed(1) : "--"}</span>
            <span className="metric-unit">min MTTR</span>
          </div>
          <div className="metric-foot mono">
            <span>{dora ? `${dora.resolved_incidents} resolved` : "--"}</span>
            <span style={{ color: (dora?.open_incidents ?? 0) > 0 ? "#F87171" : undefined }}>
              {dora ? `${dora.open_incidents} open` : ""}
            </span>
          </div>
        </div>
      </div>

      {openIncidents.length > 0 && (
        <div className="alert-box alert-crimson">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <ShieldAlert size={18} />
            <div>
              <strong>{openIncidents.length} Open Rollback Incident{openIncidents.length > 1 ? "s" : ""}</strong>
              <div style={{ fontSize: 12, marginTop: 2 }}>
                {openIncidents[0].service_name}: {openIncidents[0].title}
              </div>
            </div>
          </div>
          <button
            type="button"
            className="btn btn-emerald"
            onClick={() => onResolveIncident(openIncidents[0].id)}
          >
            <CheckCircle2 size={14} />
            Mark Resolved
          </button>
        </div>
      )}

      {/* Fleet Table + Live SSE Event Stream */}
      <div className="command-split">
        <div className="panel">
          <div className="panel-header">
            <div className="panel-title">
              <Activity size={15} color="var(--amber)" />
              Service Fleet &amp; SLO Burn-Rate Matrix
            </div>
            <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
              {services.length} services tracked
            </span>
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Service</th>
                  <th>Version / Canary</th>
                  <th>SLO Budget</th>
                  <th>1h / 6h Burn</th>
                  <th>Budget Remaining</th>
                  <th>P99 / Err%</th>
                  <th style={{ textAlign: "right" }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {services.map((svc) => {
                  const rem = svc.slo.error_budget_remaining_pct;
                  const fillColor =
                    rem > 75 ? "var(--emerald)" : rem > 40 ? "var(--amber)" : "var(--crimson)";
                  return (
                    <tr key={svc.id}>
                      <td>
                        <div style={{ fontWeight: 700 }}>{svc.name}</div>
                        <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 4 }}>
                          <span
                            className={`badge ${svc.environment === "production" ? "badge-amber" : "badge-sky"}`}
                          >
                            {svc.environment}
                          </span>
                          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>{svc.owner_team}</span>
                        </div>
                      </td>

                      <td>
                        <div className="mono" style={{ fontSize: 12, fontWeight: 600 }}>
                          {svc.current_version}
                        </div>
                        <div style={{ marginTop: 4 }}>
                          {svc.active_rollout_status ? (
                            <span className="badge badge-amber">
                              {svc.active_rollout_status} ({svc.active_canary_weight}%)
                            </span>
                          ) : (
                            <span className="badge">STABLE 100%</span>
                          )}
                        </div>
                      </td>

                      <td className="mono" style={{ fontSize: 12 }}>
                        <div>{svc.availability_target_pct.toFixed(2)}% avail</div>
                        <div style={{ color: "var(--text-muted)", fontSize: 11 }}>
                          P99 &le; {svc.p99_latency_budget_ms}ms
                        </div>
                      </td>

                      <td>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          {sloBadge(svc.slo.status)}
                        </div>
                        <div className="mono" style={{ fontSize: 11, color: "var(--text-secondary)", marginTop: 4 }}>
                          <Flame size={11} style={{ verticalAlign: "middle", marginRight: 3, color: "var(--amber)" }} />
                          1h: {svc.slo.effective_burn_rate.toFixed(1)}x | 6h: {svc.slo.burn_rate_6h.toFixed(1)}x
                        </div>
                      </td>

                      <td>
                        <div className="mono" style={{ fontSize: 12, marginBottom: 4 }}>
                          {rem.toFixed(2)}%
                        </div>
                        <div className="budget-track">
                          <div
                            className="budget-fill"
                            style={{ width: `${Math.max(4, rem)}%`, backgroundColor: fillColor }}
                          />
                        </div>
                      </td>

                      <td className="mono" style={{ fontSize: 12 }}>
                        <div
                          style={{
                            color:
                              svc.slo.latest_p99_latency_ms > svc.p99_latency_budget_ms
                                ? "#F87171"
                                : "var(--text-primary)",
                          }}
                        >
                          {svc.slo.latest_p99_latency_ms.toFixed(1)} ms
                        </div>
                        <div style={{ color: "var(--text-muted)", fontSize: 11 }}>
                          {(svc.slo.latest_error_rate * 100).toFixed(3)}% err
                        </div>
                      </td>

                      <td style={{ textAlign: "right" }}>
                        <div style={{ display: "inline-flex", gap: 6 }}>
                          <button
                            type="button"
                            className="btn"
                            onClick={() => onInspectService(svc.id)}
                          >
                            <Timer size={13} />
                            Inspect
                          </button>
                          <button
                            type="button"
                            className="btn btn-amber"
                            onClick={() => onTriggerCanaryForService(svc.id)}
                          >
                            <Play size={13} />
                            Canary
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Live SSE Telemetry Event Stream */}
        <div className="panel">
          <div className="panel-header">
            <div className="panel-title">
              <Radio size={15} color="var(--emerald)" />
              Live SSE Telemetry Stream
            </div>
            <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
              /api/v1/stream
            </span>
          </div>

          <div className="stream-feed">
            {events.length === 0 ? (
              <div style={{ padding: 24, textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
                Awaiting rollout or SLO telemetry events...
              </div>
            ) : (
              events.map((ev, index) => {
                const desc = describeEvent(ev);
                return (
                  <div key={`${ev.id}-${ev.timestamp}-${index}`} className="stream-item">
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                      <span className={`badge ${desc.badgeClass}`}>
                        {ev.event_type.toUpperCase()}
                      </span>
                      <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                        {formatTime(ev.timestamp)}
                      </span>
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-primary)", lineHeight: 1.4 }}>
                      {desc.summary}
                    </div>
                  </div>
                );
              })
            )}
          </div>

          {openIncidents.length === 0 && incidents.length > 0 && (
            <div
              style={{
                padding: "10px 14px",
                borderTop: "1px solid var(--border)",
                fontSize: 11,
                color: "var(--text-muted)",
                display: "flex",
                alignItems: "center",
                gap: 6,
              }}
            >
              <AlertTriangle size={12} color="var(--amber)" />
              Last recorded incident: {incidents[0].service_name} ({incidents[0].status})
            </div>
          )}
        </div>
      </div>
    </>
  );
}
