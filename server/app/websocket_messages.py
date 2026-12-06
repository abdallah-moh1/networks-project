from collections.abc import Callable
from datetime import datetime
from enum import Enum
from typing import Annotated, Literal, TypeAlias, TypeVar
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
)


class ClientWebSocketMessageType(str, Enum):
    SYNC_REQUEST = "sync_request"
    SEND_MESSAGE = "send_message"
    CONFIRM_DELIVERY = "confirm_delivery"
    CONFIRM_SEEN = "confirm_seen"


class ServerWebSocketMessageType(str, Enum):
    AUTHENTICATED = "authenticated"
    SYNC_COMPLETE = "sync_complete"
    MESSAGE_STORED = "message_stored"
    NEW_MESSAGE = "new_message"
    MESSAGE_DELIVERED = "message_delivered"
    CONFIRM_SEEN = "confirm_seen"
    PRESENCE_CHANGED = "presence_changed"
    ERROR = "error"


class WebSocketMessageValidationError(ValueError):
    """Raised when a WebSocket message does not match the protocol."""


def _validate_uuid(value: str) -> str:
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise ValueError("must be a canonical UUID") from exc
    if str(parsed) != value.lower():
        raise ValueError("must be a canonical UUID")
    return value


def _validate_timestamp(value: str) -> str:
    if "T" not in value and "t" not in value:
        raise ValueError("must be an ISO timestamp")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as exc:
        raise ValueError("must be an ISO timestamp") from exc
    return value


def _validate_sync_cursor(value: str) -> str:
    _validate_timestamp(value)
    parsed = datetime.fromisoformat(
        value.replace("Z", "+00:00").replace("z", "+00:00")
    )
    if parsed.utcoffset() is None:
        raise ValueError("must include a timezone")
    return value


NonEmptyString = Annotated[str, StringConstraints(min_length=1)]
UuidString = Annotated[str, AfterValidator(_validate_uuid)]
IsoTimestamp = Annotated[str, AfterValidator(_validate_timestamp)]
SyncCursor = Annotated[str, AfterValidator(_validate_sync_cursor)]
ErrorCode = Literal[
    "invalid_token",
    "token_expired",
    "malformed_frame",
    "unknown_recipient",
    "invalid_receipt",
    "session_replaced",
]


class _ProtocolMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _SyncRequest(_ProtocolMessage):
    type: Literal["sync_request"]
    last_received_at: SyncCursor | None


class _SendMessage(_ProtocolMessage):
    type: Literal["send_message"]
    message_id: UuidString
    recipient_username: NonEmptyString
    encryption_nonce: NonEmptyString
    ciphertext: NonEmptyString
    created_at: IsoTimestamp


class _ConfirmDelivery(_ProtocolMessage):
    type: Literal["confirm_delivery"]
    message_id: UuidString


class _ConfirmSeen(_ProtocolMessage):
    type: Literal["confirm_seen"]
    message_ids: list[UuidString] = Field(min_length=1)


class _Authenticated(_ProtocolMessage):
    type: Literal["authenticated"]
    online_usernames: list[NonEmptyString]


class _SyncComplete(_ProtocolMessage):
    type: Literal["sync_complete"]


class _MessageStored(_ProtocolMessage):
    type: Literal["message_stored"]
    message_id: UuidString


class _NewMessage(_ProtocolMessage):
    type: Literal["new_message"]
    message_id: UuidString
    sender_username: NonEmptyString
    encryption_nonce: NonEmptyString
    ciphertext: NonEmptyString
    created_at: IsoTimestamp


class _MessageDelivered(_ProtocolMessage):
    type: Literal["message_delivered"]
    message_id: UuidString


class _SeenConfirmation(_ProtocolMessage):
    type: Literal["confirm_seen"]
    message_ids: list[UuidString]
    read_at: IsoTimestamp


class _PresenceChanged(_ProtocolMessage):
    type: Literal["presence_changed"]
    username: NonEmptyString
    is_online: bool


class _Error(_ProtocolMessage):
    type: Literal["error"]
    error_code: ErrorCode
    error_detail: str


ClientMessage: TypeAlias = (
    _SyncRequest | _SendMessage | _ConfirmDelivery | _ConfirmSeen
)
ServerMessage: TypeAlias = (
    _Authenticated
    | _SyncComplete
    | _MessageStored
    | _NewMessage
    | _MessageDelivered
    | _SeenConfirmation
    | _PresenceChanged
    | _Error
)

_CLIENT_MESSAGE_ADAPTER: TypeAdapter[ClientMessage] = TypeAdapter(
    Annotated[ClientMessage, Field(discriminator="type")]
)
_SERVER_MESSAGE_ADAPTER: TypeAdapter[ServerMessage] = TypeAdapter(
    Annotated[ServerMessage, Field(discriminator="type")]
)

MessageT = TypeVar("MessageT", bound=BaseModel)


def _validate_message(
    message: object,
    validate: Callable[[object], MessageT],
) -> MessageT:
    try:
        return validate(message)
    except ValidationError as exc:
        raise WebSocketMessageValidationError(
            "Message does not match the WebSocket protocol."
        ) from exc


def validate_client_message(message: object) -> ClientMessage:
    """Validate a message received from a client."""
    return _validate_message(message, _CLIENT_MESSAGE_ADAPTER.validate_python)


def validate_server_message(message: object) -> ServerMessage:
    """Validate a message sent to a client."""
    return _validate_message(message, _SERVER_MESSAGE_ADAPTER.validate_python)
