import unittest
from unittest.mock import AsyncMock, patch

from app.routes.websocket import websocket_endpoint
from fastapi import WebSocketDisconnect


class WebSocketRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_utf8_frame_reports_error_and_keeps_connection_open(self):
        websocket = AsyncMock()
        websocket.client = None
        websocket.receive_json.side_effect = [
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
            WebSocketDisconnect(),
        ]

        with (
            patch(
                "app.routes.websocket.connection_manager.connect",
                new=AsyncMock(),
            ),
            patch(
                "app.routes.websocket.connection_manager.disconnect",
                new=AsyncMock(),
            ) as disconnect,
            patch(
                "app.routes.websocket.connection_manager.get_connection",
                return_value=websocket,
            ),
            patch(
                "app.routes.websocket.CommunicationManager.send_error",
                new=AsyncMock(),
            ) as send_error,
        ):
            with self.assertRaises(WebSocketDisconnect):
                await websocket_endpoint(websocket, "alice")

        send_error.assert_awaited_once_with(
            "alice",
            "invalid_json",
            "WebSocket message must contain valid JSON.",
        )
        disconnect.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
