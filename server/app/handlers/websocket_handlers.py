import time
from datetime import datetime
from uuid import UUID

from app.db import get_pool
from fastapi import HTTPException
from app.managers.communication_manager import CommunicationManager
from app.metrics import record_db_handle


class WebsocketHandlers:
    """Handlers for incoming WebSocket message types."""

    @staticmethod
    def _parse_created_at(value: str) -> datetime:
        return datetime.fromisoformat(
            value.replace("Z", "+00:00").replace("z", "+00:00")
        )

    @staticmethod
    async def handle_sync_request(username: str, message: dict[str, object]) -> None:
        last_received_at_value = message["last_received_at"]
        last_received_at = (
            WebsocketHandlers._parse_created_at(str(last_received_at_value))
            if last_received_at_value is not None
            else None
        )

        db_start = time.perf_counter()
        try:
            async with get_pool().acquire() as connection:
                rows = await connection.fetch(
                    """
                    SELECT message_id, sender_username, encryption_nonce, ciphertext,
                           created_at
                    FROM messages
                    WHERE recipient_username = $1
                      AND (
                          $2::timestamptz IS NULL
                          OR delivered_at IS NULL
                          OR created_at > $2
                      )
                    ORDER BY created_at, message_id
                    """,
                    username,
                    last_received_at,
                )
        finally:
            record_db_handle((time.perf_counter() - db_start) * 1000.0)

        for row in rows:
            await CommunicationManager.send_json(
                username,
                {
                    "type": "new_message",
                    "message_id": str(row["message_id"]),
                    "sender_username": row["sender_username"],
                    "encryption_nonce": row["encryption_nonce"],
                    "ciphertext": row["ciphertext"],
                    "created_at": row["created_at"].isoformat(),
                },
            )

        await CommunicationManager.send_json(username, {"type": "sync_complete"})

    @staticmethod
    async def handle_send_message(username: str, message: dict[str, object], http: bool = False) -> None:
        message_id = UUID(str(message["message_id"]))
        recipient_username = str(message["recipient_username"])
        encryption_nonce = str(message["encryption_nonce"])
        ciphertext = str(message["ciphertext"])
        created_at = WebsocketHandlers._parse_created_at(str(message["created_at"]))
        error: tuple[str, str] | None = None
        inserted = None

        db_start = time.perf_counter()
        try:
            async with get_pool().acquire() as connection:
                async with connection.transaction():
                    recipient_exists = await connection.fetchval(
                        "SELECT EXISTS(SELECT 1 FROM users WHERE username = $1)",
                        recipient_username,
                    )
                    if not recipient_exists:
                        error = ("unknown_recipient", "The recipient does not exist.")
                    else:
                        inserted = await connection.fetchrow(
                            """
                            INSERT INTO messages (
                                message_id,
                                sender_username,
                                recipient_username,
                                encryption_nonce,
                                ciphertext,
                                created_at
                            )
                            VALUES ($1, $2, $3, $4, $5, $6)
                            ON CONFLICT (message_id) DO NOTHING
                            RETURNING message_id
                            """,
                            message_id,
                            username,
                            recipient_username,
                            encryption_nonce,
                            ciphertext,
                            created_at,
                        )
                        if inserted is None:
                            existing = await connection.fetchrow(
                                """
                                SELECT sender_username, recipient_username,
                                       encryption_nonce, ciphertext, created_at
                                FROM messages
                                WHERE message_id = $1
                                """,
                                message_id,
                            )
                            if (
                                existing is None
                                or existing["sender_username"] != username
                                or existing["recipient_username"] != recipient_username
                                or existing["encryption_nonce"] != encryption_nonce
                                or existing["ciphertext"] != ciphertext
                                or existing["created_at"] != created_at
                            ):
                                error = (
                                    "malformed_frame",
                                    "message_id has already been used for a different "
                                    "message.",
                                )
        finally:
            record_db_handle((time.perf_counter() - db_start) * 1000.0)

        if error is not None:
            if http:
                raise HTTPException(status_code=400, detail=error[0])
            await CommunicationManager.send_error(
                username,
                error[0],
                error[1],
            )
            return

        await CommunicationManager.send_json(
            username,
            {
                "type": "message_stored",
                "message_id": str(message_id),
            },
        )

        if inserted is not None:
            await CommunicationManager.send_json(
                recipient_username,
                {
                    "type": "new_message",
                    "message_id": str(message_id),
                    "sender_username": username,
                    "encryption_nonce": encryption_nonce,
                    "ciphertext": ciphertext,
                    "created_at": str(message["created_at"]),
                },
            )

    @staticmethod
    async def handle_confirm_delivery(
        username: str, message: dict[str, object], http: bool = False
    ) -> None:
        message_id = UUID(str(message["message_id"]))
        db_start = time.perf_counter()
        try:
            async with get_pool().acquire() as connection:
                async with connection.transaction():
                    updated = await connection.fetchrow(
                        """
                        UPDATE messages
                        SET delivered_at = NOW()
                        WHERE message_id = $1
                          AND recipient_username = $2
                          AND delivered_at IS NULL
                        RETURNING sender_username
                        """,
                        message_id,
                        username,
                    )

                    if updated is not None:
                        sender_username = updated["sender_username"]
                        invalid_receipt = False
                    else:
                        existing = await connection.fetchrow(
                            """
                            SELECT recipient_username
                            FROM messages
                            WHERE message_id = $1
                            """,
                            message_id,
                        )
                        invalid_receipt = (
                            existing is None
                            or existing["recipient_username"] != username
                        )
                        sender_username = None
        finally:
            record_db_handle((time.perf_counter() - db_start) * 1000.0)

        if invalid_receipt:
            if http:
                raise HTTPException(status_code=400, detail="invalid_receipt")
            await CommunicationManager.send_error(
                username,
                "invalid_receipt",
                "The message cannot be marked delivered by this user.",
            )
        elif sender_username is not None:
            await CommunicationManager.send_json(
                sender_username,
                {
                    "type": "message_delivered",
                    "message_id": str(message_id),
                },
            )

    @staticmethod
    async def handle_confirm_seen(username: str, message: dict[str, object], http: bool = False) -> None:
        message_ids = list(
            dict.fromkeys(UUID(str(value)) for value in message["message_ids"])
        )
        newly_read_by_sender: dict[str, list[UUID]] = {}
        read_at_by_id: dict[UUID, datetime] = {}

        db_start = time.perf_counter()
        try:
            async with get_pool().acquire() as connection:
                async with connection.transaction():
                    rows = await connection.fetch(
                        """
                        SELECT message_id, sender_username, recipient_username, read_at
                        FROM messages
                        WHERE message_id = ANY($1::uuid[])
                        ORDER BY message_id
                        FOR UPDATE
                        """,
                        message_ids,
                    )
                    rows_by_id = {row["message_id"]: row for row in rows}
                    invalid_receipt = len(rows_by_id) != len(message_ids) or any(
                        message_id not in rows_by_id
                        or rows_by_id[message_id]["recipient_username"] != username
                        for message_id in message_ids
                    )

                    if not invalid_receipt:
                        newly_read_ids = {
                            message_id
                            for message_id in message_ids
                            if rows_by_id[message_id]["read_at"] is None
                        }
                        updated_rows = await connection.fetch(
                            """
                            UPDATE messages
                            SET read_at = COALESCE(read_at, NOW()),
                                delivered_at = COALESCE(delivered_at, NOW())
                            WHERE message_id = ANY($1::uuid[])
                              AND recipient_username = $2
                            RETURNING message_id, sender_username, read_at
                            """,
                            message_ids,
                            username,
                        )
                        for row in updated_rows:
                            message_id = row["message_id"]
                            if message_id in newly_read_ids:
                                newly_read_by_sender.setdefault(
                                    row["sender_username"], []
                                ).append(message_id)
                                read_at_by_id[message_id] = row["read_at"]
        finally:
            record_db_handle((time.perf_counter() - db_start) * 1000.0)

        if invalid_receipt:
            if http:
                raise HTTPException(status_code=400, detail="invalid_receipt")
            await CommunicationManager.send_error(
                username,
                "invalid_receipt",
                "Every message must exist and be addressed to this reader.",
            )
            return

        for sender_username, newly_read_ids_for_sender in newly_read_by_sender.items():
            read_at = read_at_by_id[newly_read_ids_for_sender[0]]
            await CommunicationManager.send_json(
                sender_username,
                {
                    "type": "confirm_seen",
                    "message_ids": [
                        str(message_id) for message_id in newly_read_ids_for_sender
                    ],
                    "read_at": read_at.isoformat(),
                },
            )
