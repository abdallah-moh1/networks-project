import asyncpg

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.db import get_pool

from app.core.auth import (
    hash_password,
    verify_password,
    create_access_token,
    create_refresh_token,
    decode_refresh_token,
)

from app.routes.users import is_valid_x25519_key


router = APIRouter(prefix="/auth", tags=["Authentication"])


# Registration request
class SignupRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    public_key: str
    encrypted_private_key: str | None = Field(default=None, max_length=2048)


# Login request
class LoginRequest(BaseModel):
    username: str
    password: str = Field(max_length=128)
    encrypted_private_key: str | None = Field(default=None, max_length=2048)


# Refresh request
class RefreshRequest(BaseModel):
    refresh_token: str


# Generate both tokens
def generate_tokens(username: str):
    return {
        "access_token": create_access_token(username),
        "refresh_token": create_refresh_token(username),
        "token_type": "bearer",
    }


# 1. SIGN UP
@router.post("/signup", status_code=201)
async def signup(body: SignupRequest):

    if not is_valid_x25519_key(body.public_key):
        raise HTTPException(
            status_code=400,
            detail="invalid_public_key",
        )

    pool = get_pool()

    existing_user = await pool.fetchrow(
        "SELECT username FROM users WHERE username = $1",
        body.username,
    )

    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="username_already_exists",
        )

    password_hash = await run_in_threadpool(
        hash_password, body.password
    )

    try:
        await pool.execute(
            """
            INSERT INTO users (
                username,
                password_hash,
                public_key,
                first_name,
                last_name,
                encrypted_private_key
            )
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            body.username,
            password_hash,
            body.public_key,
            body.first_name,
            body.last_name,
            body.encrypted_private_key,
        )

    except asyncpg.UniqueViolationError:
        raise HTTPException(
            status_code=409,
            detail="username_already_exists",
        )

    return {
    **generate_tokens(body.username),
    "first_name": body.first_name,
    "last_name": body.last_name,
}


# 2. LOGIN
@router.post("/login")
async def login(body: LoginRequest):

    user = await get_pool().fetchrow(
        """
        SELECT username, password_hash, first_name, last_name, public_key, encrypted_private_key
        FROM users
        WHERE username = $1
        """,
        body.username,
    )

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="invalid_credentials",
        )

    valid_password = await run_in_threadpool(
        verify_password,
        body.password,
        user["password_hash"],
    )

    if not valid_password:
        raise HTTPException(
            status_code=401,
            detail="invalid_credentials",
        )

    if body.encrypted_private_key and not user["encrypted_private_key"]:
        await get_pool().execute(
            """
            UPDATE users
            SET encrypted_private_key = $2
            WHERE username = $1 AND encrypted_private_key IS NULL
            """,
            body.username,
            body.encrypted_private_key,
        )

    backup = await get_pool().fetchval(
        "SELECT encrypted_private_key FROM users WHERE username = $1",
        body.username,
    )

    return {
        "public_key": user["public_key"],
        "encrypted_private_key": backup,
        **generate_tokens(user["username"]),
        "first_name": user["first_name"],
        "last_name": user["last_name"],
    }


# 3. REFRESH ACCESS TOKEN
@router.post("/refresh")
async def refresh(body: RefreshRequest):

    username = decode_refresh_token(
        body.refresh_token
    )

    user = await get_pool().fetchrow(
        "SELECT username FROM users WHERE username = $1",
        username,
    )

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="unknown_user",
        )

    return {
        "access_token": create_access_token(username),
        "token_type": "bearer",
    }