import math
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

from app.handlers.websocket_handlers import WebsocketHandlers
from app.managers.communication_manager import CommunicationManager
from app.metrics import MetricsCollector, metrics_collector
from app.metrics.collector import MAX_TRACKED_HTTP_ROUTES


class FakeDbConnection:
    """Async context manager stub simulating an asyncpg transaction + queries."""

    def __init__(self, inserted_id: UUID) -> None:
        self._inserted_id = inserted_id

    async def __aenter__(self) -> "FakeDbConnection":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    def transaction(self) -> "FakeDbConnection":
        return self

    async def fetchval(self, query: str, *args: object) -> bool:
        return True

    async def fetchrow(self, query: str, *args: object) -> dict[str, object]:
        return {"message_id": self._inserted_id}


class FakeDbPool:
    def __init__(self, inserted_id: UUID) -> None:
        self._conn = FakeDbConnection(inserted_id)

    def acquire(self) -> FakeDbConnection:
        return self._conn


class MetricsCollectorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        metrics_collector.reset()

    def test_bounded_deque_eviction_and_percentiles(self) -> None:
        collector = MetricsCollector(max_samples=1000)
        for value in range(1, 1251):
            collector.record_db_handle(float(value))

        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            snap = collector.snapshot()

        db_stats = snap["server_latencies_ms"]["db_handle_ms"]
        self.assertEqual(db_stats["count"], 1000)
        self.assertEqual(db_stats["total_count"], 1250)
        self.assertEqual(db_stats["min"], 251.0)
        self.assertEqual(db_stats["max"], 1250.0)
        self.assertEqual(db_stats["avg"], 750.5)
        self.assertEqual(db_stats["p50"], 750.5)
        self.assertEqual(db_stats["p95"], 1200.05)

    def test_empty_and_single_sample_summaries(self) -> None:
        collector = MetricsCollector(max_samples=100)
        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            empty_snap = collector.snapshot()

        empty_ws = empty_snap["server_latencies_ms"]["ws_send_ms"]
        self.assertEqual(
            empty_ws,
            {
                "count": 0,
                "total_count": 0,
                "avg": 0.0,
                "p50": 0.0,
                "p95": 0.0,
                "min": 0.0,
                "max": 0.0,
            },
        )

        collector.record_ws_send(12.345)
        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            single_snap = collector.snapshot()

        single_ws = single_snap["server_latencies_ms"]["ws_send_ms"]
        self.assertEqual(single_ws["count"], 1)
        self.assertEqual(single_ws["total_count"], 1)
        self.assertEqual(single_ws["avg"], 12.345)
        self.assertEqual(single_ws["p50"], 12.345)
        self.assertEqual(single_ws["p95"], 12.345)
        self.assertEqual(single_ws["min"], 12.345)
        self.assertEqual(single_ws["max"], 12.345)

    def test_rolling_throughput_window_and_expiry(self) -> None:
        now = [100.0]
        collector = MetricsCollector(
            max_samples=1000,
            throughput_window_sec=10.0,
            clock=lambda: now[0],
        )

        for _ in range(10):
            collector.record_ws_frame_in(100)
            collector.record_ws_frame_out(150)

        now[0] = 102.0
        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            snap = collector.snapshot()

        tp = snap["throughput"]
        self.assertEqual(tp["msgs_in_per_sec"], 5.0)
        self.assertEqual(tp["msgs_out_per_sec"], 5.0)
        self.assertEqual(tp["total_msgs_per_sec"], 10.0)
        self.assertEqual(tp["bytes_in_per_sec"], 500.0)
        self.assertEqual(tp["bytes_out_per_sec"], 750.0)
        self.assertEqual(tp["total_bytes_per_sec"], 1250.0)
        self.assertEqual(tp["ws_messages_in_total"], 10)
        self.assertEqual(tp["ws_messages_out_total"], 10)
        self.assertEqual(tp["ws_bytes_in_total"], 1000)
        self.assertEqual(tp["ws_bytes_out_total"], 1500)

        # Advance past the 10s rolling window; rates decay to 0 while totals remain.
        now[0] = 113.0
        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            expired_snap = collector.snapshot()

        expired_tp = expired_snap["throughput"]
        self.assertEqual(expired_tp["msgs_in_per_sec"], 0.0)
        self.assertEqual(expired_tp["msgs_out_per_sec"], 0.0)
        self.assertEqual(expired_tp["bytes_in_per_sec"], 0.0)
        self.assertEqual(expired_tp["bytes_out_per_sec"], 0.0)
        self.assertEqual(expired_tp["ws_messages_in_total"], 10)
        self.assertEqual(expired_tp["ws_bytes_in_total"], 1000)
        self.assertEqual(expired_tp["ws_bytes_out_total"], 1500)

    def test_live_active_connections_reads_connection_manager_directly(self) -> None:
        collector = MetricsCollector()

        with patch(
            "app.metrics.collector.get_online_usernames",
            return_value={"alice", "bob", "carol"},
        ):
            snap = collector.snapshot()
            self.assertEqual(snap["connections"], {"active": 3, "peak": 3})

        with patch(
            "app.metrics.collector.get_online_usernames",
            return_value={"alice", "bob"},
        ):
            snap = collector.snapshot()
            self.assertEqual(snap["connections"], {"active": 2, "peak": 3})

            collector.reset()
            after_reset = collector.snapshot()
            self.assertEqual(after_reset["connections"], {"active": 2, "peak": 2})

    def test_client_metric_validation_and_http_route_capping(self) -> None:
        collector = MetricsCollector()
        collector.record_client_sample("encrypt_ms", 1.25)
        collector.record_client_sample("plaintext_bytes", 64)

        for bad_name in ("unknown_metric", ""):
            with self.subTest(bad_name=bad_name):
                with self.assertRaises(ValueError):
                    collector.record_client_sample(bad_name, 1.0)

        for bad_value in (-0.1, math.nan, math.inf, -math.inf):
            with self.subTest(bad_value=bad_value):
                with self.assertRaises(ValueError):
                    collector.record_client_sample("http_rtt_ms", bad_value)

        for idx in range(MAX_TRACKED_HTTP_ROUTES + 5):
            collector.record_http_request(
                "GET", f"/api/route-{idx}", 200 if idx % 2 == 0 else 404, 2.5, 128
            )

        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            snap = collector.snapshot()

        self.assertEqual(snap["client_latencies_ms"]["encrypt_ms"]["avg"], 1.25)
        self.assertEqual(snap["payload_bytes"]["plaintext_bytes"]["avg"], 64.0)
        http = snap["http"]
        self.assertEqual(http["requests_total"], MAX_TRACKED_HTTP_ROUTES + 5)
        self.assertIn("OTHER", http["routes"])
        self.assertEqual(http["routes"]["OTHER"]["count"], 5)
        self.assertEqual(len(http["routes"]), MAX_TRACKED_HTTP_ROUTES + 1)

    async def test_communication_manager_send_json_hook(self) -> None:
        fake_ws = AsyncMock()
        mock_cm = MagicMock()
        mock_cm.get_connection.return_value = fake_ws

        with (
            patch("app.managers.communication_manager.connection_manager", mock_cm),
            patch("app.metrics.collector.get_online_usernames", return_value={"bob"}),
        ):
            await CommunicationManager.send_json(
                "bob",
                {
                    "type": "message_stored",
                    "message_id": "550e8400-e29b-41d4-a716-446655440000",
                },
            )
            snap = metrics_collector.snapshot()

        fake_ws.send_json.assert_awaited_once()
        self.assertEqual(snap["server_latencies_ms"]["ws_send_ms"]["count"], 1)
        self.assertEqual(snap["throughput"]["ws_messages_out_total"], 1)
        self.assertGreater(snap["throughput"]["ws_bytes_out_total"], 0)

    async def test_websocket_handler_db_handle_hook(self) -> None:
        msg_id = UUID("550e8400-e29b-41d4-a716-446655440000")
        fake_pool = FakeDbPool(msg_id)
        mock_send = AsyncMock()

        with (
            patch("app.handlers.websocket_handlers.get_pool", return_value=fake_pool),
            patch.object(CommunicationManager, "send_json", mock_send),
            patch("app.metrics.collector.get_online_usernames", return_value={"alice", "bob"}),
        ):
            await WebsocketHandlers.handle_send_message(
                "alice",
                {
                    "message_id": str(msg_id),
                    "recipient_username": "bob",
                    "encryption_nonce": "AAAAAAAAAAAAAAAA",
                    "ciphertext": "ZW5jcnlwdGVk",
                    "created_at": "2026-12-07T18:00:00Z",
                },
            )
            snap = metrics_collector.snapshot()

        self.assertEqual(snap["server_latencies_ms"]["db_handle_ms"]["count"], 1)
        self.assertEqual(mock_send.await_count, 2)
        sent_types = [call.args[1]["type"] for call in mock_send.await_args_list]
        self.assertEqual(sent_types, ["message_stored", "new_message"])

    def test_bool_rejected_and_record_ws_send_atomic(self) -> None:
        collector = MetricsCollector()

        with self.assertRaises(ValueError):
            collector.record_client_sample("http_rtt_ms", True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            collector.record_db_handle(False)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            collector.record_db_handle("5.0")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            collector.record_ws_send(5.0, -1)
        with self.assertRaises(ValueError):
            collector.record_http_request("GET", "/api/health", True, 1.0, 10)  # type: ignore[arg-type]

        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            snap = collector.snapshot()

        self.assertEqual(snap["client_latencies_ms"]["http_rtt_ms"]["count"], 0)
        self.assertEqual(snap["server_latencies_ms"]["db_handle_ms"]["count"], 0)
        self.assertEqual(snap["server_latencies_ms"]["ws_send_ms"]["count"], 0)
        self.assertEqual(snap["http"]["requests_total"], 0)


if __name__ == "__main__":
    unittest.main()
