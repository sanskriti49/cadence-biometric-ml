
BEGIN;

CREATE TABLE IF NOT EXISTS users (
    id            UUID        PRIMARY KEY,
    username      TEXT        NOT NULL UNIQUE,
    password_hash TEXT        NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL,
    CONSTRAINT users_username_non_blank CHECK (length(btrim(username)) > 0)
);

CREATE TABLE IF NOT EXISTS revoked_auth_sessions (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL CHECK (length(session_id) = 64),
    expires_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (user_id, session_id)
);
CREATE INDEX IF NOT EXISTS revoked_auth_expiry ON revoked_auth_sessions (expires_at);

COMMIT;