import json

from app.managers import CommunicationManager, connection_manager
from app.metrics import estimate_json_bytes, record_ws_frame_in
from app.utils import get_online_usernames, logger
from app.websocket_messages import ServerWebSocketMessageType
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter(prefix="/ws")


@router.websocket("")
async def websocket_endpoint(websocket: WebSocket, username: str):
    # TODO: Connect this to Person 1's implementation.
    # Resolve username from the authenticated access token before accepting.
    client_ip = websocket.client.host if websocket.client else "unknown"
    await connection_manager.connect(username, websocket, client_ip)

    await CommunicationManager.send_json(
        username,
        {
            "type": ServerWebSocketMessageType.AUTHENTICATED.value,
            "online_usernames": sorted(get_online_usernames() - {username}),
        },
    )

    try:
        while True:
            try:
                message = await websocket.receive_json()
            except (json.JSONDecodeError, UnicodeDecodeError):
                logger.warning(f"Invalid JSON from user {username!r} at {client_ip}")
                if connection_manager.get_connection(username) is not websocket:
                    break
                await CommunicationManager.send_error(
                    username,
                    "malformed_frame",
                    "WebSocket message must contain valid JSON.",
                )
                continue

            if connection_manager.get_connection(username) is not websocket:
                logger.debug(
                    f"Ignoring a message from a replaced connection for "
                    f"{username!r} at {client_ip}"
                )
                break

            record_ws_frame_in(estimate_json_bytes(message))

            await CommunicationManager.handle_message(
                username=username,
                client_ip=client_ip,
                message=message,
            )
    except WebSocketDisconnect:
        pass
    finally:
        await connection_manager.disconnect(
            username=username,
            websocket=websocket,
            client_ip=client_ip,
        )
