import { memo, useRef } from "react";
import { Link } from "react-router-dom";
import { Avatar } from "../components/Avatar";
import { ListState } from "../components/ListState";
import { useApi } from "../hooks/useApi";
import { useWsEvent } from "../hooks/useWsEvent";
import { formatChatTime } from "../lib/time";

interface Conversation {
  username: string;
  unread_count: number;
  last_message_at: string | null;
}

const ConversationRow = memo(function ConversationRow({ chat }: { chat: Conversation }) {
  const unread = chat.unread_count;
  return (
    <Link className="conversation-row" to={`/chats/${encodeURIComponent(chat.username)}`}>
      <Avatar />
      <span className="conversation-copy">
        <span className="conversation-name">{chat.username}</span>
      </span>
      <span className="conversation-meta">
        <time className="conversation-time">{formatChatTime(chat.last_message_at)}</time>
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
  const { data: chats, setData, error, loading, reload } = useApi<Conversation[]>("/api/chats");
  const counted = useRef(new Set<string>());

  // Live message -> move that chat to the top and bump its unread badge.
  useWsEvent("new_message", (f) => {
    const id = String(f.message_id);
    if (f.replay || counted.current.has(id)) return;
    counted.current.add(id);
    const from = String(f.sender_username);
    setData((list) => {
      const old = list?.find((c) => c.username === from);
      const updated = { username: from, unread_count: (old?.unread_count ?? 0) + 1, last_message_at: String(f.created_at) };
      return [updated, ...(list ?? []).filter((c) => c.username !== from)];
    });
  });

  return (
    <ListState
      loading={loading}
      error={error}
      onRetry={reload}
      isEmpty={!chats?.length}
      what="chats"
      empty={["No conversations yet.", "Start a chat from the Discover tab."]}
    >
      {chats?.map((chat) => <ConversationRow key={chat.username} chat={chat} />)}
    </ListState>
  );
}
