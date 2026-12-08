// Building blocks of the Metrics dashboard.
import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import {
  EMPTY_SERIES,
  formatBytes,
  formatMs,
  type MetricsSnapshot,
  type SeriesSummary,
} from "../lib/metricsFormat";

export function KpiCard({ label, Icon, value, online, children }: {
  label: string;
  Icon: LucideIcon;
  value: ReactNode;
  online?: boolean;
  children: ReactNode;
}) {
  const tone = online ? "is-online" : "is-accent";
  return (
    <article className="metrics-card metrics-kpi-card">
      <div className="metrics-kpi-head">
        <span>{label}</span>
        <Icon size={18} className={`metrics-kpi-icon ${tone}`} />
      </div>
      <p className={`metrics-kpi-value ${online ? "is-online" : ""}`}>{value}</p>
      {children}
    </article>
  );
}

// [key, label, from client or server]
export type LatencyRow = [key: string, label: string, source: "client" | "server"];

export function LatencyCard({ title, accent, rows, snapshot }: {
  title: string;
  accent: "crypto" | "rtt" | "server";
  rows: LatencyRow[];
  snapshot: MetricsSnapshot;
}) {
  const series = rows.map(([key, label, source]): [string, string, SeriesSummary] => [
    key,
    label,
    (source === "server" ? snapshot.server_latencies_ms : snapshot.client_latencies_ms)[key] ?? EMPTY_SERIES,
  ]);
  const maxP95 = Math.max(1, ...series.map(([, , s]) => s.p95));

  return (
    <article className="metrics-card metrics-latency-card">
      <div className="metrics-card-header">
        <h2>{title}</h2>
        <span className="metrics-window-note">Last {snapshot.window_size} samples</span>
      </div>
      <div className="metrics-latency-list">
        {series.map(([key, label, s]) => (
          <div className="metrics-latency-row" key={key}>
            <div className="metrics-latency-top">
              <span className="metrics-latency-label">{label}</span>
              <span className="metrics-latency-count">n={s.total_count}</span>
            </div>
            <div className="metrics-bar-track" aria-hidden="true">
              <div
                className={`metrics-bar-fill is-${accent}`}
                style={{ width: `${s.total_count ? Math.max(4, Math.min(100, (s.p95 / maxP95) * 100)) : 0}%` }}
              />
            </div>
            <dl className="metrics-stat-grid">
              {(["avg", "p50", "p95", "max"] as const).map((k) => (
                <div key={k}>
                  <dt>{k === "avg" ? "Avg" : k === "max" ? "Max" : k}</dt>
                  <dd>{formatMs(s[k])}</dd>
                </div>
              ))}
            </dl>
          </div>
        ))}
      </div>
    </article>
  );
}

export function PayloadCard({ snapshot }: { snapshot: MetricsSnapshot }) {
  const plain = snapshot.payload_bytes.plaintext_bytes ?? EMPTY_SERIES;
  const cipher = snapshot.payload_bytes.ciphertext_bytes ?? EMPTY_SERIES;
  const delta = plain.total_count && cipher.total_count ? Math.max(0, cipher.avg - plain.avg) : 0;
  const t = snapshot.throughput;
  const items: [string, number, ReactNode][] = [
    ["Avg Plaintext", plain.avg, `p95 ${formatBytes(plain.p95)} · n=${plain.total_count}`],
    ["Avg Ciphertext", cipher.avg, `p95 ${formatBytes(cipher.p95)} · n=${cipher.total_count}`],
    ["Avg Size Delta", delta, `Tag +16B · WS total ${formatBytes(t.ws_bytes_in_total + t.ws_bytes_out_total)}`],
  ];

  return (
    <article className="metrics-card">
      <div className="metrics-card-header">
        <h2>E2EE Payload Sizes</h2>
        <span className="metrics-window-note">ChaCha20-Poly1305 (+16B tag)</span>
      </div>
      <div className="metrics-payload-grid">
        {items.map(([label, value, note]) => (
          <div className="metrics-payload-item" key={label}>
            <span className="metrics-payload-label">{label}</span>
            <strong>{formatBytes(value)}</strong>
            <small>{note}</small>
          </div>
        ))}
      </div>
    </article>
  );
}

export function RoutesTable({ routes }: { routes: MetricsSnapshot["http"]["routes"] }) {
  const sorted = Object.entries(routes).sort(([, a], [, b]) => b.count - a.count);
  return (
    <article className="metrics-card metrics-routes-card">
      <div className="metrics-card-header">
        <h2>HTTP Route Breakdown</h2>
        <span className="metrics-window-note">Excludes /api/metrics* polling</span>
      </div>
      {sorted.length === 0 ? (
        <p className="metrics-table-empty">No application HTTP requests recorded yet since last reset.</p>
      ) : (
        <div className="metrics-table-wrap">
          <table className="metrics-table">
            <thead>
              <tr>
                {["Route", "Reqs", "Errors", "Avg", "p50", "p95", "Bytes Out"].map((h) => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sorted.map(([route, r]) => (
                <tr key={route}>
                  <td className="metrics-route-cell">{route}</td>
                  <td>{r.count}</td>
                  <td className={r.errors > 0 ? "metrics-error-cell" : ""}>{r.errors}</td>
                  <td>{formatMs(r.latency_ms.avg)}</td>
                  <td>{formatMs(r.latency_ms.p50)}</td>
                  <td>{formatMs(r.latency_ms.p95)}</td>
                  <td>{formatBytes(r.bytes_out_total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </article>
  );
}
