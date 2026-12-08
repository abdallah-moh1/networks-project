import os
import unittest
from unittest.mock import patch

os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-key-at-least-32-bytes")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import create_access_token
from app.metrics import metrics_collector
from app.middlewares import MetricsMiddleware
from app.routes import api_router
from app.routes.metrics import MAX_CLIENT_BATCH_SIZE
from tests.test_users import SEEDED_USERS, FakePool


def _build_test_app() -> FastAPI:
    test_app = FastAPI()
    test_app.add_middleware(MetricsMiddleware)
    test_app.include_router(api_router)
    return test_app


class MetricsApiAndMiddlewareTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            metrics_collector.reset()

    def test_get_metrics_is_open_and_returns_expected_schema(self) -> None:
        client = TestClient(_build_test_app())
        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            resp = client.get("/api/metrics")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(
            set(data.keys()),
            {
                "window_size",
                "throughput_window_sec",
                "uptime_sec",
                "timestamp",
                "connections",
                "throughput",
                "server_latencies_ms",
                "client_latencies_ms",
                "payload_bytes",
                "http",
            },
        )
        self.assertEqual(data["connections"], {"active": 0, "peak": 0})

    def test_middleware_records_app_routes_status_bytes_and_normalizes_templates(
        self,
    ) -> None:
        client = TestClient(_build_test_app())
        fake_pool = FakePool(SEEDED_USERS)
        alice_token = create_access_token("alice")
        auth_headers = {"Authorization": f"Bearer {alice_token}"}

        with (
            patch("app.core.auth.get_pool", return_value=fake_pool),
            patch("app.routes.users.get_pool", return_value=fake_pool),
            patch("app.routes.users.get_online_usernames", return_value={"bob"}),
            patch("app.metrics.collector.get_online_usernames", return_value={"bob"}),
        ):
            self.assertEqual(client.get("/api/health").status_code, 200)
            self.assertEqual(client.get("/api/users").status_code, 401)
            self.assertEqual(
                client.get(
                    "/api/users",
                    headers=auth_headers,
                ).status_code,
                200,
            )
            self.assertEqual(
                client.get(
                    "/api/users/bob/public-key",
                    headers=auth_headers,
                ).status_code,
                200,
            )
            self.assertEqual(
                client.get(
                    "/api/users/carol/public-key",
                    headers=auth_headers,
                ).status_code,
                200,
            )
            snap = client.get("/api/metrics").json()

        http = snap["http"]
        self.assertEqual(http["requests_total"], 5)
        self.assertEqual(http["status_counts"], {"200": 4, "401": 1})
        self.assertEqual(snap["server_latencies_ms"]["http_request_ms"]["count"], 5)
        self.assertGreater(http["bytes_out_total"], 0)

        routes = http["routes"]
        self.assertIn("GET /api/users/{username}/public-key", routes)
        self.assertEqual(routes["GET /api/users/{username}/public-key"]["count"], 2)
        self.assertEqual(routes["GET /api/users/{username}/public-key"]["errors"], 0)
        self.assertEqual(routes["GET /api/users"]["count"], 2)
        self.assertEqual(routes["GET /api/users"]["errors"], 1)

    def test_middleware_excludes_metrics_endpoints_and_dashboard_path(self) -> None:
        test_app = _build_test_app()

        @test_app.get("/metrics")
        async def dashboard_stub():
            return {"ok": True}

        client = TestClient(test_app)
        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            for _ in range(5):
                self.assertEqual(client.get("/api/metrics").status_code, 200)
            self.assertEqual(
                client.post(
                    "/api/metrics/client",
                    json={"samples": [{"name": "http_rtt_ms", "value": 4.2}]},
                ).status_code,
                200,
            )
            self.assertEqual(client.post("/api/metrics/reset").status_code, 200)
            self.assertEqual(client.get("/metrics").status_code, 200)
            snap = client.get("/api/metrics").json()

        self.assertEqual(snap["http"]["requests_total"], 0)
        self.assertEqual(snap["server_latencies_ms"]["http_request_ms"]["count"], 0)

    def test_client_batch_ingestion_and_percentiles(self) -> None:
        client = TestClient(_build_test_app())
        samples = [{"name": "encrypt_ms", "value": float(i)} for i in range(1, 11)]
        samples.extend(
            [
                {"name": "http_rtt_ms", "value": 12.5},
                {"name": "server_ack_ms", "value": 8.0},
                {"name": "delivery_ack_ms", "value": 15.0},
                {"name": "ws_ping_rtt_ms", "value": 6.5},
                {"name": "decrypt_ms", "value": 0.9},
                {"name": "plaintext_bytes", "value": 64},
                {"name": "ciphertext_bytes", "value": 80},
            ]
        )

        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            post_resp = client.post("/api/metrics/client", json={"samples": samples})
            self.assertEqual(post_resp.status_code, 200)
            self.assertEqual(post_resp.json(), {"accepted": 17})

            snap = client.get("/api/metrics").json()

        encrypt_stats = snap["client_latencies_ms"]["encrypt_ms"]
        self.assertEqual(encrypt_stats["count"], 10)
        self.assertEqual(encrypt_stats["avg"], 5.5)
        self.assertEqual(encrypt_stats["p50"], 5.5)
        self.assertEqual(encrypt_stats["p95"], 9.55)
        self.assertEqual(snap["client_latencies_ms"]["http_rtt_ms"]["avg"], 12.5)
        self.assertEqual(snap["client_latencies_ms"]["server_ack_ms"]["avg"], 8.0)
        self.assertEqual(snap["client_latencies_ms"]["delivery_ack_ms"]["avg"], 15.0)
        self.assertEqual(snap["client_latencies_ms"]["ws_ping_rtt_ms"]["avg"], 6.5)
        self.assertEqual(snap["client_latencies_ms"]["decrypt_ms"]["avg"], 0.9)
        self.assertEqual(snap["payload_bytes"]["plaintext_bytes"]["avg"], 64.0)
        self.assertEqual(snap["payload_bytes"]["ciphertext_bytes"]["avg"], 80.0)

    def test_client_batch_validation_rejects_bad_payloads(self) -> None:
        client = TestClient(_build_test_app())
        bad_payloads = [
            {"samples": []},
            {"samples": [{"name": "not_a_metric", "value": 1.0}]},
            {"samples": [{"name": "http_rtt_ms", "value": -1.0}]},
            {"samples": [{"name": "http_rtt_ms", "value": True}]},
            {"samples": [{"name": "http_rtt_ms", "value": "5.0"}]},
            {"samples": [{"name": "http_rtt_ms", "value": 1.0, "extra": 2}]},
            {"samples": [{"name": "http_rtt_ms", "value": 1.0}], "extra": True},
            {
                "samples": [
                    {"name": "http_rtt_ms", "value": 1.0}
                    for _ in range(MAX_CLIENT_BATCH_SIZE + 1)
                ]
            },
        ]

        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            for idx, payload in enumerate(bad_payloads):
                with self.subTest(case=idx):
                    resp = client.post("/api/metrics/client", json=payload)
                    self.assertEqual(resp.status_code, 422)

            snap = client.get("/api/metrics").json()

        self.assertEqual(snap["client_latencies_ms"]["http_rtt_ms"]["count"], 0)

    def test_reset_clears_counters_but_preserves_live_connections(self) -> None:
        client = TestClient(_build_test_app())
        with patch(
            "app.metrics.collector.get_online_usernames",
            return_value={"alice", "bob"},
        ):
            self.assertEqual(client.get("/api/health").status_code, 200)
            self.assertEqual(
                client.post(
                    "/api/metrics/client",
                    json={"samples": [{"name": "encrypt_ms", "value": 2.5}]},
                ).status_code,
                200,
            )
            metrics_collector.record_ws_send(1.2, 128)

            reset_resp = client.post("/api/metrics/reset")
            self.assertEqual(reset_resp.status_code, 200)
            body = reset_resp.json()

        self.assertEqual(body["status"], "reset")
        snap = body["snapshot"]
        self.assertEqual(snap["connections"], {"active": 2, "peak": 2})
        self.assertEqual(snap["http"]["requests_total"], 0)
        self.assertEqual(snap["throughput"]["ws_messages_out_total"], 0)
        self.assertEqual(snap["server_latencies_ms"]["ws_send_ms"]["count"], 0)
        self.assertEqual(snap["client_latencies_ms"]["encrypt_ms"]["count"], 0)

    def test_middleware_records_unhandled_500_errors(self) -> None:
        test_app = _build_test_app()

        @test_app.get("/api/boom")
        async def boom():
            raise RuntimeError("boom")

        client = TestClient(test_app, raise_server_exceptions=False)
        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            resp = client.get("/api/boom")
            self.assertEqual(resp.status_code, 500)
            snap = client.get("/api/metrics").json()

        self.assertEqual(snap["http"]["requests_total"], 1)
        self.assertEqual(snap["http"]["status_counts"], {"500": 1})
        self.assertEqual(snap["http"]["routes"]["GET /api/boom"]["errors"], 1)

    def test_middleware_collapses_mounted_static_paths(self) -> None:
        test_app = _build_test_app()

        async def dummy_static(scope, receive, send) -> None:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"application/javascript")],
                }
            )
            await send({"type": "http.response.body", "body": b"console.log(1);"})

        test_app.mount("/assets", dummy_static)
        client = TestClient(test_app)

        with patch("app.metrics.collector.get_online_usernames", return_value=set()):
            resp = client.get("/assets/index-123.js")
            self.assertEqual(resp.status_code, 200)
            snap = client.get("/api/metrics").json()

        routes = snap["http"]["routes"]
        self.assertIn("GET /assets/*", routes)
        self.assertNotIn("GET /assets/assets", routes)
        self.assertEqual(routes["GET /assets/*"]["count"], 1)


if __name__ == "__main__":
    unittest.main()
