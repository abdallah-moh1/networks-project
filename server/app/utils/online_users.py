def get_online_usernames() -> set[str]:
    from app.managers.connection_manager import connection_manager

    return set(connection_manager.active_connections)


def is_user_online(username: str) -> bool:
    return username in get_online_usernames()
