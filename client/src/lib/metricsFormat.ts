export interface SeriesSummary {
  count: number;
  total_count: number;
  avg: number;
  p50: number;
  p95: number;
  min: number;
  max: number;
}

export interface HttpRouteSummary {
  count: number;
  errors: number;
  bytes_out_total: number;
  latency_ms: SeriesSummary;
}

export interface MetricsSnapshot {
  window_size: number;
  throughput_window_sec: number;
  uptime_sec: number;
  timestamp: string;
  connections: {
    active: number;
    peak: number;
  };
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
  server_latencies_ms: Record<string, SeriesSummary>;
  client_latencies_ms: Record<string, SeriesSummary>;
  payload_bytes: Record<string, SeriesSummary>;
  http: {
    requests_total: number;
    bytes_out_total: number;
    status_counts: Record<string, number>;
    routes: Record<string, HttpRouteSummary>;
  };
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isSeriesSummary(value: unknown): value is SeriesSummary {
  if (!isObjectRecord(value)) return false;
  return (
    isFiniteNumber(value.count) &&
    isFiniteNumber(value.total_count) &&
    isFiniteNumber(value.avg) &&
    isFiniteNumber(value.p50) &&
    isFiniteNumber(value.p95) &&
    isFiniteNumber(value.min) &&
    isFiniteNumber(value.max)
  );
}

function isSeriesMap(value: unknown): value is Record<string, SeriesSummary> {
  if (!isObjectRecord(value)) return false;
  return Object.values(value).every(isSeriesSummary);
}

export function isMetricsSnapshot(value: unknown): value is MetricsSnapshot {
  if (!isObjectRecord(value)) return false;

  const {
    window_size,
    throughput_window_sec,
    uptime_sec,
    timestamp,
    connections,
    throughput,
    server_latencies_ms,
    client_latencies_ms,
    payload_bytes,
    http,
  } = value;

  if (
    !isFiniteNumber(window_size) ||
    !isFiniteNumber(throughput_window_sec) ||
    !isFiniteNumber(uptime_sec) ||
    typeof timestamp !== "string"
  ) {
    return false;
  }

  if (
    !isObjectRecord(connections) ||
    !isFiniteNumber(connections.active) ||
    !isFiniteNumber(connections.peak)
  ) {
    return false;
  }

  if (
    !isObjectRecord(throughput) ||
    !isFiniteNumber(throughput.msgs_in_per_sec) ||
    !isFiniteNumber(throughput.msgs_out_per_sec) ||
    !isFiniteNumber(throughput.total_msgs_per_sec) ||
    !isFiniteNumber(throughput.bytes_in_per_sec) ||
    !isFiniteNumber(throughput.bytes_out_per_sec) ||
    !isFiniteNumber(throughput.total_bytes_per_sec) ||
    !isFiniteNumber(throughput.ws_messages_in_total) ||
    !isFiniteNumber(throughput.ws_messages_out_total) ||
    !isFiniteNumber(throughput.ws_bytes_in_total) ||
    !isFiniteNumber(throughput.ws_bytes_out_total)
  ) {
    return false;
  }

  if (
    !isSeriesMap(server_latencies_ms) ||
    !isSeriesMap(client_latencies_ms) ||
    !isSeriesMap(payload_bytes)
  ) {
    return false;
  }

  if (
    !isObjectRecord(http) ||
    !isFiniteNumber(http.requests_total) ||
    !isFiniteNumber(http.bytes_out_total) ||
    !isObjectRecord(http.status_counts) ||
    !isObjectRecord(http.routes)
  ) {
    return false;
  }

  return (
    Object.values(http.status_counts).every(isFiniteNumber) &&
    Object.values(http.routes).every(
      (route) =>
        isObjectRecord(route) &&
        isFiniteNumber(route.count) &&
        isFiniteNumber(route.errors) &&
        isFiniteNumber(route.bytes_out_total) &&
        isSeriesSummary(route.latency_ms),
    )
  );
}

export function formatMs(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0.00 ms";
  if (value >= 100) return `${value.toFixed(1)} ms`;
  return `${value.toFixed(2)} ms`;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(2)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatBytesPerSec(bytesPerSec: number): string {
  return `${formatBytes(bytesPerSec)}/s`;
}

export function formatRate(rate: number, unit: string): string {
  if (!Number.isFinite(rate) || rate <= 0) return `0.0 ${unit}`;
  return `${rate.toFixed(rate >= 10 ? 1 : 2)} ${unit}`;
}

export function formatUptime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0s";
  const whole = Math.floor(seconds);
  const hrs = Math.floor(whole / 3600);
  const mins = Math.floor((whole % 3600) / 60);
  const secs = whole % 60;
  if (hrs > 0) return `${hrs}h ${String(mins).padStart(2, "0")}m`;
  if (mins > 0) return `${mins}m ${String(secs).padStart(2, "0")}s`;
  return `${secs}s`;
}

function escapeCsvCell(value: string | number): string {
  const text = String(value);
  if (/[",\r\n]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

function csvRow(cells: Array<string | number>): string {
  return cells.map(escapeCsvCell).join(",");
}

export function buildMetricsCsv(snapshot: MetricsSnapshot): string {
  const rows: string[] = [
    csvRow([
      "category",
      "metric",
      "count",
      "total_count",
      "avg",
      "p50",
      "p95",
      "min",
      "max",
      "unit_or_notes",
    ]),
    csvRow([
      "connections",
      "active",
      snapshot.connections.active,
      snapshot.connections.active,
      snapshot.connections.active,
      "",
      "",
      "",
      snapshot.connections.peak,
      "clients",
    ]),
    csvRow([
      "connections",
      "peak",
      snapshot.connections.peak,
      snapshot.connections.peak,
      snapshot.connections.peak,
      "",
      "",
      "",
      snapshot.connections.peak,
      "clients",
    ]),
    csvRow([
      "throughput",
      "msgs_in_per_sec",
      snapshot.throughput.ws_messages_in_total,
      snapshot.throughput.ws_messages_in_total,
      snapshot.throughput.msgs_in_per_sec,
      "",
      "",
      "",
      "",
      "msgs/sec",
    ]),
    csvRow([
      "throughput",
      "msgs_out_per_sec",
      snapshot.throughput.ws_messages_out_total,
      snapshot.throughput.ws_messages_out_total,
      snapshot.throughput.msgs_out_per_sec,
      "",
      "",
      "",
      "",
      "msgs/sec",
    ]),
    csvRow([
      "throughput",
      "total_msgs_per_sec",
      snapshot.throughput.ws_messages_in_total +
        snapshot.throughput.ws_messages_out_total,
      snapshot.throughput.ws_messages_in_total +
        snapshot.throughput.ws_messages_out_total,
      snapshot.throughput.total_msgs_per_sec,
      "",
      "",
      "",
      "",
      "msgs/sec",
    ]),
    csvRow([
      "throughput",
      "bytes_in_per_sec",
      snapshot.throughput.ws_bytes_in_total,
      snapshot.throughput.ws_bytes_in_total,
      snapshot.throughput.bytes_in_per_sec,
      "",
      "",
      "",
      "",
      "bytes/sec",
    ]),
    csvRow([
      "throughput",
      "bytes_out_per_sec",
      snapshot.throughput.ws_bytes_out_total,
      snapshot.throughput.ws_bytes_out_total,
      snapshot.throughput.bytes_out_per_sec,
      "",
      "",
      "",
      "",
      "bytes/sec",
    ]),
    csvRow([
      "throughput",
      "total_bytes_per_sec",
      snapshot.throughput.ws_bytes_in_total +
        snapshot.throughput.ws_bytes_out_total,
      snapshot.throughput.ws_bytes_in_total +
        snapshot.throughput.ws_bytes_out_total,
      snapshot.throughput.total_bytes_per_sec,
      "",
      "",
      "",
      "",
      "bytes/sec",
    ]),
  ];

  const appendSeriesGroup = (
    category: string,
    group: Record<string, SeriesSummary>,
    unit: string,
  ) => {
    for (const [metric, summary] of Object.entries(group)) {
      rows.push(
        csvRow([
          category,
          metric,
          summary.count,
          summary.total_count,
          summary.avg,
          summary.p50,
          summary.p95,
          summary.min,
          summary.max,
          unit,
        ]),
      );
    }
  };

  appendSeriesGroup("server_latency", snapshot.server_latencies_ms, "ms");
  appendSeriesGroup("client_latency", snapshot.client_latencies_ms, "ms");
  appendSeriesGroup("payload_bytes", snapshot.payload_bytes, "bytes");

  rows.push(
    csvRow([
      "http_summary",
      "requests_total",
      snapshot.http.requests_total,
      snapshot.http.requests_total,
      "",
      "",
      "",
      "",
      "",
      JSON.stringify(snapshot.http.status_counts),
    ]),
    csvRow([
      "http_summary",
      "bytes_out_total",
      snapshot.http.bytes_out_total,
      snapshot.http.bytes_out_total,
      "",
      "",
      "",
      "",
      "",
      "bytes",
    ]),
  );

  for (const [route, stats] of Object.entries(snapshot.http.routes)) {
    rows.push(
      csvRow([
        "http_route",
        route,
        stats.latency_ms.count,
        stats.count,
        stats.latency_ms.avg,
        stats.latency_ms.p50,
        stats.latency_ms.p95,
        stats.latency_ms.min,
        stats.latency_ms.max,
        `errors=${stats.errors};bytes_out=${stats.bytes_out_total}`,
      ]),
    );
  }

  return rows.join("\r\n");
}
