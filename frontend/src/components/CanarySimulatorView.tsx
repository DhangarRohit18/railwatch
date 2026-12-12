import { useEffect, useMemo, useState } from "react";
import {
  AlertOctagon,
  ArrowRight,
  CheckCircle2,
  FileCode2,
  Flame,
  GitBranch,
  Pause,
  Play,
  RotateCcw,
  Rocket,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { ApiError, railwatchApi } from "../api";
import type { GitOpsManifest, RolloutItem, ServiceItem, TelemetryPoint } from "../types";
import { SparklineChart } from "./SparklineChart";

interface CanarySimulatorViewProps {
  services: ServiceItem[];
  rollouts: RolloutItem[];
  selectedServiceId: number;
  selectedRolloutId: number | null;
  onSelectService: (serviceId: number) => void;
  onSelectRollout: (rolloutId: number) => void;
  onRefreshAll: () => Promise<void>;
}

const PIPELINE_STAGES: Array<{ key: RolloutItem["status"]; label: string; weight: number }> = [
  { key: "PENDING", label: "PENDING", weight: 0 },
  { key: "CANARY_10", label: "CANARY 10%", weight: 10 },
  { key: "CANARY_25", label: "CANARY 25%", weight: 25 },
  { key: "CANARY_50", label: "CANARY 50%", weight: 50 },
  { key: "PROMOTED", label: "PROMOTED", weight: 100 },
];

function bumpVersion(ver: string): string {
  const m = ver.match(/^v?(\d+)\.(\d+)\.(\d+)(.*)$/);
  if (!m) return `${ver}-canary`;
  const patch = Number(m[3]) + 1;
  return `v${m[1]}.${m[2]}.${patch}`;
}

function formatChartTime(iso: string): string {
  const d = new Date(iso.endsWith("Z") ? iso : `${iso}Z`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit" });
}

function rolloutStatusBadge(status: RolloutItem["status"]): string {
  if (status === "PROMOTED") return "badge badge-emerald";
  if (status === "ROLLED_BACK") return "badge badge-crimson";
  if (status === "PAUSED") return "badge badge-amber";
  if (status.startsWith("CANARY_")) return "badge badge-amber";
  return "badge badge-sky";
}

export function CanarySimulatorView({
  services,
  rollouts,
  selectedServiceId,
  selectedRolloutId,
  onSelectService,
  onSelectRollout,
  onRefreshAll,
}: CanarySimulatorViewProps) {
  const [telemetry, setTelemetry] = useState<TelemetryPoint[]>([]);
  const [banner, setBanner] = useState<{ kind: "crimson" | "emerald" | "amber"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  // Trigger Canary form
  const selectedService = useMemo(
    () => services.find((s) => s.id === selectedServiceId) ?? services[0],
    [services, selectedServiceId],
  );
  const [targetVersion, setTargetVersion] = useState("v2.14.4");
  const [commitSha, setCommitSha] = useState("f91c2a7b");
  const [autoPromote, setAutoPromote] = useState(false);
  const [syntheticPass, setSyntheticPass] = useState(true);

  // Custom telemetry simulator inputs
  const [simErrorRatePct, setSimErrorRatePct] = useState("2.80");
  const [simP99Ms, setSimP99Ms] = useState("520");
  const [simRps, setSimRps] = useState("980");

  // GitOps YAML Diff modal
  const [manifest, setManifest] = useState<GitOpsManifest | null>(null);
  const [manifestTab, setManifestTab] = useState<"diff" | "k8s" | "helm">("diff");

  useEffect(() => {
    if (selectedService) {
      setTargetVersion(bumpVersion(selectedService.current_version));
    }
  }, [selectedService?.id, selectedService?.current_version]);

  const serviceRollouts = useMemo(() => {
    if (!selectedService) return rollouts;
    const filtered = rollouts.filter((r) => r.service_id === selectedService.id);
    return filtered.length > 0 ? filtered : rollouts;
  }, [rollouts, selectedService]);

  const activeRollout = useMemo(() => {
    if (selectedRolloutId !== null) {
      const match = rollouts.find((r) => r.id === selectedRolloutId);
      if (match) return match;
    }
    return serviceRollouts[0] ?? rollouts[0] ?? null;
  }, [rollouts, serviceRollouts, selectedRolloutId]);

  const chartService = useMemo(() => {
    if (activeRollout) {
      return services.find((s) => s.id === activeRollout.service_id) ?? selectedService;
    }
    return selectedService;
  }, [activeRollout, services, selectedService]);

  const loadTelemetry = async (svcId: number) => {
    try {
      const pts = await railwatchApi.getServiceTelemetry(svcId, 32);
      setTelemetry(pts);
    } catch {
      // handled cleanly by empty chart state
    }
  };

  useEffect(() => {
    if (chartService) {
      void loadTelemetry(chartService.id);
    }
  }, [chartService?.id, rollouts]);

  const handleAction = async (fn: () => Promise<void>) => {
    setBusy(true);
    setBanner(null);
    try {
      await fn();
      await onRefreshAll();
      if (chartService) {
        await loadTelemetry(chartService.id);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setBanner({ kind: "crimson", text: `[${err.code}] ${err.message}` });
      } else {
        setBanner({ kind: "crimson", text: err instanceof Error ? err.message : "Operation failed" });
      }
    } finally {
      setBusy(false);
    }
  };

  const handleTriggerCanary = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedService) return;
    await handleAction(async () => {
      const created = await railwatchApi.triggerRollout({
        service_id: selectedService.id,
        target_version: targetVersion.trim(),
        commit_sha: commitSha.trim() || "a1b2c3d4",
        triggered_by: "mission-control",
        synthetic_check_passed: syntheticPass,
        auto_promote: autoPromote,
        auto_start: true,
      });
      onSelectRollout(created.id);
      setBanner({
        kind: "emerald",
        text: `Canary rollout #${created.id} started for ${created.service_name} ${created.target_version} (${created.canary_weight}%)`,
      });
    });
  };

  const handleInjectTelemetry = async (errorRate: number, p99Ms: number, rps: number, saturation: number, label: string) => {
    if (!chartService) return;
    await handleAction(async () => {
      const res = await railwatchApi.ingestTelemetry({
        service_id: chartService.id,
        rollout_id:
          activeRollout && activeRollout.service_id === chartService.id ? activeRollout.id : undefined,
        error_rate: errorRate,
        p99_latency_ms: p99Ms,
        rps,
        saturation_pct: saturation,
        source: "ui-telemetry-simulator",
      });
      const kind =
        res.gate_action === "AUTO_ROLLED_BACK"
          ? "crimson"
          : res.gate_action === "SLOW_BURN_PAUSED"
            ? "amber"
            : "emerald";
      setBanner({
        kind,
        text: `${label}: ${res.gate_message} (1h/eff burn=${res.slo.effective_burn_rate.toFixed(1)}x)`,
      });
    });
  };

  const handleOpenManifest = async (rolloutId: number) => {
    setBusy(true);
    try {
      const data = await railwatchApi.getRolloutManifest(rolloutId);
      setManifest(data);
      setManifestTab("diff");
    } catch (err) {
      setBanner({ kind: "crimson", text: err instanceof Error ? err.message : "Failed to render GitOps manifest" });
    } finally {
      setBusy(false);
    }
  };

  const p99Points = useMemo(
    () =>
      telemetry.map((pt) => ({
        label: formatChartTime(pt.timestamp),
        value: pt.p99_latency_ms,
        subLabel: `${pt.rps.toFixed(0)} rps`,
      })),
    [telemetry],
  );

  const errorPoints = useMemo(
    () =>
      telemetry.map((pt) => ({
        label: formatChartTime(pt.timestamp),
        value: pt.error_rate * 100.0,
        subLabel: `${pt.saturation_pct.toFixed(0)}% sat`,
      })),
    [telemetry],
  );

  const isActiveStage =
    activeRollout !== null &&
    (activeRollout.status === "PENDING" ||
      activeRollout.status === "CANARY_10" ||
      activeRollout.status === "CANARY_25" ||
      activeRollout.status === "CANARY_50");

  const activeStageIndex = activeRollout
    ? PIPELINE_STAGES.findIndex(
        (s) => s.key === (activeRollout.status === "PAUSED" ? activeRollout.paused_from_status : activeRollout.status),
      )
    : -1;

  return (
    <>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 16, fontWeight: 700 }}>
            Canary Rollouts &amp; Telemetry Simulator
          </h2>
          <p style={{ margin: "2px 0 0", fontSize: 12, color: "var(--text-muted)" }}>
            Drive progressive traffic shifts, simulate SLO error/latency spikes to trigger automated rollback gates, and inspect GitOps YAML diffs.
          </p>
        </div>
      </div>

      {banner && (
        <div className={`alert-box alert-${banner.kind}`}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            {banner.kind === "crimson" ? (
              <AlertOctagon size={16} />
            ) : banner.kind === "emerald" ? (
              <CheckCircle2 size={16} />
            ) : (
              <Flame size={16} />
            )}
            <span>{banner.text}</span>
          </div>
          <button
            type="button"
            onClick={() => setBanner(null)}
            style={{ background: "none", border: "none", color: "inherit", cursor: "pointer" }}
          >
            <X size={15} />
          </button>
        </div>
      )}

      <div className="simulator-split">
        {/* Left Column: Trigger Canary Form & Rollout History */}
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <form className="panel" onSubmit={handleTriggerCanary}>
            <div className="panel-header">
              <div className="panel-title">
                <Rocket size={15} color="var(--amber)" />
                Trigger Canary Release
              </div>
            </div>
            <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div>
                <label style={{ display: "block", fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
                  TARGET SERVICE
                </label>
                <select
                  className="select"
                  value={selectedService?.id ?? ""}
                  onChange={(e) => onSelectService(Number(e.target.value))}
                >
                  {services.map((svc) => (
                    <option key={svc.id} value={svc.id}>
                      {svc.name} ({svc.environment} · {svc.current_version})
                    </option>
                  ))}
                </select>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                <div>
                  <label style={{ display: "block", fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
                    TARGET VERSION
                  </label>
                  <input
                    className="input mono"
                    value={targetVersion}
                    onChange={(e) => setTargetVersion(e.target.value)}
                    required
                  />
                </div>
                <div>
                  <label style={{ display: "block", fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
                    COMMIT SHA
                  </label>
                  <input
                    className="input mono"
                    value={commitSha}
                    onChange={(e) => setCommitSha(e.target.value)}
                    required
                  />
                </div>
              </div>

              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={syntheticPass}
                  onChange={(e) => setSyntheticPass(e.target.checked)}
                />
                <ShieldCheck size={14} color="var(--emerald)" />
                Pre-flight synthetic checks passing
              </label>

              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={autoPromote}
                  onChange={(e) => setAutoPromote(e.target.checked)}
                />
                <Sparkles size={14} color="var(--amber)" />
                Auto-promote stages on healthy SLO ticks
              </label>

              <button type="submit" className="btn btn-amber" disabled={busy || !selectedService}>
                <Play size={14} />
                Launch Canary (10%)
              </button>
            </div>
          </form>

          {/* Rollout Queue / History */}
          <div className="panel">
            <div className="panel-header">
              <div className="panel-title">
                <GitBranch size={15} color="var(--amber)" />
                Rollouts ({rollouts.length})
              </div>
            </div>
            <div style={{ maxHeight: 380, overflowY: "auto" }}>
              {rollouts.map((r) => {
                const isSelected = activeRollout?.id === r.id;
                return (
                  <button
                    key={r.id}
                    type="button"
                    onClick={() => {
                      onSelectService(r.service_id);
                      onSelectRollout(r.id);
                    }}
                    style={{
                      width: "100%",
                      textAlign: "left",
                      padding: "11px 14px",
                      border: "none",
                      borderBottom: "1px solid var(--border)",
                      background: isSelected ? "rgba(245, 158, 11, 0.09)" : "transparent",
                      color: "inherit",
                      cursor: "pointer",
                      display: "flex",
                      flexDirection: "column",
                      gap: 5,
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                      <strong style={{ fontSize: 13 }}>{r.service_name}</strong>
                      <span className={rolloutStatusBadge(r.status)}>{r.status}</span>
                    </div>
                    <div className="mono" style={{ fontSize: 11, color: "var(--text-secondary)", display: "flex", justifyContent: "space-between" }}>
                      <span>
                        {r.previous_version} &rarr; {r.target_version}
                      </span>
                      <span>{r.canary_weight}%</span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Right Column: Active Canary Pipeline + Telemetry Simulator + Charts */}
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          {activeRollout && (
            <div className="panel">
              <div className="panel-header" style={{ flexWrap: "wrap" }}>
                <div>
                  <div className="panel-title">
                    Rollout #{activeRollout.id} · {activeRollout.service_name} ({activeRollout.environment})
                  </div>
                  <div className="mono" style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 3 }}>
                    {activeRollout.previous_version} &rarr; {activeRollout.target_version} · sha:{activeRollout.commit_sha} · by {activeRollout.triggered_by}
                  </div>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span className={rolloutStatusBadge(activeRollout.status)}>
                    {activeRollout.status} ({activeRollout.canary_weight}%)
                  </span>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => handleOpenManifest(activeRollout.id)}
                    disabled={busy}
                  >
                    <FileCode2 size={14} />
                    Inspect GitOps YAML Diff
                  </button>
                </div>
              </div>

              <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                {/* Progressive Canary Stage Stepper */}
                <div className="pipeline-stages">
                  {PIPELINE_STAGES.map((stage, idx) => {
                    const isRolledBack = activeRollout.status === "ROLLED_BACK";
                    const isCurrent =
                      !isRolledBack &&
                      (activeRollout.status === stage.key ||
                        (activeRollout.status === "PAUSED" && activeRollout.paused_from_status === stage.key));
                    const isDone =
                      !isRolledBack &&
                      (activeRollout.status === "PROMOTED" || (activeStageIndex > idx && activeStageIndex !== -1));

                    let nodeClass = "stage-node";
                    if (isRolledBack && idx === 0) nodeClass += " failed";
                    else if (isCurrent) nodeClass += " current";
                    else if (isDone) nodeClass += " done";

                    return (
                      <div key={stage.key} className={nodeClass}>
                        <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                          STAGE {idx + 1}
                        </div>
                        <div style={{ fontSize: 12, fontWeight: 700 }}>{stage.label}</div>
                        <div className="mono" style={{ fontSize: 12, color: isCurrent ? "var(--amber)" : "var(--text-secondary)" }}>
                          {stage.weight}% traffic
                        </div>
                      </div>
                    );
                  })}
                </div>

                {activeRollout.rollback_reason && (
                  <div className="alert-box alert-crimson">
                    <div>
                      <strong>Automated Rollback Reason:</strong> {activeRollout.rollback_reason}
                    </div>
                  </div>
                )}

                {/* Stage Controls */}
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 10 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className="btn btn-emerald"
                      disabled={busy || !isActiveStage}
                      onClick={() =>
                        handleAction(async () => {
                          const updated = await railwatchApi.advanceRollout(activeRollout.id);
                          setBanner({
                            kind: "emerald",
                            text: `Advanced ${updated.service_name} to ${updated.status} (${updated.canary_weight}%)`,
                          });
                        })
                      }
                    >
                      <ArrowRight size={14} />
                      Advance Stage
                    </button>

                    {activeRollout.status === "PAUSED" ? (
                      <button
                        type="button"
                        className="btn btn-amber"
                        disabled={busy}
                        onClick={() =>
                          handleAction(async () => {
                            const updated = await railwatchApi.resumeRollout(activeRollout.id);
                            setBanner({
                              kind: "amber",
                              text: `Resumed ${updated.service_name} at ${updated.status}`,
                            });
                          })
                        }
                      >
                        <Play size={14} />
                        Resume Canary
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn"
                        disabled={busy || !isActiveStage || activeRollout.status === "PENDING"}
                        onClick={() =>
                          handleAction(async () => {
                            await railwatchApi.pauseRollout(activeRollout.id);
                            setBanner({ kind: "amber", text: `Paused rollout #${activeRollout.id}` });
                          })
                        }
                      >
                        <Pause size={14} />
                        Pause
                      </button>
                    )}

                    <button
                      type="button"
                      className="btn btn-crimson"
                      disabled={
                        busy ||
                        activeRollout.status === "PROMOTED" ||
                        activeRollout.status === "ROLLED_BACK"
                      }
                      onClick={() =>
                        handleAction(async () => {
                          await railwatchApi.rollbackRollout(activeRollout.id);
                          setBanner({ kind: "crimson", text: `Manually rolled back rollout #${activeRollout.id}` });
                        })
                      }
                    >
                      <RotateCcw size={14} />
                      Manual Rollback
                    </button>
                  </div>

                  <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    Auto-Promote: {activeRollout.auto_promote ? "ENABLED" : "MANUAL GATE"}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Telemetry Simulator & Dual SVG Sparklines */}
          {chartService && (
            <div className="panel">
              <div className="panel-header" style={{ flexWrap: "wrap" }}>
                <div className="panel-title">
                  <Flame size={15} color="var(--amber)" />
                  Telemetry Simulator &amp; SLO Burn-Rate Evaluator · {chartService.name}
                </div>
                <div className="mono" style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                  Fast-Burn Gate &ge; {chartService.fast_burn_threshold}x | Allowed Err &le;{" "}
                  {(chartService.slo.allowed_error_rate * 100).toFixed(3)}% | P99 &le;{" "}
                  {chartService.p99_latency_budget_ms}ms
                </div>
              </div>

              <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                <div style={{ display: "flex", alignItems: "flex-end", gap: 10, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn-emerald"
                    disabled={busy}
                    onClick={() =>
                      handleInjectTelemetry(
                        0.00018,
                        Math.round(chartService.p99_latency_budget_ms * 0.58),
                        940,
                        41,
                        "Healthy Tick",
                      )
                    }
                  >
                    <CheckCircle2 size={14} />
                    Inject Healthy Tick
                  </button>

                  <button
                    type="button"
                    className="btn btn-amber"
                    disabled={busy}
                    onClick={() =>
                      handleInjectTelemetry(
                        Math.min(0.1, chartService.slo.allowed_error_rate * 7.5),
                        Math.round(chartService.p99_latency_budget_ms * 1.35),
                        1120,
                        78,
                        "Slow-Burn Warning",
                      )
                    }
                  >
                    <Flame size={14} />
                    Inject Slow-Burn Warning
                  </button>

                  <button
                    type="button"
                    className="btn btn-crimson"
                    disabled={busy}
                    onClick={() =>
                      handleInjectTelemetry(
                        0.032,
                        Math.round(chartService.p99_latency_budget_ms * 2.4),
                        1280,
                        94,
                        "SLO Breach Spike",
                      )
                    }
                  >
                    <AlertOctagon size={14} />
                    Inject Telemetry Spike (Auto-Rollback)
                  </button>

                  <div style={{ display: "flex", alignItems: "flex-end", gap: 6, marginLeft: "auto" }}>
                    <div style={{ width: 86 }}>
                      <label style={{ display: "block", fontSize: 10, color: "var(--text-muted)", marginBottom: 3 }}>
                        ERR %
                      </label>
                      <input
                        className="input mono"
                        value={simErrorRatePct}
                        onChange={(e) => setSimErrorRatePct(e.target.value)}
                      />
                    </div>
                    <div style={{ width: 86 }}>
                      <label style={{ display: "block", fontSize: 10, color: "var(--text-muted)", marginBottom: 3 }}>
                        P99 MS
                      </label>
                      <input
                        className="input mono"
                        value={simP99Ms}
                        onChange={(e) => setSimP99Ms(e.target.value)}
                      />
                    </div>
                    <div style={{ width: 86 }}>
                      <label style={{ display: "block", fontSize: 10, color: "var(--text-muted)", marginBottom: 3 }}>
                        RPS
                      </label>
                      <input
                        className="input mono"
                        value={simRps}
                        onChange={(e) => setSimRps(e.target.value)}
                      />
                    </div>
                    <button
                      type="button"
                      className="btn"
                      disabled={busy}
                      onClick={() =>
                        handleInjectTelemetry(
                          Math.max(0, Math.min(1, Number(simErrorRatePct) / 100)),
                          Math.max(0, Number(simP99Ms)),
                          Math.max(0, Number(simRps)),
                          72,
                          "Custom Snapshot",
                        )
                      }
                    >
                      Send Custom
                    </button>
                  </div>
                </div>

                <div className="charts-grid">
                  <SparklineChart
                    title="P99 Latency"
                    unit="ms"
                    points={p99Points}
                    budgetValue={chartService.p99_latency_budget_ms}
                    budgetLabel="SLO P99 Budget"
                    accentColor="#F59E0B"
                    formatValue={(v) => v.toFixed(1)}
                  />
                  <SparklineChart
                    title="Error Rate"
                    unit="%"
                    points={errorPoints}
                    budgetValue={chartService.slo.allowed_error_rate * 100.0}
                    budgetLabel="Error Budget"
                    accentColor="#10B981"
                    formatValue={(v) => v.toFixed(3)}
                  />
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* GitOps YAML Diff Modal */}
      {manifest && (
        <div className="modal-backdrop" onClick={() => setManifest(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="panel-header">
              <div>
                <div className="panel-title">
                  <FileCode2 size={15} color="var(--amber)" />
                  GitOps Manifest Diff · {manifest.service_name} ({manifest.previous_version} &rarr;{" "}
                  {manifest.target_version})
                </div>
                <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                  Environment: {manifest.environment} | Canary Traffic Weight: {manifest.canary_weight}%
                </div>
              </div>
              <button type="button" className="btn" onClick={() => setManifest(null)}>
                <X size={14} />
                Close
              </button>
            </div>

            <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                <div style={{ display: "flex", gap: 6 }}>
                  <button
                    type="button"
                    className={`btn ${manifestTab === "diff" ? "btn-amber" : ""}`}
                    onClick={() => setManifestTab("diff")}
                  >
                    Unified YAML Diff
                  </button>
                  <button
                    type="button"
                    className={`btn ${manifestTab === "k8s" ? "btn-amber" : ""}`}
                    onClick={() => setManifestTab("k8s")}
                  >
                    Kubernetes Canary Manifests
                  </button>
                  <button
                    type="button"
                    className={`btn ${manifestTab === "helm" ? "btn-amber" : ""}`}
                    onClick={() => setManifestTab("helm")}
                  >
                    Helm values.yaml
                  </button>
                </div>

                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    const text =
                      manifestTab === "diff"
                        ? manifest.unified_diff
                        : manifestTab === "k8s"
                          ? manifest.kubernetes_yaml
                          : manifest.helm_values_yaml;
                    void navigator.clipboard?.writeText(text);
                  }}
                >
                  Copy YAML
                </button>
              </div>

              <div className="code-viewer">
                {manifestTab === "diff"
                  ? manifest.unified_diff.split("\n").map((line, i) => {
                      let color = "#CBD5E1";
                      if (line.startsWith("+") && !line.startsWith("+++")) color = "#34D399";
                      else if (line.startsWith("-") && !line.startsWith("---")) color = "#F87171";
                      else if (line.startsWith("@@") || line.startsWith("---") || line.startsWith("+++"))
                        color = "#FBBF24";
                      return (
                        <div key={i} style={{ color }}>
                          {line}
                        </div>
                      );
                    })
                  : manifestTab === "k8s"
                    ? manifest.kubernetes_yaml
                    : manifest.helm_values_yaml}
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
