// Open live dashboard: polls GET /api/metrics every 1.5s (no reload needed),
// with pause, reset and JSON/CSV export.
import { useEffect, useRef, useState } from "react";
import { Activity, Download, FileJson, Globe, Pause, Play, RotateCcw, Users, Wifi } from "lucide-react";
import { KpiCard, LatencyCard, PayloadCard, RoutesTable, type LatencyRow } from "../components/metrics";
import {
  buildMetricsCsv,
  formatBytes,
  formatRate,
  formatUptime,
  isMetricsSnapshot,
  type MetricsSnapshot,
} from "../lib/metricsFormat";
import "../styles/metrics.css";

const POLL_MS = 1_500;

const CRYPTO: LatencyRow[] = [
  ["encrypt_ms", "Encrypt (ChaCha20-Poly1305)", "client"],
  ["decrypt_ms", "Decrypt (ChaCha20-Poly1305)", "client"],
];
const RTT: LatencyRow[] = [
  ["http_rtt_ms", "HTTP Request RTT", "client"],
  ["ws_ping_rtt_ms", "WebSocket Ping RTT", "client"],
  ["server_ack_ms", "Server Storage ACK RTT", "client"],
  ["delivery_ack_ms", "Recipient Delivery RTT", "client"],
];
const SERVER: LatencyRow[] = [
  ["db_handle_ms", "PostgreSQL Handler", "server"],
  ["ws_send_ms", "WebSocket Frame Send", "server"],
  ["http_request_ms", "HTTP App Handler", "server"],
];

const perSec = (b: number) => `${formatBytes(b)}/s`;
const errorText = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

function download(snapshot: MetricsSnapshot, ext: "json" | "csv") {
  const body = ext === "json" ? JSON.stringify(snapshot, null, 2) : buildMetricsCsv(snapshot);
  const type = ext === "json" ? "application/json" : "text/csv;charset=utf-8";
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([body], { type }));
  a.download = `metrics-snapshot-${snapshot.timestamp.replace(/[:.]/g, "-")}.${ext}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export default function Metrics() {
  const [snapshot, setSnapshot] = useState<MetricsSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [updatedAt, setUpdatedAt] = useState("--:--:--");
  const [version, setVersion] = useState(0);
  const resettingRef = useRef(false);

  function show(snap: MetricsSnapshot) {
    setSnapshot(snap);
    setError(null);
    setUpdatedAt(new Date().toLocaleTimeString());
  }

  useEffect(() => {
    if (paused) return;
    let ctrl: AbortController | null = null; // non-null while a request is in flight
    const poll = async () => {
      if (ctrl || resettingRef.current) return;
      const mine = (ctrl = new AbortController());
      try {
        const res = await fetch("/api/metrics", { signal: mine.signal, cache: "no-store" });
        if (!res.ok) throw new Error(`Metrics request failed (HTTP ${res.status}).`);
        const raw: unknown = await res.json();
        if (!isMetricsSnapshot(raw)) throw new Error("Received invalid metrics snapshot format.");
        if (!mine.signal.aborted) show(raw);
      } catch (e) {
        if (!mine.signal.aborted) setError(errorText(e, "Unable to reach /api/metrics."));
      } finally {
        if (ctrl === mine) ctrl = null;
      }
    };
    void poll();
    const id = setInterval(poll, POLL_MS);
    return () => {
      clearInterval(id);
      ctrl?.abort();
    };
  }, [paused, version]);

  async function reset() {
    resettingRef.current = true;
    setResetting(true);
    try {
      const res = await fetch("/api/metrics/reset", { method: "POST" });
      if (!res.ok) throw new Error(`Reset failed (HTTP ${res.status}).`);
      const { snapshot: snap } = (await res.json()) as { snapshot?: unknown };
      if (isMetricsSnapshot(snap)) show(snap);
      else setVersion((v) => v + 1);
    } catch (e) {
      setError(errorText(e, "Could not reset metrics."));
    } finally {
      resettingRef.current = false;
      setResetting(false);
    }
  }

  function resume() {
    setPaused(false);
    setError(null);
    setVersion((v) => v + 1);
  }

  const t = snapshot?.throughput;
  const badge = paused ? ["is-paused", "Paused"] : error ? ["is-warn", "Reconnecting"] : ["is-live", `Live · ${POLL_MS / 1000}s`];

  return (
    <main className="metrics-page">
      <header className="metrics-header">
        <div className="metrics-title-block">
          <div className="metrics-title-row">
            <h1>Server Live Metrics</h1>
            <span className={`metrics-live-badge ${badge[0]}`} role="status">
              <span className="metrics-live-dot" aria-hidden="true" />
              {badge[1]}
            </span>
          </div>
          <p className="metrics-subtitle">
            {snapshot
              ? `Uptime ${formatUptime(snapshot.uptime_sec)} · Rolling ${snapshot.throughput_window_sec}s rate · Updated ${updatedAt}`
              : "Polling /api/metrics automatically without reload"}
          </p>
        </div>

        <div className="metrics-actions">
          <button className="metrics-btn metrics-btn-secondary" type="button" onClick={() => setPaused((p) => !p)}>
            {paused ? <Play size={16} /> : <Pause size={16} />}
            {paused ? "Resume" : "Pause"}
          </button>
          <button className="metrics-btn metrics-btn-secondary" type="button" onClick={reset} disabled={resetting}>
            <RotateCcw size={16} />
            {resetting ? "Resetting…" : "Reset Metrics"}
          </button>
          <button className="metrics-btn metrics-btn-primary" type="button" onClick={() => snapshot && download(snapshot, "json")} disabled={!snapshot}>
            <FileJson size={16} />
            Export JSON
          </button>
          <button className="metrics-btn metrics-btn-primary" type="button" onClick={() => snapshot && download(snapshot, "csv")} disabled={!snapshot}>
            <Download size={16} />
            Export CSV
          </button>
        </div>
      </header>

      {error && snapshot && (
        <div className="metrics-banner is-warning" role="alert">
          <span>
            {error} Showing last valid snapshot — retrying every {POLL_MS / 1000}s.
          </span>
        </div>
      )}

      {!snapshot || !t ? (
        <section className="metrics-empty-state" role={error ? "alert" : "status"}>
          {paused || error ? (
            <>
              <p>{error ?? "Polling paused. Click Resume to fetch live server telemetry."}</p>
              <button className="metrics-btn metrics-btn-primary" type="button" onClick={resume}>
                {error ? "Retry" : "Resume"}
              </button>
            </>
          ) : (
            <>
              <span className="metrics-spinner" aria-hidden="true" />
              <p>Connecting to live server telemetry…</p>
            </>
          )}
        </section>
      ) : (
        <>
          <section className="metrics-kpi-grid" aria-label="Key live gauges">
            <KpiCard label="Active Connections" Icon={Users} value={snapshot.connections.active} online>
              <p className="metrics-kpi-sub">Peak concurrent: {snapshot.connections.peak}</p>
            </KpiCard>
            <KpiCard label="WS Message Rate" Icon={Activity} value={formatRate(t.total_msgs_per_sec, "msgs/s")}>
              <p className="metrics-kpi-sub">
                In {t.msgs_in_per_sec.toFixed(1)}/s · Out {t.msgs_out_per_sec.toFixed(1)}/s · Total{" "}
                {t.ws_messages_in_total + t.ws_messages_out_total}
              </p>
            </KpiCard>
            <KpiCard label="WS Bandwidth" Icon={Wifi} value={perSec(t.total_bytes_per_sec)}>
              <p className="metrics-kpi-sub">
                In {perSec(t.bytes_in_per_sec)} · Out {perSec(t.bytes_out_per_sec)}
              </p>
            </KpiCard>
            <KpiCard label="HTTP Requests" Icon={Globe} value={snapshot.http.requests_total}>
              <div className="metrics-status-pills">
                <span>Out {formatBytes(snapshot.http.bytes_out_total)}</span>
                {Object.entries(snapshot.http.status_counts)
                  .sort(([a], [b]) => a.localeCompare(b))
                  .map(([code, count]) => (
                    <span key={code} className={`metrics-status-pill ${Number(code) >= 400 ? "is-error" : "is-ok"}`}>
                      {code}: {count}
                    </span>
                  ))}
              </div>
            </KpiCard>
          </section>

          <section className="metrics-latency-grid" aria-label="Latency breakdown">
            <LatencyCard title="E2E Cryptography (Client)" accent="crypto" rows={CRYPTO} snapshot={snapshot} />
            <LatencyCard title="Network & Protocol RTT (Client)" accent="rtt" rows={RTT} snapshot={snapshot} />
            <LatencyCard title="Server Handling" accent="server" rows={SERVER} snapshot={snapshot} />
          </section>

          <section className="metrics-bottom-grid">
            <PayloadCard snapshot={snapshot} />
            <RoutesTable routes={snapshot.http.routes} />
          </section>
        </>
      )}
    </main>
  );
}
