import time
from types import MappingProxyType

from app.managers.connection_manager import connection_manager
from app.metrics import estimate_json_bytes, record_ws_send
from app.utils import logger
from app.websocket_messages import (
    ClientWebSocketMessageType,
    ServerWebSocketMessageType,
    WebSocketMessageValidationError,
    validate_client_message,
)


class CommunicationManager:
    """Dispatch incoming WebSocket messages by protocol type."""

    _HANDLERS = MappingProxyType(
        {
            ClientWebSocketMessageType.SYNC_REQUEST.value: "handle_sync_request",
            ClientWebSocketMessageType.SEND_MESSAGE.value: "handle_send_message",
            ClientWebSocketMessageType.CONFIRM_DELIVERY.value: (
                "handle_confirm_delivery"
            ),
            ClientWebSocketMessageType.CONFIRM_SEEN.value: "handle_confirm_seen",
        }
    )

    @staticmethod
    async def handle_message(
        username: str,
        client_ip: str,
        message: object,
    ) -> None:
        try:
            validated_message = validate_client_message(message)
        except WebSocketMessageValidationError as exc:
            logger.warning(
                f"Invalid WebSocket message from user {username!r} at {client_ip}"
            )
            await CommunicationManager.send_error(
                username,
                "malformed_frame",
                str(exc),
            )
            return

        raw_message_type = validated_message.type
        logger.info(
            f"WebSocket message from user {username!r} at {client_ip}: "
            f"type={raw_message_type[:64]!r}"
        )

        handler_name = CommunicationManager._HANDLERS[raw_message_type]

        from app.handlers import WebsocketHandlers

        handler = getattr(WebsocketHandlers, handler_name)
        await handler(username, validated_message.model_dump())

    @staticmethod
    async def send_json(username: str, message: dict[str, object]) -> None:
        websocket = connection_manager.get_connection(username)
        message_type = message.get("type", "unknown")
        if websocket is None:
            logger.warning(
                f"Cannot send WebSocket message type {message_type!r} to "
                f"{username!r}: no active connection"
            )
            return

        start = time.perf_counter()
        try:
            await websocket.send_json(message)
        except (OSError, RuntimeError):
            logger.warning(
                f"Failed to send WebSocket message type {message_type!r} "
                f"to {username!r}"
            )
        else:
            record_ws_send(
                (time.perf_counter() - start) * 1000.0,
                estimate_json_bytes(message),
            )

    @staticmethod
    async def send_error(
        username: str,
        error_code: str,
        error_detail: str,
    ) -> None:
        await CommunicationManager.send_json(
            username,
            {
                "type": ServerWebSocketMessageType.ERROR.value,
                "error_code": error_code,
                "error_detail": error_detail,
            },
        )
