import { useState } from "react";
import { Lock, Plus, ShieldAlert, ShieldCheck, Unlock } from "lucide-react";
import { railwatchApi } from "../api";
import type { FreezeWindowItem, PolicyAuditEvent } from "../types";

interface PoliciesViewProps {
  freezeWindows: FreezeWindowItem[];
  auditEvents: PolicyAuditEvent[];
  onRefreshAll: () => Promise<void>;
}

function auditBadgeClass(eventType: string): string {
  if (eventType.includes("ROLLBACK") || eventType === "GATE_BLOCKED" || eventType === "INCIDENT_OPENED") {
    return "badge badge-crimson";
  }
  if (eventType.includes("PROMOTE") || eventType === "INCIDENT_RESOLVED") {
    return "badge badge-emerald";
  }
  if (eventType.includes("FREEZE") || eventType.includes("PAUSE")) {
    return "badge badge-amber";
  }
  return "badge badge-sky";
}

function formatDateTime(iso: string): string {
  const d = new Date(iso.endsWith("Z") ? iso : `${iso}Z`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString([], { hour12: false });
}

export function PoliciesView({ freezeWindows, auditEvents, onRefreshAll }: PoliciesViewProps) {
  const [name, setName] = useState("");
  const [environment, setEnvironment] = useState<"production" | "staging" | "all">("production");
  const [reason, setReason] = useState("");
  const [active, setActive] = useState(true);
  const [filterType, setFilterType] = useState("ALL");
  const [busy, setBusy] = useState(false);

  const handleToggleFreeze = async (freezeId: number) => {
    setBusy(true);
    try {
      await railwatchApi.toggleFreezeWindow(freezeId);
      await onRefreshAll();
    } finally {
      setBusy(false);
    }
  };

  const handleCreateFreeze = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !reason.trim()) return;
    setBusy(true);
    try {
      await railwatchApi.createFreezeWindow({
        name: name.trim(),
        environment,
        reason: reason.trim(),
        active,
        created_by: "sre-oncall",
      });
      setName("");
      setReason("");
      await onRefreshAll();
    } finally {
      setBusy(false);
    }
  };

  const filteredEvents = auditEvents.filter((evt) => {
    if (filterType === "ALL") return true;
    return evt.event_type === filterType;
  });

  const eventTypes = Array.from(new Set(auditEvents.map((e) => e.event_type)));

  return (
    <>
      <div>
        <h2 style={{ margin: 0, fontSize: 16, fontWeight: 700 }}>
          Policies, Freeze Windows &amp; Audit Trail
        </h2>
        <p style={{ margin: "2px 0 0", fontSize: 12, color: "var(--text-muted)" }}>
          Enforce production deployment freezes (HTTP 409 policy gate) and inspect immutable rollout &amp; SLO audit records.
        </p>
      </div>

      <div className="simulator-split">
        {/* Create Freeze Window */}
        <form className="panel" onSubmit={handleCreateFreeze}>
          <div className="panel-header">
            <div className="panel-title">
              <Plus size={15} color="var(--amber)" />
              New Freeze Window
            </div>
          </div>
          <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div>
              <label style={{ display: "block", fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
                WINDOW NAME
              </label>
              <input
                className="input"
                placeholder="e.g. Incident Response Lockdown"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
              />
            </div>

            <div>
              <label style={{ display: "block", fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
                TARGET ENVIRONMENT
              </label>
              <select
                className="select"
                value={environment}
                onChange={(e) => setEnvironment(e.target.value as "production" | "staging" | "all")}
              >
                <option value="production">production</option>
                <option value="staging">staging</option>
                <option value="all">all</option>
              </select>
            </div>

            <div>
              <label style={{ display: "block", fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
                POLICY REASON
              </label>
              <input
                className="input"
                placeholder="Peak load protection or change freeze"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                required
              />
            </div>

            <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, cursor: "pointer" }}>
              <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
              Activate immediately on creation
            </label>

            <button type="submit" className="btn btn-amber" disabled={busy}>
              <Lock size={14} />
              Create Freeze Policy
            </button>
          </div>
        </form>

        {/* Active / Configured Freeze Windows */}
        <div className="panel">
          <div className="panel-header">
            <div className="panel-title">
              <ShieldAlert size={15} color="var(--crimson)" />
              Deployment Freeze Windows
            </div>
            <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
              {freezeWindows.filter((w) => w.active).length} active
            </span>
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Policy Name</th>
                  <th>Scope</th>
                  <th>Status</th>
                  <th>Reason</th>
                  <th style={{ textAlign: "right" }}>Gate Control</th>
                </tr>
              </thead>
              <tbody>
                {freezeWindows.map((win) => (
                  <tr key={win.id}>
                    <td>
                      <div style={{ fontWeight: 700 }}>{win.name}</div>
                      <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                        by {win.created_by}
                      </div>
                    </td>
                    <td>
                      <span className={`badge ${win.environment === "production" ? "badge-amber" : "badge-sky"}`}>
                        {win.environment}
                      </span>
                    </td>
                    <td>
                      {win.active ? (
                        <span className="badge badge-crimson">BLOCKING</span>
                      ) : (
                        <span className="badge badge-emerald">OPEN</span>
                      )}
                    </td>
                    <td style={{ fontSize: 12, color: "var(--text-secondary)" }}>{win.reason}</td>
                    <td style={{ textAlign: "right" }}>
                      <button
                        type="button"
                        className={`btn ${win.active ? "btn-emerald" : "btn-crimson"}`}
                        disabled={busy}
                        onClick={() => handleToggleFreeze(win.id)}
                      >
                        {win.active ? <Unlock size={13} /> : <Lock size={13} />}
                        {win.active ? "Lift Freeze" : "Activate Freeze"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Policy & Rollout Audit Trail */}
      <div className="panel">
        <div className="panel-header" style={{ flexWrap: "wrap" }}>
          <div className="panel-title">
            <ShieldCheck size={15} color="var(--emerald)" />
            Immutable Policy &amp; Gate Audit Log
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            <button
              type="button"
              className={`btn ${filterType === "ALL" ? "btn-amber" : ""}`}
              onClick={() => setFilterType("ALL")}
            >
              ALL
            </button>
            {eventTypes.map((type) => (
              <button
                key={type}
                type="button"
                className={`btn ${filterType === type ? "btn-amber" : ""}`}
                onClick={() => setFilterType(type)}
              >
                {type}
              </button>
            ))}
          </div>
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Timestamp</th>
                <th>Event Type</th>
                <th>Service</th>
                <th>Actor</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {filteredEvents.map((evt) => (
                <tr key={evt.id}>
                  <td className="mono" style={{ fontSize: 11, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
                    {formatDateTime(evt.created_at)}
                  </td>
                  <td>
                    <span className={auditBadgeClass(evt.event_type)}>{evt.event_type}</span>
                  </td>
                  <td className="mono" style={{ fontSize: 12 }}>
                    {evt.service_name ?? "global"}
                  </td>
                  <td className="mono" style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                    {evt.actor}
                  </td>
                  <td style={{ fontSize: 12 }}>{evt.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
