// client/src/lib/ws.ts — Person 3: resilient WebSocket client
// One shared connection per phone: 2s auto-reconnect, 10s/20s heartbeat,
// an outbox that survives reloads, and offline sync on every reconnect.

import { getAccessToken, getUsername } from "./storage";

const PING_AFTER_MS = 10_000; // quiet for 10s -> send a ping
const DEAD_AFTER_MS = 20_000; // quiet for 20s -> connection is lost
const RECONNECT_MS = 2_000; // wait 2s between reconnect attempts

// ---------- event bus: pages subscribe to server frames ----------
export type ServerFrame = { type: string; [key: string]: unknown };
type Listener = (frame: ServerFrame) => void;

const listeners = new Map<string, Set<Listener>>();

// Listen to one frame type (e.g. "new_message") or "*" for all. Returns an unsubscribe function.
export function onWsEvent(type: string, fn: Listener): () => void {
  if (!listeners.has(type)) listeners.set(type, new Set());
  listeners.get(type)!.add(fn);
  return () => listeners.get(type)?.delete(fn);
}

function emit(frame: ServerFrame): void {
  listeners.get(frame.type)?.forEach((fn) => fn(frame));
  listeners.get("*")?.forEach((fn) => fn(frame));
}

// ---------- telemetry hook (Person 4 plugs logMetric in) ----------
type MetricFn = (name: string, value: number) => void;
let metric: MetricFn = () => {};
export function setWsMetricHook(fn: MetricFn): void {
  metric = fn;
}

// ---------- connection state ----------
let socket: WebSocket | null = null;
let stopped = true; // true after logout / session_replaced -> no auto-reconnect
let authenticated = false;
let pingTimer: ReturnType<typeof setTimeout> | undefined;
let deadTimer: ReturnType<typeof setTimeout> | undefined;
let reconnectTimer: ReturnType<typeof setTimeout> | undefined;

export function isConnected(): boolean {
  return authenticated && socket?.readyState === WebSocket.OPEN;
}

function rawSend(frame: object): boolean {
  if (socket?.readyState !== WebSocket.OPEN) return false;
  socket.send(JSON.stringify(frame));
  return true;
}

// ---------- 1. connect / reconnect ----------
export function connect(): void {
  const username = getUsername();
  if (!username) return; // not logged in
  stopped = false;
  if (socket && socket.readyState <= WebSocket.OPEN) return; // already connecting/open

  clearTimeout(reconnectTimer);
  authenticated = false;

  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(
    `${proto}//${location.host}/api/ws?username=${encodeURIComponent(username)}`,
  );
  socket = ws;

  ws.onopen = () => {
    resetHeartbeat();
    // The server must see this within 5s of connecting.
    rawSend({ type: "authenticate", access_token: getAccessToken() });
  };

  ws.onmessage = (event) => {
    if (ws !== socket) return; // frame from an old, replaced socket
    resetHeartbeat(); // ANY frame from the server proves the connection is alive
    let frame: ServerFrame;
    try {
      frame = JSON.parse(event.data);
    } catch {
      return;
    }
    handleFrame(frame);
  };

  ws.onclose = () => {
    if (ws !== socket) return;
    clearHeartbeat();
    authenticated = false;
    socket = null;
    emit({ type: "connection_changed", connected: false });
    scheduleReconnect();
  };
}

function scheduleReconnect(): void {
  if (stopped) return;
  clearTimeout(reconnectTimer); // only ever one reconnect timer
  reconnectTimer = setTimeout(connect, RECONNECT_MS);
}

// Called on logout: close and stay closed.
export function disconnect(): void {
  stopped = true;
  clearTimeout(reconnectTimer);
  clearHeartbeat();
  authenticated = false;
  const ws = socket;
  socket = null;
  ws?.close();
}

// ---------- 2. heartbeat: 10s ping, 20s dead ----------
let pingSentAt = 0;

function resetHeartbeat(): void {
  clearHeartbeat();
  pingTimer = setTimeout(() => {
    pingSentAt = performance.now();
    rawSend({ type: "ping" });
  }, PING_AFTER_MS);
  deadTimer = setTimeout(() => {
    socket?.close(); // nothing heard for 20s -> treat as lost; onclose reconnects
  }, DEAD_AFTER_MS);
}

function clearHeartbeat(): void {
  clearTimeout(pingTimer);
  clearTimeout(deadTimer);
}

function handleFrame(frame: ServerFrame): void {
  switch (frame.type) {
    case "authenticated":
      authenticated = true;
      emit({ type: "connection_changed", connected: true });
      break;

    case "pong":
      if (pingSentAt) metric("ws_ping_rtt_ms", performance.now() - pingSentAt);
      pingSentAt = 0;
      break;

    case "error":
      if (frame.error_code === "session_replaced") {
        stopped = true; // another tab/phone took over: don't fight it
      }
      break;
  }
  emit(frame);
}
