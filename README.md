# Mahfaza API

A small digital-wallet backend: users hold one USD wallet, top it up via an
(async, mocked) payment provider, transfer money to other users by handle,
and read their transaction history. A `support` role has read-only access
for dispute handling.

**Stack:** Python 3.12 · FastAPI · PostgreSQL 16 · Redis 7 · Docker Compose

## Quick start

```bash
docker compose up --build
```

That brings up PostgreSQL, Redis and the API (dev configuration, works out
of the box on a clean machine). The API listens on `http://localhost:8000`;
interactive OpenAPI docs are at `/docs` (dev only).

Run the tests (self-contained, builds a test image and throwaway
PostgreSQL/Redis containers):

```bash
make test
```

Other useful targets: `make up`, `make down`, `make logs`,
`make seed-support HANDLE=<handle>` (grants the support role),
`make migrate` (migrations also run automatically on API start).

### Production

```bash
cp .env.example .env       # then set real values (openssl rand -hex 32)
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

Configuration is 12-factor: everything comes from the environment (see
`.env.example`); no secrets are committed. Two guards prevent accidents:
compose fails fast if required production variables are missing (`:?`),
and the app itself refuses to boot with `APP_ENV=production` while any
development default secret is still in place. In production the OpenAPI
docs are disabled and DB/Redis ports are not exposed to the host (they are
only published in `docker-compose.override.yml`, which applies to plain
dev `docker compose up` only). All containers have healthchecks; a load
balancer should use `/readyz`.

### Try it in 60 seconds

```bash
# register (returns a session token)
curl -s -X POST localhost:8000/auth/register -H 'Content-Type: application/json' \
  -d '{"email":"amal@example.com","handle":"amal","password":"s3cure-pass"}'

# top up $50 — confirmed asynchronously by the mock provider ~0.5s later
curl -s -X POST localhost:8000/wallet/topups \
  -H "Authorization: Bearer $TOKEN" -H 'Idempotency-Key: t1' \
  -H 'Content-Type: application/json' -d '{"amount_cents":5000}'

# transfer $12.50 to another user
curl -s -X POST localhost:8000/transfers \
  -H "Authorization: Bearer $TOKEN" -H 'Idempotency-Key: x1' \
  -H 'Content-Type: application/json' \
  -d '{"recipient_handle":"basim","amount_cents":1250}'

# history (newest first) + always-consistent balance
curl -s localhost:8000/transactions -H "Authorization: Bearer $TOKEN"
```

## API reference

All amounts are **integer cents** (never floats). Authentication is
`Authorization: Bearer <token>`. Money-writing endpoints require an
`Idempotency-Key` header. Unknown fields in request bodies are rejected.

Errors always have this shape (machine-readable `code`, no stack traces):

```json
{"error": {"code": "INSUFFICIENT_FUNDS", "message": "...", "details": {}}}
```

Codes: `VALIDATION_ERROR`, `UNAUTHENTICATED`, `INVALID_CREDENTIALS`,
`FORBIDDEN`, `NOT_FOUND`, `EMAIL_TAKEN`, `HANDLE_TAKEN`,
`RECIPIENT_NOT_FOUND`, `SELF_TRANSFER`, `AMOUNT_TOO_SMALL`,
`INSUFFICIENT_FUNDS`, `IDEMPOTENCY_KEY_REQUIRED`,
`IDEMPOTENCY_KEY_CONFLICT`, `RATE_LIMITED`, `INVALID_SIGNATURE`,
`NOT_READY`, `INTERNAL`.

Every response carries an `X-Request-ID` header (client-provided or
generated) that also appears on every log line of that request.

### Accounts & sessions

| Endpoint | Auth | Description |
|---|---|---|
| `POST /auth/register` | – | `{email, handle, password}` → `201 {user, wallet, token}`. Creates the user's USD wallet; signs the client in. Handle: 3–30 chars `[A-Za-z0-9_]`, case-insensitively unique. Password ≥ 8 chars. |
| `POST /auth/login` | – | `{email, password}` → `{user, wallet, token}`. Rate limited: 10 failed attempts per email per 15 min → `429 RATE_LIMITED`. |
| `POST /auth/logout` | user | Revokes the session. `204`. |
| `GET /me` | user | Current user + wallet. |

### Wallet & transfers

| Endpoint | Auth | Description |
|---|---|---|
| `GET /wallet` | user | `{id, currency, balance_cents}`. |
| `POST /wallet/topups` | user + `Idempotency-Key` | `{amount_cents}` → `202 {topup}` with `status: "pending"`. The (mock) provider confirms asynchronously via webhook; only then is the wallet credited. Poll `GET /wallet/topups/{id}`. The mock declines exactly `666` cents (configurable) to demo the failure path. |
| `GET /wallet/topups/{id}` | user (owner) | Top-up status: `pending` / `completed` / `failed`. |
| `POST /transfers` | user + `Idempotency-Key` | `{recipient_handle, amount_cents}` → `201 {transfer, balance_cents}`. Minimum 100 cents; wallet can never go negative. Retrying with the same key returns the original result without moving money again; the same key with a different body → `409 IDEMPOTENCY_KEY_CONFLICT`. |
| `GET /transactions` | user | Query: `limit` (1–100, default 20), `cursor` (opaque, from `next_cursor`). → `{balance_cents, currency, transactions[], next_cursor}` — newest first; balance and entries come from one database snapshot, so they always agree. |

### Support (read-only)

| Endpoint | Auth | Description |
|---|---|---|
| `GET /support/users/{handle}` | support | User profile + wallet. Never includes credential material. |
| `GET /support/users/{handle}/transactions` | support | Same shape as `/transactions`. |

The support role is granted out of band by an operator
(`make seed-support HANDLE=alice`); there is deliberately no API for role
changes. Support has no endpoint that moves money; transfers always debit
the authenticated caller's own wallet.

### Webhooks & ops

| Endpoint | Auth | Description |
|---|---|---|
| `POST /webhooks/payments` | HMAC | Provider callback. Raw body signed with HMAC-SHA256 (`X-Provider-Signature`, secret `PAYMENT_PROVIDER_SECRET`). Idempotent per top-up: replays cannot double-credit. |
| `GET /healthz` | – | Liveness (process up). |
| `GET /readyz` | – | Readiness: PostgreSQL + Redis checks; `503 not_ready` with per-dependency detail when degraded. |

## Layout

```
app/            FastAPI app: routes/, services/, config, db, errors, logging
migrations/     Plain SQL migrations, applied in filename order
scripts/        migrate.py (advisory-locked runner), grant_support.py, start.sh
tests/          52 tests; run against real PostgreSQL/Redis (make test)
```

## Design decisions

### Why Python / FastAPI

Both allowed stacks are fine here; Python + FastAPI was chosen for
pydantic's strict request validation (`extra="forbid"` gives the required
unknown-field rejection for free), first-class OpenAPI docs, and minimal
framework ceremony for a small, review-friendly codebase. Data access is
deliberately plain SQL via psycopg3 — for a money-moving core, explicit
transactions and explicit `SELECT ... FOR UPDATE` are easier to audit than
ORM behaviour, and the schema lives in plain SQL migration files
(no ORM sync anywhere).

### Session/token strategy

Opaque random bearer tokens (256-bit), stored **SHA-256-hashed** in
PostgreSQL, with a short-TTL (5 min) Redis cache in front.

- *Why opaque server-side sessions rather than JWTs:* users stay signed in
  for weeks, so revocation matters (logout, stolen device, support
  intervention). Server-side sessions revoke instantly; long-lived JWTs
  cannot be revoked without a server-side denylist — at which point they
  are sessions with extra steps. No cross-service SSO exists to justify
  stateless tokens.
- *Long-lived usage:* sliding expiry — 30-day TTL, extended on use but
  written at most once per 24h so hot sessions don't cause a DB write per
  request. An active user stays signed in indefinitely; an abandoned
  session dies after 30 days.
- *Hashed at rest* so a DB dump doesn't leak usable tokens. Passwords are
  Argon2id.

### Transfer correctness

Never losing or creating money rests on three layers:

1. **One transaction, ordered row locks.** A transfer runs in a single
   PostgreSQL transaction that locks both wallet rows with
   `SELECT ... FOR UPDATE` in ascending wallet-id order (two opposite
   transfers can therefore never deadlock), checks the balance under the
   lock, updates both balances, and writes the transfer plus two
   append-only ledger entries. `CHECK (balance_cents >= 0)` is the
   database-level last line of defence.
2. **Ledger = balance, by construction.** Balances and ledger entries are
   written in the same transaction, and each entry records
   `balance_after_cents`. History reads run in a `REPEATABLE READ`
   snapshot, so the balance shown always equals the sum of the entries.
3. **Idempotency for flaky mobile retries.** `POST /transfers` and
   `POST /wallet/topups` require an `Idempotency-Key`. The key row is
   inserted **in the same transaction** as the money movement and the
   response is stored on commit. A concurrent duplicate blocks on the
   key's primary key, hits a unique violation once the first commits,
   rolls back all its own work, and returns the stored response — so a
   retry storm executes exactly once (covered by a threaded test).
   A failed attempt rolls back the key too, so retrying after a failure
   re-executes — exactly what a client wants. Same key + different body →
   `409`.

The top-up webhook is separately idempotent: the top-up row is locked and
only the `pending → completed` transition credits the wallet, so provider
replays cannot double-credit.

### History read path (~90% of traffic)

- Keyset pagination on the ledger's monotonic `bigint` id backed by a
  `(wallet_id, id DESC)` index: page cost is flat at any depth, unlike
  `OFFSET`.
- One round trip per page inside a `REPEATABLE READ` transaction for the
  balance/entries consistency guarantee.
- Deliberately **not** cached in Redis: a cache would risk serving a
  balance that disagrees with the entries (the requirement explicitly
  forbids that) for invalidation complexity the beta doesn't need. The
  index + keyset design serves beta-scale hot reads comfortably; the next
  scaling step would be read replicas, not a cache.

### Use of Redis

Only where it genuinely helps, and never as a source of truth:

1. **Session cache** — every authenticated request resolves a token; the
   cache turns the hottest lookup into a Redis GET, with PostgreSQL
   fallback. Wiping Redis signs nobody out (tested).
2. **Login rate limiting** — counters with TTL are exactly what Redis is
   good at; brute-force protection on `/auth/login`.

All Redis calls degrade gracefully: if Redis is down, auth falls back to
PostgreSQL and rate limiting is skipped, with a warning logged. `/readyz`
still reports the instance not-ready so the LB rotates it out.

### Mock payment provider

In-process module (`app/mock_provider.py`): creating a top-up schedules a
callback that fires ~0.5s later, HMAC-SHA256-signing the payload the same
way a real PSP would; the webhook verifies the signature over the raw
body before parsing. Top-ups of exactly 666 cents are declined to make
the failure path demonstrable. In tests the auto-callback is disabled
(`MOCK_PROVIDER_MODE=manual`) and tests fire signed/tampered webhooks
directly.

### Deliberately not built for the beta

- **Money precision beyond integer cents / multi-currency** — single-USD
  wallets are a hard requirement; integer cents remove all float risk.
  The `currency` column exists so multi-currency is a migration, not a
  rewrite.
- **JWT/refresh-token machinery, OAuth, 2FA** — see session strategy;
  password + revocable sessions are enough for a private beta.
- **Withdrawals/payouts, transfer reversals** — disputes are handled by
  support reading the ledger; reversals as compensating ledger entries
  are a natural later addition (the append-only ledger is designed for
  that).
- **Role-management API / admin UI** — one operator script instead;
  fewer privilege-escalation surfaces.
- **History caching & read replicas** — see history section; not needed at
  beta scale and the consistency requirement argues against a cache.
- **Async workers/queue for the provider callback** — the mock provider
  is in-process; a real PSP integration would move charge creation to the
  PSP's own async flow, which the webhook design already accommodates.
- **Per-endpoint global rate limiting / WAF concerns** — only login is
  rate limited; the rest belongs at the reverse proxy in front of the VPS.
- **Email verification and password reset** — needs an email provider
  decision; register/login is sufficient for invite-scale beta testing.

Smaller assumptions: registration returns a session token (saves the
mobile client a round trip); per-operation amount cap of $1,000,000
(`VALIDATION_ERROR` above it) keeps values far from bigint limits;
idempotency keys are scoped per user + endpoint, max 200 chars; support
users also have a normal wallet of their own (they are users too).

## Logging

One JSON object per line to stdout (12-factor). Every line carries the
`request_id` (from `X-Request-ID` or generated), and each request emits a
summary line with method, path, status and duration. Domain events
(registration, transfers, top-ups, webhook decisions, idempotent replays)
are logged with their entity ids — enough to reconstruct any dispute from
logs plus the append-only ledger.

## Tests

`make test` — builds the test image and runs 52 tests against real
throwaway PostgreSQL/Redis containers (the guarantees under test are
database behaviour; mocking the DB would test nothing). Coverage focus:
auth/session lifecycle, privilege isolation (user↔user, user↔support),
idempotent retries incl. concurrent same-key storms, concurrent transfer
conservation of money, deadlock-freedom of opposite transfers, webhook
signature/replay/mismatch handling, pagination invariants, rate limiting,
and the balance-matches-ledger invariant. The suite also proves the
migrations run from a clean database on every run.
