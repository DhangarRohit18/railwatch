import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, Gauge, Lock, Radar, ShieldAlert } from "lucide-react";
import { railwatchApi } from "./api";
import { CanarySimulatorView } from "./components/CanarySimulatorView";
import { DoraFleetView } from "./components/DoraFleetView";
import { PoliciesView } from "./components/PoliciesView";
import type {
  DORAMetrics,
  FreezeWindowItem,
  IncidentItem,
  PolicyAuditEvent,
  RolloutItem,
  SSEEventEnvelope,
  ServiceItem,
} from "./types";

type TabId = "command" | "canary" | "policies";

export function App() {
  const [activeTab, setActiveTab] = useState<TabId>("command");
  const [envFilter, setEnvFilter] = useState<string>("all");
  const [services, setServices] = useState<ServiceItem[]>([]);
  const [rollouts, setRollouts] = useState<RolloutItem[]>([]);
  const [dora, setDora] = useState<DORAMetrics | null>(null);
  const [freezeWindows, setFreezeWindows] = useState<FreezeWindowItem[]>([]);
  const [incidents, setIncidents] = useState<IncidentItem[]>([]);
  const [auditEvents, setAuditEvents] = useState<PolicyAuditEvent[]>([]);
  const [sseEvents, setSseEvents] = useState<SSEEventEnvelope[]>([]);
  const [streamStatus, setStreamStatus] = useState<"connected" | "reconnecting">("reconnecting");
  const [selectedServiceId, setSelectedServiceId] = useState<number>(1);
  const [selectedRolloutId, setSelectedRolloutId] = useState<number | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [svcList, rolloutList, doraData, freezes, incidentList, audits] = await Promise.all([
        railwatchApi.getServices(envFilter),
        railwatchApi.getRollouts(),
        railwatchApi.getDoraMetrics(envFilter, 30),
        railwatchApi.getFreezeWindows(),
        railwatchApi.getIncidents(),
        railwatchApi.getAuditEvents(60),
      ]);
      setServices(svcList);
      setRollouts(rolloutList);
      setDora(doraData);
      setFreezeWindows(freezes);
      setIncidents(incidentList);
      setAuditEvents(audits);
      setErrorMsg(null);

      setSelectedServiceId((prev) =>
        svcList.length > 0 && !svcList.some((s) => s.id === prev) ? svcList[0].id : prev,
      );
      setSelectedRolloutId((prev) => {
        if (prev !== null || rolloutList.length === 0) return prev;
        const active = rolloutList.find((r) => r.status.startsWith("CANARY_")) ?? rolloutList[0];
        return active.id;
      });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to connect to Railwatch API");
    }
  }, [envFilter]);

  const loadAllRef = useRef(loadAll);
  useEffect(() => {
    loadAllRef.current = loadAll;
  }, [loadAll]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    const source = new EventSource("/api/v1/stream");
    source.onopen = () => {
      setStreamStatus("connected");
    };
    source.onmessage = (msg) => {
      try {
        const envelope = JSON.parse(msg.data) as SSEEventEnvelope;
        if (envelope.event_type === "heartbeat") return;
        setSseEvents((prev) => [envelope, ...prev].slice(0, 45));
        if (envelope.event_type !== "connected") {
          void loadAllRef.current();
        }
      } catch {
        // ignore malformed frames
      }
    };
    source.onerror = () => {
      setStreamStatus("reconnecting");
    };
    return () => {
      source.close();
    };
  }, []);

  const activeFreezes = freezeWindows.filter((w) => w.active);

  const handleInspectService = (serviceId: number) => {
    setSelectedServiceId(serviceId);
    const matchingRollout = rollouts.find((r) => r.service_id === serviceId);
    if (matchingRollout) {
      setSelectedRolloutId(matchingRollout.id);
    }
    setActiveTab("canary");
  };

  const handleResolveIncident = async (incidentId: number) => {
    await railwatchApi.resolveIncident(incidentId);
    await loadAll();
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">
            <Radar size={18} />
          </div>
          <div className="brand-title">
            <strong>Railwatch</strong>
            <span>CANARY // SLO GATE // DORA</span>
          </div>
        </div>

        <nav className="nav-tabs" aria-label="Control plane sections">
          <button
            type="button"
            className={`nav-tab ${activeTab === "command" ? "active" : ""}`}
            onClick={() => setActiveTab("command")}
          >
            <Gauge size={15} />
            DORA &amp; Fleet Command
          </button>
          <button
            type="button"
            className={`nav-tab ${activeTab === "canary" ? "active" : ""}`}
            onClick={() => setActiveTab("canary")}
          >
            <Activity size={15} />
            Canary Rollouts &amp; Simulator
          </button>
          <button
            type="button"
            className={`nav-tab ${activeTab === "policies" ? "active" : ""}`}
            onClick={() => setActiveTab("policies")}
          >
            <Lock size={15} />
            Policies &amp; Freeze Windows
          </button>
        </nav>

        <div className="status-cluster">
          {activeFreezes.length > 0 && (
            <button
              type="button"
              className="freeze-banner-pill"
              onClick={() => setActiveTab("policies")}
            >
              <ShieldAlert size={13} />
              FREEZE ACTIVE ({activeFreezes.map((f) => f.environment).join(", ")})
            </button>
          )}

          <a
            href="/metrics"
            target="_blank"
            rel="noreferrer"
            className="live-pill"
            style={{ textDecoration: "none" }}
          >
            /metrics
          </a>

          <div className="live-pill">
            <span className={`live-dot ${streamStatus}`} />
            {streamStatus === "connected" ? "SSE LIVE" : "SYNCING"}
          </div>
        </div>
      </header>

      <main className="main-content">
        {errorMsg && (
          <div className="alert-box alert-crimson">
            <span>Control plane API unreachable: {errorMsg}</span>
            <button type="button" className="btn" onClick={() => void loadAll()}>
              Retry
            </button>
          </div>
        )}

        {activeTab === "command" && (
          <DoraFleetView
            dora={dora}
            services={services}
            incidents={incidents}
            events={sseEvents}
            envFilter={envFilter}
            onEnvFilterChange={setEnvFilter}
            onInspectService={handleInspectService}
            onTriggerCanaryForService={handleInspectService}
            onResolveIncident={handleResolveIncident}
          />
        )}

        {activeTab === "canary" && (
          <CanarySimulatorView
            services={services}
            rollouts={rollouts}
            selectedServiceId={selectedServiceId}
            selectedRolloutId={selectedRolloutId}
            onSelectService={setSelectedServiceId}
            onSelectRollout={setSelectedRolloutId}
            onRefreshAll={loadAll}
          />
        )}

        {activeTab === "policies" && (
          <PoliciesView
            freezeWindows={freezeWindows}
            auditEvents={auditEvents}
            onRefreshAll={loadAll}
          />
        )}
      </main>
    </div>
  );
}

export default App;
