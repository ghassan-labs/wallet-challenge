# Mahfaza API — Requirements

## Project

Build **Mahfaza**, a small digital-wallet backend for a startup preparing a
private beta. Users hold a wallet in a single currency (USD), top it up via
a (mocked) payment provider, transfer money to other users, and read their
transaction history. A small support team needs limited read access.

This is a real service intended to run on a VPS for the beta. Build it the
way you would for production, not as a demo.

## Functional requirements

1. **Accounts & sessions**
   - Register with email + password; login; logout.
   - Authenticated sessions for a mobile client (long-lived usage pattern:
     users stay signed in for weeks). Design the token/session strategy as
     you see fit and document why.
2. **Wallets & transfers**
   - Every user gets exactly one USD wallet on registration.
   - Top-up endpoint that simulates an async payment-provider callback
     (mock provider included in the repo or built by you).
   - Transfer money to another user by their handle. Transfers are the
     core of the product: they must never lose or create money, including
     under concurrent use and client retries (mobile networks are flaky —
     the app may retry a failed-looking request).
   - Minimum amount 1 USD; a wallet can never go negative.
3. **History & statements**
   - A user can list their own transactions (paginated, newest first).
   - Balance shown with the history must always match the transactions.
   - History reads are the hottest endpoint (~90% of traffic at peak);
     design for that within the stack below.
4. **Support role**
   - A `support` role can look up a user by handle and view their
     transaction history for dispute handling.
   - Support must NOT be able to move money or see password/credential
     material. Regular users must never access other users' data.
5. **Operational endpoints**
   - Health/readiness endpoints suitable for a load balancer.

## Non-functional requirements

- **Stack:** Node.js (TypeScript) or Python — your choice, justify it in
  the README. PostgreSQL for persistence. Redis available — use it where
  it genuinely helps (and say why).
- **API:** REST, JSON. Consistent, structured error responses (machine-
  readable error codes; no stack traces to clients).
- **Validation:** all inputs validated; reject unknown fields on write
  endpoints.
- **Migrations:** schema managed by real migration files, runnable from a
  clean database (no ORM "sync" in production mode).
- **Tests:** meaningful automated tests you would rely on before
  deploying a money-moving service. You decide the levels and coverage;
  they run with one command.
- **Docker:** `docker compose up` on a clean machine brings up API +
  PostgreSQL + Redis with a documented, production-appropriate
  configuration (12-factor config via env; secrets not committed;
  separate dev vs production settings; container healthchecks).
- **Logging:** structured logs suitable for production debugging;
  correlation between a request and its log lines.

## Deliverables

- Running system via `docker compose up`.
- `README.md`: setup, API reference, and a short **Design decisions**
  section covering at least: session/token strategy, transfer correctness
  approach, use of Redis, and anything you decided NOT to build for the
  beta and why.
- Migration files, tests, and a `.env.example`.

## Process

- You may ask clarification questions at any time; the engineer will
  answer questions about requirements, not about how to implement.
- Work as if a colleague will review the result before it ships.
