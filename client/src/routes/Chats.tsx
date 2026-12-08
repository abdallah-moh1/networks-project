
import { logout } from "../lib/storage";
import { apiFetch } from "../lib/api";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { LogOut, MessagesSquare, UserRound } from "lucide-react";
import { subscribeToIncomingChatMessages } from "../lib/chatEvents";
import { connect } from "../lib/ws";
import "./styles/chats.css";

interface Conversation {
  username: string;
  unread_count: number;
  last_message_at: string | null;
}

const todayFormatter = new Intl.DateTimeFormat(undefined, {
  hour: "numeric",
  minute: "2-digit",
});

const dateFormatter = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
});

function parseConversations(value: unknown): Conversation[] {
  if (!Array.isArray(value)) {
    throw new Error("The chats response was not a list.");
  }

  return value.map((item: unknown) => {
    if (!item || typeof item !== "object") {
      throw new Error("The chats response contained an invalid conversation.");
    }

    const conversation = item as Record<string, unknown>;
    const lastMessageAt = conversation.last_message_at;

    if (
      typeof conversation.username !== "string" ||
      conversation.username.length === 0 ||
      typeof conversation.unread_count !== "number" ||
      !Number.isInteger(conversation.unread_count) ||
      conversation.unread_count < 0 ||
      (lastMessageAt !== null &&
        (typeof lastMessageAt !== "string" ||
          !Number.isFinite(Date.parse(lastMessageAt))))
    ) {
      throw new Error("The chats response contained an invalid conversation.");
    }

    return {
      username: conversation.username,
      unread_count: conversation.unread_count,
      last_message_at: lastMessageAt,
    };
  });
}

function displayNameFromToken(token: string | null): string {
  if (!token) return "Chats";

  const payload = token.split(".")[1];
  if (!payload) return "Chats";

  try {
    const decoded = JSON.parse(
      atob(payload.replace(/-/g, "+").replace(/_/g, "/")),
    );

    return typeof decoded.sub === "string"
      ? decoded.sub
      : "Chats";
  } catch {
    return "Chats";
  }
}

function formatConversationTime(value: string | null): string {
  if (!value) return "";

  const date = new Date(value);
  const now = new Date();
  const isToday = date.toDateString() === now.toDateString();

  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);

  if (isToday) return todayFormatter.format(date);

  if (date.toDateString() === yesterday.toDateString()) {
    return "Yesterday";
  }

  return dateFormatter.format(date);
}

function Avatar({ large = false }: { large?: boolean }) {
  return (
    <span
      className={`chat-avatar${large ? " chat-avatar-large" : ""}`}
      aria-hidden="true"
    >
      <UserRound
        size={large ? 20 : 22}
        strokeWidth={1.75}
      />
    </span>
  );
}

export function Chats() {
  const navigate = useNavigate();

  const accessToken =
    window.localStorage.getItem("access_token");

  const [chats, setChats] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(Boolean(accessToken));
  const [error, setError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const seenMessageIds = useRef(new Set<string>());

  const displayName =
    window.localStorage.getItem("username") ??
    displayNameFromToken(accessToken);

  useEffect(() => {
    if (!localStorage.getItem("access_token")) return;

    const controller = new AbortController();

    apiFetch("/api/chats", {
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!response.ok) {
          if (response.status === 401) {
            throw new Error(
              "Your session has expired. Please sign in again.",
            );
          }

          throw new Error(
            `Could not load chats (HTTP ${response.status}).`,
          );
        }

        return parseConversations(await response.json());
      })
      .then((conversations) => {
        if (!controller.signal.aborted) {
          setChats(conversations);
        }
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;

        if (
          reason instanceof DOMException &&
          reason.name === "AbortError"
        ) {
          return;
        }

        setError(
          reason instanceof Error
            ? reason.message
            : "Could not load your chats.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, [displayName, refreshKey]);

  // Person 3: open the shared WebSocket as soon as the logged-in home page loads.
  useEffect(() => {
    connect();
  }, []);

  useEffect(() => {
    // Person 3: ws.ts forwards only live new_message frames here, not sync replays.

    return subscribeToIncomingChatMessages((message) => {
      if (seenMessageIds.current.has(message.message_id)) {
        return;
      }

      seenMessageIds.current.add(message.message_id);

      if (seenMessageIds.current.size > 500) {
        const oldestId =
          seenMessageIds.current.values().next().value;

        if (oldestId) {
          seenMessageIds.current.delete(oldestId);
        }
      }

      setChats((current) => {
        const existing = current.find(
          (chat) => chat.username === message.sender_username,
        );

        const updated: Conversation = existing
          ? {
              ...existing,
              unread_count: existing.unread_count + 1,
              last_message_at: message.created_at,
            }
          : {
              username: message.sender_username,
              unread_count: 1,
              last_message_at: message.created_at,
            };

        return [
          updated,
          ...current.filter(
            (chat) =>
              chat.username !== message.sender_username,
          ),
        ];
      });
    });
  }, []);

  function retry() {
    setError(null);
    setLoading(true);
    setRefreshKey((key) => key + 1);
  }

  function logOut() {
    logout();
    navigate("/login", { replace: true });
  }

  return (
    <main className="chats-shell">
      <aside className="chats-sidebar" aria-label="Chats">
        <header className="chats-header">
          <div className="chats-profile">
            <Avatar large />
            <h1>{displayName}</h1>
          </div>

          <button
            className="chats-icon-button"
            type="button"
            onClick={logOut}
            aria-label="Log out"
            title="Log out"
          >
            <LogOut
              size={20}
              strokeWidth={1.6}
              aria-hidden="true"
            />
          </button>
        </header>

        <nav className="chats-tabs" aria-label="Main navigation">
          <button
            className="chats-tab is-active"
            type="button"
            aria-current="page"
          >
            Chats
          </button>

          {/* TODO: Person 4: connect the nearby users route. */}

          <button
            className="chats-tab"
            type="button"
            onClick={() => navigate("/users")}
          >
            Nearby Users
          </button>
        </nav>

        <section
          className="conversation-list"
          aria-label="Your conversations"
        >
          {loading ? (
            <div className="chats-state" role="status">
              <span
                className="chats-spinner"
                aria-hidden="true"
              />
              <p>Loading chats…</p>
            </div>
          ) : error ? (
            <div className="chats-state" role="alert">
              <p>{error}</p>

              <button
                className="chats-action-link"
                type="button"
                onClick={retry}
              >
                Try again
              </button>
            </div>
          ) : chats.length === 0 ? (
            <div className="chats-state">
              <p>No conversations yet.</p>

              <p className="chats-state-hint">
                Start a chat with someone nearby.
              </p>
            </div>
          ) : (
            chats.map((chat) => (
              <button
                className="conversation-row"
                key={chat.username}
                type="button"
                onClick={() =>
                  navigate(
                    `/chats/${encodeURIComponent(chat.username)}`,
                  )
                }
                aria-label={`${chat.username}${chat.unread_count ? `, ${chat.unread_count} unread messages` : ""}`}
              >
                <Avatar />

                <span className="conversation-copy">
                  <span className="conversation-name">
                    {chat.username}
                  </span>
                </span>

                <span className="conversation-meta">
                  <time className="conversation-time">
                    {chat.last_message_at
                      ? formatConversationTime(
                          chat.last_message_at,
                        )
                      : ""}
                  </time>

                  {chat.unread_count > 0 && (
                    <span
                      className="unread-badge"
                      aria-label={`${chat.unread_count} unread`}
                    >
                      {chat.unread_count > 99
                        ? "99+"
                        : chat.unread_count}
                    </span>
                  )}
                </span>
              </button>
            ))
          )}
        </section>
      </aside>

      <section
        className="chat-welcome"
        aria-label="Conversation preview"
      >
        <div className="chat-welcome-content">
          <MessagesSquare
            size={76}
            strokeWidth={1.5}
            aria-hidden="true"
          />

          <h2>Select a conversation</h2>

          <p>Choose a chat to start messaging.</p>
        </div>
      </section>
    </main>
  );
}
