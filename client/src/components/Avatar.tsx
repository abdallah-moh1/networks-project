import { UserRound } from "lucide-react";

// Round placeholder avatar, with an optional online/offline dot.
export function Avatar({ large = false, online }: { large?: boolean; online?: boolean }) {
  const avatar = (
    <span className={`chat-avatar${large ? " chat-avatar-large" : ""}`} aria-hidden="true">
      <UserRound size={large ? 20 : 22} strokeWidth={1.75} />
    </span>
  );
  if (online === undefined) return avatar;
  return (
    <span className="avatar-wrap" aria-hidden="true">
      {avatar}
      <span className={`status-dot ${online ? "is-online" : ""}`} />
    </span>
  );
}
