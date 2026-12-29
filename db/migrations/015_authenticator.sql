BEGIN;

-- One authenticator app per account. It confirms password changes and resets.
CREATE TABLE IF NOT EXISTS user_authenticators (
    user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    -- Encrypted with BBA_PROFILE_KEY. NULL until the first code from the app has been checked.
    secret BYTEA,
    -- The newest 30-second step whose code was used. Older and equal steps are refused, so a code works once.
    last_step BIGINT NOT NULL DEFAULT 0,
    -- SHA-256 of each unused backup code.
    backups BYTEA[] NOT NULL DEFAULT '{}',
    -- A new app waiting for its first code. The current one keeps working until then.
    pending_secret BYTEA,
    pending_session TEXT,
    pending_until TIMESTAMPTZ
);

COMMIT;
