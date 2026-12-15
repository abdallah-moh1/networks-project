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
- **Graceful Disconnect & Single-Session Isolation:** Connecting a new socket for an already-online username notifies it with `session_replaced` and closes the prior socket (`code=4002`, `Reason: Session replaced`) so old tabs halt auto-reconnect. Uvicorn configures `ws_ping_interval=5` and `ws_ping_timeout=5` (dead tabs drop in `<10s`), and disconnect cleanup checks `active_connections.get(username) is websocket` plus 5s-TTL HTTP presence (`http_presence.py`) so stale sockets never mark active users offline.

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
  - Server logs incoming `encryption_nonce`/`ciphertext` on `send_message`, maintains 5s ping/timeout, replays undelivered/newer rows on `sync_request` before `sync_complete`, and replaces duplicate sessions with `session_replaced` + close code `4002`.

### Protocol B: HTTP/REST JSON API & Independent HTTP Messaging (`/api/*`)
- **Format & Endpoints:** Stateless UTF-8 JSON (`Content-Type: application/json`):
  - **Auth:** `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/refresh`
  - **Directory & Keys:** `GET /api/users`, `GET /api/users/{username}/public-key`, `PUT /api/users/me/public-key`
  - **Conversations:** `GET /api/chats`, `GET /api/chats/{username}/history`
  - **Independent HTTP Messaging:** `POST /api/messages/send`, `GET /api/messages/poll` (~1s poll cadence, 5s HTTP presence TTL), `POST /api/messages/receipt`
  - **Health & Telemetry:** `GET /api/health`, `GET /api/metrics`, `POST /api/metrics/client`, `POST /api/metrics/reset`
- **Meaning of Each Field:**
  - `username`, `password`, `first_name`, `last_name`: Account identifier, secret password (8-128 chars), and profile display names.
  - `public_key`, `encrypted_private_key`: 32-byte Base64 X25519 public key and optional password-derived `scrypt` (`N=8192`) + `ChaCha20-Poly1305` private-key backup JSON.
  - `access_token`, `refresh_token`, `token_type`: Short-lived (15 min) and long-lived (7 day) HS256 JWTs with `"bearer"` type.
  - `is_online`: Live O(1) active session snapshot boolean per user (uniting WebSocket and 5s HTTP presence).
  - `unread_count`, `last_message_at`, `online_usernames`: Aggregated unread tally, latest timestamp, and online peer list.
  - `message_id`, `encryption_nonce`, `ciphertext`, `created_at`, `delivered_at`, `read_at`: Encrypted message metadata and receipt timestamps.
  - `samples`: Array of `{name, value}` telemetry measurements from the browser (`http_rtt_ms`, `server_ack_ms`, `delivery_ack_ms`, `ws_ping_rtt_ms`, `encrypt_ms`, `decrypt_ms`, `plaintext_bytes`, `ciphertext_bytes`).
- **Rules:**
  - Protected routes require `Authorization: Bearer <access_token>` (`401` on missing, malformed, expired, or wrong-type token). `/api/auth/*`, `/api/health`, `/api/users/{u}/public-key`, and `/api/metrics*` are unauthenticated.
  - `signup` rejects invalid 32-byte public keys (`400`), rejects duplicate usernames (`409`), hashes passwords with Argon2, and returns `201`. `login` and `refresh` return `200` (with `public_key` + `encrypted_private_key` on login) or `401`.
  - Independent HTTP messaging (`/api/messages/*`) uses Bearer auth, validates payloads identically to WebSockets (`400` on errors), logs ciphertext/nonce on `/send`, and refreshes 5s HTTP presence on `/poll`. Missing peers return `404`; telemetry batches exceeding `500` samples fail validation (`422`).

### How Protocol A (WebSockets) and Protocol B (HTTP/REST & Polling) Differ
| Aspect | Protocol A: WebSockets (`/api/ws`) | Protocol B: HTTP/REST & Polling (`/api/*`) |
| --- | --- | --- |
| **Transport & State** | Persistent full-duplex TCP stream (HTTP `101` upgrade); stateful session map | Stateless request/response transactions; no session socket; 5s TTL HTTP presence map |
| **Framing & Push** | Minimal WS frames (~2-6 B); instant bidirectional server push + 5s heartbeat | Full HTTP headers per call; client-initiated (~1s `/api/messages/poll` loop) |
| **Auth & Error Rules** | `?token=` JWT on handshake (`4001` close); `4002` replace; strict JSON `error` | `Bearer` header per request; HTTP codes (`200`/`201`/`400`/`401`/`404`/`409`/`422`) |
| **Role in System** | Real-time E2EE relay, delivery/seen ACKs, `sync_request`, live presence push | Auth/refresh, directory, keys, history, metrics batches, plus full independent HTTP chat mode |

### Full-Stack Telemetry Pipeline (`server/app/metrics/`, `middlewares/metrics.py`, `client/src/lib/metrics.ts`)
- **Server Collector:** Thread-safe `MetricsCollector` uses bounded `deque(maxlen=1000)` series (constant memory), Type-7 `p50`/`p95` percentiles, a 10s rolling WebSocket throughput window (`msgs/s`, `bytes/s`), a 100-route HTTP cap (`"OTHER"` overflow), and reads `connections.active` from unified WS + 5s HTTP presence (`get_online_usernames()`).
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
  - Missing database index on `(sender_username, recipient_username, created_at)` means large message tables perform sequential scans at scale, and HTTP polling currently returns the user's full history on each poll.

### Extra Feature 2: End-to-End Encryption (`client/src/lib/crypto.ts`)
- **What It Does:** Ensures plaintext messages are encrypted on the sender's device and decrypted only on the recipient's device; the FastAPI server logs and PostgreSQL database store/relay only nonces and ciphertext.
- **How It Works & Main Design Decisions:**
  - Generates an **X25519** keypair on signup (`private_key` kept in browser `localStorage`, 32-byte `public_key` uploaded to PostgreSQL).
  - Backs up the private key using password-derived **scrypt** (`N=8192`, `r=8`, `p=1` — mobile-safe ~8 MiB RAM) + **ChaCha20-Poly1305** in `users.encrypted_private_key`, verified against `public_key` on a second device to recover full encrypted message history across devices.
  - Derives per-partner shared keys via **X25519 ECDH + HKDF-SHA256** (`info="csen503-chat-v1"`), cached in memory (`partner:publicKey`).
  - Encrypts UTF-8 payloads with **ChaCha20-Poly1305 AEAD** using a fresh CSPRNG 12-byte nonce (`crypto.getRandomValues`) and 16-byte authentication tag per message.
  - Implemented with pure-JS audited `@noble/curves` + `@noble/ciphers` instead of Web Crypto (`crypto.subtle`) because browsers disable `crypto.subtle` on insecure plain `http://<LAN_IP>` origins.
- **Known Limits:**
  - **Trust-On-First-Use (TOFU) Key Directory:** Public keys are served by the central server without out-of-band safety-number/QR verification; a compromised server could substitute a key.
  - **No Forward Secrecy Ratchet:** A single static X25519 keypair protects a thread until rotated; compromising a device's `localStorage` exposes `private_key` (readable to same-origin XSS).
  - **Legacy Backup & Plain HTTP Scope:** Legacy accounts created without an encrypted backup must log in once on their original device to upload their backup; plain LAN HTTP does not shield login credentials on untrusted networks.

---

## 4. Verification & Performance Evaluation (Real Benchmarked Results)

- **Automated & Live E2E Verification (`31/31` unit/benchmark + `17/17` browser E2E):**
  - `server/tests/` (`20/20`): `GET /api/users` auth + O(1) online mapping, bounded `deque` eviction, Type-7 percentiles, 10s throughput decay, pure-ASGI `/assets/*` & parameterized route collapsing, `/metrics` self-exclusion, Pydantic batch validation, reset behavior.
  - `benchmarks/test_benchmarks.py` (`11/11`): Real loopback FastAPI/Uvicorn WebSocket + HTTP benchmarks (`token` JWT mode & `query` mode), socket-leak cleanup, error fast-exit, duplicate checks, and 200-DPI PNG chart rendering.
  - `client/qa-extended.mjs` (`17/17` Playwright E2E, requires Playwright + Chromium): Verifies WebSocket chat, independent HTTP polling chat, mixed WS/HTTP chat, 2nd-device key recovery, offline recovery, duplicate prevention, and `4002` WS session replacement (`client` TypeScript + Vite build passes in `0.6s`).
  - Live PostgreSQL 16.2 E2E smoke checks verified wrong-password `401`, `/api/auth/refresh`, `/api/users` + `/api/chats` profile/online fields, `/api/messages/*` HTTP messaging + unified active presence, Arabic + special characters (quotes, braces, pipe, backslash, literal `\n` and `\t`, multiline), `encrypted_private_key` roundtrip, and ciphertext-only DB storage.

### Metric 1: Concurrency Scalability (`2, 10, 25, 50` Clients on `172.16.0.2:8000`)
- **Setup:** Single-host LAN NIC (`0 m`), Uvicorn `--prod` + PostgreSQL 16.2, `benchmarks/load_test.py --auth-mode token`, `20 msgs/client`, `128 B` plaintext (`144 B` ChaCha20-Poly1305 ciphertext + `12 B` nonce) over `/api/ws?token=<JWT>` (`benchmarks/results/benchmark_lan-scalability_20261211T172608Z.json`, `benchmarks/results/charts/report_fig1_scalability.png`).

| Clients | Samples (`n`) | Throughput | WS Server ACK Avg / p95 | WS Delivery Avg / p95 | Server DB Avg | HTTP `/api/health` Avg | Lost / Dup |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 40 | 147.0 msg/s | 77.99 / 144.88 ms | 210.61 / 255.48 ms | 5.65 ms | 9.56 ms | 0 / 0 |
| 10 | 200 | 246.2 msg/s | 241.50 / 445.48 ms | 630.75 / 766.02 ms | 18.13 ms | 12.75 ms | 0 / 0 |
| 25 | 500 | 236.1 msg/s | 564.49 / 1132.92 ms | 1675.21 / 2038.57 ms | 48.40 ms | 13.17 ms | 0 / 0 |
| 50 | 1000 | 241.1 msg/s | 1175.48 / 2407.24 ms | 3151.19 / 3978.70 ms | 81.42 ms | 11.62 ms | 0 / 0 |

- **Explanation:** Throughput peaks at **246.2 msg/s** (10 clients) and holds **~241.1 msg/s** (`250.3 KB/s` total server WS wire bandwidth) up to 50 concurrent burst senders as PostgreSQL transactional inserts saturate the 10-connection `asyncpg` pool (`max_size=10`), increasing queue wait linearly while keeping **0% loss/duplication** and `0.22-0.30 ms` `ws_send_ms`.

### Metric 2: Application-Layer Protocol Comparison (WebSocket Chat vs. HTTP Chat)
- **Setup:** Sequential apples-to-apples benchmarks (`n = 50` samples/op after 2 warmups, `192.168.1.2:8000`, Uvicorn `--prod` + real `PostgreSQL 16.2`, `128 B` E2EE frames) plus `n = 15` 2-client asynchronous 1s HTTP polling E2E runs (`benchmarks/results/protocol_comparison.json`, `benchmarks/results/charts/report_fig2_protocol_e2ee.png`).

| Protocol & Chat Operation (`128 B` E2EE) | Avg (ms) | p50 (ms) | p95 (ms) | Work / Payload Performed |
| --- | ---: | ---: | ---: | --- |
| **WS:** `send_message -> message_stored` (`n=50`) | 0.86 | 0.76 | 1.28 | 397 B WS frame; PostgreSQL `INSERT` + ACK |
| **WS:** `send_message -> message_delivered` (`n=50`) | 1.59 | 1.44 | 2.10 | 2-client instant push + `delivered_at` DB update |
| **HTTP:** `POST /api/messages/send` (`n=50`) | 3.15 | 3.15 | 3.61 | 397 B JSON + Bearer JWT + HTTP headers + `INSERT` |
| **HTTP:** `POST /api/messages/receipt` (`n=50`) | 3.06 | 3.03 | 3.50 | Bearer JWT + `confirm_delivery` PostgreSQL `UPDATE` |
| **HTTP:** `GET /api/messages/poll` (`n=50`) | 3.77 | 3.79 | 4.28 | ~38.5 KB JSON (full history + 5s presence touch) |
| **HTTP:** E2E Cycle (0s poll wait, `n=50`) | 13.74 | 13.70 | 15.27 | `POST /send` + `GET /poll` + `POST /receipt` + sender `poll` |
| **HTTP:** E2E Delivery (1s poll loop, `n=15`) | 719.94 | 738.94 | 852.75 | 2-client 1.0s async polling loop (min 571.4 / max 860.6 ms) |

- **Explanation:** Writing an identical 128 B E2EE message over persistent WebSockets (`0.86 ms`) is **3.68x faster** than HTTP `POST /api/messages/send` (`3.15 ms`) because WebSockets authenticate once at handshake (`4001`) and skip per-request HTTP header parsing and Bearer verification. End-to-end WS delivery (`1.59 ms`) is **8.64x faster** than an unthrottled HTTP E2E cycle (`13.74 ms`) and **~453x faster** than the live 1s HTTP polling loop (`719.94 ms` avg) due to instant server push rather than waiting on a client poll interval. Dedicated physical Wi-Fi disconnection timing was not separately benchmarked.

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



