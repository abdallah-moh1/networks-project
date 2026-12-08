// Subscribe a component to one WebSocket frame type. The handler can change
// every render without re-subscribing (kept in a ref).
import { useEffect, useRef } from "react";
import { onWsEvent, type ServerFrame } from "../lib/ws";

export function useWsEvent(type: string, handler: (frame: ServerFrame) => void) {
  const latest = useRef(handler);
  useEffect(() => {
    latest.current = handler;
  });
  useEffect(() => onWsEvent(type, (frame) => latest.current(frame)), [type]);
}
