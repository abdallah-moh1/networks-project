from enum import Enum


class ClientWebSocketMessageType(str, Enum):
    SYNC_REQUEST = "sync_request"
    SEND_MESSAGE = "send_message"
    CONFIRM_DELIVERY = "confirm_delivery"
    CONFIRM_SEEN = "confirm_seen"


class ServerWebSocketMessageType(str, Enum):
    PRESENCE_CHANGED = "presence_changed"
    ERROR = "error"
