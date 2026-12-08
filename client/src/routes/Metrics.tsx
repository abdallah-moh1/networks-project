import { useEffect, useRef, useState } from "react";
import {
  Activity,
  Download,
  FileJson,
  Globe,
  Pause,
  Play,
  RotateCcw,
  Users,
  Wifi,
} from "lucide-react";
import {
  buildMetricsCsv,
  formatBytes,
  formatBytesPerSec,
  formatMs,
  formatRate,
  formatUptime,
  isMetricsSnapshot,
  MetricsSnapshot,
  SeriesSummary,
} from "../lib/metricsFormat";
import "./styles/metrics.css";

const POLL_INTERVAL_MS = 1_500;

interface MetricRowConfig {
  key: string;
  label: string;
  source: "server" | "client";
}

const CRYPTO_ROWS: MetricRowConfig[] = [
  { key: "encrypt_ms", label: "Encrypt (ChaCha20-Poly1305)", source: "client" },
  { key: "decrypt_ms", label: "Decrypt (ChaCha20-Poly1305)", source: "client" },
];

const NETWORK_RTT_ROWS: MetricRowConfig[] = [
  { key: "http_rtt_ms", label: "HTTP Request RTT", source: "client" },
  { key: "ws_ping_rtt_ms", label: "WebSocket Ping RTT", source: "client" },
  { key: "server_ack_ms", label: "Server Storage ACK RTT", source: "client" },
  {
    key: "delivery_ack_ms",
    label: "Recipient Delivery RTT",
    source: "client",
  },
];

const SERVER_ROWS: MetricRowConfig[] = [
  { key: "db_handle_ms", label: "PostgreSQL Handler", source: "server" },
  { key: "ws_send_ms", label: "WebSocket Frame Send", source: "server" },
  { key: "http_request_ms", label: "HTTP App Handler", source: "server" },
];

const EMPTY_SERIES: SeriesSummary = {
  count: 0,
  total_count: 0,
  avg: 0,
  p50: 0,
  p95: 0,
  min: 0,
  max: 0,
};

function readSeries(
  snapshot: MetricsSnapshot,
  config: MetricRowConfig,
): SeriesSummary {
  const map =
    config.source === "server"
      ? snapshot.server_latencies_ms
      : snapshot.client_latencies_ms;
  return map[config.key] ?? EMPTY_SERIES;
}

function triggerDownload(filename: string, mimeType: string, content: string) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function fileTimestamp(isoString: string): string {
  return isoString.replace(/[:.]/g, "-");
}

function LatencySection({
  title,
  accentClass,
  rows,
  snapshot,
}: {
  title: string;
  accentClass: "crypto" | "rtt" | "server";
  rows: MetricRowConfig[];
  snapshot: MetricsSnapshot;
}) {
  const seriesList = rows.map((cfg) => ({
    cfg,
    series: readSeries(snapshot, cfg),
  }));
  const maxP95 = Math.max(
    1,
    ...seriesList.map((entry) => entry.series.p95),
  );

  return (
    <article className="metrics-card metrics-latency-card">
      <div className="metrics-card-header">
        <h2>{title}</h2>
        <span className="metrics-window-note">
          Last {snapshot.window_size} samples
        </span>
      </div>

      <div className="metrics-latency-list">
        {seriesList.map(({ cfg, series }) => {
          const widthPct =
            series.total_count > 0
              ? Math.max(4, Math.min(100, (series.p95 / maxP95) * 100))
              : 0;
          return (
            <div className="metrics-latency-row" key={cfg.key}>
              <div className="metrics-latency-top">
                <span className="metrics-latency-label">{cfg.label}</span>
                <span className="metrics-latency-count">
                  n={series.total_count}
                </span>
              </div>

              <div className="metrics-bar-track" aria-hidden="true">
                <div
                  className={`metrics-bar-fill is-${accentClass}`}
                  style={{ width: `${widthPct}%` }}
                />
              </div>

              <dl className="metrics-stat-grid">
                <div>
                  <dt>Avg</dt>
                  <dd>{formatMs(series.avg)}</dd>
                </div>
                <div>
                  <dt>p50</dt>
                  <dd>{formatMs(series.p50)}</dd>
                </div>
                <div>
                  <dt>p95</dt>
                  <dd>{formatMs(series.p95)}</dd>
                </div>
                <div>
                  <dt>Max</dt>
                  <dd>{formatMs(series.max)}</dd>
                </div>
              </dl>
            </div>
          );
        })}
      </div>
    </article>
  );
}

export function Metrics() {
  const [snapshot, setSnapshot] = useState<MetricsSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [lastUpdatedLabel, setLastUpdatedLabel] = useState<string>("--:--:--");
  const pollGenRef = useRef(0);
  const pollAbortRef = useRef<AbortController | null>(null);
  const resettingRef = useRef(false);

  useEffect(() => {
    if (paused) return;

    let disposed = false;
    let inFlight = false;

    const poll = () => {
      if (inFlight || disposed || resettingRef.current) return;
      inFlight = true;

      const controller = new AbortController();
      pollAbortRef.current = controller;
      const requestGen = ++pollGenRef.current;

      fetch("/api/metrics", {
        signal: controller.signal,
        cache: "no-store",
      })
        .then(async (response) => {
          if (!response.ok) {
            throw new Error(`Metrics request failed (HTTP ${response.status}).`);
          }
          const raw: unknown = await response.json();
          if (!isMetricsSnapshot(raw)) {
            throw new Error("Received invalid metrics snapshot format.");
          }
          return raw;
        })
        .then((raw) => {
          if (disposed || requestGen !== pollGenRef.current) return;
          setSnapshot(raw);
          setError(null);
          setLastUpdatedLabel(new Date().toLocaleTimeString());
        })
        .catch((reason: unknown) => {
          if (
            disposed ||
            requestGen !== pollGenRef.current ||
            (reason instanceof DOMException && reason.name === "AbortError")
          ) {
            return;
          }
          setError(
            reason instanceof Error
              ? reason.message
              : "Unable to reach /api/metrics.",
          );
        })
        .finally(() => {
          inFlight = false;
          if (!disposed && requestGen === pollGenRef.current) {
            setLoading(false);
          }
        });
    };

    poll();
    const intervalId = window.setInterval(poll, POLL_INTERVAL_MS);

    return () => {
      disposed = true;
      pollAbortRef.current?.abort();
      window.clearInterval(intervalId);
    };
  }, [paused, refreshKey]);

  async function handleReset() {
    if (resettingRef.current) return;
    resettingRef.current = true;
    setResetting(true);
    pollGenRef.current += 1;
    pollAbortRef.current?.abort();
    try {
      const response = await fetch("/api/metrics/reset", { method: "POST" });
      if (!response.ok) {
        throw new Error(`Reset failed (HTTP ${response.status}).`);
      }
      const body = (await response.json()) as { snapshot?: unknown };
      pollGenRef.current += 1;
      if (isMetricsSnapshot(body.snapshot)) {
        setSnapshot(body.snapshot);
        setLastUpdatedLabel(new Date().toLocaleTimeString());
      } else {
        setRefreshKey((key) => key + 1);
      }
      setError(null);
    } catch (reason: unknown) {
      setError(
        reason instanceof Error ? reason.message : "Could not reset metrics.",
      );
    } finally {
      resettingRef.current = false;
      setResetting(false);
    }
  }

  function handleExportJson() {
    if (!snapshot) return;
    triggerDownload(
      `metrics-snapshot-${fileTimestamp(snapshot.timestamp)}.json`,
      "application/json",
      JSON.stringify(snapshot, null, 2),
    );
  }

  function handleExportCsv() {
    if (!snapshot) return;
    triggerDownload(
      `metrics-snapshot-${fileTimestamp(snapshot.timestamp)}.csv`,
      "text/csv;charset=utf-8",
      buildMetricsCsv(snapshot),
    );
  }

  const plaintextSummary =
    snapshot?.payload_bytes.plaintext_bytes ?? EMPTY_SERIES;
  const ciphertextSummary =
    snapshot?.payload_bytes.ciphertext_bytes ?? EMPTY_SERIES;
  const encryptionOverheadBytes =
    plaintextSummary.total_count > 0 && ciphertextSummary.total_count > 0
      ? Math.max(0, ciphertextSummary.avg - plaintextSummary.avg)
      : 0;

  const sortedRoutes = snapshot
    ? Object.entries(snapshot.http.routes).sort(
        ([, a], [, b]) => b.count - a.count,
      )
    : [];

  const statusPills = snapshot
    ? Object.entries(snapshot.http.status_counts).sort(([a], [b]) =>
        a.localeCompare(b),
      )
    : [];

  return (
    <main className="metrics-page">
      <header className="metrics-header">
        <div className="metrics-title-block">
          <div className="metrics-title-row">
            <h1>Server Live Metrics</h1>
            <span
              className={`metrics-live-badge ${
                paused ? "is-paused" : error ? "is-warn" : "is-live"
              }`}
              role="status"
            >
              <span className="metrics-live-dot" aria-hidden="true" />
              {paused
                ? "Paused"
                : error
                  ? "Reconnecting"
                  : `Live · ${POLL_INTERVAL_MS / 1000}s`}
            </span>
          </div>
          <p className="metrics-subtitle">
            {snapshot
              ? `Uptime ${formatUptime(snapshot.uptime_sec)} · Rolling ${snapshot.throughput_window_sec}s rate · Updated ${lastUpdatedLabel}`
              : "Polling /api/metrics automatically without reload"}
          </p>
        </div>

        <div className="metrics-actions">
          <button
            className="metrics-btn metrics-btn-secondary"
            type="button"
            onClick={() => setPaused((p) => !p)}
          >
            {paused ? <Play size={16} /> : <Pause size={16} />}
            {paused ? "Resume" : "Pause"}
          </button>

          <button
            className="metrics-btn metrics-btn-secondary"
            type="button"
            onClick={() => void handleReset()}
            disabled={resetting}
          >
            <RotateCcw size={16} />
            {resetting ? "Resetting…" : "Reset Metrics"}
          </button>

          <button
            className="metrics-btn metrics-btn-primary"
            type="button"
            onClick={handleExportJson}
            disabled={!snapshot}
          >
            <FileJson size={16} />
            Export JSON
          </button>

          <button
            className="metrics-btn metrics-btn-primary"
            type="button"
            onClick={handleExportCsv}
            disabled={!snapshot}
          >
            <Download size={16} />
            Export CSV
          </button>
        </div>
      </header>

      {error && snapshot && (
        <div className="metrics-banner is-warning" role="alert">
          <span>
            {error} Showing last valid snapshot — retrying every{" "}
            {POLL_INTERVAL_MS / 1000}s.
          </span>
        </div>
      )}

      {paused && !snapshot ? (
        <section className="metrics-empty-state" role="status">
          <p>Polling paused. Click Resume to fetch live server telemetry.</p>
          <button
            className="metrics-btn metrics-btn-primary"
            type="button"
            onClick={() => {
              setPaused(false);
              setLoading(true);
              setError(null);
              setRefreshKey((key) => key + 1);
            }}
          >
            Resume
          </button>
        </section>
      ) : loading && !snapshot ? (
        <section className="metrics-empty-state" role="status">
          <span className="metrics-spinner" aria-hidden="true" />
          <p>Connecting to live server telemetry…</p>
        </section>
      ) : error && !snapshot ? (
        <section className="metrics-empty-state" role="alert">
          <p>{error}</p>
          <button
            className="metrics-btn metrics-btn-primary"
            type="button"
            onClick={() => {
              setPaused(false);
              setLoading(true);
              setError(null);
              setRefreshKey((key) => key + 1);
            }}
          >
            Retry
          </button>
        </section>
      ) : snapshot ? (
        <>
          <section className="metrics-kpi-grid" aria-label="Key live gauges">
            <article className="metrics-card metrics-kpi-card">
              <div className="metrics-kpi-head">
                <span>Active Connections</span>
                <Users size={18} className="metrics-kpi-icon is-online" />
              </div>
              <p className="metrics-kpi-value is-online">
                {snapshot.connections.active}
              </p>
              <p className="metrics-kpi-sub">
                Peak concurrent: {snapshot.connections.peak}
              </p>
            </article>

            <article className="metrics-card metrics-kpi-card">
              <div className="metrics-kpi-head">
                <span>WS Message Rate</span>
                <Activity size={18} className="metrics-kpi-icon is-accent" />
              </div>
              <p className="metrics-kpi-value">
                {formatRate(snapshot.throughput.total_msgs_per_sec, "msgs/s")}
              </p>
              <p className="metrics-kpi-sub">
                In {snapshot.throughput.msgs_in_per_sec.toFixed(1)}/s · Out{" "}
                {snapshot.throughput.msgs_out_per_sec.toFixed(1)}/s · Total{" "}
                {snapshot.throughput.ws_messages_in_total +
                  snapshot.throughput.ws_messages_out_total}
              </p>
            </article>

            <article className="metrics-card metrics-kpi-card">
              <div className="metrics-kpi-head">
                <span>WS Bandwidth</span>
                <Wifi size={18} className="metrics-kpi-icon is-accent" />
              </div>
              <p className="metrics-kpi-value">
                {formatBytesPerSec(snapshot.throughput.total_bytes_per_sec)}
              </p>
              <p className="metrics-kpi-sub">
                In {formatBytesPerSec(snapshot.throughput.bytes_in_per_sec)} ·
                Out {formatBytesPerSec(snapshot.throughput.bytes_out_per_sec)}
              </p>
            </article>

            <article className="metrics-card metrics-kpi-card">
              <div className="metrics-kpi-head">
                <span>HTTP Requests</span>
                <Globe size={18} className="metrics-kpi-icon is-accent" />
              </div>
              <p className="metrics-kpi-value">
                {snapshot.http.requests_total}
              </p>
              <div className="metrics-status-pills">
                <span>Out {formatBytes(snapshot.http.bytes_out_total)}</span>
                {statusPills.map(([code, count]) => (
                  <span
                    className={`metrics-status-pill ${
                      Number(code) >= 400 ? "is-error" : "is-ok"
                    }`}
                    key={code}
                  >
                    {code}: {count}
                  </span>
                ))}
              </div>
            </article>
          </section>

          <section
            className="metrics-latency-grid"
            aria-label="Latency breakdown"
          >
            <LatencySection
              title="E2E Cryptography (Client)"
              accentClass="crypto"
              rows={CRYPTO_ROWS}
              snapshot={snapshot}
            />
            <LatencySection
              title="Network & Protocol RTT (Client)"
              accentClass="rtt"
              rows={NETWORK_RTT_ROWS}
              snapshot={snapshot}
            />
            <LatencySection
              title="Server Handling"
              accentClass="server"
              rows={SERVER_ROWS}
              snapshot={snapshot}
            />
          </section>

          <section className="metrics-bottom-grid">
            <article className="metrics-card">
              <div className="metrics-card-header">
                <h2>E2EE Payload Sizes</h2>
                <span className="metrics-window-note">
                  ChaCha20-Poly1305 (+16B tag)
                </span>
              </div>
              <div className="metrics-payload-grid">
                <div className="metrics-payload-item">
                  <span className="metrics-payload-label">Avg Plaintext</span>
                  <strong>{formatBytes(plaintextSummary.avg)}</strong>
                  <small>
                    p95 {formatBytes(plaintextSummary.p95)} · n=
                    {plaintextSummary.total_count}
                  </small>
                </div>
                <div className="metrics-payload-item">
                  <span className="metrics-payload-label">Avg Ciphertext</span>
                  <strong>{formatBytes(ciphertextSummary.avg)}</strong>
                  <small>
                    p95 {formatBytes(ciphertextSummary.p95)} · n=
                    {ciphertextSummary.total_count}
                  </small>
                </div>
                <div className="metrics-payload-item">
                  <span className="metrics-payload-label">Avg Size Delta</span>
                  <strong>{formatBytes(encryptionOverheadBytes)}</strong>
                  <small>
                    Tag +16B · WS total{" "}
                    {formatBytes(
                      snapshot.throughput.ws_bytes_in_total +
                        snapshot.throughput.ws_bytes_out_total,
                    )}
                  </small>
                </div>
              </div>
            </article>

            <article className="metrics-card metrics-routes-card">
              <div className="metrics-card-header">
                <h2>HTTP Route Breakdown</h2>
                <span className="metrics-window-note">
                  Excludes /api/metrics* polling
                </span>
              </div>

              {sortedRoutes.length === 0 ? (
                <p className="metrics-table-empty">
                  No application HTTP requests recorded yet since last reset.
                </p>
              ) : (
                <div className="metrics-table-wrap">
                  <table className="metrics-table">
                    <thead>
                      <tr>
                        <th>Route</th>
                        <th>Reqs</th>
                        <th>Errors</th>
                        <th>Avg</th>
                        <th>p50</th>
                        <th>p95</th>
                        <th>Bytes Out</th>
                      </tr>
                    </thead>
                    <tbody>
                      {sortedRoutes.map(([route, stats]) => (
                        <tr key={route}>
                          <td className="metrics-route-cell">{route}</td>
                          <td>{stats.count}</td>
                          <td
                            className={
                              stats.errors > 0 ? "metrics-error-cell" : ""
                            }
                          >
                            {stats.errors}
                          </td>
                          <td>{formatMs(stats.latency_ms.avg)}</td>
                          <td>{formatMs(stats.latency_ms.p50)}</td>
                          <td>{formatMs(stats.latency_ms.p95)}</td>
                          <td>{formatBytes(stats.bytes_out_total)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </article>
          </section>
        </>
      ) : null}
    </main>
  );
}
