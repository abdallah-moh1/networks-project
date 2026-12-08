export const CLIENT_METRIC_NAMES = [
  "http_rtt_ms",
  "server_ack_ms",
  "delivery_ack_ms",
  "ws_ping_rtt_ms",
  "encrypt_ms",
  "decrypt_ms",
  "plaintext_bytes",
  "ciphertext_bytes",
] as const;

export type ClientMetricName = (typeof CLIENT_METRIC_NAMES)[number];

export interface ClientMetricSample {
  name: ClientMetricName;
  value: number;
}

export const METRICS_FLUSH_INTERVAL_MS = 5_000;
export const MAX_METRIC_BUFFER_SIZE = 500;
export const MAX_CLIENT_BATCH_SIZE = 500;
export const METRICS_CLIENT_ENDPOINT = "/api/metrics/client";

const CLIENT_METRIC_NAME_SET = new Set<string>(CLIENT_METRIC_NAMES);

type FetchLike = (
  input: string,
  init?: RequestInit,
) => Promise<{ ok: boolean; status: number }>;

export interface MetricsReporterOptions {
  endpoint?: string;
  maxBufferSize?: number;
  flushIntervalMs?: number;
  fetchImpl?: FetchLike;
}

export interface FlushOptions {
  keepalive?: boolean;
}

export interface MetricsReporter {
  logMetric: (
    name: string,
    value: number,
    extra?: Record<string, number>,
  ) => void;
  flush: (options?: FlushOptions) => Promise<boolean>;
  start: () => () => void;
  stop: () => void;
  getPendingCount: () => number;
  clear: () => void;
  measureAsync: <T>(
    name: ClientMetricName,
    fn: () => Promise<T>,
  ) => Promise<T>;
}

function isClientMetricName(name: string): name is ClientMetricName {
  return CLIENT_METRIC_NAME_SET.has(name);
}

function isValidMetricValue(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

export function createMetricsReporter(
  options: MetricsReporterOptions = {},
): MetricsReporter {
  const endpoint = options.endpoint ?? METRICS_CLIENT_ENDPOINT;
  const maxBufferSize = options.maxBufferSize ?? MAX_METRIC_BUFFER_SIZE;
  const flushIntervalMs =
    options.flushIntervalMs ?? METRICS_FLUSH_INTERVAL_MS;
  const resolveFetch = (): FetchLike | null => {
    if (options.fetchImpl) return options.fetchImpl;
    if (typeof globalThis.fetch === "function") {
      return globalThis.fetch.bind(globalThis);
    }
    return null;
  };

  if (!Number.isInteger(maxBufferSize) || maxBufferSize <= 0) {
    throw new Error("maxBufferSize must be a positive integer.");
  }
  if (!Number.isFinite(flushIntervalMs) || flushIntervalMs <= 0) {
    throw new Error("flushIntervalMs must be positive.");
  }

  let buffer: ClientMetricSample[] = [];
  let clearGen = 0;
  let isFlushing = false;
  let timerId: ReturnType<typeof globalThis.setInterval> | null = null;
  let stopListeners: (() => void) | null = null;

  function trimBuffer(): void {
    if (buffer.length > maxBufferSize) {
      buffer.splice(0, buffer.length - maxBufferSize);
    }
  }

  function pushSample(name: string, value: number): void {
    if (!isClientMetricName(name) || !isValidMetricValue(value)) return;
    buffer.push({ name, value });
    trimBuffer();
  }

  function logMetric(
    name: string,
    value: number,
    extra?: Record<string, number>,
  ): void {
    pushSample(name, value);
    if (!extra) return;
    for (const [extraName, extraValue] of Object.entries(extra)) {
      pushSample(extraName, extraValue);
    }
  }

  async function flush(flushOptions?: FlushOptions): Promise<boolean> {
    if (isFlushing || buffer.length === 0) return false;
    const fetchFn = resolveFetch();
    if (!fetchFn) return false;

    const flushGen = clearGen;
    const batchSize = Math.min(maxBufferSize, MAX_CLIENT_BATCH_SIZE);
    const batch = buffer.splice(0, batchSize);
    isFlushing = true;
    try {
      const response = await fetchFn(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ samples: batch }),
        keepalive: Boolean(flushOptions?.keepalive),
      });
      if (response.ok) return true;
      // Drop 4xx batches (schema mismatch) to avoid an infinite retry loop;
      // re-queue on 5xx transient server errors unless clear() ran mid-flush.
      if (response.status >= 500 && flushGen === clearGen) {
        buffer = [...batch, ...buffer];
        trimBuffer();
      }
      return false;
    } catch {
      // Fail gracefully when offline/airplane mode so chat UX is never disrupted.
      if (flushGen === clearGen) {
        buffer = [...batch, ...buffer];
        trimBuffer();
      }
      return false;
    } finally {
      isFlushing = false;
    }
  }

  function stop(): void {
    if (timerId !== null) {
      globalThis.clearInterval(timerId);
      timerId = null;
    }
    if (stopListeners !== null) {
      stopListeners();
      stopListeners = null;
    }
  }

  function start(): () => void {
    if (timerId !== null) return stop;

    timerId = globalThis.setInterval(() => {
      void flush();
    }, flushIntervalMs);

    const cleanups: Array<() => void> = [];
    if (typeof document !== "undefined") {
      const onVisibilityChange = () => {
        if (document.visibilityState === "hidden") {
          void flush({ keepalive: true });
        }
      };
      document.addEventListener("visibilitychange", onVisibilityChange);
      cleanups.push(() =>
        document.removeEventListener("visibilitychange", onVisibilityChange),
      );
    }
    if (typeof window !== "undefined") {
      const onPageHide = () => {
        void flush({ keepalive: true });
      };
      window.addEventListener("pagehide", onPageHide);
      cleanups.push(() => window.removeEventListener("pagehide", onPageHide));
    }

    stopListeners = () => {
      for (const cleanup of cleanups) cleanup();
    };
    return stop;
  }

  async function measureAsync<T>(
    name: ClientMetricName,
    fn: () => Promise<T>,
  ): Promise<T> {
    const t0 = performance.now();
    const result = await fn();
    logMetric(name, Math.max(0, performance.now() - t0));
    return result;
  }

  return {
    logMetric,
    flush,
    start,
    stop,
    getPendingCount: () => buffer.length,
    clear: () => {
      clearGen += 1;
      buffer = [];
    },
    measureAsync,
  };
}

export const defaultMetricsReporter = createMetricsReporter();
export const logMetric = defaultMetricsReporter.logMetric;
export const flushMetrics = defaultMetricsReporter.flush;
export const startMetricsReporter = defaultMetricsReporter.start;
export const stopMetricsReporter = defaultMetricsReporter.stop;
export const measureAsync = defaultMetricsReporter.measureAsync;
export const getPendingMetricCount = defaultMetricsReporter.getPendingCount;
export const clearPendingMetrics = defaultMetricsReporter.clear;
