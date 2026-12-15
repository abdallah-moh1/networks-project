# Server API

HTTP and WebSocket routes are mounted under `/api`. Local default: `http://localhost:8000`; interactive docs: `/api/docs`, `/api/redoc`, `/api/openapi.json`.

**Current identity:** Protected HTTP requests use `Authorization: Bearer <access_token>`; WebSocket connections use `?token=<access_token>`.

## HTTP

### `GET /api/health`

```sh
curl http://localhost:8000/api/health
```

```json
{"status":"ok"}
```

### `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/refresh`

Creates accounts (`201`, rejects invalid public keys with `400` and duplicates with `409`), authenticates credentials (`200` or `401`), and refreshes short-lived access tokens (`200` or `401`). `signup` and `login` support optional `encrypted_private_key` (`scrypt` + `ChaCha20-Poly1305` backup) for cross-device encrypted history recovery, and `login` returns `"public_key"` + `"encrypted_private_key"`.

```sh
curl -X POST http://localhost:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"alice","password":"password123"}'
```

### `GET /api/users`

Returns all registered users except the caller with live unified (WebSocket + 5s HTTP) online status, sorted online-first alphabetically. Requires Bearer auth.

```sh
curl http://localhost:8000/api/users -H 'Authorization: Bearer <access_token>'
```

```json
[{"username":"bob","first_name":"Bob","last_name":"Jones","is_online":true}]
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

Updates the caller's key. The value must be base64 for 32 bytes. Requires Bearer auth.

```sh
curl -X PUT http://localhost:8000/api/users/me/public-key \
  -H 'Authorization: Bearer <access_token>' -H 'Content-Type: application/json' \
  -d '{"public_key":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}'
```

```json
{"username":"alice","public_key":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}
```

Invalid keys return `400`; missing auth returns `401`; unknown users return `404`.

### `GET /api/chats`

Returns conversations ordered newest first, including profile names, unread incoming count, and live `is_online` status. Requires Bearer auth.

```sh
curl http://localhost:8000/api/chats -H 'Authorization: Bearer <access_token>'
```

```json
[{"username":"bob","first_name":"Bob","last_name":"Jones","unread_count":2,"last_message_at":"2026-12-05T08:30:00+00:00","is_online":true}]
```

### `GET /api/chats/{username}/history`

Returns the conversation in `(created_at, message_id)` order. Requires the same Bearer header.

```sh
curl http://localhost:8000/api/chats/bob/history \
  -H 'Authorization: Bearer <access_token>'
```

```json
[{"message_id":"550e8400-e29b-41d4-a716-446655440000","sender_username":"alice","recipient_username":"bob","encryption_nonce":"...","ciphertext":"...","created_at":"2026-12-05T08:30:00+00:00","delivered_at":null,"read_at":null}]
```

An unknown conversation partner returns `404 {"detail":"unknown_user"}`.

### Independent HTTP Messaging (`/api/messages/*`)

Protocol B runs full encrypted chat over stateless HTTP with 1-second client polling and a 5-second server-side HTTP presence timeout (`app/utils/http_presence.py`). All three routes require Bearer auth and share UUID v4 idempotency (`ON CONFLICT DO NOTHING`) and ciphertext-only persistence with WebSockets.

- **`POST /api/messages/send`**: Validates a `send_message` payload (same strict schema as WebSocket), logs only `encryption_nonce` and `ciphertext`, persists to PostgreSQL (also pushing to recipient if on WebSocket), and returns `{"type":"message_stored","message_id":"..."}`.
- **`GET /api/messages/poll`**: Refreshes the caller's 5s HTTP online TTL and returns `{"messages":[...],"online_usernames":[...]}`.
- **`POST /api/messages/receipt`**: Validates `confirm_delivery` or `confirm_seen` (`message_ids`) and returns `{"ok":true}`.

```sh
curl -X POST http://localhost:8000/api/messages/send \
  -H 'Authorization: Bearer <access_token>' -H 'Content-Type: application/json' \
  -d '{"type":"send_message","message_id":"550e8400-e29b-41d4-a716-446655440000","recipient_username":"bob","encryption_nonce":"...","ciphertext":"...","created_at":"2026-12-05T08:30:00Z"}'
```

Invalid message/receipt types or malformed frames return `400`; unknown recipients or invalid receipts also return `400`.

### Telemetry (`/api/metrics*`)

Intentionally unauthenticated so `/metrics` can monitor the server directly during live demos:

- **`GET /api/metrics`**: Returns live `connections` (`active`, `peak` uniting WebSocket + HTTP presence), 10s rolling WebSocket `throughput`, bounded `deque(maxlen=1000)` `server_latencies_ms`, `client_latencies_ms`, `payload_bytes`, and `http` stats (`avg`/`p50`/`p95`).
- **`POST /api/metrics/client`**: Accepts `1..500` client samples (`http_rtt_ms`, `server_ack_ms`, `delivery_ack_ms`, `ws_ping_rtt_ms`, `encrypt_ms`, `decrypt_ms`, `plaintext_bytes`, `ciphertext_bytes`); invalid names/values return `422`.
- **`POST /api/metrics/reset`**: Clears rolling counters while preserving current live active connections.

## WebSocket

Connect to `/api/ws?token=<access_token>` (`ws://localhost:8000/api/ws?token=<access_token>` locally). Invalid or expired tokens close with code `4001`. Server configures `ws_ping_interval=5` and `ws_ping_timeout=5` so unexpected disconnects drop within 10s, logs incoming `encryption_nonce`/`ciphertext` on `send_message`, sends `authenticated` on connect, and broadcasts `presence_changed` to other clients. A second WebSocket for the same username sends a `session_replaced` error frame and closes the old socket with code `4002` and reason `Session replaced`.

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

`sync_request` replays messages addressed to the user that are undelivered or newer than the cursor, then sends `sync_complete`. `confirm_seen` IDs must all exist and belong to the reader. Emitted error codes are `malformed_frame`, `unknown_recipient`, `invalid_receipt`, and `session_replaced`; replaced sockets close with code `4002` and reason `Session replaced`.

```json
{"type":"error","error_code":"malformed_frame","error_detail":"Message does not match the WebSocket protocol."}
{"type":"error","error_code":"invalid_receipt","error_detail":"The message cannot be marked delivered by this user."}
```
