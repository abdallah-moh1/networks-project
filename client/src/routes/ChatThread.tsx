// client/src/routes/ChatThread.tsx — Person 3: encrypted chat screen
// Loads history, decrypts everything locally, merges live/replayed messages
// (dedupe by message_id, sort by created_at then message_id), and shows
// pending -> sent -> delivered -> seen status for my messages.

import { useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ChevronLeft, SendHorizontal, UserRound } from "lucide-react";
import { apiFetch } from "../lib/api";
import { decryptMessage, deriveSharedKey, encryptMessage } from "../lib/crypto";
import { getPrivateKey, getUsername } from "../lib/storage";
import { confirmSeen, connect, getPending, onWsEvent, sendEncryptedMessage } from "../lib/ws";
import "./styles/chat-thread.css";

type Status = "pending" | "sent" | "delivered" | "seen";
const statusRank: Record<Status, number> = { pending: 0, sent: 1, delivered: 2, seen: 3 };
const statusLabel: Record<Status, string> = {
  pending: "Sending…",
  sent: "Sent",
  delivered: "Delivered",
  seen: "Seen",
};

interface ChatMessage {
  id: string;
  mine: boolean;
  text: string;
  createdAt: string;
  status: Status; // only meaningful for my messages
}

interface EncryptedRow {
  message_id: string;
  sender_username: string;
  encryption_nonce: string;
  ciphertext: string;
  created_at: string;
  delivered_at?: string | null;
  read_at?: string | null;
}

const timeFormatter = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

// Same order on every phone: created_at first, message_id breaks ties.
function byTimeThenId(a: ChatMessage, b: ChatMessage): number {
  return Date.parse(a.createdAt) - Date.parse(b.createdAt) || a.id.localeCompare(b.id);
}

// key={partner} gives every chat a fresh screen when you switch conversations.
export function ChatThread() {
  const { username: partner = "" } = useParams();
  return <ChatThreadView key={partner} partner={partner} />;
}

function ChatThreadView({ partner }: { partner: string }) {
  const navigate = useNavigate();
  const me = getUsername() ?? "";

  const [key, setKey] = useState<Uint8Array | null>(null);
  const [byId, setById] = useState<Map<string, ChatMessage>>(new Map());
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [draft, setDraft] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);

  // Add or update messages. Never downgrades a status (e.g. seen -> delivered).
  function upsert(list: ChatMessage[]) {
    setById((prev) => {
      const next = new Map(prev);
      for (const m of list) {
        const old = next.get(m.id);
        if (!old || statusRank[m.status] > statusRank[old.status]) next.set(m.id, m);
      }
      return next;
    });
  }

  function setStatus(ids: string[], status: Status) {
    setById((prev) => {
      let changed = false;
      const next = new Map(prev);
      for (const id of ids) {
        const m = next.get(id);
        if (m?.mine && statusRank[status] > statusRank[m.status]) {
          next.set(id, { ...m, status });
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }

  function decryptRow(k: Uint8Array, row: EncryptedRow): ChatMessage {
    let text: string;
    try {
      text = decryptMessage(k, row.encryption_nonce, row.ciphertext);
    } catch {
      text = "🔒 Unable to decrypt this message";
    }
    const status: Status = row.read_at ? "seen" : row.delivered_at ? "delivered" : "sent";
    return { id: row.message_id, mine: row.sender_username === me, text, createdAt: row.created_at, status };
  }

  // ---------- 1. open the thread: partner's key -> shared key -> history ----------
  useEffect(() => {
    connect();
    let cancelled = false;

    (async () => {
      const privateKey = getPrivateKey();
      if (!privateKey) throw new Error("This device has no private key for your account.");

      const keyRes = await apiFetch(`/api/users/${encodeURIComponent(partner)}/public-key`);
      if (keyRes.status === 404) throw new Error(`User "${partner}" does not exist.`);
      if (!keyRes.ok) throw new Error(`Could not load ${partner}'s key (HTTP ${keyRes.status}).`);
      const { public_key } = await keyRes.json();
      const k = deriveSharedKey(partner, privateKey, public_key);

      const histRes = await apiFetch(`/api/chats/${encodeURIComponent(partner)}/history`);
      if (!histRes.ok) throw new Error(`Could not load messages (HTTP ${histRes.status}).`);
      const rows: EncryptedRow[] = await histRes.json();
      if (cancelled) return;

      const history = rows.map((row) => decryptRow(k, row));
      // Messages still in my outbox (sent while offline) show as pending.
      const pending = getPending()
        .filter((f) => f.recipient_username === partner)
        .map((f) => ({
          ...decryptRow(k, { ...f, sender_username: me }),
          status: "pending" as Status,
        }));

      setKey(k);
      upsert([...history, ...pending]);

      // Opening a thread with unread messages -> ONE batched confirm_seen.
      const unread = rows
        .filter((r) => r.sender_username === partner && !r.read_at)
        .map((r) => r.message_id);
      confirmSeen(unread);
    })()
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not open this chat.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [partner]);

  // ---------- 2. live frames from ws.ts ----------
  useEffect(() => {
    if (!key) return;
    const offs = [
      onWsEvent("new_message", (f) => {
        if (f.sender_username !== partner) return; // belongs to another chat
        upsert([decryptRow(key, f as unknown as EncryptedRow)]);
        confirmSeen([String(f.message_id)]); // thread is open -> seen right away
      }),
      onWsEvent("message_stored", (f) => setStatus([String(f.message_id)], "sent")),
      onWsEvent("message_delivered", (f) => setStatus([String(f.message_id)], "delivered")),
      onWsEvent("confirm_seen", (f) => {
        if (Array.isArray(f.message_ids)) setStatus(f.message_ids.map(String), "seen");
      }),
    ];
    return () => offs.forEach((off) => off());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, partner]);

  const messages = useMemo(() => [...byId.values()].sort(byTimeThenId), [byId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length]);

  // ---------- 3. sending ----------
  function send(e?: FormEvent) {
    e?.preventDefault();
    if (!key || draft.trim() === "") return;
    const frame = sendEncryptedMessage(partner, encryptMessage(key, draft)); // exact text, not trimmed
    upsert([{ id: frame.message_id, mine: true, text: draft, createdAt: frame.created_at, status: "pending" }]);
    setDraft("");
  }

  // Laptop: Enter sends, Shift+Enter = new line. Phone: Enter = new line, tap the send button.
  const isTouch = typeof window !== "undefined" && window.matchMedia("(pointer: coarse)").matches;
  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !isTouch) {
      e.preventDefault();
      send();
    }
  }

  const lastMineId = [...messages].reverse().find((m) => m.mine)?.id;

  return (
    <main className="thread-shell">
      <header className="thread-header">
        <button className="thread-back" type="button" onClick={() => navigate("/chats")} aria-label="Back">
          <ChevronLeft size={24} strokeWidth={1.75} />
        </button>
        <span className="thread-avatar" aria-hidden="true">
          <UserRound size={20} strokeWidth={1.75} />
        </span>
        <h1>{partner}</h1>
      </header>

      <section className="thread-messages" aria-live="polite">
        {loading ? (
          <div className="thread-state">Loading…</div>
        ) : error ? (
          <div className="thread-state" role="alert">{error}</div>
        ) : messages.length === 0 ? (
          <div className="thread-state">
            <strong>No messages yet</strong>
            <p>Send a message to start the conversation.</p>
          </div>
        ) : (
          messages.map((m) => (
            <div key={m.id} className={`bubble-row ${m.mine ? "mine" : "theirs"}`}>
              <div className="bubble">{m.text}</div>
              <div className="bubble-meta">
                <time>{timeFormatter.format(new Date(m.createdAt))}</time>
                {m.mine && (m.id === lastMineId || m.status === "pending") && (
                  <span className={`bubble-status ${m.status}`}>{statusLabel[m.status]}</span>
                )}
              </div>
            </div>
          ))
        )}
        <div ref={bottomRef} />
      </section>

      <form className="thread-composer" onSubmit={send}>
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Message…"
          rows={1}
          disabled={!key}
        />
        <button type="submit" aria-label="Send" disabled={!key || draft.trim() === ""}>
          <SendHorizontal size={22} strokeWidth={1.75} />
        </button>
      </form>
    </main>
  );
}
