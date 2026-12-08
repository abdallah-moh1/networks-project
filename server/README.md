# Server API

HTTP and WebSocket routes are mounted under `/api`. Local default: `http://localhost:8000`; docs: `/api/docs`, `/api/redoc`, `/api/openapi.json`.

**Current identity:** Protected HTTP requests use `Authorization: Bearer <access_token>`; WebSocket connections use `?token=<access_token>`.

## HTTP

### `GET /api/health`

```sh
curl http://localhost:8000/api/health
```

```json
{"status":"ok"}
```

### `GET /api/users/{username}/public-key`

Returns the user's public X25519 key. No auth required.

```sh
curl http://localhost:8000/api/users/alice/public-key
```

```json
{"username":"alice","public_key":"base64-public-key"}
```

Unknown users return `404 {"detail":"unknown_user"}`.

### `PUT /api/users/me/public-key`

Updates the caller's key. The value must be base64 for 32 bytes.

```sh
curl -X PUT http://localhost:8000/api/users/me/public-key \
  -H 'Authorization: Bearer alice' -H 'Content-Type: application/json' \
  -d '{"public_key":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}'
```

```json
{"username":"alice","public_key":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}
```

Invalid keys return `400`; missing auth returns `401`; unknown users return `404`.

### `GET /api/chats`

Returns conversations ordered newest first, with unread incoming count.

```sh
curl http://localhost:8000/api/chats -H 'Authorization: Bearer alice'
```

```json
[{"username":"bob","unread_count":2,"last_message_at":"2026-12-05T08:30:00+00:00"}]
```

### `GET /api/chats/{username}/history`

Returns the conversation in `(created_at, message_id)` order. Requires the same Bearer header.

```sh
curl http://localhost:8000/api/chats/bob/history \
  -H 'Authorization: Bearer alice'
```

```json
[{"message_id":"550e8400-e29b-41d4-a716-446655440000","sender_username":"alice","recipient_username":"bob","encryption_nonce":"...","ciphertext":"...","created_at":"2026-12-05T08:30:00+00:00","delivered_at":null,"read_at":null}]
```

An unknown conversation partner returns `404 {"detail":"unknown_user"}`.

## WebSocket

Connect to `/api/ws?token=<access_token>` (`ws://localhost:8000/api/ws?token=<access_token>` locally). The access token is obtained via the auth endpoints. It sends `authenticated` on connect and presence updates to other clients. A second connection for the same username closes the old socket with reason `Session replaced`.

Client frames are JSON. Fields shown are required; unknown fields are rejected.

| Action | Example |
| --- | --- |
| Request offline sync; use an ISO timestamp with timezone or `null` | `{"type":"sync_request","last_received_at":"2026-12-05T08:30:00Z"}` |
| Send an encrypted message; the socket username is the sender | `{"type":"send_message","message_id":"550e8400-e29b-41d4-a716-446655440000","recipient_username":"bob","encryption_nonce":"...","ciphertext":"...","created_at":"2026-12-05T08:30:00Z"}` |
| Confirm delivery | `{"type":"confirm_delivery","message_id":"550e8400-e29b-41d4-a716-446655440000"}` |
| Confirm seen; IDs are always a non-empty array | `{"type":"confirm_seen","message_ids":["550e8400-e29b-41d4-a716-446655440000"]}` |

Server frames:

| Event | Example |
| --- | --- |
| Connection accepted; excludes the current user | `{"type":"authenticated","online_usernames":["bob","carol"]}` |
| Sync finished | `{"type":"sync_complete"}` |
| Message stored; identical retries are acknowledged without duplicate delivery | `{"type":"message_stored","message_id":"550e8400-e29b-41d4-a716-446655440000"}` |
| Incoming or replayed message | `{"type":"new_message","message_id":"550e8400-e29b-41d4-a716-446655440000","sender_username":"alice","encryption_nonce":"...","ciphertext":"...","created_at":"2026-12-05T08:30:00Z"}` |
| Delivery receipt to original sender | `{"type":"message_delivered","message_id":"550e8400-e29b-41d4-a716-446655440000"}` |
| Seen receipt to original sender | `{"type":"confirm_seen","message_ids":["550e8400-e29b-41d4-a716-446655440000"],"read_at":"2026-12-05T08:31:00Z"}` |
| Presence change | `{"type":"presence_changed","username":"bob","is_online":true}` |
| Protocol or message error | `{"type":"error","error_code":"unknown_recipient","error_detail":"The recipient does not exist."}` |

`sync_request` replays messages addressed to the user that are undelivered or newer than the cursor, then sends `sync_complete`. `confirm_seen` IDs must all exist and belong to the reader. Emitted error codes are `malformed_frame`, `unknown_recipient`, and `invalid_receipt`; replaced sockets close with reason `Session replaced`.

```json
{"type":"error","error_code":"malformed_frame","error_detail":"Message does not match the WebSocket protocol."}
{"type":"error","error_code":"invalid_receipt","error_detail":"The message cannot be marked delivered by this user."}
```
