export interface IncomingChatMessage {
  message_id: string;
  sender_username: string;
  created_at: string;
}

const incomingMessageEvent = "messaging:new-message";

function isIncomingChatMessage(value: unknown): value is IncomingChatMessage {
  if (!value || typeof value !== "object") return false;

  const message = value as Record<string, unknown>;
  return (
    typeof message.message_id === "string" &&
    typeof message.sender_username === "string" &&
    typeof message.created_at === "string" &&
    Number.isFinite(Date.parse(message.created_at))
  );
}

export function publishIncomingChatMessage(message: IncomingChatMessage): void {
  window.dispatchEvent(
    new CustomEvent(incomingMessageEvent, { detail: message }),
  );
}

export function subscribeToIncomingChatMessages(
  listener: (message: IncomingChatMessage) => void,
): () => void {
  const handleEvent = (event: Event) => {
    const message = (event as CustomEvent<unknown>).detail;
    if (isIncomingChatMessage(message)) listener(message);
  };

  window.addEventListener(incomingMessageEvent, handleEvent);
  return () => window.removeEventListener(incomingMessageEvent, handleEvent);
}
