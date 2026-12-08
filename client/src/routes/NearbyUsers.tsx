import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { LogOut, RefreshCw, UserRound, Users } from "lucide-react";
import { clearSharedKeys } from "../lib/crypto";
import { measureAsync } from "../lib/metrics";
import { wsEvents } from "../lib/wsEvents";
import "./styles/chats.css";
import "./styles/nearby-users.css";

interface NearbyUser {
  username: string;
  first_name: string;
  last_name: string;
  is_online: boolean;
}

function parseNearbyUsers(value: unknown): NearbyUser[] {
  if (!Array.isArray(value)) {
    throw new Error("The nearby users response was not a list.");
  }

  return value.map((item: unknown) => {
    if (!item || typeof item !== "object") {
      throw new Error("The nearby users response contained an invalid entry.");
    }

    const user = item as Record<string, unknown>;
    if (
      typeof user.username !== "string" ||
      user.username.length === 0 ||
      typeof user.first_name !== "string" ||
      typeof user.last_name !== "string" ||
      typeof user.is_online !== "boolean"
    ) {
      throw new Error("The nearby users response contained an invalid entry.");
    }

    return {
      username: user.username,
      first_name: user.first_name,
      last_name: user.last_name,
      is_online: user.is_online,
    };
  });
}

function sortNearbyUsers(users: NearbyUser[]): NearbyUser[] {
  return [...users].sort((a, b) => {
    if (a.is_online !== b.is_online) return a.is_online ? -1 : 1;
    return (
      a.username.toLowerCase().localeCompare(b.username.toLowerCase()) ||
      a.username.localeCompare(b.username)
    );
  });
}

function displayNameFromToken(token: string | null): string {
  if (!token) return "Nearby Users";

  const payload = token.split(".")[1];
  if (!payload) return token;

  try {
    const base64 = payload.replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
    const decoded = JSON.parse(atob(padded));
    return typeof decoded.sub === "string" ? decoded.sub : "Nearby Users";
  } catch {
    return "Nearby Users";
  }
}

function formatUserDisplayName(user: NearbyUser): string {
  const fullName = `${user.first_name} ${user.last_name}`.trim();
  return fullName || user.username;
}

export function NearbyUsers() {
  const navigate = useNavigate();
  const accessToken = window.localStorage.getItem("access_token");
  const currentUsername =
    window.localStorage.getItem("username") ??
    displayNameFromToken(accessToken);

  const [users, setUsers] = useState<NearbyUser[]>([]);
  const [loading, setLoading] = useState(Boolean(accessToken));
  const [error, setError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const knownUsernamesRef = useRef<Set<string>>(new Set());
  const isFetchingRef = useRef(false);

  useEffect(() => {
    if (!accessToken) return;

    const controller = new AbortController();
    isFetchingRef.current = true;

    // TODO: Person 1: replace with apiFetch (and drop measureAsync since apiFetch already logs http_rtt_ms).
    measureAsync("http_rtt_ms", () =>
      fetch("/api/users", {
        headers: { Authorization: `Bearer ${accessToken}` },
        signal: controller.signal,
      }),
    )
      .then(async (response) => {
        if (!response.ok) {
          if (response.status === 401) {
            throw new Error("Your session has expired. Please sign in again.");
          }
          throw new Error(
            `Could not load nearby users (HTTP ${response.status}).`,
          );
        }
        return sortNearbyUsers(parseNearbyUsers(await response.json()));
      })
      .then((list) => {
        knownUsernamesRef.current = new Set(list.map((user) => user.username));
        setUsers(list);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (reason instanceof DOMException && reason.name === "AbortError") {
          return;
        }
        setError(
          reason instanceof Error
            ? reason.message
            : "Could not load nearby users.",
        );
      })
      .finally(() => {
        isFetchingRef.current = false;
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => {
      isFetchingRef.current = false;
      controller.abort();
    };
  }, [accessToken, refreshKey]);

  useEffect(() => {
    const unsubPresence = wsEvents.on(
      "presence_changed",
      ({ username, is_online }) => {
        if (username === currentUsername) return;

        if (!knownUsernamesRef.current.has(username)) {
          // If a newly registered teammate came online, re-fetch directory metadata.
          if (is_online && !isFetchingRef.current) {
            setRefreshKey((key) => key + 1);
          }
          return;
        }

        setUsers((current) =>
          sortNearbyUsers(
            current.map((user) =>
              user.username === username ? { ...user, is_online } : user,
            ),
          ),
        );
      },
    );

    const unsubAuth = wsEvents.on("authenticated", ({ online_usernames }) => {
      const onlineSet = new Set(online_usernames);
      const hasUnknownOnline = online_usernames.some(
        (username) =>
          username !== currentUsername &&
          !knownUsernamesRef.current.has(username),
      );
      if (hasUnknownOnline && !isFetchingRef.current) {
        setRefreshKey((key) => key + 1);
      }
      setUsers((current) =>
        sortNearbyUsers(
          current.map((user) => ({
            ...user,
            is_online: onlineSet.has(user.username),
          })),
        ),
      );
    });

    return () => {
      unsubPresence();
      unsubAuth();
    };
  }, [currentUsername]);

  function retry() {
    setError(null);
    setLoading(true);
    setRefreshKey((key) => key + 1);
  }

  function logOut() {
    // TODO: Person 1: call logout() from ../lib/storage once merged.
    // Preserve private_key in localStorage so encrypted chat history stays readable.
    window.localStorage.removeItem("access_token");
    window.localStorage.removeItem("refresh_token");
    window.localStorage.removeItem("username");
    clearSharedKeys();
    navigate("/login");
  }

  const onlineCount = users.filter((user) => user.is_online).length;

  return (
    <main className="chats-shell">
      <aside className="chats-sidebar" aria-label="Nearby Users">
        <header className="chats-header">
          <div className="chats-profile">
            <span
              className="chat-avatar chat-avatar-large"
              aria-hidden="true"
            >
              <UserRound size={20} strokeWidth={1.75} />
            </span>
            <h1>{currentUsername}</h1>
          </div>
          <button
            className="chats-icon-button"
            type="button"
            onClick={logOut}
            aria-label="Log out"
            title="Log out"
          >
            <LogOut size={20} strokeWidth={1.6} aria-hidden="true" />
          </button>
        </header>

        <nav className="chats-tabs" aria-label="Main navigation">
          <button
            className="chats-tab"
            type="button"
            onClick={() => navigate("/chats")}
          >
            Chats
          </button>
          <button
            className="chats-tab is-active"
            type="button"
            aria-current="page"
          >
            Nearby Users
          </button>
        </nav>

        <div className="nearby-subheader">
          <p className="nearby-caption">
            People registered on this local Wi-Fi network.
          </p>
          <div className="nearby-subheader-actions">
            <span className="nearby-online-pill" aria-live="polite">
              <span className="nearby-pill-dot" aria-hidden="true" />
              {onlineCount} online
            </span>
            <button
              className="nearby-refresh-btn"
              type="button"
              onClick={retry}
              aria-label="Refresh nearby users"
              title="Refresh nearby users"
            >
              <RefreshCw size={15} strokeWidth={1.8} aria-hidden="true" />
            </button>
          </div>
        </div>

        <section
          className="conversation-list"
          aria-label="Local Wi-Fi user directory"
        >
          {loading ? (
            <div className="chats-state" role="status">
              <span className="chats-spinner" aria-hidden="true" />
              <p>Loading nearby users…</p>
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
          ) : users.length === 0 ? (
            <div className="chats-state">
              <p>No other users registered yet.</p>
              <p className="chats-state-hint">
                Ask teammates to sign up on this local Wi-Fi network.
              </p>
            </div>
          ) : (
            users.map((user) => {
              const displayName = formatUserDisplayName(user);
              const showHandle = displayName !== user.username;
              return (
                <div className="nearby-user-row" key={user.username}>
                  <span className="nearby-avatar-wrap" aria-hidden="true">
                    <span className="chat-avatar">
                      <UserRound size={22} strokeWidth={1.75} />
                    </span>
                    <span
                      className={`nearby-status-dot ${user.is_online ? "is-online" : "is-offline"}`}
                    />
                  </span>

                  <span className="nearby-user-copy">
                    <span className="nearby-user-name-line">
                      <span className="nearby-user-name">{displayName}</span>
                      {showHandle && (
                        <span className="nearby-user-handle">
                          @{user.username}
                        </span>
                      )}
                    </span>
                    <span
                      className={`nearby-user-status ${user.is_online ? "is-online" : ""}`}
                    >
                      {user.is_online ? "Online now" : "Offline"}
                    </span>
                  </span>

                  <button
                    className="nearby-chat-button"
                    type="button"
                    onClick={() =>
                      navigate(`/chats/${encodeURIComponent(user.username)}`)
                    }
                    aria-label={`Chat with ${displayName}`}
                  >
                    Chat
                  </button>
                </div>
              );
            })
          )}
        </section>
      </aside>

      <section className="chat-welcome" aria-label="Nearby users overview">
        <div className="chat-welcome-content">
          <Users size={76} strokeWidth={1.5} aria-hidden="true" />
          <h2>Discover nearby users</h2>
          <p>
            Tap Chat next to any teammate to start an encrypted conversation.
          </p>
        </div>
      </section>
    </main>
  );
}
