"""Non-blocking instrumentation hooks for WebSocket and database paths."""

from __future__ import annotations

import json

from app.metrics.collector import metrics_collector
from app.utils.logger import logger


def estimate_json_bytes(payload: object) -> int:
    """Estimate compact UTF-8 JSON wire size without failing the caller."""
    try:
        return len(json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8"))
    except Exception:
        return 0


def record_ws_send(duration_ms: float, payload_bytes: int | None = None) -> None:
    """Record WebSocket send latency and optional outbound frame byte count."""
    try:
        metrics_collector.record_ws_send(duration_ms, payload_bytes)
    except ValueError as exc:
        logger.debug(f"Ignored invalid ws_send metric: {exc}")


def record_db_handle(duration_ms: float) -> None:
    """Record database query/transaction handling latency in milliseconds."""
    try:
        metrics_collector.record_db_handle(duration_ms)
    except ValueError as exc:
        logger.debug(f"Ignored invalid db_handle metric: {exc}")


def record_ws_frame_in(payload_bytes: int) -> None:
    """Record an inbound WebSocket frame byte count for rolling throughput."""
    try:
        metrics_collector.record_ws_frame_in(payload_bytes)
    except ValueError as exc:
        logger.debug(f"Ignored invalid ws_frame_in metric: {exc}")


def record_ws_frame_out(payload_bytes: int) -> None:
    """Record an outbound WebSocket frame byte count for rolling throughput."""
    try:
        metrics_collector.record_ws_frame_out(payload_bytes)
    except ValueError as exc:
        logger.debug(f"Ignored invalid ws_frame_out metric: {exc}")


def observe_active_connections() -> None:
    """Update peak active connection water-mark from ConnectionManager state."""
    metrics_collector.observe_active_connections()
