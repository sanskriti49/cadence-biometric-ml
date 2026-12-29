BEGIN;

-- Raised by a password reset. Tokens carry the value they were issued under, so a reset ends every older session.
ALTER TABLE users ADD COLUMN IF NOT EXISTS session_epoch INTEGER NOT NULL DEFAULT 0;

-- Google's stable account id. The email address is not stored.
ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub ON users (google_sub) WHERE google_sub IS NOT NULL;

ALTER TABLE browser_live_sessions DROP CONSTRAINT IF EXISTS browser_live_sessions_reason_check;
ALTER TABLE browser_live_sessions ADD CONSTRAINT browser_live_sessions_reason_check
    CHECK (restriction_reason IS NULL OR restriction_reason IN ('behavior', 'idle', 'account', 'liveness', 'sign_in'))
    NOT VALID;

COMMIT;
