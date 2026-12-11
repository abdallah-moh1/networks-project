"""Async multi-client WebSocket & HTTP load tester for CSEN 503 messaging benchmarks."""

from __future__ import annotations

import argparse
import asyncio
import base64
import csv
import inspect
import json
import math
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
import websockets

CHACHA20_NONCE_BYTES = 12
POLY1305_TAG_BYTES = 16
DEFAULT_CLIENTS = "2,10,25,50"
DEFAULT_BENCH_PASSWORD = "BenchPass123!"
DEFAULT_RESULTS_DIR = Path(__file__).resolve().parent / "results"
_WS_SUPPORTS_PROXY = "proxy" in inspect.signature(websockets.connect).parameters


def parse_client_tiers(raw: str) -> list[int]:
    """Parse comma-separated client tier counts (each >= 2 for pairwise ring chat)."""
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if not parts:
        raise ValueError("At least one client tier must be provided.")
    tiers: list[int] = []
    for part in parts:
        try:
            count = int(part)
        except ValueError as exc:
            raise ValueError(f"Invalid client count: {part!r}") from exc
        if count < 2:
            raise ValueError(f"Client tier must be >= 2 (got {count}).")
        if count not in tiers:
            tiers.append(count)
    return tiers


def normalize_base_urls(raw_host: str) -> tuple[str, str]:
    """Normalize a host or URL into (http_base_url, ws_base_url)."""
    trimmed = raw_host.strip()
    if not trimmed:
        raise ValueError("Host must not be empty.")
    if any(ch.isspace() for ch in trimmed):
        raise ValueError("Host must not contain whitespace.")

    lower = trimmed.lower()
    if lower.startswith("https://"):
        rest = trimmed[len("https://") :].rstrip("/")
        http_scheme, ws_scheme = "https", "wss"
    elif lower.startswith("http://"):
        rest = trimmed[len("http://") :].rstrip("/")
        http_scheme, ws_scheme = "http", "ws"
    elif lower.startswith("wss://"):
        rest = trimmed[len("wss://") :].rstrip("/")
        http_scheme, ws_scheme = "https", "wss"
    elif lower.startswith("ws://"):
        rest = trimmed[len("ws://") :].rstrip("/")
        http_scheme, ws_scheme = "http", "ws"
    else:
        rest = trimmed.rstrip("/")
        http_scheme, ws_scheme = "http", "ws"

    if not rest:
        raise ValueError(f"Invalid host or URL: {raw_host!r}")

    http_url = f"{http_scheme}://{rest}"
    ws_url = f"{ws_scheme}://{rest}"
    parsed = urlsplit(http_url)
    if not parsed.hostname or parsed.query or parsed.fragment:
        raise ValueError(f"Invalid host or URL: {raw_host!r}")
    return http_url, ws_url


def build_encrypted_wire_fields(payload_bytes: int) -> tuple[str, str]:
    """Generate base64 12-byte nonce and (payload + 16-byte Poly1305 tag) ciphertext."""
    if isinstance(payload_bytes, bool) or not isinstance(payload_bytes, int) or payload_bytes < 1:
        raise ValueError("payload_bytes must be a positive integer >= 1.")
    nonce = os.urandom(CHACHA20_NONCE_BYTES)
    ciphertext = os.urandom(payload_bytes + POLY1305_TAG_BYTES)
    return (
        base64.b64encode(nonce).decode("ascii"),
        base64.b64encode(ciphertext).decode("ascii"),
    )


def _percentile(sorted_values: list[float], quantile: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    index = (len(sorted_values) - 1) * quantile
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return sorted_values[lower]
    fraction = index - lower
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * fraction


def summarize_samples(samples: list[float]) -> dict[str, float | int]:
    """Compute count, avg, p50, p95, min, max (Type-7 linear interpolation)."""
    if not samples:
        return {
            "count": 0,
            "avg": 0.0,
            "p50": 0.0,
            "p95": 0.0,
            "min": 0.0,
            "max": 0.0,
        }
    for value in samples:
        if isinstance(value, bool) or not math.isfinite(value):
            raise ValueError(f"Sample values must be finite numbers (got {value!r}).")
    ordered = sorted(samples)
    count = len(ordered)
    return {
        "count": count,
        "avg": round(sum(ordered) / count, 3),
        "p50": round(_percentile(ordered, 0.50), 3),
        "p95": round(_percentile(ordered, 0.95), 3),
        "min": round(ordered[0], 3),
        "max": round(ordered[-1], 3),
    }


def resolve_usernames(
    count: int,
    user_prefix: str = "bench_user_",
    explicit_users: list[str] | None = None,
) -> list[str]:
    """Resolve `count` unique usernames from explicit list or generated prefix."""
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("count must be a positive integer >= 1.")
    if explicit_users is not None:
        cleaned = [u.strip() for u in explicit_users]
        if any(not u for u in cleaned):
            raise ValueError("--users must not contain empty usernames.")
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("--users must not contain duplicate usernames.")
        if len(cleaned) < count:
            raise ValueError(
                f"--users provided {len(cleaned)} names, need at least {count}."
            )
        return cleaned[:count]

    if not user_prefix or not user_prefix.strip():
        raise ValueError("--user-prefix must not be blank.")
    return [f"{user_prefix}{idx}" for idx in range(1, count + 1)]


def generate_seed_sql(usernames: list[str]) -> str:
    """Build idempotent PostgreSQL INSERT statement for benchmark user accounts."""
    if not usernames:
        raise ValueError("At least one username is required to generate seed SQL.")
    dummy_pubkey = base64.b64encode(b"\x01" * 32).decode("ascii")
    values_lines = []
    for name in usernames:
        escaped = name.replace("'", "''")
        values_lines.append(
            f"  ('{escaped}', 'bench-dev-hash', '{dummy_pubkey}', '{escaped}', 'Bench')"
        )
    return (
        "INSERT INTO users (username, password_hash, public_key, first_name, last_name)\n"
        "VALUES\n"
        + ",\n".join(values_lines)
        + "\nON CONFLICT (username) DO NOTHING;"
    )


def _validate_benchmark_params(
    *,
    messages_per_client: int,
    payload_bytes: int,
    http_samples: int,
    send_interval_ms: float,
    timeout_sec: float,
    auth_mode: str,
) -> None:
    if isinstance(messages_per_client, bool) or not isinstance(messages_per_client, int) or messages_per_client < 1:
        raise ValueError("messages_per_client must be >= 1.")
    if isinstance(payload_bytes, bool) or not isinstance(payload_bytes, int) or payload_bytes < 1:
        raise ValueError("payload_bytes must be >= 1.")
    if isinstance(http_samples, bool) or not isinstance(http_samples, int) or http_samples < 1:
        raise ValueError("http_samples must be >= 1.")
    if isinstance(send_interval_ms, bool) or not math.isfinite(send_interval_ms) or send_interval_ms < 0:
        raise ValueError("send_interval_ms must be finite and >= 0.")
    if isinstance(timeout_sec, bool) or not math.isfinite(timeout_sec) or timeout_sec <= 0:
        raise ValueError("timeout_sec must be finite and > 0.")
    if auth_mode not in ("token", "query", "jwt"):
        raise ValueError(f"Unsupported auth_mode: {auth_mode!r}")


@dataclass
class _SharedTierStats:
    send_times: dict[str, float] = field(default_factory=dict)
    server_ack_ms: list[float] = field(default_factory=list)
    delivery_ack_ms: list[float] = field(default_factory=list)
    seen_stored_ids: set[str] = field(default_factory=set)
    seen_received_ids: set[str] = field(default_factory=set)
    seen_delivered_ids: set[str] = field(default_factory=set)
    received_count: int = 0
    stored_count: int = 0
    delivered_count: int = 0
    duplicate_count: int = 0
    protocol_errors: int = 0
    send_failures: int = 0
    ws_bytes_sent: int = 0
    completed_at: float | None = None
    errors: list[str] = field(default_factory=list)


def _check_all_done(
    stats: _SharedTierStats,
    expected_total: int,
    all_done: asyncio.Event,
) -> None:
    unaccounted = stats.protocol_errors + stats.send_failures
    if (
        stats.stored_count + unaccounted >= expected_total
        and stats.received_count + unaccounted >= expected_total
        and stats.delivered_count + unaccounted >= expected_total
    ):
        if stats.completed_at is None:
            stats.completed_at = time.perf_counter()
        all_done.set()


async def _probe_http_health(
    client: httpx.AsyncClient,
    http_base: str,
    samples: int,
) -> list[float]:
    rtts: list[float] = []
    for _ in range(samples):
        t0 = time.perf_counter()
        resp = await client.get(f"{http_base}/api/health")
        resp.raise_for_status()
        rtts.append((time.perf_counter() - t0) * 1000.0)
    return rtts


async def _ensure_jwt_tokens(
    client: httpx.AsyncClient,
    http_base: str,
    usernames: list[str],
    password: str,
    existing_tokens: dict[str, str] | None = None,
) -> dict[str, str]:
    """Ensure every benchmark user has a valid JWT access token via /api/auth."""
    tokens = dict(existing_tokens or {})
    dummy_pubkey = base64.b64encode(b"\x01" * 32).decode("ascii")

    for username in usernames:
        existing = tokens.get(username)
        if isinstance(existing, str) and existing.strip():
            continue

        login_resp = await client.post(
            f"{http_base}/api/auth/login",
            json={"username": username, "password": password},
        )
        if login_resp.status_code == 200:
            tokens[username] = str(login_resp.json()["access_token"])
            continue

        signup_resp = await client.post(
            f"{http_base}/api/auth/signup",
            json={
                "username": username,
                "password": password,
                "first_name": username,
                "last_name": "Bench",
                "public_key": dummy_pubkey,
            },
        )
        if signup_resp.status_code == 201:
            tokens[username] = str(signup_resp.json()["access_token"])
            continue
        if signup_resp.status_code == 409:
            retry_login = await client.post(
                f"{http_base}/api/auth/login",
                json={"username": username, "password": password},
            )
            if retry_login.status_code == 200:
                tokens[username] = str(retry_login.json()["access_token"])
                continue
        signup_resp.raise_for_status()

    return tokens


async def _connect_and_auth(
    ws_base: str,
    username: str,
    auth_mode: str,
    token: str | None,
    timeout_sec: float,
):
    if auth_mode not in ("token", "query", "jwt"):
        raise ValueError(f"Unsupported auth_mode: {auth_mode!r}")

    connect_kwargs: dict[str, Any] = {
        "open_timeout": timeout_sec,
        "close_timeout": 5.0,
        "max_queue": 4096,
    }
    if _WS_SUPPORTS_PROXY:
        connect_kwargs["proxy"] = None

    if auth_mode == "query":
        encoded_user = quote(username, safe="")
        ws = await websockets.connect(
            f"{ws_base}/api/ws?username={encoded_user}",
            **connect_kwargs,
        )
    elif auth_mode == "token":
        if not isinstance(token, str) or not token.strip():
            raise ValueError(
                f"Missing JWT access_token for user {username!r} in auth_mode='token'."
            )
        encoded_token = quote(token, safe="")
        ws = await websockets.connect(
            f"{ws_base}/api/ws?token={encoded_token}",
            **connect_kwargs,
        )
    else:
        if not isinstance(token, str) or not token.strip():
            raise ValueError(
                f"Missing JWT access_token for user {username!r}; provide --tokens-file."
            )
        ws = await websockets.connect(f"{ws_base}/api/ws", **connect_kwargs)

    try:
        if auth_mode == "jwt":
            await ws.send(json.dumps({"type": "authenticate", "access_token": token}))

        deadline = time.monotonic() + timeout_sec
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Timed out waiting for authenticated frame for {username}"
                )
            raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
            frame = json.loads(raw)
            if not isinstance(frame, dict):
                raise RuntimeError(f"Unexpected non-object WS auth frame for {username}")
            frame_type = frame.get("type")
            if frame_type == "authenticated":
                return ws
            if frame_type == "error":
                raise RuntimeError(
                    f"WS auth error for {username}: {frame.get('error_code')} {frame.get('error_detail')}"
                )
    except BaseException:
        try:
            await ws.close()
        except Exception:
            pass
        raise


async def _run_client_reader(
    ws: Any,
    username: str,
    expected_total: int,
    stats: _SharedTierStats,
    all_done: asyncio.Event,
    reader_state: dict[str, Any],
) -> None:
    try:
        while not all_done.is_set():
            try:
                raw = await ws.recv()
            except websockets.ConnectionClosed as exc:
                if not all_done.is_set():
                    stats.errors.append(f"recv_closed({username}): {exc}")
                break

            now = time.perf_counter()
            try:
                frame = json.loads(raw)
            except (json.JSONDecodeError, TypeError) as exc:
                stats.errors.append(f"invalid_json({username}): {exc}")
                continue
            if not isinstance(frame, dict):
                stats.errors.append(f"non_object_frame({username})")
                continue

            msg_type = frame.get("type")
            if msg_type == "message_stored":
                msg_id = str(frame.get("message_id", ""))
                if msg_id in stats.send_times:
                    if msg_id in stats.seen_stored_ids:
                        stats.duplicate_count += 1
                    else:
                        stats.seen_stored_ids.add(msg_id)
                        stats.stored_count += 1
                        stats.server_ack_ms.append((now - stats.send_times[msg_id]) * 1000.0)
            elif msg_type == "new_message":
                msg_id = str(frame.get("message_id", ""))
                if msg_id in stats.send_times:
                    if msg_id in stats.seen_received_ids:
                        stats.duplicate_count += 1
                    else:
                        stats.seen_received_ids.add(msg_id)
                        stats.received_count += 1
                        try:
                            await ws.send(
                                json.dumps({"type": "confirm_delivery", "message_id": msg_id})
                            )
                        except websockets.ConnectionClosed as exc:
                            if not all_done.is_set():
                                stats.errors.append(f"confirm_send_closed({username}): {exc}")
                            break
            elif msg_type == "message_delivered":
                msg_id = str(frame.get("message_id", ""))
                if msg_id in stats.send_times:
                    if msg_id in stats.seen_delivered_ids:
                        stats.duplicate_count += 1
                    else:
                        stats.seen_delivered_ids.add(msg_id)
                        stats.delivered_count += 1
                        stats.delivery_ack_ms.append(
                            (now - stats.send_times[msg_id]) * 1000.0
                        )
            elif msg_type == "error":
                detail = f"{frame.get('error_code')}: {frame.get('error_detail')}"
                stats.errors.append(detail)
                stats.protocol_errors += 1

            _check_all_done(stats, expected_total, all_done)
    except asyncio.CancelledError:
        return
    finally:
        reader_state["remaining"] -= 1
        if reader_state["remaining"] <= 0:
            reader_state["all_exited"].set()


async def _run_client_sender(
    ws: Any,
    username: str,
    recipient: str,
    messages: int,
    payload_bytes: int,
    send_interval_ms: float,
    stats: _SharedTierStats,
    expected_total: int,
    all_done: asyncio.Event,
) -> None:
    for idx in range(messages):
        msg_id = str(uuid.uuid4())
        nonce_b64, ct_b64 = build_encrypted_wire_fields(payload_bytes)
        frame = {
            "type": "send_message",
            "message_id": msg_id,
            "recipient_username": recipient,
            "encryption_nonce": nonce_b64,
            "ciphertext": ct_b64,
            "created_at": datetime.now(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
        }
        wire = json.dumps(frame, separators=(",", ":"))
        stats.send_times[msg_id] = time.perf_counter()
        try:
            await ws.send(wire)
        except websockets.ConnectionClosed as exc:
            stats.send_times.pop(msg_id, None)
            stats.errors.append(f"send_closed({username}): {exc}")
            stats.send_failures += messages - idx
            _check_all_done(stats, expected_total, all_done)
            break
        stats.ws_bytes_sent += len(wire.encode("utf-8"))
        if send_interval_ms > 0 and idx + 1 < messages:
            await asyncio.sleep(send_interval_ms / 1000.0)


async def run_tier(
    *,
    http_base: str,
    ws_base: str,
    clients: int,
    messages_per_client: int,
    payload_bytes: int,
    http_samples: int,
    send_interval_ms: float,
    timeout_sec: float,
    auth_mode: str,
    usernames: list[str],
    tokens_by_user: dict[str, str] | None = None,
    bench_password: str = DEFAULT_BENCH_PASSWORD,
) -> dict[str, Any]:
    """Execute one concurrency tier and return client + server telemetry summary."""
    if isinstance(clients, bool) or not isinstance(clients, int) or clients < 2:
        raise ValueError("clients must be >= 2.")
    if len(usernames) != clients or len(set(usernames)) != clients:
        raise ValueError("usernames must contain `clients` distinct usernames.")
    _validate_benchmark_params(
        messages_per_client=messages_per_client,
        payload_bytes=payload_bytes,
        http_samples=http_samples,
        send_interval_ms=send_interval_ms,
        timeout_sec=timeout_sec,
        auth_mode=auth_mode,
    )

    expected_total = clients * messages_per_client
    stats = _SharedTierStats()
    all_done = asyncio.Event()
    all_readers_exited = asyncio.Event()
    reader_state: dict[str, Any] = {
        "remaining": clients,
        "all_exited": all_readers_exited,
    }
    sockets: list[Any] = []
    reader_tasks: list[asyncio.Task[None]] = []

    async with httpx.AsyncClient(timeout=timeout_sec, trust_env=False) as http_client:
        active_tokens = dict(tokens_by_user or {})
        if auth_mode == "token":
            active_tokens = await _ensure_jwt_tokens(
                http_client,
                http_base,
                usernames,
                bench_password,
                active_tokens,
            )

        reset_resp = await http_client.post(f"{http_base}/api/metrics/reset")
        reset_resp.raise_for_status()

        http_rtts = await _probe_http_health(http_client, http_base, http_samples)

        try:
            connect_results = await asyncio.gather(
                *(
                    _connect_and_auth(
                        ws_base=ws_base,
                        username=username,
                        auth_mode=auth_mode,
                        token=active_tokens.get(username),
                        timeout_sec=timeout_sec,
                    )
                    for username in usernames
                ),
                return_exceptions=True,
            )
            first_error: BaseException | None = None
            for item in connect_results:
                if isinstance(item, BaseException):
                    if first_error is None:
                        first_error = item
                else:
                    sockets.append(item)
            if first_error is not None:
                raise first_error

            reader_tasks = [
                asyncio.create_task(
                    _run_client_reader(
                        sockets[idx],
                        usernames[idx],
                        expected_total,
                        stats,
                        all_done,
                        reader_state,
                    )
                )
                for idx in range(clients)
            ]

            # Briefly drain initial presence_changed broadcasts before timing messages.
            await asyncio.sleep(0.05)

            t0 = time.perf_counter()
            await asyncio.gather(
                *(
                    _run_client_sender(
                        ws=sockets[idx],
                        username=usernames[idx],
                        recipient=usernames[(idx + 1) % clients],
                        messages=messages_per_client,
                        payload_bytes=payload_bytes,
                        send_interval_ms=send_interval_ms,
                        stats=stats,
                        expected_total=expected_total,
                        all_done=all_done,
                    )
                    for idx in range(clients)
                )
            )

            done_waiter = asyncio.create_task(all_done.wait())
            exit_waiter = asyncio.create_task(all_readers_exited.wait())
            try:
                _done, pending = await asyncio.wait(
                    {done_waiter, exit_waiter},
                    timeout=timeout_sec,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            except BaseException:
                for task in (done_waiter, exit_waiter):
                    task.cancel()
                await asyncio.gather(done_waiter, exit_waiter, return_exceptions=True)
                raise

            duration_sec = max((stats.completed_at or time.perf_counter()) - t0, 1e-6)

            for task in reader_tasks:
                task.cancel()
            await asyncio.gather(*reader_tasks, return_exceptions=True)

            metrics_resp = await http_client.get(f"{http_base}/api/metrics")
            metrics_resp.raise_for_status()
            server_snapshot = metrics_resp.json()
        finally:
            for task in reader_tasks:
                if not task.done():
                    task.cancel()
            if reader_tasks:
                await asyncio.gather(*reader_tasks, return_exceptions=True)
            if sockets:
                await asyncio.gather(
                    *(ws.close() for ws in sockets),
                    return_exceptions=True,
                )

    sent_total = len(stats.send_times)
    message_loss = max(0, expected_total - stats.received_count)
    return {
        "clients": clients,
        "messages_per_client": messages_per_client,
        "expected_messages": expected_total,
        "payload_bytes": payload_bytes,
        "duration_sec": round(duration_sec, 4),
        "sent_messages": sent_total,
        "stored_acks": stats.stored_count,
        "received_messages": stats.received_count,
        "delivered_acks": stats.delivered_count,
        "duplicate_messages": stats.duplicate_count,
        "errors": len(stats.errors),
        "error_samples": stats.errors[:5],
        "message_loss": message_loss,
        "achieved_msgs_per_sec": round(stats.delivered_count / duration_sec, 3),
        "achieved_bytes_per_sec": round(stats.ws_bytes_sent / duration_sec, 3),
        "client_latencies_ms": {
            "server_ack_ms": summarize_samples(stats.server_ack_ms),
            "delivery_ack_ms": summarize_samples(stats.delivery_ack_ms),
            "http_rtt_ms": summarize_samples(http_rtts),
        },
        "server_snapshot": server_snapshot,
    }


def _safe_label(label: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", label.strip()).strip("-")
    return (cleaned[:64].strip("-")) or "run"


def export_results(
    report: dict[str, Any],
    output_dir: Path,
) -> tuple[Path, Path]:
    """Write benchmark JSON report and flat per-tier CSV summary to output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base_stem = f"benchmark_{_safe_label(str(report.get('label', 'wifi')))}_{stamp}"
    stem = base_stem
    suffix = 2
    while (output_dir / f"{stem}.json").exists() or (output_dir / f"{stem}.csv").exists():
        stem = f"{base_stem}_{suffix}"
        suffix += 1
    json_path = output_dir / f"{stem}.json"
    csv_path = output_dir / f"{stem}.csv"

    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    fieldnames = [
        "label",
        "clients",
        "messages_per_client",
        "payload_bytes",
        "duration_sec",
        "sent_messages",
        "stored_acks",
        "received_messages",
        "delivered_acks",
        "duplicate_messages",
        "message_loss",
        "errors",
        "achieved_msgs_per_sec",
        "achieved_bytes_per_sec",
        "http_rtt_avg_ms",
        "http_rtt_p95_ms",
        "server_ack_avg_ms",
        "server_ack_p50_ms",
        "server_ack_p95_ms",
        "delivery_ack_avg_ms",
        "delivery_ack_p50_ms",
        "delivery_ack_p95_ms",
        "server_active_connections",
        "server_peak_connections",
        "server_ws_send_avg_ms",
        "server_ws_send_p95_ms",
        "server_db_handle_avg_ms",
        "server_db_handle_p95_ms",
        "server_total_msgs_per_sec",
        "server_total_bytes_per_sec",
    ]

    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for tier in report["tiers"]:
            cl = tier["client_latencies_ms"]
            srv = tier["server_snapshot"]
            srv_lat = srv["server_latencies_ms"]
            srv_tp = srv["throughput"]
            writer.writerow(
                {
                    "label": report["label"],
                    "clients": tier["clients"],
                    "messages_per_client": tier["messages_per_client"],
                    "payload_bytes": tier["payload_bytes"],
                    "duration_sec": tier["duration_sec"],
                    "sent_messages": tier["sent_messages"],
                    "stored_acks": tier["stored_acks"],
                    "received_messages": tier["received_messages"],
                    "delivered_acks": tier["delivered_acks"],
                    "duplicate_messages": tier.get("duplicate_messages", 0),
                    "message_loss": tier["message_loss"],
                    "errors": tier["errors"],
                    "achieved_msgs_per_sec": tier["achieved_msgs_per_sec"],
                    "achieved_bytes_per_sec": tier["achieved_bytes_per_sec"],
                    "http_rtt_avg_ms": cl["http_rtt_ms"]["avg"],
                    "http_rtt_p95_ms": cl["http_rtt_ms"]["p95"],
                    "server_ack_avg_ms": cl["server_ack_ms"]["avg"],
                    "server_ack_p50_ms": cl["server_ack_ms"]["p50"],
                    "server_ack_p95_ms": cl["server_ack_ms"]["p95"],
                    "delivery_ack_avg_ms": cl["delivery_ack_ms"]["avg"],
                    "delivery_ack_p50_ms": cl["delivery_ack_ms"]["p50"],
                    "delivery_ack_p95_ms": cl["delivery_ack_ms"]["p95"],
                    "server_active_connections": srv["connections"]["active"],
                    "server_peak_connections": srv["connections"]["peak"],
                    "server_ws_send_avg_ms": srv_lat["ws_send_ms"]["avg"],
                    "server_ws_send_p95_ms": srv_lat["ws_send_ms"]["p95"],
                    "server_db_handle_avg_ms": srv_lat["db_handle_ms"]["avg"],
                    "server_db_handle_p95_ms": srv_lat["db_handle_ms"]["p95"],
                    "server_total_msgs_per_sec": srv_tp["total_msgs_per_sec"],
                    "server_total_bytes_per_sec": srv_tp["total_bytes_per_sec"],
                }
            )

    return json_path, csv_path


def print_summary_table(report: dict[str, Any]) -> None:
    header = (
        f"{'Clients':>7} {'Sent':>6} {'Deliv':>6} {'Dup':>4} {'Loss':>5} {'Err':>4} "
        f"{'Msgs/s':>8} {'HTTP avg':>9} {'Ack avg':>9} {'Deliv avg':>10} {'Deliv p95':>10}"
    )
    print(f"\nBenchmark Summary ({report['label']}) -> {report['host']}")
    print(header)
    print("-" * len(header))
    for tier in report["tiers"]:
        cl = tier["client_latencies_ms"]
        print(
            f"{tier['clients']:>7} "
            f"{tier['sent_messages']:>6} "
            f"{tier['delivered_acks']:>6} "
            f"{tier.get('duplicate_messages', 0):>4} "
            f"{tier['message_loss']:>5} "
            f"{tier['errors']:>4} "
            f"{tier['achieved_msgs_per_sec']:>8.1f} "
            f"{cl['http_rtt_ms']['avg']:>7.2f}ms "
            f"{cl['server_ack_ms']['avg']:>7.2f}ms "
            f"{cl['delivery_ack_ms']['avg']:>8.2f}ms "
            f"{cl['delivery_ack_ms']['p95']:>8.2f}ms"
        )
    for tier in report["tiers"]:
        if tier.get("error_samples"):
            print(
                f"  Tier {tier['clients']} sample errors: {tier['error_samples']}",
                file=sys.stderr,
            )


async def run_benchmark(
    *,
    host: str,
    tiers: list[int],
    messages_per_client: int,
    payload_bytes: int,
    http_samples: int,
    send_interval_ms: float,
    timeout_sec: float,
    auth_mode: str,
    user_prefix: str,
    explicit_users: list[str] | None,
    label: str,
    output_dir: Path,
    tokens_by_user: dict[str, str] | None = None,
    bench_password: str = DEFAULT_BENCH_PASSWORD,
    quiet: bool = False,
) -> tuple[dict[str, Any], Path, Path]:
    """Run all client concurrency tiers sequentially and export JSON + CSV reports."""
    if not tiers:
        raise ValueError("At least one client tier must be provided.")
    if any(isinstance(t, bool) or not isinstance(t, int) or t < 2 for t in tiers):
        raise ValueError("Every client tier must be an integer >= 2.")
    _validate_benchmark_params(
        messages_per_client=messages_per_client,
        payload_bytes=payload_bytes,
        http_samples=http_samples,
        send_interval_ms=send_interval_ms,
        timeout_sec=timeout_sec,
        auth_mode=auth_mode,
    )

    max_users = resolve_usernames(max(tiers), user_prefix, explicit_users)
    if auth_mode == "jwt":
        missing = [
            u
            for u in max_users
            if not isinstance((tokens_by_user or {}).get(u), str)
            or not (tokens_by_user or {}).get(u, "").strip()
        ]
        if missing:
            raise ValueError(
                f"auth_mode='jwt' requires tokens for all users (missing: {missing[:5]})."
            )

    http_base, ws_base = normalize_base_urls(host)
    resolved_tokens = dict(tokens_by_user or {})
    if auth_mode == "token":
        async with httpx.AsyncClient(timeout=timeout_sec, trust_env=False) as auth_client:
            resolved_tokens = await _ensure_jwt_tokens(
                auth_client,
                http_base,
                max_users,
                bench_password,
                resolved_tokens,
            )

    tier_results: list[dict[str, Any]] = []

    for client_count in tiers:
        usernames = resolve_usernames(client_count, user_prefix, explicit_users)
        if not quiet:
            print(
                f"Running tier: {client_count} clients x {messages_per_client} msgs "
                f"({payload_bytes}B plaintext)...",
                flush=True,
            )
        result = await run_tier(
            http_base=http_base,
            ws_base=ws_base,
            clients=client_count,
            messages_per_client=messages_per_client,
            payload_bytes=payload_bytes,
            http_samples=http_samples,
            send_interval_ms=send_interval_ms,
            timeout_sec=timeout_sec,
            auth_mode=auth_mode,
            usernames=usernames,
            tokens_by_user=resolved_tokens,
            bench_password=bench_password,
        )
        tier_results.append(result)

    report: dict[str, Any] = {
        "label": label,
        "host": http_base,
        "auth_mode": auth_mode,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "tiers": tiers,
            "messages_per_client": messages_per_client,
            "payload_bytes": payload_bytes,
            "wire_ciphertext_bytes": payload_bytes + POLY1305_TAG_BYTES,
            "http_samples_per_tier": http_samples,
            "send_interval_ms": send_interval_ms,
        },
        "tiers": tier_results,
    }

    json_path, csv_path = export_results(report, output_dir)
    if not quiet:
        print_summary_table(report)
        print(f"\nSaved JSON: {json_path}")
        print(f"Saved CSV:  {csv_path}")
    return report, json_path, csv_path


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Async multi-client WebSocket & HTTP load tester for CSEN 503."
    )
    parser.add_argument(
        "--host",
        default="localhost:8000",
        help="Server host:port or base URL (default: localhost:8000).",
    )
    parser.add_argument(
        "--clients",
        default=DEFAULT_CLIENTS,
        help=f"Comma-separated client concurrency tiers >=2 (default: {DEFAULT_CLIENTS}).",
    )
    parser.add_argument(
        "--messages",
        type=int,
        default=20,
        help="Messages sent per client per tier (default: 20).",
    )
    parser.add_argument(
        "--payload-bytes",
        type=int,
        default=128,
        help="Simulated plaintext size in bytes before +16B Poly1305 tag (default: 128).",
    )
    parser.add_argument(
        "--http-samples",
        type=int,
        default=20,
        help="Number of HTTP GET /api/health RTT samples per tier (default: 20).",
    )
    parser.add_argument(
        "--send-interval-ms",
        type=float,
        default=0.0,
        help="Optional delay between sends per client in ms (default: 0).",
    )
    parser.add_argument(
        "--timeout-sec",
        type=float,
        default=30.0,
        help="Per-tier timeout in seconds (default: 30).",
    )
    parser.add_argument(
        "--auth-mode",
        choices=("token", "query", "jwt"),
        default="token",
        help=(
            "WebSocket auth mode: 'token' (?token=<JWT> via /api/auth signup/login, default), "
            "'query' (?username=), or 'jwt' (authenticate frame)."
        ),
    )
    parser.add_argument(
        "--bench-password",
        default=DEFAULT_BENCH_PASSWORD,
        help="Password used when auto-registering/logging in benchmark users (default: BenchPass123!).",
    )
    parser.add_argument(
        "--tokens-file",
        type=Path,
        default=None,
        help="Optional JSON file mapping username -> JWT access_token for --auth-mode token/jwt.",
    )
    parser.add_argument(
        "--user-prefix",
        default="bench_user_",
        help="Username prefix when --users is omitted (default: bench_user_).",
    )
    parser.add_argument(
        "--users",
        default=None,
        help="Optional comma-separated explicit usernames (e.g., alice,bob,carol).",
    )
    parser.add_argument(
        "--label",
        default="wifi",
        help="Run label stored in outputs (e.g., wifi-near, wifi-far).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_RESULTS_DIR,
        help=f"Directory for JSON/CSV outputs (default: {DEFAULT_RESULTS_DIR}).",
    )
    parser.add_argument(
        "--print-seed-sql",
        action="store_true",
        help="Print idempotent PostgreSQL INSERT SQL for all benchmark users and exit.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    tiers = parse_client_tiers(args.clients)
    explicit_users = (
        [u.strip() for u in args.users.split(",")]
        if args.users is not None
        else None
    )

    if args.print_seed_sql:
        all_users = resolve_usernames(max(tiers), args.user_prefix, explicit_users)
        print(generate_seed_sql(all_users))
        return 0

    _validate_benchmark_params(
        messages_per_client=args.messages,
        payload_bytes=args.payload_bytes,
        http_samples=args.http_samples,
        send_interval_ms=args.send_interval_ms,
        timeout_sec=args.timeout_sec,
        auth_mode=args.auth_mode,
    )
    if args.messages < 10 or args.http_samples < 10:
        print(
            "Warning: fewer than 10 samples may produce noisy averages and percentiles.",
            file=sys.stderr,
        )

    tokens_by_user: dict[str, str] | None = None
    if args.tokens_file is not None:
        raw_tokens = json.loads(args.tokens_file.read_text(encoding="utf-8"))
        if not isinstance(raw_tokens, dict):
            raise ValueError("--tokens-file must contain a JSON object {username: token}.")
        tokens_by_user = {}
        for k, v in raw_tokens.items():
            if not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip():
                raise ValueError("--tokens-file must map non-empty username strings to non-empty token strings.")
            tokens_by_user[k] = v

    asyncio.run(
        run_benchmark(
            host=args.host,
            tiers=tiers,
            messages_per_client=args.messages,
            payload_bytes=args.payload_bytes,
            http_samples=args.http_samples,
            send_interval_ms=args.send_interval_ms,
            timeout_sec=args.timeout_sec,
            auth_mode=args.auth_mode,
            user_prefix=args.user_prefix,
            explicit_users=explicit_users,
            label=args.label,
            output_dir=args.output_dir,
            tokens_by_user=tokens_by_user,
            bench_password=args.bench_password,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
