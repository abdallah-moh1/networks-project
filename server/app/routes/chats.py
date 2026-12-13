from app.db import get_pool
from app.core.auth import get_current_user
from app.utils import get_online_usernames
from fastapi import APIRouter, Depends

router = APIRouter(prefix="/chats")


@router.get("")
async def list_chats(username: str = Depends(get_current_user)):
    """List conversations with profile names and online status."""
    rows = await get_pool().fetch(
        """
        WITH conversations AS (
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
        )
        SELECT
            conversations.username,
            users.first_name,
            users.last_name,
            conversations.unread_count,
            conversations.last_message_at
        FROM conversations
        LEFT JOIN users
            ON users.username = conversations.username
        ORDER BY conversations.last_message_at DESC
        """,
        username,
    )

    online_usernames = get_online_usernames()

    return [
        {
            **dict(row),
            "is_online": row["username"] in online_usernames,
        }
        for row in rows
    ]