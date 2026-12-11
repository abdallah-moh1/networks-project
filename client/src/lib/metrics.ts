// Client telemetry: buffer samples in memory, POST them every 5s to /api/metrics/client.
const NAMES = new Set([
  "http_rtt_ms",
  "server_ack_ms",
  "delivery_ack_ms",
  "ws_ping_rtt_ms",
  "encrypt_ms",
  "decrypt_ms",
  "plaintext_bytes",
  "ciphertext_bytes",
]);
const FLUSH_MS = 5_000;
const MAX_BUFFER = 500;

let buffer: { name: string; value: number }[] = [];
let flushing = false;

function push(name: string, value: number) {
  if (!NAMES.has(name) || !Number.isFinite(value) || value < 0) return;
  buffer.push({ name, value });
  if (buffer.length > MAX_BUFFER) buffer.splice(0, buffer.length - MAX_BUFFER);
}

export function logMetric(name: string, value: number, extra?: Record<string, number>): void {
  push(name, value);
  for (const [k, v] of Object.entries(extra ?? {})) push(k, v);
}

async function flush(keepalive = false) {
  if (flushing || buffer.length === 0) return;
  const batch = buffer;
  buffer = [];
  flushing = true;
  try {
    const res = await fetch("/api/metrics/client", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ samples: batch }),
      keepalive,
    });
    if (res.status >= 500) throw new Error(); // 4xx = bad batch, drop it (no retry loop)
  } catch {
    buffer = [...batch, ...buffer].slice(-MAX_BUFFER); // offline / server error: retry later
  } finally {
    flushing = false;
  }
}

export function startMetricsReporter(): void {
  setInterval(() => void flush(), FLUSH_MS);
  const flushNow = () => void flush(true);
  addEventListener("pagehide", flushNow);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) flushNow();
  });
}
