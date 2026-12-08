import os
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from dotenv import load_dotenv
from fastapi import Header, HTTPException

from app.db import get_pool


load_dotenv()

JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")

if not JWT_SECRET_KEY:
    raise RuntimeError("JWT_SECRET_KEY is missing")

ALGORITHM = "HS256"

ACCESS_TOKEN_EXPIRE_MINUTES = 15
REFRESH_TOKEN_EXPIRE_DAYS = 7

password_hasher = PasswordHasher()


# 1. Hash a password
def hash_password(password: str) -> str:
    return password_hasher.hash(password)


# 2. Verify a password
def verify_password(password: str, password_hash: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


# 3. Create a JWT token
def create_token(
    username: str,
    token_type: str,
    expires_delta: timedelta,
) -> str:

    now = datetime.now(timezone.utc)

    payload = {
        "sub": username,
        "type": token_type,
        "iat": now,
        "exp": now + expires_delta,
    }

    return jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=ALGORITHM,
    )


# 4. Create access token
def create_access_token(username: str) -> str:
    return create_token(
        username,
        "access",
        timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    )


# 5. Create refresh token
def create_refresh_token(username: str) -> str:
    return create_token(
        username,
        "refresh",
        timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS),
    )


# 6. Decode and validate a token
def decode_token(token: str, expected_type: str) -> str:
    try:
        payload = jwt.decode(
            token,
            JWT_SECRET_KEY,
            algorithms=[ALGORITHM],
            options={
                "require": ["sub", "type", "iat", "exp"]
            },
        )

        username = payload.get("sub")

        if not isinstance(username, str) or not username:
            raise HTTPException(
                status_code=401,
                detail="invalid_token",
            )

        if payload.get("type") != expected_type:
            raise HTTPException(
                status_code=401,
                detail="invalid_token_type",
            )

        return username

    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=401,
            detail="token_expired",
        )

    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=401,
            detail="invalid_token",
        )


# 7. Decode access token
def decode_access_token(token: str) -> str:
    return decode_token(token, "access")


# 8. Decode refresh token
def decode_refresh_token(token: str) -> str:
    return decode_token(token, "refresh")


# 9. Identify the authenticated user
async def get_current_user(
    authorization: str = Header(default=""),
) -> str:

    scheme, _, token = authorization.partition(" ")

    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=401,
            detail="not_authenticated",
        )

    username = decode_access_token(token)

    user = await get_pool().fetchrow(
        "SELECT username FROM users WHERE username = $1",
        username,
    )

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="unknown_user",
        )

    return username