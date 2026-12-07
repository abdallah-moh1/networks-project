export interface PresenceChangedEvent {
  username: string;
  is_online: boolean;
}

export interface AuthenticatedEvent {
  online_usernames: string[];
}

export interface WsEventMap {
  presence_changed: PresenceChangedEvent;
  authenticated: AuthenticatedEvent;
}

const WS_EVENT_NAMES: { [K in keyof WsEventMap]: string } = {
  presence_changed: "messaging:ws:presence_changed",
  authenticated: "messaging:ws:authenticated",
};

const fallbackTarget = new EventTarget();

function getEventTarget(): EventTarget {
  return typeof window !== "undefined" ? window : fallbackTarget;
}

export function isPresenceChangedEvent(
  value: unknown,
): value is PresenceChangedEvent {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.username === "string" &&
    candidate.username.length > 0 &&
    typeof candidate.is_online === "boolean"
  );
}

export function isAuthenticatedEvent(
  value: unknown,
): value is AuthenticatedEvent {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    Array.isArray(candidate.online_usernames) &&
    candidate.online_usernames.every(
      (item) => typeof item === "string" && item.length > 0,
    )
  );
}

const VALIDATORS: {
  [K in keyof WsEventMap]: (value: unknown) => value is WsEventMap[K];
} = {
  presence_changed: isPresenceChangedEvent,
  authenticated: isAuthenticatedEvent,
};

export const wsEvents = {
  emit<K extends keyof WsEventMap>(type: K, payload: WsEventMap[K]): void {
    const validate = VALIDATORS[type];
    if (!validate(payload)) return;
    getEventTarget().dispatchEvent(
      new CustomEvent(WS_EVENT_NAMES[type], { detail: payload }),
    );
  },

  on<K extends keyof WsEventMap>(
    type: K,
    listener: (payload: WsEventMap[K]) => void,
  ): () => void {
    const validate = VALIDATORS[type];
    const eventName = WS_EVENT_NAMES[type];
    const target = getEventTarget();

    const handleEvent = (event: Event) => {
      const detail = (event as CustomEvent<unknown>).detail;
      if (validate(detail)) listener(detail);
    };

    target.addEventListener(eventName, handleEvent);
    return () => target.removeEventListener(eventName, handleEvent);
  },
};

export function publishPresenceChanged(event: PresenceChangedEvent): void {
  wsEvents.emit("presence_changed", event);
}

export function subscribeToPresenceChanged(
  listener: (event: PresenceChangedEvent) => void,
): () => void {
  return wsEvents.on("presence_changed", listener);
}

export function publishAuthenticated(event: AuthenticatedEvent): void {
  wsEvents.emit("authenticated", event);
}

export function subscribeToAuthenticated(
  listener: (event: AuthenticatedEvent) => void,
): () => void {
  return wsEvents.on("authenticated", listener);
}
