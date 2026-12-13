
import { memo, useRef } from "react";
import { Link } from "react-router-dom";
import { Avatar } from "../components/Avatar";
import { ListState } from "../components/ListState";
import { useApi } from "../hooks/useApi";
import { useWsEvent } from "../hooks/useWsEvent";
import { formatChatTime } from "../lib/time";
import "../styles/discover.css";

interface Conversation {
  username: string;
  first_name?: string | null;
  last_name?: string | null;
  is_online?: boolean;
  unread_count: number;
  last_message_at: string | null;
}

const ConversationRow = memo(function ConversationRow({
  chat,
}: {
  chat: Conversation;
}) {
  const unread = chat.unread_count;

  const fullName =
    `${chat.first_name ?? ""} ${chat.last_name ?? ""}`.trim() ||
    chat.username;

  return (
    <Link
      className="conversation-row"
      to={`/chats/${encodeURIComponent(chat.username)}`}
    >
      <Avatar online={chat.is_online === true} />

      <span className="conversation-copy">
        <span className="conversation-name">{fullName}</span>

        <span
          className={`user-status ${chat.is_online ? "is-online" : ""}`}
        >
          {chat.is_online === undefined
            ? "Status unavailable"
            : chat.is_online
              ? "Online now"
              : "Offline"}
        </span>
      </span>

      <span className="conversation-meta">
        <time className="conversation-time">
          {formatChatTime(chat.last_message_at)}
        </time>

        {unread > 0 && (
          <span className="unread-badge" aria-label={`${unread} unread`}>
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </span>
    </Link>
  );
});

export default function Chats() {
  const { data: chats, setData, error, loading, reload } =
    useApi<Conversation[]>("/api/chats");

  const counted = useRef(new Set<string>());

  useWsEvent("presence_changed", (f) => {
    const username = String(f.username);

    setData((list) =>
      list && list.map((chat) =>
        chat.username === username
          ? { ...chat, is_online: Boolean(f.is_online) }
          : chat
      )
    );
  });

  useWsEvent("authenticated", (f) => {
    const online = new Set(
      Array.isArray(f.online_usernames)
        ? f.online_usernames.map(String)
        : []
    );

    setData((list) =>
      list && list.map((chat) => ({
        ...chat,
        is_online: online.has(chat.username),
      }))
    );
  });

  useWsEvent("new_message", (f) => {
    const id = String(f.message_id);

    if (f.replay || counted.current.has(id)) return;

    counted.current.add(id);

    const from = String(f.sender_username);
    const existingChat = chats?.find((c) => c.username === from);

    setData((list) => {
      const old = list?.find((c) => c.username === from);

      const updated: Conversation = {
        ...old,
        username: from,
        unread_count: (old?.unread_count ?? 0) + 1,
        last_message_at: String(f.created_at),
      };

      return [
        updated,
        ...(list ?? []).filter((c) => c.username !== from),
      ];
    });

    if (!existingChat) {
      reload();
    }
  });

  return (
    <ListState
      loading={loading}
      error={error}
      onRetry={reload}
      isEmpty={!chats?.length}
      what="chats"
      empty={[
        "No conversations yet.",
        "Start a chat from the Discover tab.",
      ]}
    >
      {chats?.map((chat) => (
        <ConversationRow key={chat.username} chat={chat} />
      ))}
    </ListState>
  );
}

