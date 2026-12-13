import time

from app.metrics import (
    estimate_json_bytes,
    observe_active_connections,
    record_ws_send,
)
from app.utils import logger
from app.websocket_messages import ServerWebSocketMessageType
from fastapi import WebSocket, WebSocketDisconnect


class ConnectionManager:
    """Track the active WebSocket connection for each username."""

    def __init__(self) -> None:
        self.active_connections: dict[str, WebSocket] = {}
        self._client_ips: dict[str, str] = {}

    async def connect(
        self, username: str, websocket: WebSocket, client_ip: str
    ) -> None:
        await websocket.accept()
        old_websocket = self.active_connections.get(username)
        old_client_ip = self._client_ips.get(username, "unknown")
        self.active_connections[username] = websocket
        self._client_ips[username] = client_ip
        observe_active_connections()

        if old_websocket is not None and old_websocket is not websocket:
            logger.info(
                f"Replacing WebSocket for user {username!r} from {old_client_ip} "
                f"with a connection from {client_ip}"
            )
            try:
                await old_websocket.send_json({
                    "type": "error",
                    "error_code": "session_replaced",
                    "error_detail": "Your account was opened on another device.",
                })
            except (OSError, RuntimeError, WebSocketDisconnect):
                pass

            await self.disconnect(
                username,
                old_websocket,
                reason="Session replaced",
                client_ip=old_client_ip,
            )
        else:
            logger.info(f"WebSocket connected for user {username!r} from {client_ip}")

        await self._broadcast_presence_changed(username, True)

    async def disconnect(
        self,
        username: str,
        websocket: WebSocket,
        reason: str = "Connection closed",
        client_ip: str = "unknown",
    ) -> None:
        # Don't remove a newer connection or broadcast offline for a stale socket.
        was_active = self.active_connections.get(username) is websocket
        if was_active:
            del self.active_connections[username]
            client_ip = self._client_ips.pop(username, client_ip)
            logger.info(
                f"Removing WebSocket for user {username!r} from {client_ip}: {reason}"
            )
        else:
            logger.debug(
                f"Closing stale WebSocket for user {username!r} from {client_ip}; "
                "keeping the current connection"
            )

        try:
            await websocket.close(
                code=4002 if reason == "Session replaced" else 1000,
                reason=reason,
            )
            logger.info(
                f"Closed WebSocket for user {username!r} from {client_ip}: {reason}"
            )
        except (OSError, RuntimeError, WebSocketDisconnect):
            # The socket may already be closed or disconnected.
            logger.debug(
                f"WebSocket for user {username!r} from {client_ip} was already closed"
            )

        from app.utils.http_presence import get_http_online_users

        if was_active and username not in get_http_online_users():
            await self._broadcast_presence_changed(username, False)

    async def _broadcast_presence_changed(self, username: str, is_online: bool) -> None:
        message = {
            "type": ServerWebSocketMessageType.PRESENCE_CHANGED.value,
            "username": username,
            "is_online": is_online,
        }
        payload_bytes = estimate_json_bytes(message)
        for recipient, websocket in list(self.active_connections.items()):
            if recipient == username:
                continue

            start = time.perf_counter()
            try:
                await websocket.send_json(message)
            except (OSError, RuntimeError, WebSocketDisconnect):
                logger.debug(
                    f"Could not broadcast presence for {username!r} to {recipient!r}"
                )
            else:
                record_ws_send((time.perf_counter() - start) * 1000.0, payload_bytes)

    def get_connection(self, username: str) -> WebSocket | None:
        return self.active_connections.get(username)


connection_manager = ConnectionManager()
