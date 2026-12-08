-- Anti-spoofing: liveness verdicts, replay sketches, passkey-gated adaptation and operation-bound grants.
-- Idempotent: every statement can be re-applied, and migrations are re-run on each start.
BEGIN;

-- "spoof": the window failed a liveness check (scripted timing or a replay). It restricts at once.
ALTER TABLE browser_risk_windows DROP CONSTRAINT IF EXISTS browser_risk_windows_observation_check;
ALTER TABLE browser_risk_windows ADD CONSTRAINT browser_risk_windows_observation_check
    CHECK (observation IN ('genuine_like', 'suspicious', 'uncertain', 'insufficient', 'spoof'));
ALTER TABLE browser_risk_windows ADD COLUMN IF NOT EXISTS liveness JSONB;

ALTER TABLE browser_live_sessions DROP CONSTRAINT IF EXISTS browser_live_sessions_reason_check;
ALTER TABLE browser_live_sessions ADD CONSTRAINT browser_live_sessions_reason_check
    CHECK (restriction_reason IS NULL OR restriction_reason IN ('behavior', 'idle', 'account', 'liveness'));

-- Grants and tickets name the DPoP key of the session they were issued to, and a grant can be bound to
-- the SHA-256 of the exact operation it authorizes (for example the note text).
ALTER TABLE browser_tokens ADD COLUMN IF NOT EXISTS jkt TEXT;
ALTER TABLE browser_tokens ADD COLUMN IF NOT EXISTS operation BYTEA;

-- Encrypted timing sketches of recently seen windows, to recognize modified replays.
-- Live sketches are kept for 24 hours (at most 240 per user); enrollment sketches live with the profile.
CREATE TABLE IF NOT EXISTS browser_replay_sketches (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source TEXT NOT NULL CHECK (source IN ('enrollment', 'live')),
    received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    ciphertext BYTEA NOT NULL
);
CREATE INDEX IF NOT EXISTS browser_replay_sketches_user ON browser_replay_sketches (user_id, id DESC);
CREATE INDEX IF NOT EXISTS browser_replay_sketches_retention ON browser_replay_sketches (received_at);

-- Encrypted embeddings of high-confidence, liveness-passing windows. They change the profile only when
-- the same session later verifies the passkey without having been restricted in between.
CREATE TABLE IF NOT EXISTS browser_adaptation_candidates (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    bundle_id TEXT NOT NULL,
    revision BIGINT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    ciphertext BYTEA NOT NULL
);
CREATE INDEX IF NOT EXISTS browser_adaptation_candidates_session
    ON browser_adaptation_candidates (user_id, session_id, id);
CREATE INDEX IF NOT EXISTS browser_adaptation_candidates_retention ON browser_adaptation_candidates (received_at);

COMMIT;
