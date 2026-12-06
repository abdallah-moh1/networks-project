# server/app/routes/users.py
# Person 3: public-key "phone book" endpoints used for end-to-end encryption.
# The server only stores PUBLIC keys. Private keys never leave the phone.
# (Person 4: add GET /users below these routes.)

from app.db import get_pool
from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/users")


@router.get("/{username}/public-key")
async def get_public_key(username: str):
    """Return a user's X25519 public key so the caller can derive a shared chat key."""
    row = await get_pool().fetchrow(
        "SELECT public_key FROM users WHERE username = $1", username
    )
    if row is None:
        raise HTTPException(status_code=404, detail="unknown_user")
    return {"username": username, "public_key": row["public_key"]}
