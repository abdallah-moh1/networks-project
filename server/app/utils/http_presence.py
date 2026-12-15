import asyncio
import time

HTTP_TIMEOUT = 5.0

_deadlines: dict[str, float] = {}
_timers: dict[str, asyncio.TimerHandle] = {}


def get_http_online_users() -> set[str]:
    now = time.monotonic()
    return {
        username for username, deadline in _deadlines.items()
        if deadline > now
    }


async def expire_user(username: str) -> None:
    if username in get_http_online_users():
        return

    _deadlines.pop(username, None)
    _timers.pop(username, None)

    from app.managers.connection_manager import connection_manager

    if connection_manager.get_connection(username) is None:
        await connection_manager._broadcast_presence_changed(
            username, False
        )


async def touch_http_user(username: str) -> None:
    from app.managers.connection_manager import connection_manager

    was_online = (
        username in get_http_online_users()
        or connection_manager.get_connection(username) is not None
    )

    _deadlines[username] = time.monotonic() + HTTP_TIMEOUT

    previous = _timers.pop(username, None)
    if previous:
        previous.cancel()

    loop = asyncio.get_running_loop()

    _timers[username] = loop.call_later(
        HTTP_TIMEOUT,
        lambda: asyncio.create_task(expire_user(username))
    )

    if not was_online:
        from app.metrics import observe_active_connections

        observe_active_connections()
        await connection_manager._broadcast_presence_changed(
            username, True
        )
