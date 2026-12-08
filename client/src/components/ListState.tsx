import type { ReactNode } from "react";

interface Props {
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  isEmpty: boolean;
  what: string; // e.g. "chats" -> "Loading chats…"
  empty: [title: string, hint: string];
  children: ReactNode;
}

// Shows loading / error+retry / empty, otherwise the list itself.
export function ListState({ loading, error, onRetry, isEmpty, what, empty, children }: Props) {
  if (loading) {
    return (
      <div className="chats-state" role="status">
        <span className="chats-spinner" aria-hidden="true" />
        <p>Loading {what}…</p>
      </div>
    );
  }
  if (error) {
    return (
      <div className="chats-state" role="alert">
        <p>{error}</p>
        <button className="chats-action-link" type="button" onClick={onRetry}>
          Try again
        </button>
      </div>
    );
  }
  if (isEmpty) {
    return (
      <div className="chats-state">
        <p>{empty[0]}</p>
        <p className="chats-state-hint">{empty[1]}</p>
      </div>
    );
  }
  return children;
}
