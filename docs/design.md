# CSEN 503: System Design & Performance Evaluation Reference

- **Course:** CSEN 503 - Introduction to Communication Networks (Winter 2026)
- **Team:** Youssef Amr Abdelkader, Abdallah Mohammad Mamdouh, Omar Ayman, Rokaya Hazem Hussein
- **Stack:** Python 3.12 (`FastAPI`, `uvicorn`, `asyncpg`, `PyJWT`, `argon2-cffi`), PostgreSQL 16, React 19 + TypeScript + Vite (`@noble/curves`, `@noble/ciphers`), `asyncio` + `matplotlib` benchmarks

---

## 1. System Architecture & IP Stack Design Decisions

### Modular Repository Structure
- `client/` - Mobile-first React SPA (`pages/`: `Login`, `SignUp`, `Chats`, `Discover`, `ChatThread`, `Metrics`; `lib/`: `api.ts`, `crypto.ts`, `ws.ts`, `metrics.ts`, `metricsFormat.ts`, `storage.ts`).
- `server/` - Modular FastAPI backend (`routes/`, `handlers/`, `managers/`, `metrics/`, `middlewares/`, `db/`, `core/`, `utils/`).
- `benchmarks/` - Async load-testing suite (`load_test.py`) and PNG chart pipeline (`generate_charts.py`).

### Network & Link Layer (`server/app/core/config.py`, `server/app/utils/network.py`)
- **LAN Interface Binding:** Server binds to `0.0.0.0:8000` (not `127.0.0.1`) so phones and laptops on the same Wi-Fi subnet connect directly over IEEE 802.11 Wi-Fi; Windows Firewall allows inbound TCP traffic on port `8000`.
- **LAN IP Auto-Discovery:** `get_lan_ip()` opens a non-routed UDP socket (`SOCK_DGRAM`) toward `8.8.8.8:80`, reads `getsockname()[0]`, and prints `http://<LAN_IP>:8000` at startup so devices join without manual `ipconfig` lookup.
- **Hotspot / Client Isolation Constraint:** Campus APs with L2/L3 client isolation block host-to-host LAN frames; running on a personal router or mobile hotspot avoids AP isolation.

### Transport Layer & Reliability Guarantees (`server/app/routes/websocket.py`, `handlers/websocket_handlers.py`, `managers/`)
- **Reliable TCP Transport:** Both HTTP/REST (`/api/*`) and persistent WebSockets (`/api/ws`) run over TCP, preventing silent wireless packet loss or frame reordering on lossy Wi-Fi links.
- **Concurrent Event-Driven I/O:** FastAPI/Uvicorn runs all active WebSocket sessions on a single `asyncio` event loop; async `asyncpg` PostgreSQL pooling ensures slow database or socket operations never block other connected peers.
- **Zero Message Duplication (Idempotency):** Clients attach a locally generated UUID v4 `message_id` (`newMessageId()`). Server executes `INSERT INTO messages (...) ON CONFLICT (message_id) DO NOTHING`; retries verify field identity and re-emit `message_stored` without duplicate relay.
- **Zero Loss & Ordering:** `send_message` persists to PostgreSQL *before* acknowledging (`message_stored`) and forwarding (`new_message`). On reconnect, `ws.ts` sends `sync_request(last_received_at)` to replay missed/undelivered rows sorted by `(created_at, message_id)` before flushing any offline `localStorage` outbox messages.
- **Graceful Disconnect & Single-Session Isolation:** Connecting a new socket for an already-online username replaces the prior socket (`code=1000`, `Reason: Session replaced`). Disconnect cleanup verifies `active_connections.get(username) is websocket` so a stale socket cannot delete or mark offline a newer active connection.

---

## 2. Application Layer: Two Protocols, Field Meanings, Rules & Telemetry

All application endpoints live under `/api/*`, while non-`/api` browser routes serve the React SPA via `mount_frontend()`.

### Protocol A: Real-Time Messaging over WebSockets (`/api/ws?token=<JWT>`)
- **Format:** Full-duplex UTF-8 JSON frames validated by strict Pydantic v2 (`extra="forbid", strict=True` in `server/app/websocket_messages.py`).
- **Message Types:**
  - *Client -> Server:* `send_message`, `confirm_delivery`, `confirm_seen`, `sync_request`.
  - *Server -> Client:* `authenticated`, `presence_changed`, `message_stored`, `new_message`, `message_delivered`, `confirm_seen`, `sync_complete`, `error`.
- **Meaning of Each Field:**
  - `type`: Frame discriminator identifying the message type.
  - `message_id`: Canonical UUID v4 client-generated idempotency and receipt key.
  - `sender_username` / `recipient_username`: Registered account usernames.
  - `encryption_nonce`: 12-byte Base64 ChaCha20 nonce generated per message.
  - `ciphertext`: Base64 encrypted UTF-8 message bytes + 16-byte Poly1305 authentication tag.
  - `created_at` / `read_at`: ISO-8601 timestamps recording creation and read times.
  - `last_received_at`: Timezone-aware UTC sync cursor (`null` on initial full sync).
  - `message_ids`: Non-empty UUID array acknowledged as read (`confirm_seen`).
  - `online_usernames`: Sorted list of currently connected peers excluding caller.
  - `username` / `is_online`: Peer presence update target and boolean online status.
  - `error_code` / `error_detail`: Protocol error tag (`malformed_frame`, `unknown_recipient`, `invalid_receipt`, `invalid_token`, `token_expired`, `session_replaced`) and explanation string.
- **Rules:**
  - Connection handshake requires a valid HS256 access JWT in `?token=`; failures close the socket with code `4001`.
  - Incoming frames must conform to strict Pydantic schemas (`extra="forbid", strict=True`); invalid JSON, invalid schemas, or mismatched reused `message_id` payloads trigger an `error` frame (`malformed_frame`).
  - Unknown recipient triggers `unknown_recipient`; invalid/unauthorized delivery or read receipts trigger `invalid_receipt`.
  - `sync_request` replays undelivered or newer rows ordered by `(created_at, message_id)` and concludes with `sync_complete`; logging in on a new socket replaces the existing socket (`Session replaced`).

### Protocol B: HTTP/REST JSON API (`/api/*`)
- **Format & Endpoints:** Stateless UTF-8 JSON (`Content-Type: application/json`):
  - **Auth:** `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/refresh`
  - **Directory & Keys:** `GET /api/users`, `GET /api/users/{username}/public-key`, `PUT /api/users/me/public-key`
  - **Conversations:** `GET /api/chats`, `GET /api/chats/{username}/history`
  - **Health & Telemetry:** `GET /api/health`, `GET /api/metrics`, `POST /api/metrics/client`, `POST /api/metrics/reset`
- **Meaning of Each Field:**
  - `username`, `password`, `first_name`, `last_name`: Account identifier, secret password (8-128 chars), and profile display names.
  - `public_key`: 32-byte Base64 X25519 public key.
  - `access_token`, `refresh_token`, `token_type`: Short-lived (15 min) and long-lived (7 day) HS256 JWTs with `"bearer"` type.
  - `is_online`: Live O(1) active WebSocket snapshot boolean per user.
  - `unread_count`, `last_message_at`: Aggregated unread tally and latest conversation timestamp in `/api/chats`.
  - `delivered_at`, `read_at`: Optional server receipt timestamps returned in `/api/chats/{username}/history`.
  - `samples`: Array of `{name, value}` telemetry measurements from the browser (`http_rtt_ms`, `server_ack_ms`, `delivery_ack_ms`, `ws_ping_rtt_ms`, `encrypt_ms`, `decrypt_ms`, `plaintext_bytes`, `ciphertext_bytes`).
- **Rules:**
  - Protected routes require `Authorization: Bearer <access_token>` (`401` on missing, malformed, expired, or wrong-type token). `/api/auth/*`, `/api/health`, and `/api/metrics*` are unauthenticated.
  - `signup` rejects invalid 32-byte public keys (`400`), rejects duplicate usernames (`409`), hashes passwords with Argon2, and returns `201` with tokens + names. `login` and `refresh` return `200` on success or `401` on invalid credentials/tokens.
  - Missing peers return `404`; invalid schemas or client telemetry batches exceeding `500` samples fail Pydantic validation (`422`).

### How Protocol A (WebSockets) and Protocol B (HTTP/REST) Differ
| Aspect | Protocol A: WebSockets (`/api/ws`) | Protocol B: HTTP/REST (`/api/*`) |
| --- | --- | --- |
| **Transport & State** | Persistent full-duplex TCP stream (HTTP `101` upgrade); stateful session map | Stateless request/response transactions; no server session state |
| **Framing & Push** | Minimal WS frames (~2-6 B); instant bidirectional server push without polling | Full HTTP headers per request; strictly client-initiated |
| **Auth & Error Rules** | `?token=` JWT on handshake (`4001` close); strict frames + JSON `error` | `Bearer` header per request; HTTP status codes (`200`/`201`/`400`/`401`/`404`/`409`/`422`) |
| **Role in System** | Real-time E2EE relay, delivery/seen ACKs, offline sync, live presence updates | Auth/refresh, Discover directory, X25519 key fetch, history, telemetry batches |

### Full-Stack Telemetry Pipeline (`server/app/metrics/`, `middlewares/metrics.py`, `client/src/lib/metrics.ts`)
- **Server Collector:** Thread-safe `MetricsCollector` uses bounded `deque(maxlen=1000)` series (constant memory), Type-7 `p50`/`p95` percentiles, a 10s rolling WebSocket throughput window (`msgs/s`, `bytes/s`), a 100-route HTTP cap (`"OTHER"` overflow), and reads `connections.active` directly from `ConnectionManager`.
- **Pure-ASGI Middleware:** `MetricsMiddleware` wraps ASGI `send` directly to capture exact status code, latency (`time.perf_counter()`), and response bytes while skipping `/api/metrics*` and `/metrics*` (preventing dashboard self-pollution) and collapsing parameterized routes + `/assets/*`.
- **Client Reporter & UI:** Browser hooks (`setApiMetricHook`, `setCryptoMetricHook`, `setWsMetricHook`) buffer up to 500 samples in memory and flush every `5s` (`keepalive: true` on tab hide) to `/api/metrics/client`; `/metrics` polls `/api/metrics` every `1.5s` with Pause, race-safe Reset, and JSON/CSV export.

---

## 3. Additional Functionalities (With Design Decisions & Known Limits)

### Extra Feature 1: User Accounts & Persistent PostgreSQL Storage
- **What It Does:** Authenticates users cleanly, enforces protected route access, and stores users + message ciphertexts across disconnects and server restarts so any device can fetch full history.
- **How It Works & Main Design Decisions:**
  - Uses **Argon2** (`argon2-cffi`, offloaded to threadpool via `run_in_threadpool` so hashing never stalls the event loop) and stateless **HS256 JWT** access (`15m`) / refresh (`7d`) tokens (`server/app/core/auth.py`).
  - Client `apiFetch` uses a single-flight `refreshPromise` lock so simultaneous `401` calls trigger only one `/api/auth/refresh`.
  - Schema auto-creates `users` and `messages` tables in `init_db()` via `asyncpg`.
- **Known Limits:**
  - Stateless JWTs have no server-side revocation/blocklist table; stolen access tokens remain valid until their 15-minute expiry.
  - Requires a local PostgreSQL instance on the server laptop; losing the DB volume loses account records and server-stored message history.
  - Missing database index on `(sender_username, recipient_username, created_at)` means large message tables perform sequential scans at scale.

### Extra Feature 2: End-to-End Encryption (`client/src/lib/crypto.ts`)
- **What It Does:** Ensures plaintext messages are encrypted on the sender's device and decrypted only on the recipient's device; the FastAPI server and PostgreSQL database store only nonces and ciphertext.
- **How It Works & Main Design Decisions:**
  - Generates an **X25519** keypair on signup (`private_key` kept in browser `localStorage`, 32-byte `public_key` uploaded to PostgreSQL).
  - Derives per-partner shared keys via **X25519 ECDH + HKDF-SHA256** (`info="csen503-chat-v1"`), cached in memory (`partner:publicKey`).
  - Encrypts UTF-8 payloads with **ChaCha20-Poly1305 AEAD** using a fresh CSPRNG 12-byte nonce (`crypto.getRandomValues`) and 16-byte authentication tag per message.
  - Implemented with pure-JS audited `@noble/curves` + `@noble/ciphers` instead of Web Crypto (`crypto.subtle`) because browsers disable `crypto.subtle` on insecure plain `http://<LAN_IP>` origins.
- **Known Limits:**
  - **Trust-On-First-Use (TOFU) Key Directory:** Public keys are served by the central server without out-of-band safety-number/QR verification; a compromised server could substitute a key.
  - **No Forward Secrecy Ratchet:** A single static X25519 keypair protects a thread until rotated; compromising a device's `localStorage` exposes `private_key` (which also leaves keys readable to XSS on the same origin).
  - Switching browsers/devices without migrating `private_key` prevents decrypting prior ciphertext history.

---

## 4. Verification & Performance Evaluation (Real Benchmarked Results)

- **Automated & Live E2E Verification (`31/31` passing + Live PostgreSQL 16.2 E2E):**
  - `server/tests/` (`20/20`): `GET /api/users` auth + O(1) online mapping, bounded `deque` eviction, Type-7 percentiles, 10s throughput decay, pure-ASGI `/assets/*` & parameterized route collapsing, `/metrics` self-exclusion, Pydantic batch validation, reset behavior.
  - `benchmarks/test_benchmarks.py` (`11/11`): Real loopback FastAPI/Uvicorn WebSocket + HTTP benchmarks (`token` JWT mode & `query` mode), socket-leak cleanup, error fast-exit, duplicate checks, and 200-DPI PNG chart rendering.
  - Client TypeScript/production build (`tsc -b && vite build`, `vite v8.3.8`) passes cleanly in `3.33s`.
  - Live E2E test on `http://172.16.0.2:8000` with Uvicorn `--prod` + real `PostgreSQL 16.2`: verified wrong-password `401`, `/api/auth/refresh`, `/api/users` live presence, Arabic + special characters (quotes, braces, pipe, backslash, literal `\n` and `\t`, multiline), `message_stored` / `message_delivered` / `confirm_seen` / `sync_request`, and verified PostgreSQL `messages` stores only ciphertext and nonces (no plaintext).

### Metric 1: Concurrency Scalability (`2, 10, 25, 50` Clients on `172.16.0.2:8000`)
- **Setup:** Single-host LAN NIC (`0 m`), Uvicorn `--prod` + PostgreSQL 16.2, `benchmarks/load_test.py --auth-mode token`, `20 msgs/client`, `128 B` plaintext (`144 B` ChaCha20-Poly1305 ciphertext + `12 B` nonce) over `/api/ws?token=<JWT>` (`benchmarks/results/benchmark_lan-scalability_20261211T172608Z.json`, `benchmarks/results/charts/report_fig1_scalability.png`).

| Clients | Samples (`n`) | Throughput | WS Server ACK Avg / p95 | WS Delivery Avg / p95 | Server DB Avg | HTTP `/api/health` Avg | Lost / Dup |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 40 | 147.0 msg/s | 77.99 / 144.88 ms | 210.61 / 255.48 ms | 5.65 ms | 9.56 ms | 0 / 0 |
| 10 | 200 | 246.2 msg/s | 241.50 / 445.48 ms | 630.75 / 766.02 ms | 18.13 ms | 12.75 ms | 0 / 0 |
| 25 | 500 | 236.1 msg/s | 564.49 / 1132.92 ms | 1675.21 / 2038.57 ms | 48.40 ms | 13.17 ms | 0 / 0 |
| 50 | 1000 | 241.1 msg/s | 1175.48 / 2407.24 ms | 3151.19 / 3978.70 ms | 81.42 ms | 11.62 ms | 0 / 0 |

- **Explanation:** Throughput peaks at **246.2 msg/s** (10 clients) and holds **~241.1 msg/s** (`250.3 KB/s` total server WS wire bandwidth) up to 50 concurrent burst senders as PostgreSQL transactional inserts saturate the 10-connection `asyncpg` pool (`max_size=10`), increasing queue wait linearly while keeping **0% loss/duplication** and `0.22-0.30 ms` `ws_send_ms`.

### Metric 2: Application-Layer Protocol Comparison (WebSocket vs. HTTP/REST)
- **Setup:** Sequential benchmarks (`n = 50` samples per operation after 2 warmups, `0 m` on `172.16.0.2:8000`, real PostgreSQL 16.2) comparing persistent WebSocket frames (`128 B` E2EE, `400 B` JSON) against keep-alive HTTP/REST calls (`benchmarks/results/protocol_comparison.json`, `benchmarks/results/charts/report_fig2_protocol_e2ee.png`).

| Protocol & Operation (`n = 50`) | Avg (ms) | p50 (ms) | p95 (ms) | Work / Payload Performed |
| --- | ---: | ---: | ---: | --- |
| **WS:** `send_message -> message_stored` | 5.66 | 5.47 | 7.09 | 400 B frame; PostgreSQL `INSERT` + ACK |
| **WS:** `send_message -> message_delivered` | 10.63 | 10.38 | 12.69 | 2-client E2E relay + `delivered_at` DB update |
| **HTTP:** `GET /api/health` | 10.31 | 7.37 | 17.11 | 15 B JSON; no DB, HTTP header parse per call |
| **HTTP:** `POST /api/auth/refresh` | 18.07 | 18.23 | 21.32 | Refresh token verify + DB check + JWT sign |
| **HTTP:** `GET /api/users` | 21.52 | 21.44 | 24.52 | Bearer JWT + PostgreSQL 49-user dir + O(1) presence |
| **HTTP:** `GET /api/chats/bench_user_2/history` | 30.51 | 29.60 | 36.80 | 48,201 B JSON (100 persisted E2EE rows) |

- **Explanation:** Persistent WebSocket persist+ACK (`5.66 ms`) is **1.82x faster** than empty HTTP `/api/health` (`10.31 ms`) and **3.80x faster** than `GET /api/users` (`21.52 ms`), because WebSockets authenticate once at handshake (`4001` guard) and avoid repeated HTTP header serialization and per-request Bearer JWT DB checks.

### Metric 3: Additional Feature Comparison (E2EE ChaCha20-Poly1305 vs. Plaintext Overhead)
- **Setup:** Real `@noble/curves@1.9.7` + `@noble/ciphers@1.3.0` + `@noble/hashes@1.8.0` benchmarks (`n = 50` per payload size `64-1024 B` after 20 warmups) + `200` client telemetry samples verified via `POST /api/metrics/client` + live WS+PostgreSQL delivery (`n = 50`) for `128 B` vs. `1024 B` (`benchmarks/results/e2ee_benchmark.json`).
  - One-time session crypto: `generateKeyPair()` = **4.90 ms** avg (`6.21 ms` p95); `deriveSharedKey()` (X25519 ECDH + HKDF-SHA256) = **5.18 ms** avg (`6.20 ms` p95).

| Plaintext Size (`n = 50`) | Encrypt Avg / p95 | Decrypt Avg / p95 | Plain -> E2EE Wire Frame | Expansion | Live WS Delivery Avg (p95) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 64 B | 0.079 / 0.156 ms | 0.075 / 0.123 ms | 230 B -> 313 B (+83 B) | +36.09% | - |
| 128 B | 0.059 / 0.111 ms | 0.050 / 0.096 ms | 294 B -> 397 B (+103 B) | +35.03% | 9.03 ms (11.09 ms) |
| 512 B | 0.085 / 0.121 ms | 0.080 / 0.122 ms | 678 B -> 909 B (+231 B) | +34.07% | - |
| 1024 B | 0.087 / 0.118 ms | 0.099 / 0.144 ms | 1190 B -> 1593 B (+403 B) | +33.87% | 8.57 ms (9.51 ms) |

- **Explanation:** Per-message AEAD compute averages **0.11-0.19 ms** (`encrypt + decrypt`), under **2.2%** of the ~9 ms end-to-end WebSocket + PostgreSQL delivery RTT, and shows no measurable latency penalty between `128 B` (`9.03 ms`) and `1024 B` (`8.57 ms`) frames despite `+33.87%` to `+36.09%` Base64 + 12 B nonce + 16 B Poly1305 tag expansion.


## Independent Messaging Protocols

The application supports two selectable messaging modes:

- Protocol A: persistent WebSocket communication.
- Protocol B: independent HTTP messaging using one-second polling.

HTTP messaging endpoints:

- POST `/api/messages/send`: persist an encrypted message.
- GET `/api/messages/poll`: retrieve messages, receipts and online users.
- POST `/api/messages/receipt`: confirm delivery or reading.

Both protocols share encrypted message storage, UUID-based duplicate prevention, delivery receipts and offline recovery.

HTTP presence uses a five-second inactivity timeout. WebSocket ping interval and timeout are each configured to five seconds.

New WebSocket sessions replace older sessions using close code 4002, preventing automatic reconnection conflicts.

Private keys can be recovered across devices using a password-derived scrypt key and ChaCha20-Poly1305 encrypted backup. Existing accounts without a backup must first log in on a device holding their original key.

### Regression Testing

The extended browser regression suite passed 17 of 17 tests, covering both messaging protocols, encrypted history recovery, offline recovery, duplicate prevention and WebSocket session replacement.

Run from the client directory with the server running:

`node qa-extended.mjs`

Playwright and its Chromium browser must be installed.

Dedicated HTTP presence timing and physical network-disconnection timing have not been independently measured. Earlier performance benchmarks compare WebSocket messaging with REST operations, not the new HTTP messaging endpoints.

HTTP polling currently retrieves the user's full message history. Presence is maintained in memory for a single-server deployment. Session replacement applies to WebSocket sessions. Plain LAN HTTP does not protect login credentials against network interception.
