-- Cadence 1.0: one runtime mode, fail-closed sessions, sign-in throttling and passkey recovery.
-- Idempotent: every statement can be re-applied, and migrations are re-run on each start.
BEGIN;

-- Retired: the synthetic-data prototype and the raw-sequence study export.
DROP TABLE IF EXISTS behavioral_session_states;
DROP TABLE IF EXISTS behavioral_profiles;
DROP TABLE IF EXISTS browser_study_sequences;
DROP TABLE IF EXISTS browser_study_enrollment;
DROP TABLE IF EXISTS browser_neural_profiles;
ALTER TABLE browser_risk_windows DROP COLUMN IF EXISTS neural_score;
ALTER TABLE browser_risk_windows DROP COLUMN IF EXISTS scorer;

-- Per-username sign-in throttling. The key is a digest of the submitted name.
CREATE TABLE IF NOT EXISTS auth_login_failures (
    key BYTEA PRIMARY KEY,
    failures INTEGER NOT NULL CHECK (failures > 0),
    first_at TIMESTAMPTZ NOT NULL,
    locked_until TIMESTAMPTZ
);

-- A behavior-triggered restriction survives a new password sign-in until a passkey check.
CREATE TABLE IF NOT EXISTS browser_account_restrictions (
    user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    since TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- One-time recovery codes (SHA-256 digests) for a lost passkey.
CREATE TABLE IF NOT EXISTS browser_recovery_codes (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    digest BYTEA NOT NULL,
    PRIMARY KEY (user_id, digest)
);

ALTER TABLE browser_live_sessions ADD COLUMN IF NOT EXISTS restriction_reason TEXT;
ALTER TABLE browser_live_sessions ADD COLUMN IF NOT EXISTS last_evidence_at TIMESTAMPTZ;
ALTER TABLE browser_live_sessions DROP CONSTRAINT IF EXISTS browser_live_sessions_reason_check;
ALTER TABLE browser_live_sessions ADD CONSTRAINT browser_live_sessions_reason_check
    CHECK (restriction_reason IS NULL OR restriction_reason IN ('behavior', 'idle', 'account'));

ALTER TABLE browser_step_up_events DROP CONSTRAINT IF EXISTS browser_step_up_events_outcome_check;
ALTER TABLE browser_step_up_events ADD CONSTRAINT browser_step_up_events_outcome_check
    CHECK (outcome IN ('required', 'requested', 'failed', 'abandoned', 'verified', 'recovered'));

COMMIT;
