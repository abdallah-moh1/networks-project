// client/src/lib/ws.ts — Person 3: resilient WebSocket client
// One shared connection per phone: 2s auto-reconnect, server-managed WebSocket heartbeat,
// an outbox that survives reloads, and offline sync on every reconnect.

import { refreshAccessToken, apiFetch, postJson } from "./api";
import {
  getAccessToken,
  getPendingMessages,
  getUsername,
  savePendingMessages,
} from "./storage";


export function getProtocol(): "ws" | "http" {
  return sessionStorage.getItem("chat_protocol") === "http"
    ? "http" : "ws";
}

export function setProtocol(mode: "ws" | "http"): void {
  disconnect();
  sessionStorage.setItem("chat_protocol", mode);
  window.location.reload();
}

let httpTimer: ReturnType<typeof setTimeout> | undefined;
let httpGeneration = 0;
let httpRunning = false;
let httpTrigger: (() => void) | null = null;

const RECONNECT_MS = 2_000; // wait 2s between reconnect attempts

// ---------- event bus: pages subscribe to server frames ----------
export type ServerFrame = { type: string; [key: string]: unknown };
type Listener = (frame: ServerFrame) => void;

const listeners = new Map<string, Set<Listener>>();

// Listen to one frame type (e.g. "new_message") or "*" for all. Returns an unsubscribe function.
export function onWsEvent(type: string, fn: Listener): () => void {
  if (!listeners.has(type)) listeners.set(type, new Set());
  listeners.get(type)!.add(fn);
  return () => {
    listeners.get(type)?.delete(fn);
  };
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
let socketUser: string | null = null; // who this socket is logged in as
let syncing = false; // true between sync_request and sync_complete
let reconnectTimer: ReturnType<typeof setTimeout> | undefined;

export function isConnected(): boolean {
  if (getProtocol() === "http") return authenticated;
  return authenticated && socket?.readyState === WebSocket.OPEN;
}

function rawSend(frame: object): boolean {
  if (socket?.readyState !== WebSocket.OPEN) return false;
  socket.send(JSON.stringify(frame));
  return true;
}

// ---------- 1. connect / reconnect ----------
export function connect(): void {
  if (getProtocol() === "http") {
    startHttp();
    return;
  }
  const username = getUsername();
  if (!username) return; // not logged in
  stopped = false;
  if (socket && socketUser !== username) {
    // Logged out and in as someone else: drop the old user's socket first.
    const old = socket;
    socket = null;
    old.close();
  }
  if (socket && socket.readyState <= WebSocket.OPEN) return; // already connecting/open

  clearTimeout(reconnectTimer);
  authenticated = false;

  const token = getAccessToken();
if (!token) return;

const proto = location.protocol === "https:" ? "wss:" : "ws:";
const ws = new WebSocket(
  `${proto}//${location.host}/api/ws?token=${encodeURIComponent(token)}`,
);
  socket = ws;
  socketUser = username;

  ws.onopen = () => {};

  ws.onmessage = (event) => {
    if (ws !== socket) return; // frame from an old, replaced socket
    let frame: ServerFrame;
    try {
      frame = JSON.parse(event.data);
    } catch {
      return;
    }
    handleFrame(frame);
  };

  ws.onclose = (event) => {
    if (ws !== socket) return;
    if (event.code === 4002) {
      stopped = true;
      clearTimeout(reconnectTimer);
    }
    authenticated = false;
    socket = null;
    emit({ type: "connection_changed", connected: false });
    scheduleReconnect();
  };
}

function scheduleReconnect(): void {
  if (stopped) return;

  clearTimeout(reconnectTimer);

  reconnectTimer = setTimeout(async () => {
    if (stopped || !getUsername()) return;

    const username = getUsername();

    try {
      await refreshAccessToken();

      if (!stopped && getUsername() === username) {
        connect();
      }
    } catch {
      if (!getAccessToken()) {
        disconnect();
        window.location.replace("/login");
      } else if (!stopped && getUsername() === username) {
        scheduleReconnect();
      }
    }
  }, RECONNECT_MS);
}

// Called on logout: close and stay closed.
export function disconnect(): void {
  httpGeneration++;
  httpRunning = false;
  httpTrigger = null;
  clearTimeout(httpTimer);
  unsentSeen.clear();
  stopped = true;
  clearTimeout(reconnectTimer);
  authenticated = false;
  const ws = socket;
  socket = null;
  ws?.close();
}

// ---------- 2. heartbeat: managed by the WebSocket server ----------
let pingSentAt = 0;

// ---------- 3. outbox: messages survive reloads and drops ----------
export interface OutgoingFrame {
  type: "send_message";
  message_id: string;
  recipient_username: string;
  encryption_nonce: string;
  ciphertext: string;
  created_at: string;
}

const sentAt = new Map<string, number>(); // message_id -> performance.now() when sent

// crypto.randomUUID() needs HTTPS, so build a v4 UUID from random bytes (works on plain LAN http)
export function newMessageId(): string {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

export function getPending(): OutgoingFrame[] {
  const me = getUsername();
  return me ? getPendingMessages<OutgoingFrame>(me) : [];
}

function setPending(list: OutgoingFrame[]): void {
  const me = getUsername();
  if (me) savePendingMessages(me, list);
}

// Save first, then send. If the socket is down it goes out on the next reconnect.
export function sendEncryptedMessage(
  recipient: string,
  encrypted: { encryption_nonce: string; ciphertext: string },
): OutgoingFrame {
  const frame: OutgoingFrame = {
    type: "send_message",
    message_id: newMessageId(),
    recipient_username: recipient,
    encryption_nonce: encrypted.encryption_nonce,
    ciphertext: encrypted.ciphertext,
    created_at: new Date().toISOString(),
  };
  setPending([...getPending(), frame]);
  if (getProtocol() === "ws" && isConnected()) sendFrame(frame);
  else if (getProtocol() === "http") {
    sentAt.set(frame.message_id, performance.now());
    httpTrigger?.();
  }
  return frame;
}

function sendFrame(frame: OutgoingFrame): void {
  if (rawSend(frame)) sentAt.set(frame.message_id, performance.now());
}

function flushPending(): void {
  getPending().forEach(sendFrame); // same message_id -> server ignores duplicates
}

// ---------- 4. receipts + offline sync ----------
const lastReceivedKey = () => `last_received_at:${getUsername()}`;

function noteReceived(createdAt: string): void {
  const prev = localStorage.getItem(lastReceivedKey());
  if (!prev || Date.parse(createdAt) > Date.parse(prev)) {
    localStorage.setItem(lastReceivedKey(), createdAt);
  }
}

// Seen receipts that couldn't be sent yet (socket still connecting) wait here.
const unsentSeen = new Set<string>();

export function confirmSeen(messageIds: string[]): void {
  messageIds.forEach((id) => unsentSeen.add(id));
  if (getProtocol() === "http") return;
  if (unsentSeen.size === 0 || !isConnected()) return;
  if (rawSend({ type: "confirm_seen", message_ids: [...unsentSeen] })) unsentSeen.clear();
}

function handleFrame(frame: ServerFrame): void {
  switch (frame.type) {
    case "authenticated":
      authenticated = true;
      emit({ type: "connection_changed", connected: true });
      // Reconnect sync: ask for everything newer than the last message we got.
      syncing = true;
      rawSend({
        type: "sync_request",
        last_received_at: localStorage.getItem(lastReceivedKey()),
      });
      break;

    case "sync_complete":
      syncing = false;
      flushPending(); // replayed messages handled first, now send what we owe
      confirmSeen([]);
      break;

    case "new_message":
      noteReceived(String(frame.created_at));
      rawSend({ type: "confirm_delivery", message_id: frame.message_id }); // it reached this phone
      // Replays are already counted by GET /chats, so the home page skips them.
      frame = { ...frame, replay: syncing };
      break;

    case "message_stored": {
      const id = String(frame.message_id);
      setPending(getPending().filter((m) => m.message_id !== id));
      const t = sentAt.get(id);
      if (t !== undefined) metric("server_ack_ms", performance.now() - t);
      break;
    }

    case "message_delivered": {
      const id = String(frame.message_id);
      const t = sentAt.get(id);
      if (t !== undefined) metric("delivery_ack_ms", performance.now() - t);
      sentAt.delete(id);
      break;
    }

    case "pong":
      if (pingSentAt) metric("ws_ping_rtt_ms", performance.now() - pingSentAt);
      pingSentAt = 0;
      break;

    case "error":
      if (frame.error_code === "session_replaced") {
        stopped = true;
        clearTimeout(reconnectTimer);
      } else if (frame.error_code === "token_expired") {
        const ws = socket;
        refreshAccessToken() // shared lock: only one refresh even if HTTP also got 401
          .then(() => ws?.close()) // reconnect with the fresh token
          .catch(() => disconnect());
      }
      break;
  }
  emit(frame);
}


// ---------- Protocol B: HTTP-only messaging ----------
interface HttpMessage {
  message_id: string;
  sender_username: string;
  recipient_username: string;
  encryption_nonce: string;
  ciphertext: string;
  created_at: string;
  delivered_at: string | null;
  read_at: string | null;
}

function startHttp(): void {
  const username = getUsername();
  if (!username || httpRunning) return;

  httpRunning = true;
  stopped = false;
  const generation = ++httpGeneration;
  const received = new Set<string>();
  const sentStatus = new Map<string, number>();
  let previousOnline = new Set<string>();
  let inFlight = false;
  let wakeRequested = false;

  const active = () =>
    !stopped &&
    generation === httpGeneration &&
    getUsername() === username &&
    getProtocol() === "http";

  async function tick(): Promise<void> {
    if (!active() || inFlight) return;
    inFlight = true;

    try {
      // Retry the persistent outbox with the original message IDs.
      for (const frame of getPending()) {
        if (!active()) return;

        const response = await postJson(
          "/api/messages/send", frame
        );

        if (!active()) return;
        if (!response.ok) continue;

        handleFrame(await response.json());
        sentStatus.set(frame.message_id, Math.max(sentStatus.get(frame.message_id) ?? 0, 1));
      }

      const response = await apiFetch("/api/messages/poll");

      if (!response.ok) {
        throw new Error("HTTP polling failed");
      }

      const payload: {
        messages: HttpMessage[];
        online_usernames: string[];
      } = await response.json();

      const rows = payload.messages;
      if (!active()) return;

      if (!authenticated) {
        authenticated = true;
        emit({
          type: "connection_changed",
          connected: true,
        });
      }

      const online = new Set(payload.online_usernames);

      for (const user of online) {
        if (!previousOnline.has(user)) {
          emit({
            type: "presence_changed",
            username: user,
            is_online: true,
          });
        }
      }

      for (const user of previousOnline) {
        if (!online.has(user)) {
          emit({
            type: "presence_changed",
            username: user,
            is_online: false,
          });
        }
      }

      previousOnline = online;

      for (const row of rows) {
        if (!active()) return;

        if (row.sender_username === username) {
          const nextRank = row.read_at ? 3 : row.delivered_at ? 2 : 1;
          const prevRank = sentStatus.get(row.message_id) ?? 0;
          if (nextRank > prevRank) {
            sentStatus.set(row.message_id, nextRank);
            if (prevRank < 1) {
              handleFrame({ type: "message_stored", message_id: row.message_id });
            }
            if (row.delivered_at && prevRank < 2) {
              handleFrame({ type: "message_delivered", message_id: row.message_id });
            }
            if (row.read_at && prevRank < 3) {
              emit({ type: "confirm_seen", message_ids: [row.message_id] });
            }
          }
          continue;
        }

        if (!received.has(row.message_id)) {
          received.add(row.message_id);

          emit({
            ...row,
            type: "new_message",
            replay: Boolean(row.delivered_at),
          });
        }

        if (!row.delivered_at) {
          await postJson("/api/messages/receipt", {
            type: "confirm_delivery",
            message_id: row.message_id,
          });
        }
      }

      if (!active()) return;

      const seen = [...unsentSeen];

      if (seen.length > 0) {
        const receipt = await postJson(
          "/api/messages/receipt",
          {
            type: "confirm_seen",
            message_ids: seen,
          },
        );

        if (receipt.ok && active()) {
          seen.forEach((id) => unsentSeen.delete(id));
        }
      }

    } catch {
      if (active() && authenticated) {
        authenticated = false;
        emit({
          type: "connection_changed",
          connected: false,
        });
      }
    } finally {
      inFlight = false;
      if (active()) {
        clearTimeout(httpTimer);
        if (wakeRequested) {
          wakeRequested = false;
          void tick();
        } else {
          httpTimer = setTimeout(() => void tick(), 1000);
        }
      }
    }
  }

  httpTrigger = () => {
    if (!active()) return;
    if (inFlight) {
      wakeRequested = true;
      return;
    }
    clearTimeout(httpTimer);
    void tick();
  };
  void tick();
}
