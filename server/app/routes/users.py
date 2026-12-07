# server/app/routes/users.py
# Person 3: public-key "phone book" endpoints used for end-to-end encryption.
# The server only stores PUBLIC keys. Private keys never leave the phone.
# (Person 4: add GET /users below these routes.)

import base64
import binascii

from app.db import get_pool
from app.utils import get_online_usernames
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/users")


# ---------------------------------------------------------------------------
# TEMPORARY auth placeholder until Person 1 adds JWT auth.
# For now the Bearer token is treated as the username (dev only!).
# Person 1: replace this with `from app.core.auth import get_current_user`.
# ---------------------------------------------------------------------------
async def get_current_user(authorization: str = Header(default="")) -> str:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="not_authenticated")
    return token


class PublicKeyUpdate(BaseModel):
    public_key: str


def is_valid_x25519_key(key_b64: str) -> bool:
    """An X25519 public key is exactly 32 bytes, sent as base64 text."""
    try:
        return len(base64.b64decode(key_b64, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


@router.get("/{username}/public-key")
async def get_public_key(username: str):
    """Return a user's X25519 public key so the caller can derive a shared chat key."""
    row = await get_pool().fetchrow(
        "SELECT public_key FROM users WHERE username = $1", username
    )
    if row is None:
        raise HTTPException(status_code=404, detail="unknown_user")
    return {"username": username, "public_key": row["public_key"]}


@router.put("/me/public-key")
async def update_my_public_key(
    body: PublicKeyUpdate, username: str = Depends(get_current_user)
):
    """Let the logged-in user upload/rotate their own public key."""
    if not is_valid_x25519_key(body.public_key):
        raise HTTPException(status_code=400, detail="invalid_public_key")
    result = await get_pool().execute(
        "UPDATE users SET public_key = $1 WHERE username = $2",
        body.public_key,
        username,
    )
    if result == "UPDATE 0":
        raise HTTPException(status_code=404, detail="unknown_user")
    return {"username": username, "public_key": body.public_key}


# ---------------------------------------------------------------------------
# Person 4: User directory endpoint (GET /api/users).
# ---------------------------------------------------------------------------
class UserDirectoryEntry(BaseModel):
    username: str
    first_name: str
    last_name: str
    is_online: bool


@router.get("", response_model=list[UserDirectoryEntry])
async def list_users(current_user: str = Depends(get_current_user)):
    """Return all registered users except the caller with live O(1) online status."""
    rows = await get_pool().fetch(
        """
        SELECT username, first_name, last_name
        FROM users
        WHERE username <> $1
        ORDER BY LOWER(username), username
        """,
        current_user,
    )
    # Snapshot the active WebSocket user set once so each lookup is O(1)
    # rather than rebuilding the set per row (O(N * M)).
    online_usernames = get_online_usernames()
    entries = [
        UserDirectoryEntry(
            username=row["username"],
            first_name=row["first_name"],
            last_name=row["last_name"],
            is_online=row["username"] in online_usernames,
        )
        for row in rows
    ]
    entries.sort(key=lambda entry: (not entry.is_online, entry.username.lower()))
    return entries
