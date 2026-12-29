BEGIN;

ALTER TABLE browser_risk_windows DROP CONSTRAINT IF EXISTS browser_risk_windows_observation_check;
ALTER TABLE browser_risk_windows ADD CONSTRAINT browser_risk_windows_observation_check
    CHECK (observation IN ('genuine_like', 'suspicious', 'uncertain', 'insufficient')) NOT VALID;
ALTER TABLE browser_risk_windows ADD COLUMN IF NOT EXISTS captured_from TIMESTAMPTZ;
ALTER TABLE browser_risk_windows ADD COLUMN IF NOT EXISTS captured_until TIMESTAMPTZ;
ALTER TABLE browser_risk_windows ADD COLUMN IF NOT EXISTS quality JSONB;
ALTER TABLE browser_risk_windows ADD COLUMN IF NOT EXISTS active_seconds SMALLINT;

CREATE TABLE IF NOT EXISTS browser_live_sessions (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    pending_since TIMESTAMPTZ,
    verified_at TIMESTAMPTZ,
    last_window_at TIMESTAMPTZ,
    last_capture_end TIMESTAMPTZ,
    last_revision BIGINT,
    state TEXT NOT NULL DEFAULT 'insufficient',
    PRIMARY KEY (user_id, session_id)
);

CREATE TABLE IF NOT EXISTS browser_step_up_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('required', 'requested', 'failed', 'abandoned', 'verified')),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS browser_step_up_session ON browser_step_up_events (user_id, session_id, id DESC);

CREATE TABLE IF NOT EXISTS browser_workspace_notes (
    user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    note TEXT NOT NULL CHECK (length(note) <= 2000)
);

CREATE TABLE IF NOT EXISTS browser_takeover_runs (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    bundle_id TEXT NOT NULL,
    revision BIGINT NOT NULL,
    assignment JSONB NOT NULL,
    policy JSONB NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    handover_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    UNIQUE (user_id, session_id)
);

CREATE INDEX IF NOT EXISTS browser_live_sessions_expiry ON browser_live_sessions (expires_at);
CREATE INDEX IF NOT EXISTS browser_takeover_retention ON browser_takeover_runs (started_at);

COMMIT;
