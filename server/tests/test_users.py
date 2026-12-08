import importlib.util
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-key-at-least-32-bytes")

from fastapi import FastAPI, HTTPException

from app.core.auth import create_access_token
from app.routes import api_router
from app.routes.users import get_current_user, list_users


class FakePool:
    """Minimal asyncpg pool stub returning seeded user rows for directory tests."""

    def __init__(self, users: list[dict[str, str]]) -> None:
        self._users = users
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    async def fetch(self, query: str, *args: object) -> list[dict[str, str]]:
        self.calls.append((query, args))
        caller = args[0] if args else None
        matching = [
            {
                "username": user["username"],
                "first_name": user["first_name"],
                "last_name": user["last_name"],
            }
            for user in self._users
            if user["username"] != caller
        ]
        matching.sort(key=lambda row: (row["username"].lower(), row["username"]))
        return matching

    async def fetchrow(self, query: str, *args: object) -> dict[str, str] | None:
        self.calls.append((query, args))
        target = args[0] if args else None
        for user in self._users:
            if user["username"] == target:
                return {
                    "username": user["username"],
                    "public_key": user["public_key"],
                }
        return None


SEEDED_USERS = [
    {
        "username": "alice",
        "first_name": "Alice",
        "last_name": "Smith",
        "password_hash": "hashed_alice",
        "public_key": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    },
    {
        "username": "bob",
        "first_name": "Bob",
        "last_name": "Jones",
        "password_hash": "hashed_bob",
        "public_key": "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB=",
    },
    {
        "username": "carol",
        "first_name": "Carol",
        "last_name": "Lee",
        "password_hash": "hashed_carol",
        "public_key": "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC=",
    },
]


class UserDirectoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_list_users_excludes_caller_and_attaches_online_status_o1(self) -> None:
        fake_pool = FakePool(SEEDED_USERS)
        mock_online = MagicMock(return_value={"alice", "bob"})

        with (
            patch("app.routes.users.get_pool", return_value=fake_pool),
            patch("app.routes.users.get_online_usernames", mock_online),
        ):
            entries = await list_users(current_user="alice")

        self.assertEqual(len(entries), 2)
        self.assertEqual([entry.username for entry in entries], ["bob", "carol"])
        self.assertTrue(entries[0].is_online)
        self.assertFalse(entries[1].is_online)
        for entry in entries:
            dumped = entry.model_dump()
            self.assertNotIn("password_hash", dumped)
            self.assertEqual(
                set(dumped.keys()),
                {"username", "first_name", "last_name", "is_online"},
            )
        mock_online.assert_called_once()
        self.assertEqual(len(fake_pool.calls), 1)
        self.assertEqual(fake_pool.calls[0][1], ("alice",))

    async def test_list_users_empty_when_only_caller_exists(self) -> None:
        fake_pool = FakePool([SEEDED_USERS[0]])
        mock_online = MagicMock(return_value={"alice"})

        with (
            patch("app.routes.users.get_pool", return_value=fake_pool),
            patch("app.routes.users.get_online_usernames", mock_online),
        ):
            entries = await list_users(current_user="alice")

        self.assertEqual(entries, [])
        mock_online.assert_called_once()

    async def test_get_current_user_rejects_missing_or_malformed_bearer(self) -> None:
        for header in ("", "Basic abc", "Bearer "):
            with self.subTest(header=header):
                with self.assertRaises(HTTPException) as ctx:
                    await get_current_user(header)
                self.assertEqual(ctx.exception.status_code, 401)
                self.assertEqual(ctx.exception.detail, "not_authenticated")

    def test_http_route_with_test_client(self) -> None:
        if importlib.util.find_spec("httpx") is None:
            self.skipTest("httpx not installed")

        from fastapi.testclient import TestClient

        test_app = FastAPI()
        test_app.include_router(api_router)
        fake_pool = FakePool(SEEDED_USERS)
        alice_token = create_access_token("alice")
        auth_headers = {"Authorization": f"Bearer {alice_token}"}

        with (
            patch("app.core.auth.get_pool", return_value=fake_pool),
            patch("app.routes.users.get_pool", return_value=fake_pool),
            patch("app.routes.users.get_online_usernames", return_value={"bob"}),
        ):
            client = TestClient(test_app)

            unauth_resp = client.get("/api/users")
            self.assertEqual(unauth_resp.status_code, 401)
            self.assertEqual(unauth_resp.json(), {"detail": "not_authenticated"})

            auth_resp = client.get(
                "/api/users",
                headers=auth_headers,
            )
            self.assertEqual(auth_resp.status_code, 200)
            self.assertEqual(
                auth_resp.json(),
                [
                    {
                        "username": "bob",
                        "first_name": "Bob",
                        "last_name": "Jones",
                        "is_online": True,
                    },
                    {
                        "username": "carol",
                        "first_name": "Carol",
                        "last_name": "Lee",
                        "is_online": False,
                    },
                ],
            )

            pubkey_resp = client.get(
                "/api/users/bob/public-key",
                headers=auth_headers,
            )
            self.assertEqual(pubkey_resp.status_code, 200)
            self.assertEqual(
                pubkey_resp.json(),
                {
                    "username": "bob",
                    "public_key": "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB=",
                },
            )


if __name__ == "__main__":
    unittest.main()
