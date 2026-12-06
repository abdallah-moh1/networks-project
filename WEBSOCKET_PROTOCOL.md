# WebSocket message protocol

The WebSocket endpoint is `/ws?username=<username>`. Messages are JSON objects,
and the `type` field tells the server or client what the message means. Each
message must contain exactly the fields shown below.

> **Current connection note:** The server currently takes `username` from the
> query string. Token validation is not wired up yet.

## Client to server

### Start or resume syncing

`last_received_at` is the timestamp of the last message the client received, or
`null` if it has not received any.

```json
{"type":"sync_request","last_received_at":"2026-12-05T08:30:00Z"}
```

### Send an encrypted message

`message_id` is a UUID. The timestamp should be ISO 8601.

```json
{
  "type":"send_message",
  "message_id":"550e8400-e29b-41d4-a716-446655440000",
  "recipient_username":"bob",
  "encryption_nonce":"...",
  "ciphertext":"...",
  "created_at":"2026-12-05T08:30:00Z"
}
```

The sender is taken from the identity attached to the current WebSocket
connection. Do not send `sender_username` in this frame; the server rejects
unknown fields.

### Confirm delivery

```json
{
  "type":"confirm_delivery",
  "message_id":"550e8400-e29b-41d4-a716-446655440000"
}
```

### Confirm messages were seen

`message_ids` is always an array, even when confirming one message.

```json
{
  "type":"confirm_seen",
  "sender_username":"alice",
  "message_ids":["550e8400-e29b-41d4-a716-446655440000"]
}
```

## Server to client

### Connection and sync

The server sends `authenticated` after connecting. `online_usernames` contains
the other users who are online.

```json
{"type":"authenticated","online_usernames":["bob","carol"]}
{"type":"sync_complete"}
```

### Message events

```json
{"type":"message_stored","message_id":"550e8400-e29b-41d4-a716-446655440000"}
```

```json
{
  "type":"new_message",
  "message_id":"550e8400-e29b-41d4-a716-446655440000",
  "sender_username":"alice",
  "encryption_nonce":"...",
  "ciphertext":"...",
  "created_at":"2026-12-05T08:30:00Z"
}
```

```json
{"type":"message_delivered","message_id":"550e8400-e29b-41d4-a716-446655440000"}
```

```json
{
  "type":"confirm_seen",
  "reader_username":"bob",
  "message_ids":["550e8400-e29b-41d4-a716-446655440000"],
  "read_at":"2026-12-05T08:31:00Z"
}
```

### Presence and errors

```json
{"type":"presence_changed","username":"bob","is_online":true}
```

All protocol errors use this envelope:

```json
{"type":"error","error_code":"malformed_frame","error_detail":"Message is invalid."}
```

The server protocol currently declares these error codes:

| Code | Meaning | Current behavior |
| --- | --- | --- |
| `invalid_token` | The WebSocket access token is invalid. | Declared, but not emitted: handshake token validation is not wired up. |
| `token_expired` | The WebSocket access token has expired. | Declared, but not emitted: handshake token validation is not wired up. |
| `malformed_frame` | The frame is not valid JSON or does not match the client protocol; also used when a `message_id` is reused for different message contents. | Emitted. |
| `unknown_recipient` | `send_message.recipient_username` does not identify a registered user. | Emitted. |
| `invalid_receipt` | A delivery or seen receipt refers to a missing message or one the current user is not authorized to acknowledge. | Emitted. A `confirm_seen` batch is rejected as a whole if any ID or sender is unauthorized. |
| `session_replaced` | The current session was replaced by another connection for the same user. | Declared, but not emitted as a JSON error: the old socket is closed with the reason `Session replaced`. |

There are no other error codes in the server's declared WebSocket error type.
`error_detail` is a string and varies by error case:

- Invalid JSON: `WebSocket message must contain valid JSON.`
- Invalid message shape, unknown type/field, invalid UUID/timestamp, or unsupported
  `send_message.sender_username`: `Message does not match the WebSocket protocol.`
- Reused `message_id` with different message contents: `message_id has already
  been used for a different message.`
- Unknown recipient: `The recipient does not exist.`
- Invalid delivery receipt: `The message cannot be marked delivered by this user.`
- Invalid seen batch: `Every message must belong to this reader and the declared
  sender.`

## Validation and current behavior

Client and server message models require exactly the documented fields, valid
types, canonical UUIDs, and ISO timestamps. Unknown message types and extra
fields are rejected. `confirm_seen.message_ids` must be a non-empty array of
UUIDs. The `sender_username` in `confirm_seen` names the original sender of the
messages being read; it is different from the sender identity on `send_message`,
which is derived from the current socket.

### Implemented

- The server sends `authenticated` and broadcasts `presence_changed`.
- When a user reconnects, the previous socket is closed with the reason
  `Session replaced`; no JSON `session_replaced` error frame is sent.
- `send_message` checks recipient existence, stores using the client UUID and
  `created_at`, and returns `message_stored`. An identical retry is acknowledged
  without inserting or forwarding a duplicate; reusing the ID with different
  contents returns `malformed_frame`.
- A newly stored message is forwarded as `new_message` to the recipient through
  the online-connection sender.
- `confirm_delivery` stamps `delivered_at` once and sends `message_delivered` to
  the original sender. Unauthorized or unknown message IDs return
  `invalid_receipt`.
- `confirm_seen` validates the full batch before updating. It stamps `read_at`
  and `delivered_at` without overwriting existing timestamps, then notifies the
  original sender for newly read messages. Invalid batches return
  `invalid_receipt` without partial updates.
- Invalid JSON and client protocol validation failures return
  `malformed_frame`.

### Missing or not yet implemented

- **Authentication:** `/ws` still accepts `username` from the query string.
  The TODO to connect Person 1's token verification is in place; until then,
  `invalid_token` and `token_expired` are not emitted.
- **Sync:** `sync_request` does not replay messages or return `sync_complete`.
  The current handler instead emits a legacy `message_received` object, which
  is not part of this protocol.
- **Operational failures:** database exceptions and unexpected handler errors
  are not converted to protocol error frames. Failed WebSocket sends are logged
  by the communication manager.
