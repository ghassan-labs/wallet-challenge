-- Mahfaza initial schema.
-- Money is stored as integer cents (bigint) — never floats.
-- The ledger (ledger_entries) is append-only; wallets.balance_cents is the
-- materialised running balance, updated in the same transaction as its
-- ledger entries and cross-checked by balance_after_cents on each entry.

CREATE EXTENSION IF NOT EXISTS citext;

CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         citext NOT NULL UNIQUE,
    handle        citext NOT NULL UNIQUE,
    password_hash text   NOT NULL,
    role          text   NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'support')),
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE wallets (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       uuid NOT NULL UNIQUE REFERENCES users (id),
    currency      char(3) NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    balance_cents bigint  NOT NULL DEFAULT 0 CHECK (balance_cents >= 0),
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- Opaque bearer tokens; only the SHA-256 of the token is stored.
CREATE TABLE sessions (
    token_hash   text PRIMARY KEY,
    user_id      uuid NOT NULL REFERENCES users (id),
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    revoked_at   timestamptz
);

CREATE INDEX sessions_user_id_idx ON sessions (user_id);

CREATE TABLE transfers (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    sender_wallet_id    uuid   NOT NULL REFERENCES wallets (id),
    recipient_wallet_id uuid   NOT NULL REFERENCES wallets (id),
    amount_cents        bigint NOT NULL CHECK (amount_cents > 0),
    created_at          timestamptz NOT NULL DEFAULT now(),
    CHECK (sender_wallet_id <> recipient_wallet_id)
);

CREATE TABLE topups (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    wallet_id    uuid   NOT NULL REFERENCES wallets (id),
    amount_cents bigint NOT NULL CHECK (amount_cents > 0),
    status       text   NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'completed', 'failed')),
    provider_ref text UNIQUE,
    created_at   timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz
);

CREATE INDEX topups_wallet_id_idx ON topups (wallet_id);

-- Append-only per-wallet ledger. bigint identity gives a monotonically
-- increasing id used for keyset pagination of history.
CREATE TABLE ledger_entries (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    wallet_id           uuid   NOT NULL REFERENCES wallets (id),
    kind                text   NOT NULL CHECK (kind IN ('topup', 'transfer_in', 'transfer_out')),
    amount_cents        bigint NOT NULL CHECK (amount_cents <> 0),
    balance_after_cents bigint NOT NULL CHECK (balance_after_cents >= 0),
    transfer_id         uuid REFERENCES transfers (id),
    topup_id            uuid REFERENCES topups (id),
    counterparty_handle citext,
    created_at          timestamptz NOT NULL DEFAULT now(),
    CHECK (
        (kind = 'topup'        AND topup_id IS NOT NULL AND transfer_id IS NULL) OR
        (kind <> 'topup'       AND transfer_id IS NOT NULL AND topup_id IS NULL)
    ),
    CHECK ((kind = 'transfer_out') = (amount_cents < 0))
);

-- Covering index for the hottest query: a wallet's history, newest first.
CREATE INDEX ledger_entries_wallet_id_id_desc_idx ON ledger_entries (wallet_id, id DESC);

-- Client retry safety for money-writing endpoints. The row is inserted in
-- the SAME transaction as the operation it protects, so it exists exactly
-- when the operation committed.
CREATE TABLE idempotency_keys (
    user_id         uuid  NOT NULL REFERENCES users (id),
    key             text  NOT NULL,
    endpoint        text  NOT NULL,
    request_hash    text  NOT NULL,
    response_status int   NOT NULL,
    response_body   jsonb NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, endpoint, key)
);
