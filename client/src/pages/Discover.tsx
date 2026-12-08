import { memo, useMemo } from "react";
import { Link } from "react-router-dom";
import { Avatar } from "../components/Avatar";
import { ListState } from "../components/ListState";
import { useApi } from "../hooks/useApi";
import { useWsEvent } from "../hooks/useWsEvent";
import { getUsername } from "../lib/storage";
import "../styles/discover.css";

interface User {
  username: string;
  first_name: string;
  last_name: string;
  is_online: boolean;
}

// Online first, then alphabetical.
const byOnlineThenName = (a: User, b: User) =>
  Number(b.is_online) - Number(a.is_online) || a.username.localeCompare(b.username, undefined, { sensitivity: "base" });

const UserRow = memo(function UserRow({ user }: { user: User }) {
  const name = `${user.first_name} ${user.last_name}`.trim() || user.username;
  return (
    <div className="user-row">
      <Avatar online={user.is_online} />
      <span className="user-copy">
        <span className="user-name-line">
          <span className="user-name">{name}</span>
          {name !== user.username && <span className="user-handle">@{user.username}</span>}
        </span>
        <span className={`user-status ${user.is_online ? "is-online" : ""}`}>{user.is_online ? "Online now" : "Offline"}</span>
      </span>
      <Link className="user-chat-button" to={`/chats/${encodeURIComponent(user.username)}`} aria-label={`Chat with ${name}`}>
        Chat
      </Link>
    </div>
  );
});

export default function Discover() {
  const me = getUsername();
  const { data, setData, error, loading, reload } = useApi<User[]>("/api/users");
  const users = useMemo(() => data && [...data].sort(byOnlineThenName), [data]);
  const known = useMemo(() => new Set(data?.map((u) => u.username)), [data]);

  const setOnline = (isOnline: (u: User) => boolean) =>
    setData((list) => list && list.map((u) => (u.is_online === isOnline(u) ? u : { ...u, is_online: isOnline(u) })));

  // Live presence dots. An unknown user coming online = someone new signed up -> reload the list.
  useWsEvent("presence_changed", (f) => {
    const name = String(f.username);
    if (name === me) return;
    if (!known.has(name)) {
      if (f.is_online) reload();
      return;
    }
    setOnline((u) => (u.username === name ? Boolean(f.is_online) : u.is_online));
  });

  useWsEvent("authenticated", (f) => {
    const online = new Set(Array.isArray(f.online_usernames) ? f.online_usernames.map(String) : []);
    if ([...online].some((n) => n !== me && !known.has(n))) reload();
    setOnline((u) => online.has(u.username));
  });

  return (
    <ListState
      loading={loading}
      error={error}
      onRetry={reload}
      isEmpty={!users?.length}
      what="people"
      empty={["No other users registered yet.", "Ask teammates to sign up on this local Wi-Fi network."]}
    >
      {users?.map((user) => <UserRow key={user.username} user={user} />)}
    </ListState>
  );
}
