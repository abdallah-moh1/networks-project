from app.db import get_pool
from app.routes.users import get_current_user
from fastapi import APIRouter, Depends

router = APIRouter(prefix="/chats")


@router.get("")
async def list_chats(username: str = Depends(get_current_user)):
    """List conversations involving the authenticated user, newest first."""
    rows = await get_pool().fetch(
        """
        SELECT
            CASE
                WHEN sender_username = $1 THEN recipient_username
                ELSE sender_username
            END AS username,
            COUNT(*) FILTER (
                WHERE recipient_username = $1 AND read_at IS NULL
            )::int AS unread_count,
            MAX(created_at) AS last_message_at
        FROM messages
        WHERE sender_username = $1 OR recipient_username = $1
        GROUP BY
            CASE
                WHEN sender_username = $1 THEN recipient_username
                ELSE sender_username
            END
        ORDER BY MAX(created_at) DESC
        """,
        username,
    )
    return [dict(row) for row in rows]
