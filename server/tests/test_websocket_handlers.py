import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.handlers.websocket_handlers import WebsocketHandlers
from app.websocket_messages import (
    WebSocketMessageValidationError,
    validate_client_message,
    validate_server_message,
)


class _AsyncContext:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class _FakeConnection:
    def __init__(self):
        self.users = {"alice", "bob", "carol"}
        self.messages = {}
        self.seen_update_calls = 0

    def transaction(self):
        return _AsyncContext(self)

    async def fetchval(self, query, *args):
        if "SELECT EXISTS" in query:
            return args[0] in self.users
        raise AssertionError(f"Unexpected fetchval query: {query}")

    async def fetchrow(self, query, *args):
        if "INSERT INTO messages" in query:
            message_id, sender, recipient, nonce, ciphertext, created_at = args
            if message_id in self.messages:
                return None
            self.messages[message_id] = {
                "message_id": message_id,
                "sender_username": sender,
                "recipient_username": recipient,
                "encryption_nonce": nonce,
                "ciphertext": ciphertext,
                "created_at": created_at,
                "delivered_at": None,
                "read_at": None,
            }
            return {"message_id": message_id}

        if "SELECT sender_username, recipient_username," in query:
            return self.messages.get(args[0])

        if "SET delivered_at = NOW()" in query:
            message = self.messages.get(args[0])
            if (
                message is not None
                and message["recipient_username"] == args[1]
                and message["delivered_at"] is None
            ):
                message["delivered_at"] = datetime.now(timezone.utc)
                return {"sender_username": message["sender_username"]}
            return None

        if "SELECT recipient_username" in query:
            message = self.messages.get(args[0])
            if message is None:
                return None
            return {"recipient_username": message["recipient_username"]}

        raise AssertionError(f"Unexpected fetchrow query: {query}")

    async def fetch(self, query, *args):
        if query.lstrip().startswith("SELECT message_id, sender_username"):
            return [
                {
                    "message_id": message_id,
                    "sender_username": self.messages[message_id]["sender_username"],
                    "recipient_username": self.messages[message_id][
                        "recipient_username"
                    ],
                    "read_at": self.messages[message_id]["read_at"],
                }
                for message_id in args[0]
                if message_id in self.messages
            ]

        if query.lstrip().startswith("UPDATE messages"):
            self.seen_update_calls += 1
            message_ids, sender, recipient = args
            now = datetime.now(timezone.utc)
            updated = []
            for message_id in message_ids:
                message = self.messages[message_id]
                if (
                    message["sender_username"] == sender
                    and message["recipient_username"] == recipient
                ):
                    if message["read_at"] is None:
                        message["read_at"] = now
                    if message["delivered_at"] is None:
                        message["delivered_at"] = now
                    updated.append(
                        {
                            "message_id": message_id,
                            "read_at": message["read_at"],
                        }
                    )
            return updated

        raise AssertionError(f"Unexpected fetch query: {query}")


class _FakePool:
    def __init__(self, connection):
        self.connection = connection

    def acquire(self):
        return _AsyncContext(self.connection)


class WebsocketHandlersTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = _FakeConnection()
        self.pool = _FakePool(self.connection)
        self.send_json = patch(
            "app.handlers.websocket_handlers.CommunicationManager.send_json",
            new_callable=AsyncMock,
        )
        self.send_error = patch(
            "app.handlers.websocket_handlers.CommunicationManager.send_error",
            new_callable=AsyncMock,
        )
        self.get_pool = patch(
            "app.handlers.websocket_handlers.get_pool", return_value=self.pool
        )
        self.send_json_mock = self.send_json.start()
        self.send_error_mock = self.send_error.start()
        self.get_pool.start()
        self.addCleanup(self.send_json.stop)
        self.addCleanup(self.send_error.stop)
        self.addCleanup(self.get_pool.stop)

    @staticmethod
    def _send_message(message_id=None, **overrides):
        payload = {
            "type": "send_message",
            "message_id": str(message_id or uuid4()),
            "recipient_username": "bob",
            "encryption_nonce": "nonce",
            "ciphertext": "encrypted",
            "created_at": "2026-12-06T20:00:00+00:00",
        }
        payload.update(overrides)
        return payload

    async def _store_message(self, sender="alice", recipient="bob"):
        message_id = uuid4()
        await WebsocketHandlers.handle_send_message(
            sender,
            self._send_message(message_id, recipient_username=recipient),
        )
        self.send_json_mock.reset_mock()
        self.send_error_mock.reset_mock()
        return message_id

    async def test_send_stores_and_delivers_only_once_on_retry(self):
        message_id = uuid4()
        payload = self._send_message(message_id)

        await WebsocketHandlers.handle_send_message("alice", payload)
        await WebsocketHandlers.handle_send_message("alice", payload)

        self.assertEqual(len(self.connection.messages), 1)
        self.assertEqual(
            [call.args[0] for call in self.send_json_mock.call_args_list],
            ["alice", "bob", "alice"],
        )
        self.assertEqual(
            self.send_json_mock.call_args_list[1].args[1]["type"], "new_message"
        )
        self.assertEqual(
            self.send_json_mock.call_args_list[2].args[1]["type"], "message_stored"
        )
        self.send_error_mock.assert_not_awaited()

    async def test_send_rejects_unknown_recipient(self):
        payload = self._send_message(recipient_username="dave")

        await WebsocketHandlers.handle_send_message("alice", payload)

        self.send_error_mock.assert_awaited_once_with(
            "alice", "unknown_recipient", "The recipient does not exist."
        )
        self.assertFalse(self.connection.messages)
        self.send_json_mock.assert_not_awaited()

    async def test_send_rejects_sender_mismatch(self):
        payload = self._send_message(sender_username="mallory")

        await WebsocketHandlers.handle_send_message("alice", payload)

        self.send_error_mock.assert_awaited_once()
        self.assertEqual(
            self.send_error_mock.await_args.args[:2], ("alice", "malformed_frame")
        )
        self.assertFalse(self.connection.messages)

    async def test_reused_message_id_with_different_payload_is_rejected(self):
        message_id = uuid4()
        await WebsocketHandlers.handle_send_message(
            "alice", self._send_message(message_id)
        )
        self.send_error_mock.reset_mock()
        self.send_json_mock.reset_mock()

        await WebsocketHandlers.handle_send_message(
            "alice", self._send_message(message_id, ciphertext="different")
        )

        self.send_error_mock.assert_awaited_once()
        self.assertEqual(
            self.send_error_mock.await_args.args[:2], ("alice", "malformed_frame")
        )
        self.send_json_mock.assert_not_awaited()

    async def test_delivery_receipt_notifies_sender_once_and_checks_recipient(self):
        message_id = await self._store_message()
        receipt = {"type": "confirm_delivery", "message_id": str(message_id)}

        await WebsocketHandlers.handle_confirm_delivery("mallory", receipt)
        self.send_error_mock.assert_awaited_once_with(
            "mallory",
            "invalid_receipt",
            "The message cannot be marked delivered by this user.",
        )
        self.send_error_mock.reset_mock()

        await WebsocketHandlers.handle_confirm_delivery("bob", receipt)
        await WebsocketHandlers.handle_confirm_delivery("bob", receipt)

        self.assertEqual(self.send_json_mock.await_count, 1)
        self.assertEqual(self.send_json_mock.await_args.args[0], "alice")
        self.assertEqual(
            self.send_json_mock.await_args.args[1],
            {"type": "message_delivered", "message_id": str(message_id)},
        )
        self.send_error_mock.assert_not_awaited()

    async def test_seen_batch_updates_receipts_and_notifies_sender(self):
        first_id = await self._store_message()
        second_id = await self._store_message()
        await WebsocketHandlers.handle_confirm_seen(
            "bob",
            {
                "type": "confirm_seen",
                "sender_username": "alice",
                "message_ids": [str(first_id), str(second_id)],
            },
        )

        self.assertTrue(
            all(message["read_at"] for message in self.connection.messages.values())
        )
        notification = self.send_json_mock.await_args.args[1]
        self.assertEqual(notification["type"], "confirm_seen")
        self.assertEqual(notification["reader_username"], "bob")
        self.assertEqual(
            set(notification["message_ids"]), {str(first_id), str(second_id)}
        )
        self.assertTrue(notification["read_at"])
        self.send_error_mock.assert_not_awaited()

    async def test_seen_retry_preserves_first_timestamp_without_duplicate_notice(self):
        message_id = await self._store_message()
        receipt = {
            "type": "confirm_seen",
            "sender_username": "alice",
            "message_ids": [str(message_id)],
        }

        await WebsocketHandlers.handle_confirm_seen("bob", receipt)
        first_read_at = self.connection.messages[message_id]["read_at"]
        self.send_json_mock.reset_mock()

        await WebsocketHandlers.handle_confirm_seen("bob", receipt)

        self.assertEqual(self.connection.messages[message_id]["read_at"], first_read_at)
        self.send_json_mock.assert_not_awaited()
        self.send_error_mock.assert_not_awaited()

    async def test_seen_batch_rejects_mixed_authorization_without_updates(self):
        valid_id = await self._store_message()
        other_id = await self._store_message(sender="carol")

        await WebsocketHandlers.handle_confirm_seen(
            "bob",
            {
                "type": "confirm_seen",
                "sender_username": "alice",
                "message_ids": [str(valid_id), str(other_id)],
            },
        )

        self.assertEqual(self.connection.seen_update_calls, 0)
        self.assertIsNone(self.connection.messages[valid_id]["read_at"])
        self.send_error_mock.assert_awaited_once_with(
            "bob",
            "invalid_receipt",
            "Every message must belong to this reader and the declared sender.",
        )
        self.send_json_mock.assert_not_awaited()

    def test_protocol_accepts_optional_send_identity_and_invalid_receipt_code(self):
        parsed = validate_client_message(self._send_message(sender_username="alice"))
        self.assertEqual(parsed.sender_username, "alice")

        with self.assertRaises(WebSocketMessageValidationError):
            validate_client_message(
                {
                    "type": "confirm_seen",
                    "sender_username": "alice",
                    "message_ids": [],
                }
            )

        parsed_error = validate_server_message(
            {
                "type": "error",
                "error_code": "invalid_receipt",
                "error_detail": "invalid",
            }
        )
        self.assertEqual(parsed_error.error_code, "invalid_receipt")


if __name__ == "__main__":
    unittest.main()
