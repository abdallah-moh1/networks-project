from app.db import get_pool
from app.routes.users import get_current_user
from fastapi import APIRouter, Depends, HTTPException

router = APIRouter(prefix="/chats")


@router.get("/{username}/history")
async def get_chat_history(
    username: str, current_user: str = Depends(get_current_user)
):
    """Return the chronological message history shared with a user."""
    pool = get_pool()
    counterpart_exists = await pool.fetchval(
        "SELECT EXISTS(SELECT 1 FROM users WHERE username = $1)",
        username,
    )
    if not counterpart_exists:
        raise HTTPException(status_code=404, detail="unknown_user")

    rows = await pool.fetch(
        """
        SELECT message_id, sender_username, recipient_username,
               encryption_nonce, ciphertext, created_at, delivered_at, read_at
        FROM messages
        WHERE (sender_username = $1 AND recipient_username = $2)
           OR (sender_username = $2 AND recipient_username = $1)
        ORDER BY created_at, message_id
        """,
        current_user,
        username,
    )
    return [dict(row) for row in rows]
