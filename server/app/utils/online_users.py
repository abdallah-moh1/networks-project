def get_online_usernames() -> set[str]:
    from app.managers.connection_manager import connection_manager

    from app.utils.http_presence import get_http_online_users

    return (
        set(connection_manager.active_connections)
        | get_http_online_users()
    )


def is_user_online(username: str) -> bool:
    return username in get_online_usernames()
