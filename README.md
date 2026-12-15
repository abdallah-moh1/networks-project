# CSEN 503: Real-Time End-to-End Encrypted Local Wi-Fi Messaging System

A real-time, end-to-end encrypted messaging web application built for **CSEN 503 (Introduction to Communication Networks, Winter 2026)**. A single laptop acts as the FastAPI + PostgreSQL server on a local Wi-Fi network, while mobile phones and laptops connect via any browser with zero native installation or HTTPS certificates required.

---

## Key Features & Protocols

- **Two Application-Layer Protocols:**
  - **WebSockets (`/api/ws?token=<JWT>`):** Full-duplex persistent TCP transport for instant chat relay, delivery/seen receipts, offline sync replay, heartbeat ping/pong, and live online/offline presence.
  - **HTTP/REST (`/api/*`):** Stateless JSON API for signup/login/JWT refresh, registered user directory (`GET /api/users`), X25519 public-key exchange, persisted chat history, and open telemetry endpoints.
- **Extra Feature 1 - User Authentication & Persistent Storage (PostgreSQL):**
  - Argon2 password hashing (`argon2-cffi`), short-lived HS256 JWT access tokens (15 min) + 7-day refresh tokens, and persistent `users` & `messages` tables (`asyncpg`) enabling cross-device login and server-restart durability.
- **Extra Feature 2 - End-to-End Encryption (`@noble/curves` + `@noble/ciphers`):**
  - Client-side **X25519** keypair generation + **HKDF-SHA256** shared key derivation + **ChaCha20-Poly1305** AEAD (12-byte random nonce + 16-byte authentication tag per message), running purely in JS so plain LAN `http://` works seamlessly.
- **Live Telemetry & Wi-Fi Benchmarking:**
  - Bounded server/client telemetry collector with live auto-polling `/metrics` dashboard (Pause/Resume, Reset, JSON/CSV export) and an `asyncio` multi-client load tester + chart generator (`benchmarks/`).

---

## Repository Structure

```text
networks-project/
├── client/                     # React 19 + TypeScript + Vite SPA
│   └── src/
│       ├── pages/              # Login, SignUp, Chats, Discover, ChatThread, Metrics
│       ├── components/         # Shared UI (AuthForm, Avatar, HomeLayout, metrics cards)
│       ├── hooks/              # useApi, useWsEvent
│       ├── lib/                # api.ts, crypto.ts, ws.ts, metrics.ts, storage.ts
│       └── styles/             # Vanilla CSS per view
├── server/                     # FastAPI + asyncpg backend
│   ├── app/
│   │   ├── core/               # Config (.env loader), JWT/Argon2 auth, SPA serving
│   │   ├── db/                 # asyncpg pool & auto-applied schema.sql
│   │   ├── handlers/           # WebSocket message & receipt DB handlers
│   │   ├── managers/           # ConnectionManager & CommunicationManager
│   │   ├── metrics/            # Bounded rolling-window collector & timing hooks
│   │   ├── middlewares/        # Pure-ASGI HTTP timing & logging middlewares
│   │   ├── routes/             # /api/auth, /api/users, /api/chats, /api/metrics, /api/ws
│   │   └── utils/              # LAN IPv4 discovery, online user lookup, logger
│   ├── tests/                  # Unit & ASGI middleware tests
│   └── README.md               # Detailed HTTP & WebSocket protocol specification
├── benchmarks/                 # Multi-client asyncio load tester & PNG chart generator
│   ├── load_test.py
│   ├── generate_charts.py
│   ├── test_benchmarks.py
│   └── results/                # Benchmark JSON/CSV outputs & charts/
├── docs/                       # System design docs, printable HTML source & 3-page PDF report
│   ├── CSEN503_Report.pdf
│   ├── design.md
│   └── report.html
└── justfile                    # Optional task runner shortcuts
```

---

## Prerequisites

- **Python** `3.11+`
- **Node.js** `18+` (with `npm`)
- **PostgreSQL** `14+` running locally on the server laptop
- **`just`** *(optional convenience runner)*

---

## Quick Start (Local & Wi-Fi LAN)

### 1. Database Setup (PostgreSQL)

Create an empty database matching your `DATABASE_URL` (tables `users` and `messages` are created automatically from `server/app/db/schema.sql` on server startup):

```sql
CREATE DATABASE messaging;
```

### 2. Server Configuration (`server/.env`)

```bash
cd server
cp .env.example .env
```

Edit `server/.env`:

```env
DATABASE_URL=postgresql://user:password@localhost:5432/messaging
HOST=0.0.0.0
PORT=8000
JWT_SECRET_KEY=replace-with-a-random-secret-key-at-least-32-chars
```

### 3. Install Dependencies & Build Frontend

```bash
# Build React SPA into client/dist/
cd client
npm install
npm run build

# Install backend dependencies
cd ../server
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

Or if you have `just` installed:

```bash
just install
```

### 4. Start the Server

```bash
cd server

# Development mode (auto-reload)
python -m app.main

# Production mode (recommended for demos & Wi-Fi benchmarks)
python -m app.main --prod
```

Or with `just`:

```bash
just dev   # build client + start uvicorn with reload
just run   # build client + start uvicorn --prod
```

On startup, the server logs both URLs:
- **Local browser:** `http://localhost:8000`
- **LAN Wi-Fi phones/laptops:** `http://<SERVER_LAN_IP>:8000`
- **Live Metrics Dashboard:** `http://<SERVER_LAN_IP>:8000/metrics`
- **API Docs:** `http://localhost:8000/api/docs`

> **Wi-Fi Checklist:** Connect the server laptop and all client phones to the same local Wi-Fi router or mobile hotspot (with AP/client isolation disabled) and allow inbound TCP traffic on `PORT` (`8000`) in the server laptop's firewall.

---

## Running Wi-Fi Load Tests & Generating Charts

From a second laptop on the same Wi-Fi network (replacing `<SERVER_LAN_IP>` with the server's LAN IP):

```bash
pip install -r benchmarks/requirements.txt

# 1. Near Wi-Fi test (~1-2m from router/hotspot)
python benchmarks/load_test.py --host <SERVER_LAN_IP>:8000 --clients 2,10,25,50 --messages 20 --payload-bytes 128 --http-samples 20 --label wifi-near

# 2. Far Wi-Fi test (~10-15m across rooms)
python benchmarks/load_test.py --host <SERVER_LAN_IP>:8000 --clients 2,10,25,50 --messages 20 --payload-bytes 128 --http-samples 20 --label wifi-far

# 3. Generate 200-DPI PNG charts (saves to benchmarks/results/charts/)
python benchmarks/generate_charts.py benchmarks/results/benchmark_wifi-near_<STAMP>.json --compare benchmarks/results/benchmark_wifi-far_<STAMP>.json
```

By default `--auth-mode token` automatically registers/logs in `bench_user_1..bench_user_N` via `/api/auth/signup` and `/api/auth/login` and connects to `/api/ws?token=<JWT>`.

---

## Automated Tests & Build

```bash
# Backend unit & ASGI middleware tests (20 tests)
cd server && python -m unittest discover -s tests -v

# Benchmark & loopback integration tests (11 tests)
python -m unittest discover -s benchmarks -v

# Frontend TypeScript check & production Vite build
cd client && npm run build
```

---

## Design Documentation & Evaluation Report

- **3-Page Final PDF Report:** [docs/CSEN503_Report.pdf](docs/CSEN503_Report.pdf)
- **Full Technical Design Document:** [docs/design.md](docs/design.md)
- **3-Page Report HTML Source:** [docs/report.html](docs/report.html)
- **HTTP & WebSocket Wire Reference:** [server/README.md](server/README.md)


## Independent Messaging Protocols & Regression Suite

- **Dual Messaging Modes (`HomeLayout.tsx`, `client/src/lib/ws.ts`):** Users can switch between **Protocol A (WebSockets)** and **Protocol B (HTTP polling)** in the UI while messaging peers on either protocol.
- **HTTP Messaging Endpoints (`server/app/routes/http_messages.py`):** `POST /api/messages/send`, `GET /api/messages/poll` (~1s poll), and `POST /api/messages/receipt`, sharing E2EE, UUID deduplication, receipts, offline recovery, and 5s in-memory HTTP presence (`utils/http_presence.py`).
- **WebSocket & Key Recovery Updates:** Uses 5s server ping interval/timeout, close code `4002` for session replacement, encrypted nonce/ciphertext server logs, and password-derived `scrypt` (`N=8192`) + `ChaCha20-Poly1305` key backups (`users.encrypted_private_key`) for cross-device history recovery (legacy accounts without backups first log in on their original device).
- **Extended Browser Regression (`client/qa-extended.mjs`):** Run `node qa-extended.mjs` from `client/` against a running server (requires Playwright + Chromium); passes **17/17** E2E tests across both protocols. *(Note: Earlier `benchmarks/` results compare WebSockets vs. REST endpoints; plain LAN HTTP is intended for controlled local demo environments.)*
