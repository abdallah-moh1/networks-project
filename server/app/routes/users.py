# server/app/routes/users.py
# Person 3: public-key endpoints for end-to-end encryption.
# Person 1: JWT authentication integration.

import base64
import binascii

from app.core.auth import get_current_user
from app.db import get_pool
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/users")


class PublicKeyUpdate(BaseModel):
    public_key: str


def is_valid_x25519_key(key_b64: str) -> bool:
    """An X25519 public key is exactly 32 bytes, sent as base64 text."""
    try:
        return len(base64.b64decode(key_b64, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


@router.get("/{username}/public-key")
async def get_public_key(
    username: str,
    current_user: str = Depends(get_current_user),
):
    """Return a user's X25519 public key."""
    row = await get_pool().fetchrow(
        "SELECT public_key FROM users WHERE username = $1",
        username,
    )

    if row is None:
        raise HTTPException(
            status_code=404,
            detail="unknown_user",
        )

    return {
        "username": username,
        "public_key": row["public_key"],
    }


@router.put("/me/public-key")
async def update_my_public_key(
    body: PublicKeyUpdate,
    username: str = Depends(get_current_user),
):
    """Let the logged-in user upload/rotate their own public key."""

    if not is_valid_x25519_key(body.public_key):
        raise HTTPException(
            status_code=400,
            detail="invalid_public_key",
        )

    result = await get_pool().execute(
        "UPDATE users SET public_key = $1 WHERE username = $2",
        body.public_key,
        username,
    )

    if result == "UPDATE 0":
        raise HTTPException(
            status_code=404,
            detail="unknown_user",
        )

    return {
        "username": username,
        "public_key": body.public_key,
    }