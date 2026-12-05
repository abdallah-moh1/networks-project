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

```json
{"type":"error","error_code":"malformed_frame","error_detail":"Message is invalid."}
```

Error codes are `invalid_token`, `token_expired`, `malformed_frame`,
`unknown_recipient`, and `session_replaced`.

## Validation and current behavior

Message types, required fields, UUIDs, timestamps, and value types are validated.
Unknown fields and unknown message types are rejected. Invalid client messages
receive an `error` with code `malformed_frame`.

The server currently sends `authenticated`, presence updates, and malformed
frame errors. Message handling is still incomplete: sync and confirmation
handlers currently respond with a `message_received` shape that is not part of
this protocol, and `send_message` is only logged. The other server message
shapes above describe the protocol but are not yet fully produced by the
handlers.
