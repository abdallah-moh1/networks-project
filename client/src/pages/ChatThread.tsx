// Encrypted chat screen. Loads history, decrypts it on the phone, merges
// live/replayed messages (dedupe by message_id, sort by created_at then id)
// and shows Sending… -> Sent -> Delivered -> Seen for my messages.
import { memo, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ChevronLeft, SendHorizontal } from "lucide-react";
import { Avatar } from "../components/Avatar";
import { useWsEvent } from "../hooks/useWsEvent";
import { apiFetch } from "../lib/api";
import { decryptMessage, deriveSharedKey, encryptMessage } from "../lib/crypto";
import { getPrivateKey, getUsername } from "../lib/storage";
import { formatClock } from "../lib/time";
import { confirmSeen, getPending, sendEncryptedMessage } from "../lib/ws";
import "../styles/chat-thread.css";
import "../styles/discover.css";

type Status = "pending" | "sent" | "delivered" | "seen";
const RANK: Record<Status, number> = { pending: 0, sent: 1, delivered: 2, seen: 3 };
const LABEL: Record<Status, string> = { pending: "Sending…", sent: "Sent", delivered: "Delivered", seen: "Seen" };

interface Message {
  id: string;
  mine: boolean;
  text: string;
  createdAt: string;
  status: Status;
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

const byTimeThenId = (a: Message, b: Message) =>
  Date.parse(a.createdAt) - Date.parse(b.createdAt) || a.id.localeCompare(b.id);

// Laptop: Enter sends, Shift+Enter = new line. Phone: Enter = new line, tap send.
const isTouch = window.matchMedia("(pointer: coarse)").matches;

function sameMessageGroup(a: Message, b: Message): boolean {
  return a.mine === b.mine &&
    Math.floor(Date.parse(a.createdAt) / 60000) ===
    Math.floor(Date.parse(b.createdAt) / 60000);
}

const Bubble = memo(function Bubble({ m, showStatus, showTime, grouped, animate }: { m: Message; showStatus: boolean; showTime: boolean; grouped: boolean; animate: boolean }) {
  return (
    <div className={`bubble-row ${m.mine ? "mine" : "theirs"} ${grouped ? "grouped" : ""} ${!showTime ? "continues" : ""} ${animate ? "bubble-enter" : ""}`}>
      <div className="bubble">{m.text}</div>
      {(showTime || showStatus) && <div className="bubble-meta">
        {showTime && <time>{formatClock(m.createdAt)}</time>}
        {showStatus && <span className={`bubble-status ${m.status}`}>{LABEL[m.status]}</span>}
      </div>}
    </div>
  );
});

// key={partner} gives every chat a fresh screen when you switch conversations.
export default function ChatThread() {
  const { username = "" } = useParams();
  return <Thread key={username} partner={username} />;
}

function Thread({ partner }: { partner: string }) {
  const me = getUsername() ?? "";
  const [partnerName, setPartnerName] = useState(partner);
  const [partnerOnline, setPartnerOnline] = useState<boolean | undefined>(undefined);
  const [key, setKey] = useState<Uint8Array | null>(null);
  const [byId, setById] = useState(new Map<string, Message>());
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [animatedIds, setAnimatedIds] = useState<Set<string>>(new Set());
  const bottomRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
  let cancelled = false;

  async function loadPartnerName() {
    try {
      const res = await apiFetch("/api/users");

      if (!res.ok) return;

      const users: {
        username: string;
        first_name: string;
        last_name: string;
        is_online: boolean;
      }[] = await res.json();

      const user = users.find((u) => u.username === partner);

      if (user && !cancelled) {
        setPartnerOnline((previous) => previous ?? user.is_online);
        setPartnerName(
          `${user.first_name ?? ""} ${user.last_name ?? ""}`.trim() ||
          partner
        );
      }
    } catch {
      // Keep the username if profile information is unavailable.
    }
  }

  void loadPartnerName();

  return () => {
    cancelled = true;
  };
}, [partner]);

  // Add/update messages, never downgrading a status (e.g. seen -> delivered).
  function upsert(list: Message[]) {
    setById((prev) => {
      const next = new Map(prev);
      for (const m of list) {
        const old = next.get(m.id);
        if (!old || RANK[m.status] > RANK[old.status]) next.set(m.id, m);
      }
      return next;
    });
  }

  function setStatus(ids: string[], status: Status) {
    setById((prev) => {
      const next = new Map(prev);
      let changed = false;
      for (const id of ids) {
        const m = next.get(id);
        if (m?.mine && RANK[status] > RANK[m.status]) {
          next.set(id, { ...m, status });
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }

  function decryptRow(k: Uint8Array, row: EncryptedRow): Message {
    let text: string;
    try {
      text = decryptMessage(k, row.encryption_nonce, row.ciphertext);
    } catch {
      text = "🔒 Unable to decrypt this message";
    }
    const status: Status = row.read_at ? "seen" : row.delivered_at ? "delivered" : "sent";
    return { id: row.message_id, mine: row.sender_username === me, text, createdAt: row.created_at, status };
  }

  // 1. Open: partner's public key -> shared key -> decrypt history.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const privateKey = getPrivateKey();
      if (!privateKey) throw new Error("This device has no private key for your account.");

      const keyRes = await apiFetch(`/api/users/${encodeURIComponent(partner)}/public-key`);
      if (keyRes.status === 404) throw new Error(`User "${partner}" does not exist.`);
      if (!keyRes.ok) throw new Error(`Could not load ${partner}'s key (HTTP ${keyRes.status}).`);
      const k = deriveSharedKey(partner, privateKey, (await keyRes.json()).public_key);

      const histRes = await apiFetch(`/api/chats/${encodeURIComponent(partner)}/history`);
      if (!histRes.ok) throw new Error(`Could not load messages (HTTP ${histRes.status}).`);
      const rows: EncryptedRow[] = await histRes.json();
      if (cancelled) return;

      // Messages still in my outbox (sent while offline) show as pending.
      const pending = getPending()
        .filter((f) => f.recipient_username === partner)
        .map((f) => ({ ...decryptRow(k, { ...f, sender_username: me }), status: "pending" as const }));
      setKey(k);
      upsert([...rows.map((r) => decryptRow(k, r)), ...pending]);
      // Opening a thread with unread messages -> ONE batched confirm_seen.
      confirmSeen(rows.filter((r) => r.sender_username === partner && !r.read_at).map((r) => r.message_id));
    })().catch((e: unknown) => {
      if (!cancelled) setError(e instanceof Error ? e.message : "Could not open this chat.");
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [partner]);

  // 2. Live frames from ws.ts.
  useWsEvent("presence_changed", (f) => {
    if (String(f.username) === partner) {
      setPartnerOnline(Boolean(f.is_online));
    }
  });

  useWsEvent("authenticated", (f) => {
    if (Array.isArray(f.online_usernames)) {
      setPartnerOnline(f.online_usernames.map(String).includes(partner));
    }
  });

  useWsEvent("new_message", (f) => {
    if (!key || f.sender_username !== partner) return; // another chat
    if (!f.replay) {
      setAnimatedIds((prev) => new Set([...prev, String(f.message_id)]));
    }
    upsert([decryptRow(key, f as unknown as EncryptedRow)]);
    confirmSeen([String(f.message_id)]); // thread is open -> seen right away
  });
  useWsEvent("message_stored", (f) => setStatus([String(f.message_id)], "sent"));
  useWsEvent("message_delivered", (f) => setStatus([String(f.message_id)], "delivered"));
  useWsEvent("confirm_seen", (f) => {
    if (Array.isArray(f.message_ids)) setStatus(f.message_ids.map(String), "seen");
  });

  const messages = useMemo(() => [...byId.values()].sort(byTimeThenId), [byId]);
  const lastMineId = useMemo(() => [...messages].reverse().find((m) => m.mine)?.id, [messages]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length]);

  // 3. Send: encrypt on the phone, save to the outbox, show as pending.
  function send(e?: FormEvent) {
    e?.preventDefault();
    if (!key || draft.trim() === "") return;
    const frame = sendEncryptedMessage(partner, encryptMessage(key, draft)); // exact text, not trimmed
    upsert([{ id: frame.message_id, mine: true, text: draft, createdAt: frame.created_at, status: "pending" }]);
    setAnimatedIds((prev) => new Set([...prev, frame.message_id]));
    setDraft("");
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !isTouch) {
      e.preventDefault();
      send();
    }
  }

  const loading = !key && !error;

  return (
    <main className="thread-shell">
      <header className="thread-header">
        <Link className="thread-back" to="/chats" aria-label="Back">
          <ChevronLeft size={24} strokeWidth={1.75} />
        </Link>
        <Avatar large online={partnerOnline === true} />
       <div>
          <h1>{partnerName}</h1>
          <span className={`user-status ${partnerOnline ? "is-online" : ""}`}>
            {partnerOnline === undefined ? "Status unavailable" : partnerOnline ? "Online now" : "Offline"}
          </span>
        </div>
      </header>

      <section className="thread-messages" aria-live="polite">
        {loading ? (
          <div className="thread-state">Loading…</div>
        ) : error ? (
          <div className="thread-state" role="alert">
            {error}
          </div>
        ) : messages.length === 0 ? (
          <div className="thread-state">
            <strong>No messages yet</strong>
            <p>Send a message to start the conversation.</p>
          </div>
        ) : (
          messages.map((m, index) => (
            <Bubble
              key={m.id}
              m={m}
              animate={animatedIds.has(m.id)}
              grouped={index > 0 && sameMessageGroup(messages[index - 1], m)}
              showTime={index === messages.length - 1 || !sameMessageGroup(m, messages[index + 1])}
              showStatus={m.mine && (m.id === lastMineId || m.status === "pending")}
            />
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
