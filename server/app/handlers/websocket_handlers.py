from app.managers.communication_manager import CommunicationManager
from app.websocket_messages import ClientWebSocketMessageType


class WebsocketHandlers:
    """Handlers for incoming WebSocket message types."""

    @staticmethod
    async def handle_sync_request(username: str, message: dict[str, object]) -> None:
        await CommunicationManager.send_json(
            username,
            {
                "type": "message_received",
                "message_type": ClientWebSocketMessageType.SYNC_REQUEST.value,
                "message": message,
            },
        )

    @staticmethod
    async def handle_send_message(username: str, message: dict[str, object]) -> None:
        await CommunicationManager.send_json(
            username,
            {
                "type": "message_received",
                "message_type": ClientWebSocketMessageType.SEND_MESSAGE.value,
                "message": message,
            },
        )

    @staticmethod
    async def handle_confirm_delivery(
        username: str, message: dict[str, object]
    ) -> None:
        await CommunicationManager.send_json(
            username,
            {
                "type": "message_received",
                "message_type": ClientWebSocketMessageType.CONFIRM_DELIVERY.value,
                "message": message,
            },
        )

    @staticmethod
    async def handle_confirm_seen(username: str, message: dict[str, object]) -> None:
        await CommunicationManager.send_json(
            username,
            {
                "type": "message_received",
                "message_type": ClientWebSocketMessageType.CONFIRM_SEEN.value,
                "message": message,
            },
        )
