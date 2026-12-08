"""Bounded rolling-window telemetry collector for server and client metrics."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone

from app.utils.online_users import get_online_usernames

DEFAULT_MAX_SAMPLES = 1000
DEFAULT_THROUGHPUT_WINDOW_SEC = 10.0
MAX_TRACKED_HTTP_ROUTES = 100
MAX_THROUGHPUT_EVENTS = 50_000

SERVER_LATENCY_METRICS = ("ws_send_ms", "db_handle_ms", "http_request_ms")
CLIENT_LATENCY_METRICS = (
    "http_rtt_ms",
    "server_ack_ms",
    "delivery_ack_ms",
    "ws_ping_rtt_ms",
    "encrypt_ms",
    "decrypt_ms",
)
CLIENT_PAYLOAD_METRICS = ("plaintext_bytes", "ciphertext_bytes")
CLIENT_METRIC_NAMES = frozenset(CLIENT_LATENCY_METRICS + CLIENT_PAYLOAD_METRICS)


def _percentile(sorted_values: list[float], quantile: float) -> float:
    """Compute Type-7 linear-interpolated percentile on a non-empty sorted list."""
    if len(sorted_values) == 1:
        return sorted_values[0]
    index = (len(sorted_values) - 1) * quantile
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return sorted_values[lower]
    fraction = index - lower
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * fraction


class _BoundedSeries:
    """Fixed-capacity sample window keeping memory O(maxlen) while counting all observations."""

    def __init__(self, max_samples: int = DEFAULT_MAX_SAMPLES) -> None:
        self.samples: deque[float] = deque(maxlen=max_samples)
        self.total_count: int = 0

    def add(self, value: float) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Metric value must be a finite non-negative number.")
        numeric = float(value)
        if not math.isfinite(numeric) or numeric < 0.0:
            raise ValueError("Metric value must be a finite non-negative number.")
        self.samples.append(numeric)
        self.total_count += 1

    def clear(self) -> None:
        self.samples.clear()
        self.total_count = 0

    def summary(self) -> dict[str, float | int]:
        if not self.samples:
            return {
                "count": 0,
                "total_count": self.total_count,
                "avg": 0.0,
                "p50": 0.0,
                "p95": 0.0,
                "min": 0.0,
                "max": 0.0,
            }
        ordered = sorted(self.samples)
        count = len(ordered)
        avg = sum(ordered) / count
        return {
            "count": count,
            "total_count": self.total_count,
            "avg": round(avg, 3),
            "p50": round(_percentile(ordered, 0.50), 3),
            "p95": round(_percentile(ordered, 0.95), 3),
            "min": round(ordered[0], 3),
            "max": round(ordered[-1], 3),
        }


class _HttpRouteStats:
    """Per-route HTTP counters and bounded latency series."""

    def __init__(self, max_samples: int) -> None:
        self.count: int = 0
        self.errors: int = 0
        self.bytes_out_total: int = 0
        self.latency = _BoundedSeries(max_samples=max_samples)

    def record(self, status_code: int, duration_ms: float, response_bytes: int) -> None:
        self.count += 1
        if status_code >= 400:
            self.errors += 1
        self.bytes_out_total += response_bytes
        self.latency.add(duration_ms)

    def to_dict(self) -> dict[str, object]:
        return {
            "count": self.count,
            "errors": self.errors,
            "bytes_out_total": self.bytes_out_total,
            "latency_ms": self.latency.summary(),
        }


class MetricsCollector:
    """Thread-safe bounded telemetry store for server and client metrics."""

    def __init__(
        self,
        max_samples: int = DEFAULT_MAX_SAMPLES,
        throughput_window_sec: float = DEFAULT_THROUGHPUT_WINDOW_SEC,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_samples <= 0:
            raise ValueError("max_samples must be positive.")
        if throughput_window_sec <= 0:
            raise ValueError("throughput_window_sec must be positive.")

        self._max_samples = max_samples
        self._throughput_window_sec = float(throughput_window_sec)
        self._clock = clock
        self._lock = threading.Lock()

        self._window_started_at = self._clock()
        self._peak_connections = 0

        self._server_series: dict[str, _BoundedSeries] = {
            name: _BoundedSeries(max_samples) for name in SERVER_LATENCY_METRICS
        }
        self._client_latency_series: dict[str, _BoundedSeries] = {
            name: _BoundedSeries(max_samples) for name in CLIENT_LATENCY_METRICS
        }
        self._payload_series: dict[str, _BoundedSeries] = {
            name: _BoundedSeries(max_samples) for name in CLIENT_PAYLOAD_METRICS
        }

        self._ws_in_events: deque[tuple[float, int]] = deque(maxlen=MAX_THROUGHPUT_EVENTS)
        self._ws_out_events: deque[tuple[float, int]] = deque(maxlen=MAX_THROUGHPUT_EVENTS)
        self._ws_messages_in_total = 0
        self._ws_messages_out_total = 0
        self._ws_bytes_in_total = 0
        self._ws_bytes_out_total = 0

        self._http_requests_total = 0
        self._http_bytes_out_total = 0
        self._http_status_counts: dict[str, int] = {}
        self._http_routes: dict[str, _HttpRouteStats] = {}

    @staticmethod
    def _live_active_connections() -> int:
        return len(get_online_usernames())

    def _prune_events(self, events: deque[tuple[float, int]], now: float) -> None:
        cutoff = now - self._throughput_window_sec
        while events and events[0][0] < cutoff:
            events.popleft()

    @staticmethod
    def _validate_payload_bytes(payload_bytes: int) -> int:
        if isinstance(payload_bytes, bool) or not isinstance(payload_bytes, int) or payload_bytes < 0:
            raise ValueError("payload_bytes must be a non-negative integer.")
        return payload_bytes

    def observe_active_connections(self) -> int:
        live = self._live_active_connections()
        with self._lock:
            if live > self._peak_connections:
                self._peak_connections = live
        return live

    def record_ws_send(self, duration_ms: float, payload_bytes: int | None = None) -> None:
        size = (
            self._validate_payload_bytes(payload_bytes)
            if payload_bytes is not None
            else None
        )
        with self._lock:
            self._server_series["ws_send_ms"].add(duration_ms)
            if size is not None:
                now = self._clock()
                self._prune_events(self._ws_out_events, now)
                self._ws_out_events.append((now, size))
                self._ws_messages_out_total += 1
                self._ws_bytes_out_total += size

    def record_ws_frame_in(self, payload_bytes: int) -> None:
        size = self._validate_payload_bytes(payload_bytes)
        with self._lock:
            now = self._clock()
            self._prune_events(self._ws_in_events, now)
            self._ws_in_events.append((now, size))
            self._ws_messages_in_total += 1
            self._ws_bytes_in_total += size

    def record_ws_frame_out(self, payload_bytes: int) -> None:
        size = self._validate_payload_bytes(payload_bytes)
        with self._lock:
            now = self._clock()
            self._prune_events(self._ws_out_events, now)
            self._ws_out_events.append((now, size))
            self._ws_messages_out_total += 1
            self._ws_bytes_out_total += size

    def record_db_handle(self, duration_ms: float) -> None:
        with self._lock:
            self._server_series["db_handle_ms"].add(duration_ms)

    def record_http_request(
        self,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
        response_bytes: int,
    ) -> None:
        if isinstance(status_code, bool) or not isinstance(status_code, int):
            raise ValueError("status_code must be an integer.")
        size = self._validate_payload_bytes(response_bytes)
        route_key = f"{method.upper()} {path}"
        status_key = str(status_code)
        with self._lock:
            self._server_series["http_request_ms"].add(duration_ms)
            self._http_requests_total += 1
            self._http_bytes_out_total += size
            self._http_status_counts[status_key] = (
                self._http_status_counts.get(status_key, 0) + 1
            )

            stats = self._http_routes.get(route_key)
            if stats is None:
                if len(self._http_routes) < MAX_TRACKED_HTTP_ROUTES:
                    stats = _HttpRouteStats(self._max_samples)
                    self._http_routes[route_key] = stats
                else:
                    stats = self._http_routes.setdefault(
                        "OTHER", _HttpRouteStats(self._max_samples)
                    )
            stats.record(status_code, duration_ms, size)

    def record_client_sample(self, name: str, value: float) -> None:
        if name not in CLIENT_METRIC_NAMES:
            raise ValueError(f"Unsupported client metric: {name}")
        with self._lock:
            if name in self._client_latency_series:
                self._client_latency_series[name].add(value)
            else:
                self._payload_series[name].add(value)

    def reset(self) -> None:
        live = self._live_active_connections()
        with self._lock:
            for series in self._server_series.values():
                series.clear()
            for series in self._client_latency_series.values():
                series.clear()
            for series in self._payload_series.values():
                series.clear()

            self._ws_in_events.clear()
            self._ws_out_events.clear()
            self._ws_messages_in_total = 0
            self._ws_messages_out_total = 0
            self._ws_bytes_in_total = 0
            self._ws_bytes_out_total = 0

            self._http_requests_total = 0
            self._http_bytes_out_total = 0
            self._http_status_counts.clear()
            self._http_routes.clear()

            self._window_started_at = self._clock()
            self._peak_connections = live

    def snapshot(self) -> dict[str, object]:
        live_connections = self._live_active_connections()
        with self._lock:
            now = self._clock()
            if live_connections > self._peak_connections:
                self._peak_connections = live_connections

            self._prune_events(self._ws_in_events, now)
            self._prune_events(self._ws_out_events, now)

            elapsed = max(now - self._window_started_at, 0.0)
            rate_window = max(min(elapsed, self._throughput_window_sec), 1.0)

            in_count = len(self._ws_in_events)
            out_count = len(self._ws_out_events)
            in_bytes = sum(size for _, size in self._ws_in_events)
            out_bytes = sum(size for _, size in self._ws_out_events)

            msgs_in_per_sec = in_count / rate_window
            msgs_out_per_sec = out_count / rate_window
            bytes_in_per_sec = in_bytes / rate_window
            bytes_out_per_sec = out_bytes / rate_window

            return {
                "window_size": self._max_samples,
                "throughput_window_sec": self._throughput_window_sec,
                "uptime_sec": round(elapsed, 3),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "connections": {
                    "active": live_connections,
                    "peak": self._peak_connections,
                },
                "throughput": {
                    "msgs_in_per_sec": round(msgs_in_per_sec, 3),
                    "msgs_out_per_sec": round(msgs_out_per_sec, 3),
                    "total_msgs_per_sec": round(msgs_in_per_sec + msgs_out_per_sec, 3),
                    "bytes_in_per_sec": round(bytes_in_per_sec, 3),
                    "bytes_out_per_sec": round(bytes_out_per_sec, 3),
                    "total_bytes_per_sec": round(bytes_in_per_sec + bytes_out_per_sec, 3),
                    "ws_messages_in_total": self._ws_messages_in_total,
                    "ws_messages_out_total": self._ws_messages_out_total,
                    "ws_bytes_in_total": self._ws_bytes_in_total,
                    "ws_bytes_out_total": self._ws_bytes_out_total,
                },
                "server_latencies_ms": {
                    name: series.summary() for name, series in self._server_series.items()
                },
                "client_latencies_ms": {
                    name: series.summary()
                    for name, series in self._client_latency_series.items()
                },
                "payload_bytes": {
                    name: series.summary() for name, series in self._payload_series.items()
                },
                "http": {
                    "requests_total": self._http_requests_total,
                    "bytes_out_total": self._http_bytes_out_total,
                    "status_counts": dict(self._http_status_counts),
                    "routes": {
                        route: stats.to_dict()
                        for route, stats in self._http_routes.items()
                    },
                },
            }


metrics_collector = MetricsCollector()
