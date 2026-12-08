// Types + formatting for the /api/metrics snapshot shown on the Metrics page.
export interface SeriesSummary {
  count: number;
  total_count: number;
  avg: number;
  p50: number;
  p95: number;
  min: number;
  max: number;
}

type SeriesMap = Record<string, SeriesSummary>;

export interface MetricsSnapshot {
  window_size: number;
  throughput_window_sec: number;
  uptime_sec: number;
  timestamp: string;
  connections: { active: number; peak: number };
  throughput: {
    msgs_in_per_sec: number;
    msgs_out_per_sec: number;
    total_msgs_per_sec: number;
    bytes_in_per_sec: number;
    bytes_out_per_sec: number;
    total_bytes_per_sec: number;
    ws_messages_in_total: number;
    ws_messages_out_total: number;
    ws_bytes_in_total: number;
    ws_bytes_out_total: number;
  };
  server_latencies_ms: SeriesMap;
  client_latencies_ms: SeriesMap;
  payload_bytes: SeriesMap;
  http: {
    requests_total: number;
    bytes_out_total: number;
    status_counts: Record<string, number>;
    routes: Record<string, { count: number; errors: number; bytes_out_total: number; latency_ms: SeriesSummary }>;
  };
}

export const EMPTY_SERIES: SeriesSummary = { count: 0, total_count: 0, avg: 0, p50: 0, p95: 0, min: 0, max: 0 };

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

// Shape check so a bad response never crashes the dashboard.
export function isMetricsSnapshot(v: unknown): v is MetricsSnapshot {
  return (
    isObj(v) &&
    typeof v.timestamp === "string" &&
    ["connections", "throughput", "server_latencies_ms", "client_latencies_ms", "payload_bytes"].every((k) => isObj(v[k])) &&
    isObj(v.http) &&
    isObj(v.http.status_counts) &&
    isObj(v.http.routes)
  );
}

const ok = (n: number) => Number.isFinite(n) && n > 0;

export const formatMs = (v: number) => (ok(v) ? `${v.toFixed(v >= 100 ? 1 : 2)} ms` : "0.00 ms");
export const formatRate = (v: number, unit: string) => (ok(v) ? `${v.toFixed(v >= 10 ? 1 : 2)} ${unit}` : `0.0 ${unit}`);

export function formatBytes(b: number): string {
  if (!ok(b)) return "0 B";
  if (b < 1024) return `${Math.round(b)} B`;
  return b < 1024 ** 2 ? `${(b / 1024).toFixed(2)} KB` : `${(b / 1024 ** 2).toFixed(2)} MB`;
}

export function formatUptime(sec: number): string {
  if (!ok(sec)) return "0s";
  const s = Math.floor(sec);
  const [h, m, r] = [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60];
  const pad = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}h ${pad(m)}m` : m ? `${m}m ${pad(r)}s` : `${r}s`;
}

// ---------- CSV export ----------
type Cell = string | number;
const cell = (v: Cell) => (/[",\r\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
const row = (cells: Cell[]) => cells.map(cell).join(",");
const seriesCells = (s: SeriesSummary): Cell[] => [s.count, s.total_count, s.avg, s.p50, s.p95, s.min, s.max];

export function buildMetricsCsv(s: MetricsSnapshot): string {
  const t = s.throughput;
  const msgs = t.ws_messages_in_total + t.ws_messages_out_total;
  const bytes = t.ws_bytes_in_total + t.ws_bytes_out_total;
  // [metric, total, rate, unit]
  const rates: [string, number, number, string][] = [
    ["msgs_in_per_sec", t.ws_messages_in_total, t.msgs_in_per_sec, "msgs/sec"],
    ["msgs_out_per_sec", t.ws_messages_out_total, t.msgs_out_per_sec, "msgs/sec"],
    ["total_msgs_per_sec", msgs, t.total_msgs_per_sec, "msgs/sec"],
    ["bytes_in_per_sec", t.ws_bytes_in_total, t.bytes_in_per_sec, "bytes/sec"],
    ["bytes_out_per_sec", t.ws_bytes_out_total, t.bytes_out_per_sec, "bytes/sec"],
    ["total_bytes_per_sec", bytes, t.total_bytes_per_sec, "bytes/sec"],
  ];
  const groups: [string, SeriesMap, string][] = [
    ["server_latency", s.server_latencies_ms, "ms"],
    ["client_latency", s.client_latencies_ms, "ms"],
    ["payload_bytes", s.payload_bytes, "bytes"],
  ];
  const { active, peak } = s.connections;

  return [
    row(["category", "metric", "count", "total_count", "avg", "p50", "p95", "min", "max", "unit_or_notes"]),
    row(["connections", "active", active, active, active, "", "", "", peak, "clients"]),
    row(["connections", "peak", peak, peak, peak, "", "", "", peak, "clients"]),
    ...rates.map(([name, total, rate, unit]) => row(["throughput", name, total, total, rate, "", "", "", "", unit])),
    ...groups.flatMap(([cat, map, unit]) =>
      Object.entries(map).map(([name, sum]) => row([cat, name, ...seriesCells(sum), unit])),
    ),
    row(["http_summary", "requests_total", s.http.requests_total, s.http.requests_total, "", "", "", "", "", JSON.stringify(s.http.status_counts)]),
    row(["http_summary", "bytes_out_total", s.http.bytes_out_total, s.http.bytes_out_total, "", "", "", "", "", "bytes"]),
    ...Object.entries(s.http.routes).map(([route, r]) => {
      const l = r.latency_ms;
      return row(["http_route", route, l.count, r.count, l.avg, l.p50, l.p95, l.min, l.max, `errors=${r.errors};bytes_out=${r.bytes_out_total}`]);
    }),
  ].join("\r\n");
}
