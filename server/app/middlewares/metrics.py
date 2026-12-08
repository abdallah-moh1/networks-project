"""Pure-ASGI HTTP timing, status code, and response-size telemetry middleware."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.metrics import metrics_collector
from app.utils.logger import logger

Scope = dict[str, Any]
Message = dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def _should_skip_path(path: str) -> bool:
    """Exclude telemetry endpoints and the /metrics dashboard page from app route stats."""
    return (
        path == "/api/metrics"
        or path.startswith("/api/metrics/")
        or path == "/metrics"
        or path.startswith("/metrics/")
    )


def _extract_content_length(headers: object) -> int | None:
    if not isinstance(headers, (list, tuple)):
        return None
    for item in headers:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        name, value = item
        if isinstance(name, (bytes, bytearray)) and bytes(name).lower() == b"content-length":
            try:
                parsed = int(bytes(value).decode("ascii"))
                return parsed if parsed >= 0 else None
            except (UnicodeDecodeError, ValueError):
                return None
    return None


def _resolve_route_path(scope: Scope, raw_path: str) -> str:
    """Reconstruct full templated path for APIRoutes and collapse Mount prefixes."""
    route = scope.get("route")
    route_path = getattr(route, "path", None)
    if not isinstance(route_path, str) or not route_path:
        # FastAPI 0.165 mounts (e.g., StaticFiles at /assets) set scope["root_path"]
        # without setting scope["route"].
        root_path = str(scope.get("root_path", "")).rstrip("/")
        if root_path and (raw_path == root_path or raw_path.startswith(f"{root_path}/")):
            return f"{root_path}/*"
        return raw_path
    if getattr(route, "app", None) is not None and not hasattr(route, "endpoint"):
        base = route_path.rstrip("/")
        return f"{base}/*" if base else "/*"
    if ":path}" in route_path:
        return route_path

    raw_parts = [part for part in raw_path.split("/") if part]
    route_parts = [part for part in route_path.split("/") if part]
    if len(raw_parts) > len(route_parts):
        prefix = "/" + "/".join(raw_parts[: len(raw_parts) - len(route_parts)])
        return prefix if route_path == "/" else f"{prefix}{route_path}"
    return route_path


class MetricsMiddleware:
    """Measure HTTP request latency, status codes, and response byte counts."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        raw_path = str(scope.get("path", ""))
        if _should_skip_path(raw_path):
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status_code = 500
        response_bytes = 0
        header_content_length: int | None = None

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_bytes, header_content_length
            msg_type = message.get("type")
            if msg_type == "http.response.start":
                status_code = int(message.get("status", 500))
                header_content_length = _extract_content_length(message.get("headers"))
            elif msg_type == "http.response.body":
                body = message.get("body", b"")
                if isinstance(body, (bytes, bytearray, memoryview)):
                    response_bytes += len(body)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            route_path = _resolve_route_path(scope, raw_path)
            measured_bytes = (
                response_bytes
                if response_bytes > 0
                else (header_content_length or 0)
            )
            try:
                metrics_collector.record_http_request(
                    method=str(scope.get("method", "UNKNOWN")),
                    path=str(route_path),
                    status_code=status_code,
                    duration_ms=elapsed_ms,
                    response_bytes=measured_bytes,
                )
            except ValueError as exc:
                logger.debug(f"Ignored invalid HTTP metric: {exc}")
