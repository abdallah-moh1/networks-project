from fastapi import APIRouter, Depends, HTTPException
from app.core.auth import get_current_user
from app.db import get_pool
from app.handlers import WebsocketHandlers
from app.websocket_messages import (
    validate_client_message,
    WebSocketMessageValidationError,
)
from app.utils import logger
from app.utils.online_users import get_online_usernames
from app.utils.http_presence import touch_http_user

router = APIRouter(prefix="/messages", tags=["HTTP messaging"])


@router.post("/send")
async def send_message(
    body: dict,
    username: str = Depends(get_current_user),
):
    try:
        frame = validate_client_message(body)
    except WebSocketMessageValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if frame.type != "send_message":
        raise HTTPException(status_code=400, detail="invalid_message_type")

    data = frame.model_dump()

    logger.info(
        f"Encrypted HTTP message: "
        f"nonce={data['encryption_nonce'][:64]!r}, "
        f"ciphertext={data['ciphertext'][:120]!r}"
    )

    await WebsocketHandlers.handle_send_message(
        username, data, http=True
    )

    return {
        "type": "message_stored",
        "message_id": data["message_id"],
    }


@router.get("/poll")
async def poll_messages(
    username: str = Depends(get_current_user),
):
    await touch_http_user(username)

    rows = await get_pool().fetch(
        """
        SELECT message_id, sender_username, recipient_username,
               encryption_nonce, ciphertext, created_at,
               delivered_at, read_at
        FROM messages
        WHERE sender_username = $1 OR recipient_username = $1
        ORDER BY created_at, message_id
        """,
        username,
    )

    return {
        "messages": [dict(row) for row in rows],
        "online_usernames": sorted(
            get_online_usernames() - {username}
        ),
    }


@router.post("/receipt")
async def confirm_receipt(
    body: dict,
    username: str = Depends(get_current_user),
):
    try:
        frame = validate_client_message(body)
    except WebSocketMessageValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    data = frame.model_dump()

    if frame.type == "confirm_delivery":
        await WebsocketHandlers.handle_confirm_delivery(
            username, data, http=True
        )
    elif frame.type == "confirm_seen":
        await WebsocketHandlers.handle_confirm_seen(
            username, data, http=True
        )
    else:
        raise HTTPException(status_code=400, detail="invalid_receipt_type")

    return {"ok": True}
