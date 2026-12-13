import json

from app.core.auth import decode_access_token
from app.db import get_pool
from app.managers import CommunicationManager, connection_manager
from app.metrics import estimate_json_bytes, record_ws_frame_in
from app.utils import get_online_usernames, logger
from app.websocket_messages import ServerWebSocketMessageType
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

router = APIRouter(prefix="/ws")


async def get_username_from_token(token: str) -> str:
    """Validate JWT access token and return username."""
    username = decode_access_token(token)
    user = await get_pool().fetchrow(
        "SELECT username FROM users WHERE username = $1",
        username,
    )
    if user is None:
        raise ValueError("unknown_user")
    return username


@router.websocket("")
async def websocket_endpoint(
    websocket: WebSocket,
    token: str = Query(..., description="JWT access token"),
):
    client_ip = websocket.client.host if websocket.client else "unknown"

    # Authenticate using JWT token
    try:
        username = await get_username_from_token(token)
    except ValueError as e:
        await websocket.close(code=4001, reason=str(e))
        return
    except Exception:
        await websocket.close(code=4001, reason="invalid_token")
        return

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

            if isinstance(message, dict) and message.get("type") == "send_message":
                logger.info(
                    "Encrypted WebSocket message: "
                    f"nonce={str(message.get('encryption_nonce', ''))[:64]!r}, "
                    f"ciphertext={str(message.get('ciphertext', ''))[:120]!r}"
                )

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
