import asyncio
import base64
import contextlib
import csv
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path

os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-key-at-least-32-bytes")

_SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
if str(_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVER_DIR))

import uvicorn
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from benchmarks.generate_charts import generate_all_charts, load_report
from benchmarks.load_test import (
    _SharedTierStats,
    _run_client_reader,
    build_encrypted_wire_fields,
    export_results,
    generate_seed_sql,
    normalize_base_urls,
    parse_client_tiers,
    resolve_usernames,
    run_benchmark,
    summarize_samples,
)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _build_loopback_server(*, reject_user: str | None = None, error_all_sends: bool = False):
    """Minimal in-memory FastAPI + WebSocket relay using real MetricsCollector."""
    from app.core.auth import create_access_token, decode_access_token
    from app.managers import CommunicationManager, connection_manager
    from app.metrics import estimate_json_bytes, metrics_collector, record_db_handle, record_ws_frame_in
    from app.middlewares import MetricsMiddleware
    from app.routes import health as health_route
    from app.routes import metrics as metrics_route
    from app.utils import get_online_usernames

    loop_app = FastAPI()
    loop_app.add_middleware(MetricsMiddleware)
    loop_app.include_router(health_route.router, prefix="/api")
    loop_app.include_router(metrics_route.router, prefix="/api")
    senders_by_msg_id: dict[str, str] = {}
    users: dict[str, str] = {}

    class _AuthBody(BaseModel):
        username: str
        password: str
        first_name: str = ""
        last_name: str = ""
        public_key: str = ""

    @loop_app.post("/api/auth/signup", status_code=201)
    async def bench_signup(body: _AuthBody):
        if body.username in users:
            raise HTTPException(status_code=409, detail="username_already_exists")
        users[body.username] = body.password
        return {"access_token": create_access_token(body.username), "token_type": "bearer"}

    @loop_app.post("/api/auth/login")
    async def bench_login(body: _AuthBody):
        if users.get(body.username) != body.password:
            raise HTTPException(status_code=401, detail="invalid_credentials")
        return {"access_token": create_access_token(body.username), "token_type": "bearer"}

    @loop_app.websocket("/api/ws")
    async def ws_relay(
        websocket: WebSocket,
        username: str | None = Query(default=None),
        token: str | None = Query(default=None),
    ):
        resolved_user = username
        if token is not None:
            try:
                resolved_user = decode_access_token(token)
            except Exception:
                await websocket.close(code=4001, reason="invalid_token")
                return
        if not resolved_user:
            await websocket.close(code=4001, reason="missing_identity")
            return

        if reject_user is not None and resolved_user == reject_user:
            await websocket.accept()
            await websocket.send_json(
                {
                    "type": "error",
                    "error_code": "invalid_token",
                    "error_detail": "Simulated auth rejection",
                }
            )
            await websocket.close(code=1008)
            return

        username = resolved_user
        client_ip = websocket.client.host if websocket.client else "127.0.0.1"
        await connection_manager.connect(username, websocket, client_ip)
        await CommunicationManager.send_json(
            username,
            {
                "type": "authenticated",
                "online_usernames": sorted(get_online_usernames() - {username}),
            },
        )
        try:
            while True:
                msg = await websocket.receive_json()
                record_ws_frame_in(estimate_json_bytes(msg))
                msg_type = msg.get("type")
                if msg_type == "send_message":
                    if error_all_sends:
                        await CommunicationManager.send_error(
                            username,
                            "unknown_recipient",
                            "Simulated unseeded recipient",
                        )
                        continue
                    t0 = time.perf_counter()
                    recipient = str(msg["recipient_username"])
                    msg_id = str(msg["message_id"])
                    senders_by_msg_id[msg_id] = username
                    record_db_handle((time.perf_counter() - t0) * 1000.0 + 0.1)
                    await CommunicationManager.send_json(
                        username, {"type": "message_stored", "message_id": msg_id}
                    )
                    await CommunicationManager.send_json(
                        recipient,
                        {
                            "type": "new_message",
                            "message_id": msg_id,
                            "sender_username": username,
                            "encryption_nonce": msg["encryption_nonce"],
                            "ciphertext": msg["ciphertext"],
                            "created_at": msg["created_at"],
                        },
                    )
                elif msg_type == "confirm_delivery":
                    msg_id = str(msg["message_id"])
                    sender = senders_by_msg_id.get(msg_id)
                    if sender is not None:
                        await CommunicationManager.send_json(
                            sender,
                            {"type": "message_delivered", "message_id": msg_id},
                        )
        except WebSocketDisconnect:
            pass
        finally:
            await connection_manager.disconnect(username, websocket, client_ip=client_ip)

    metrics_collector.reset()
    return loop_app


@contextlib.contextmanager
def _running_loopback_server(*, reject_user: str | None = None, error_all_sends: bool = False):
    port = _find_free_port()
    loop_app = _build_loopback_server(
        reject_user=reject_user,
        error_all_sends=error_all_sends,
    )
    config = uvicorn.Config(loop_app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 10.0
    while not server.started:
        if time.monotonic() > deadline:
            raise TimeoutError("Loopback uvicorn server failed to start in time.")
        time.sleep(0.05)

    try:
        yield port
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


class BenchmarkSuiteTests(unittest.IsolatedAsyncioTestCase):
    def test_parse_client_tiers_and_seed_sql(self) -> None:
        self.assertEqual(parse_client_tiers("2, 10, 25, 50, 10"), [2, 10, 25, 50])
        for bad in ("", "1", "2,abc", "0,5"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_client_tiers(bad)

        sql = generate_seed_sql(["bench_user_1", "o'connor"])
        self.assertIn("INSERT INTO users", sql)
        self.assertIn("'bench_user_1'", sql)
        self.assertIn("'o''connor'", sql)
        self.assertIn("ON CONFLICT (username) DO NOTHING;", sql)
        with self.assertRaises(ValueError):
            generate_seed_sql([])

    def test_normalize_base_urls_and_resolve_usernames(self) -> None:
        self.assertEqual(
            normalize_base_urls("HTTP://192.168.1.10:8000/"),
            ("http://192.168.1.10:8000", "ws://192.168.1.10:8000"),
        )
        self.assertEqual(
            normalize_base_urls("HTTPS://chat.local/"),
            ("https://chat.local", "wss://chat.local"),
        )
        self.assertEqual(
            normalize_base_urls("WSS://chat.local:8443"),
            ("https://chat.local:8443", "wss://chat.local:8443"),
        )
        self.assertEqual(
            normalize_base_urls("[::1]:8000"),
            ("http://[::1]:8000", "ws://[::1]:8000"),
        )
        for bad_host in ("", "   ", "http://", "host with spaces:8000"):
            with self.subTest(bad_host=bad_host):
                with self.assertRaises(ValueError):
                    normalize_base_urls(bad_host)

        self.assertEqual(resolve_usernames(2, explicit_users=["alice", "bob", "carol"]), ["alice", "bob"])
        for kwargs in (
            {"explicit_users": ["alice", "alice"]},
            {"explicit_users": ["alice", ""]},
            {"explicit_users": ["alice"]},
            {"user_prefix": "   "},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    resolve_usernames(2, **kwargs)

    def test_encrypted_wire_payload_and_sample_math(self) -> None:
        nonce_b64, ct_b64 = build_encrypted_wire_fields(128)
        self.assertEqual(len(base64.b64decode(nonce_b64)), 12)
        self.assertEqual(len(base64.b64decode(ct_b64)), 128 + 16)
        for bad_size in (0, -5, True):
            with self.subTest(bad_size=bad_size):
                with self.assertRaises(ValueError):
                    build_encrypted_wire_fields(bad_size)

        self.assertEqual(
            summarize_samples([]),
            {"count": 0, "avg": 0.0, "p50": 0.0, "p95": 0.0, "min": 0.0, "max": 0.0},
        )
        self.assertEqual(
            summarize_samples([7.5]),
            {"count": 1, "avg": 7.5, "p50": 7.5, "p95": 7.5, "min": 7.5, "max": 7.5},
        )
        stats = summarize_samples([float(i) for i in range(1, 101)])
        self.assertEqual(stats["count"], 100)
        self.assertEqual(stats["avg"], 50.5)
        self.assertEqual(stats["p50"], 50.5)
        self.assertEqual(stats["p95"], 95.05)

        for bad_samples in ([float("nan")], [float("inf")], [True]):
            with self.subTest(bad_samples=bad_samples):
                with self.assertRaises(ValueError):
                    summarize_samples(bad_samples)

    def test_export_results_avoids_same_second_collision(self) -> None:
        sample_tier = {
            "clients": 2,
            "messages_per_client": 1,
            "payload_bytes": 16,
            "duration_sec": 0.1,
            "sent_messages": 2,
            "stored_acks": 2,
            "received_messages": 2,
            "delivered_acks": 2,
            "duplicate_messages": 0,
            "message_loss": 0,
            "errors": 0,
            "achieved_msgs_per_sec": 20.0,
            "achieved_bytes_per_sec": 2048.0,
            "client_latencies_ms": {
                "http_rtt_ms": {"avg": 1.0, "p95": 1.5},
                "server_ack_ms": {"avg": 1.0, "p50": 1.0, "p95": 1.5},
                "delivery_ack_ms": {"avg": 2.0, "p50": 2.0, "p95": 2.5},
            },
            "server_snapshot": {
                "connections": {"active": 2, "peak": 2},
                "server_latencies_ms": {
                    "ws_send_ms": {"avg": 0.2, "p95": 0.3},
                    "db_handle_ms": {"avg": 0.4, "p95": 0.5},
                },
                "throughput": {"total_msgs_per_sec": 20.0, "total_bytes_per_sec": 2048.0},
            },
        }
        report = {"label": "collision-test", "config": {"payload_bytes": 16}, "tiers": [sample_tier]}
        with tempfile.TemporaryDirectory() as tmp_dir_str:
            out_dir = Path(tmp_dir_str)
            j1, c1 = export_results(report, out_dir)
            j2, c2 = export_results(report, out_dir)
            self.assertNotEqual(j1, j2)
            self.assertNotEqual(c1, c2)
            self.assertTrue(j1.exists() and j2.exists())
            self.assertTrue(c1.exists() and c2.exists())

    async def test_run_benchmark_fail_fast_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir_str:
            out_dir = Path(tmp_dir_str)
            invalid_cases = [
                {"auth_mode": "jwt", "tokens_by_user": None},
                {"send_interval_ms": -1.0},
                {"timeout_sec": 0.0},
                {"send_interval_ms": float("nan")},
                {"messages_per_client": 0},
                {"tiers": [1]},
            ]
            for overrides in invalid_cases:
                kwargs = {
                    "host": "127.0.0.1:8000",
                    "tiers": [2],
                    "messages_per_client": 10,
                    "payload_bytes": 64,
                    "http_samples": 10,
                    "send_interval_ms": 0.0,
                    "timeout_sec": 5.0,
                    "auth_mode": "query",
                    "user_prefix": "u_",
                    "explicit_users": None,
                    "label": "bad",
                    "output_dir": out_dir,
                    "tokens_by_user": None,
                    "quiet": True,
                }
                kwargs.update(overrides)
                with self.subTest(overrides=overrides):
                    with self.assertRaises(ValueError):
                        await run_benchmark(**kwargs)

    async def test_partial_connect_failure_closes_all_sockets(self) -> None:
        from app.utils import get_online_usernames

        with _running_loopback_server(reject_user="fail_2") as port:
            with tempfile.TemporaryDirectory() as tmp_dir_str:
                with self.assertRaises(RuntimeError):
                    await run_benchmark(
                        host=f"127.0.0.1:{port}",
                        tiers=[2],
                        messages_per_client=2,
                        payload_bytes=32,
                        http_samples=2,
                        send_interval_ms=0.0,
                        timeout_sec=5.0,
                        auth_mode="query",
                        user_prefix="fail_",
                        explicit_users=None,
                        label="partial-connect",
                        output_dir=Path(tmp_dir_str),
                        quiet=True,
                    )
            deadline = time.monotonic() + 2.0
            while get_online_usernames() and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            self.assertEqual(get_online_usernames(), set())

    async def test_error_responses_exit_immediately_without_timeout_hang(self) -> None:
        with _running_loopback_server(error_all_sends=True) as port:
            with tempfile.TemporaryDirectory() as tmp_dir_str:
                t0 = time.perf_counter()
                report, _, _ = await run_benchmark(
                    host=f"127.0.0.1:{port}",
                    tiers=[2],
                    messages_per_client=3,
                    payload_bytes=32,
                    http_samples=2,
                    send_interval_ms=0.0,
                    timeout_sec=15.0,
                    auth_mode="query",
                    user_prefix="err_",
                    explicit_users=None,
                    label="error-fast-exit",
                    output_dir=Path(tmp_dir_str),
                    quiet=True,
                )
                elapsed = time.perf_counter() - t0
                self.assertLess(elapsed, 3.0)
                tier = report["tiers"][0]
                self.assertEqual(tier["errors"], 6)
                self.assertEqual(tier["message_loss"], 6)
                self.assertEqual(tier["delivered_acks"], 0)

    def test_chart_edge_cases_and_validation(self) -> None:
        zero_tier = {
            "clients": 2,
            "payload_bytes": 128,
            "achieved_msgs_per_sec": 0.0,
            "achieved_bytes_per_sec": 0.0,
            "client_latencies_ms": {
                "http_rtt_ms": {"avg": 0.0},
                "server_ack_ms": {"avg": 0.0},
                "delivery_ack_ms": {"avg": 0.0, "p95": 0.0},
            },
            "server_snapshot": {
                "server_latencies_ms": {
                    "db_handle_ms": {"avg": 0.0},
                    "ws_send_ms": {"avg": 0.0},
                }
            },
        }
        second_tier = {
            **zero_tier,
            "clients": 4,
            "achieved_msgs_per_sec": 42.5,
            "achieved_bytes_per_sec": 8192.0,
        }
        unsorted_report = {"label": "same-label", "tiers": [second_tier, zero_tier]}

        with tempfile.TemporaryDirectory() as tmp_dir_str:
            out_dir = Path(tmp_dir_str)
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                charts = generate_all_charts(
                    {"label": "same-label", "tiers": [zero_tier]},
                    out_dir / "single",
                    dpi=100,
                )
                compare_charts = generate_all_charts(
                    unsorted_report,
                    out_dir / "compare",
                    compare_report=unsorted_report,
                    dpi=100,
                )
            user_warnings = [w for w in caught if issubclass(w.category, UserWarning)]
            self.assertEqual(user_warnings, [])
            self.assertEqual(len(charts), 3)
            self.assertEqual(len(compare_charts), 4)

            for bad_dpi in (0, -10, True):
                with self.subTest(bad_dpi=bad_dpi):
                    with self.assertRaises(ValueError):
                        generate_all_charts(unsorted_report, out_dir, dpi=bad_dpi)

            bad_json = out_dir / "bad.json"
            bad_json.write_text(json.dumps({"label": "x", "tiers": [{"clients": 2}]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_report(bad_json)

    async def test_reader_deduplicates_and_ignores_unrelated_new_message_acks(self) -> None:
        class FakeWebSocket:
            def __init__(self, frames: list[str]) -> None:
                self._frames = list(frames)
                self.sent: list[dict[str, str]] = []

            async def recv(self) -> str:
                if self._frames:
                    return self._frames.pop(0)
                await asyncio.Future()
                return ""

            async def send(self, payload: str) -> None:
                self.sent.append(json.loads(payload))

        known_id = "11111111-1111-1111-1111-111111111111"
        unrelated_id = "22222222-2222-2222-2222-222222222222"
        stats = _SharedTierStats(send_times={known_id: 1.0})
        all_done = asyncio.Event()
        all_exited = asyncio.Event()
        reader_state = {"remaining": 1, "all_exited": all_exited}
        ws = FakeWebSocket(
            [
                json.dumps({"type": "new_message", "message_id": unrelated_id}),
                json.dumps({"type": "new_message", "message_id": known_id}),
                json.dumps({"type": "new_message", "message_id": known_id}),
                json.dumps({"type": "message_stored", "message_id": known_id}),
                json.dumps({"type": "message_delivered", "message_id": known_id}),
            ]
        )

        await _run_client_reader(ws, "bob", 1, stats, all_done, reader_state)

        self.assertTrue(all_done.is_set())
        self.assertTrue(all_exited.is_set())
        self.assertEqual(stats.received_count, 1)
        self.assertEqual(stats.duplicate_count, 1)
        self.assertEqual(
            ws.sent,
            [{"type": "confirm_delivery", "message_id": known_id}],
        )

    async def test_end_to_end_loopback_benchmark_and_chart_generation(self) -> None:
        with _running_loopback_server() as port:
            with tempfile.TemporaryDirectory() as tmp_dir_str:
                tmp_dir = Path(tmp_dir_str)
                report, json_path, csv_path = await run_benchmark(
                    host=f"127.0.0.1:{port}",
                    tiers=[2, 4],
                    messages_per_client=10,
                    payload_bytes=128,
                    http_samples=10,
                    send_interval_ms=0.0,
                    timeout_sec=15.0,
                    auth_mode="query",
                    user_prefix="loop_",
                    explicit_users=None,
                    label="loopback-test",
                    output_dir=tmp_dir,
                    quiet=True,
                )

                self.assertTrue(json_path.exists())
                self.assertTrue(csv_path.exists())

                parsed_json = json.loads(json_path.read_text(encoding="utf-8"))
                self.assertEqual(len(parsed_json["tiers"]), 2)
                for n_clients, tier in zip((2, 4), report["tiers"]):
                    self.assertEqual(tier["clients"], n_clients)
                    self.assertEqual(tier["expected_messages"], n_clients * 10)
                    self.assertEqual(tier["sent_messages"], n_clients * 10)
                    self.assertEqual(tier["stored_acks"], n_clients * 10)
                    self.assertEqual(tier["received_messages"], n_clients * 10)
                    self.assertEqual(tier["delivered_acks"], n_clients * 10)
                    self.assertEqual(tier["duplicate_messages"], 0)
                    self.assertEqual(tier["errors"], 0)
                    self.assertEqual(tier["message_loss"], 0)
                    self.assertEqual(
                        tier["client_latencies_ms"]["http_rtt_ms"]["count"], 10
                    )
                    self.assertEqual(
                        tier["server_snapshot"]["connections"]["active"], n_clients
                    )

                with csv_path.open("r", encoding="utf-8", newline="") as handle:
                    csv_rows = list(csv.DictReader(handle))
                self.assertEqual(len(csv_rows), 2)
                self.assertEqual([int(r["clients"]) for r in csv_rows], [2, 4])
                self.assertEqual([int(r["duplicate_messages"]) for r in csv_rows], [0, 0])

                charts_dir = tmp_dir / "charts"
                charts = generate_all_charts(report, charts_dir, dpi=120)
                self.assertEqual(
                    [p.name for p in charts],
                    [
                        "latency_scaling.png",
                        "throughput_scaling.png",
                        "latency_breakdown.png",
                    ],
                )
                for chart_path in charts:
                    raw_bytes = chart_path.read_bytes()
                    self.assertGreater(len(raw_bytes), 1000)
                    self.assertTrue(raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

                compare_dir = tmp_dir / "compare_charts"
                compare_charts = generate_all_charts(
                    report, compare_dir, compare_report=report, dpi=120
                )
                self.assertEqual(len(compare_charts), 4)
                self.assertEqual(compare_charts[-1].name, "condition_comparison.png")
                self.assertTrue(
                    compare_charts[-1].read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
                )

    async def test_token_auth_mode_auto_signup_and_ws_benchmark(self) -> None:
        with _running_loopback_server() as port:
            with tempfile.TemporaryDirectory() as tmp_dir_str:
                report, json_path, _ = await run_benchmark(
                    host=f"127.0.0.1:{port}",
                    tiers=[2],
                    messages_per_client=10,
                    payload_bytes=64,
                    http_samples=10,
                    send_interval_ms=0.0,
                    timeout_sec=15.0,
                    auth_mode="token",
                    user_prefix="tok_",
                    explicit_users=None,
                    label="token-mode",
                    output_dir=Path(tmp_dir_str),
                    quiet=True,
                )
                self.assertTrue(json_path.exists())
                tier = report["tiers"][0]
                self.assertEqual(report["auth_mode"], "token")
                self.assertEqual(tier["delivered_acks"], 20)
                self.assertEqual(tier["errors"], 0)
                self.assertEqual(tier["message_loss"], 0)


if __name__ == "__main__":
    unittest.main()
